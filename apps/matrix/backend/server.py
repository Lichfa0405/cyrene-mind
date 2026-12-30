"""Independent Matrix HTTP server: authenticated static frontend + read-only API."""
from __future__ import annotations

import argparse
import hmac
import html
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import signal
import sqlite3
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

try:
    from . import chat, dispatch_control
    from .aggregator import DataSourceUnavailable, MatrixAggregator
except ImportError:  # direct execution: python3 apps/matrix/backend/server.py
    import chat
    import dispatch_control
    from aggregator import DataSourceUnavailable, MatrixAggregator


STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/chat.js": "chat.js",
    "/orders.js": "orders.js",
    "/dispatch.js": "dispatch.js",
    "/reflection.js": "reflection.js",
    "/thinker.js": "thinker.js",
    "/theme.js": "theme.js",
    "/matrix.js": "matrix.js",
    "/matrix.css": "matrix.css",
    "/landscape.js": "landscape.js",
    "/snapshot.js": "snapshot.js",
}

API_ROUTES = {
    "/matrix/api/dispatch/activity": "dispatch_activity",
    "/matrix/api/reflection/activity": "reflection_activity",
    "/matrix/api/thinker/activity": "thinker_activity",
    "/matrix/api/overview": "overview",
    "/matrix/api/memory": "memory",
    "/matrix/api/tasks/summary": "tasks_summary",
    "/matrix/api/reflection/summary": "reflection_summary",
    "/matrix/api/runtime": "runtime",
    "/matrix/api/health": "health",
}

# Keep body-bearing reads separate from aggregate endpoints. POST is a
# read-only RPC here: search text and detail keys never need to enter a URL.
MEMORY_CAPABILITIES = "/matrix/api/memory-center/capabilities"
MEMORY_SEARCH = "/matrix/api/memory-center/search"
MEMORY_DETAIL = "/matrix/api/memory-center/detail"
MEMORY_ROUTES = {MEMORY_CAPABILITIES, MEMORY_SEARCH, MEMORY_DETAIL}
MEMORY_SEARCH_KEYS = frozenset({"q", "start", "end", "kind", "source", "page", "limit", "task_status"})
MEMORY_MAX_BODY = 8192
CURSOR_TTL_SECONDS = 15 * 60
CURSOR_CAPACITY = 1024
CURSOR_PATTERN = re.compile(r"[A-Za-z0-9_-]{32}\.[0-9a-f]{64}")
CURSOR_FILTER_DEFAULTS = {"q": "", "start": None, "end": None, "kind": "all", "source": None, "limit": 20}


class InvalidCursor(ValueError):
    """A cursor is invalid, expired, evicted, or belongs to another context."""


COOKIE_NAME = "matrix_session"
SESSION_MAX_AGE = 30 * 24 * 3600


def _secure_cookie_setting():
    return os.environ.get("MATRIX_COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes"}


def _loopback_bind(host):
    # Bind a literal loopback address, not a host name whose resolution could
    # change. The current HTTPServer is IPv4 (127.0.0.0/8) only.
    try:
        return ipaddress.IPv4Address(host).is_loopback
    except ipaddress.AddressValueError:
        return False


def _unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _invalid_json_constant(_):
    raise ValueError("invalid constant")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def login_page(message=""):
    """Opaque standalone login document. It never loads app assets or data."""
    msg = ('<p class="msg">' + html.escape(message) + '</p>') if message else ""
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cyrene Matrix · 登录</title>
<style>
*{box-sizing:border-box}html,body{min-height:100%%}body{margin:0;background:#f5f6fb;color:#23253c;font:16px/1.6 Inter,"PingFang SC","Microsoft Yahei",system-ui,sans-serif;display:flex;align-items:center;justify-content:center;padding:24px}
.card{width:min(420px,100%%);background:#fff;border:1px solid #e7e8f1;border-radius:16px;padding:28px;box-shadow:0 18px 50px #2d2a5514}
.brand{font-size:13px;letter-spacing:.18em;color:#7b6ab5;text-transform:uppercase;margin-bottom:8px}
h1{margin:0 0 8px;font-size:24px;letter-spacing:-.02em}
p{margin:0 0 18px;color:#697188;font-size:14px}
label{display:block;font-size:13px;color:#4d536a;margin-bottom:7px}
input{width:100%%;border:1px solid #d9dbe8;border-radius:10px;padding:11px 12px;font:inherit;background:#fff;margin-bottom:12px}
input:focus{outline:3px solid #cfc4ff;border-color:#8f7ae0}
button{width:100%%;border:0;border-radius:10px;padding:11px 14px;background:#684bce;color:#fff;font:inherit;font-weight:600;cursor:pointer}
button:hover{background:#583db8}
.msg{margin:14px 0 0;color:#a13d3d;font-size:13px}
.note{margin-top:18px;padding-top:14px;border-top:1px solid #eef0f6;color:#8a90a5;font-size:12px}
</style></head><body>
<main class="card">
  <div class="brand">Cyrene Matrix</div>
  <h1>登录只读矩阵</h1>
  <p>本页与矩阵应用分开。未登录时不会加载前端脚本、记忆统计或任何生产数据。</p>
  <form method="post" action="/matrix/auth/login" autocomplete="off">
    <label for="token">访问令牌</label>
    <input id="token" name="token" type="password" autocomplete="off" spellcheck="false" autofocus required placeholder="输入固定访问令牌">
    <button type="submit">进入 Matrix</button>
  </form>
  %s
  <div class="note">登录成功后由服务端 HttpOnly Cookie 保持会话 30 天；令牌不写入 URL、前端脚本或页面源码。</div>
</main></body></html>""" % msg


def load_or_create_token(token_file: Path) -> str:
    """Token is fixed: env wins, otherwise the existing 0600 token file wins."""
    env_token = os.environ.get("MATRIX_ACCESS_TOKEN", "").strip()
    if env_token:
        if len(env_token) < 16:
            raise ValueError("MATRIX_ACCESS_TOKEN 长度至少 16 个字符。")
        return env_token
    if token_file.is_file():
        token = token_file.read_text(encoding="utf-8").strip()
        if len(token) >= 16:
            return token
        raise ValueError("Matrix token 文件内容无效。")
    token_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(token_file.parent, 0o700)
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    fd = os.open(str(token_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    return token


class MatrixServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, handler, *, static_dir, aggregator, token,
                 allowed_hosts, build_commit="unknown", token_file=None,
                 secure_cookie=None, revoke_file=None, memory_body_enabled=False, chat_config=None, dispatch_control_dir=None):
        if not isinstance(memory_body_enabled, bool):
            raise ValueError("memory_body_enabled must be boolean")
        if secure_cookie is None:
            secure_cookie = _secure_cookie_setting()
        if dispatch_control_dir and (secure_cookie is not True or not _loopback_bind(address[0])):
            raise ValueError("Dispatch management requires Secure cookies and a literal IPv4 loopback bind.")
        if (memory_body_enabled or chat_config) and (secure_cookie is not True or not _loopback_bind(address[0])):
            raise ValueError("Memory body requires Secure cookies and a literal IPv4 loopback bind; use a trusted HTTPS reverse proxy.")
        self.order_desk = None
        if dispatch_control_dir:
            self.order_desk = dispatch_control.Desk(aggregator, dispatch_control_dir)
        self.memory_body_enabled = memory_body_enabled
        self.memory_center = None
        self.chat = None
        if memory_body_enabled or chat_config:
            try:
                from .memory_center import MemoryCenter
            except ImportError:  # direct execution
                from memory_center import MemoryCenter
            owner = aggregator.owner
            if not isinstance(owner, str) or not owner.strip():
                raise ValueError("Memory owner authorization is required")
            self.memory_owner = owner
            self.memory_owner_config = Path(aggregator.prod_config).absolute()
            self.memory_owner_invalid = False
            if memory_body_enabled:
                self.memory_center = MemoryCenter(Path(aggregator.db_dir).resolve(), owner)
            if chat_config:
                self.chat = chat.MemoryChat(chat_config, owner, token)
        super().__init__(address, handler)
        self.static_dir = Path(static_dir).resolve()
        self.aggregator = aggregator
        self.token = token
        self.token_file = Path(token_file) if token_file else None
        self.revoke_file = Path(revoke_file) if revoke_file else None
        self.auth_revoked = False
        self.auth_generation = 0
        self.allowed_hosts = set(allowed_hosts)
        self.build_commit = build_commit
        self.started_at = time.time()
        self.sessions = {}
        self.session_lock = threading.Lock()
        self.secure_cookie = bool(secure_cookie)
        # Process-local registry only. Tokens contain a random nonce and MAC,
        # not search text, owner IDs, timestamps or raw record identifiers.
        self.cursor_secret = secrets.token_bytes(32)
        self.cursor_entries = {}
        self.cursor_clock = time.monotonic
        self.cursor_ttl = CURSOR_TTL_SECONDS
        self.cursor_capacity = CURSOR_CAPACITY

    def _check_revoke_file(self):
        """Explicit emergency revoke sentinel: exists => block all auth + clear sessions."""
        if not self.revoke_file:
            return
        with self.session_lock:
            # Observe the filesystem inside the auth lock so a delayed
            # earlier stat cannot undo a newer revocation observation.
            try:
                revoked = self.revoke_file.exists()
            except OSError:
                revoked = False
            if revoked and not self.auth_revoked:
                self.auth_revoked = True
                self.auth_generation += 1
                self.sessions.clear()
                self.cursor_entries.clear()
                sys.stderr.write("emergency_revoke sessions_revoked auth_blocked\n")
            elif not revoked and self.auth_revoked:
                self.auth_revoked = False
                sys.stderr.write("emergency_revoke_cleared auth_unblocked\n")

    def refresh_token(self):
        """Watch rotation + emergency revocation.

        Missing/unreadable/short token files deliberately do NOT revoke
        existing sessions; use the revoke sentinel for emergency revocation.
        """
        self._check_revoke_file()
        if not self.token_file:
            return
        with self.session_lock:
            # Serialize file observation and state update; reading outside
            # this lock allows a late old read to restore a rotated token.
            try:
                raw = self.token_file.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError):
                return
            if len(raw) < 16:
                return
            try:
                same = hmac.compare_digest(raw, self.token)
            except TypeError:
                return
            if not same:
                self.token = raw
                self.auth_generation += 1
                self.sessions.clear()
                self.cursor_entries.clear()
                sys.stderr.write("token_rotated sessions_revoked\n")

    def revoke_all_sessions(self):
        with self.session_lock:
            self.auth_generation += 1
            self.sessions.clear()
            self.cursor_entries.clear()

    def memory_owner_current(self):
        # The only authorized owner is bound at server startup. Revoking or
        # changing this config refuses body access until a deliberate restart;
        # silently adopting another owner would change the authority of all
        # existing sessions. No body data or path is logged on errors.
        try:
            config = json.loads(self.memory_owner_config.read_text(encoding="utf-8"))
            allowed = isinstance(config, dict) and config.get("owner_user_id") == self.memory_owner
        except (OSError, ValueError, UnicodeError):
            allowed = False
        with self.session_lock:
            if not allowed and not self.memory_owner_invalid:
                self.memory_owner_invalid = True
                self.auth_generation += 1
                self.cursor_entries.clear()
            return not self.memory_owner_invalid

    def _cursor_mac(self, value):
        return hmac.digest(self.cursor_secret, value, "sha256").hex()

    def cursor_principal(self, mechanism, credential):
        # Different cookie sessions and Bearer credentials are distinct, even
        # for the same owner. Never retain the raw credential in a cursor entry.
        return self._cursor_mac(b"principal\0" + mechanism.encode("ascii") + b"\0" + credential.encode("utf-8"))

    def cursor_filter_fingerprint(self, filters):
        payload = json.dumps({"owner": self.memory_owner, "filters": filters},
                             sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        return self._cursor_mac(b"filters\0" + payload)

    def _prune_cursors_locked(self, now):
        for nonce, entry in tuple(self.cursor_entries.items()):
            if entry[0] <= now:
                del self.cursor_entries[nonce]

    def cursor_anchor(self, token, fingerprint, auth):
        if not isinstance(token, str) or not CURSOR_PATTERN.fullmatch(token):
            raise InvalidCursor()
        nonce, signature = token.split(".", 1)
        correct = self._cursor_mac(b"cursor\0" + nonce.encode("ascii"))
        if not hmac.compare_digest(signature, correct):
            raise InvalidCursor()
        with self.session_lock:
            self._prune_cursors_locked(self.cursor_clock())
            entry = self.cursor_entries.get(nonce)
            if (entry is None or entry[1] != auth or self.auth_generation != auth[0]
                    or not hmac.compare_digest(entry[2], fingerprint)
                    or self.auth_revoked or self.memory_owner_invalid):
                raise InvalidCursor()
            return dict(entry[3])

    def issue_cursor(self, anchor, fingerprint, auth):
        with self.session_lock:
            if self.auth_generation != auth[0] or self.auth_revoked or self.memory_owner_invalid:
                raise InvalidCursor()
            now = self.cursor_clock()
            self._prune_cursors_locked(now)
            # FIFO bound keeps per-process memory finite even if a client
            # repeatedly requests first pages. Eviction never falls back to
            # offset pagination or extends another token's lifetime.
            while len(self.cursor_entries) >= self.cursor_capacity:
                del self.cursor_entries[next(iter(self.cursor_entries))]
            nonce = secrets.token_urlsafe(24)
            while nonce in self.cursor_entries:
                nonce = secrets.token_urlsafe(24)
            self.cursor_entries[nonce] = (now + self.cursor_ttl, auth, fingerprint, dict(anchor))
            return nonce + "." + self._cursor_mac(b"cursor\0" + nonce.encode("ascii"))

    def _create_session_locked(self):
        sid = secrets.token_urlsafe(32)
        now = int(time.time())
        self.sessions = {k: v for k, v in self.sessions.items() if v > now}
        self.sessions[sid] = now + SESSION_MAX_AGE
        return sid

    def create_session(self):
        with self.session_lock:
            return self._create_session_locked()

    def login_session(self, supplied):
        # Login authorization and session creation cannot straddle token
        # rotation or emergency revocation and create a fresh old-token session.
        with self.session_lock:
            if self.auth_revoked:
                return 403, None
            try:
                valid = bool(supplied) and hmac.compare_digest(supplied, self.token)
            except TypeError:
                valid = False
            if not valid:
                return 401, None
            return 303, self._create_session_locked()

    def session_valid(self, sid):
        if not sid:
            return False
        with self.session_lock:
            expiry = self.sessions.get(sid)
            if expiry is None:
                return False
            if expiry <= int(time.time()):
                self.sessions.pop(sid, None)
                return False
            return True

    def revoke_session(self, sid):
        if sid:
            with self.session_lock:
                self.sessions.pop(sid, None)


class MatrixHandler(BaseHTTPRequestHandler):
    server_version = "CyreneMatrix/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Only fixed, registered route names. Never log a caller-controlled
        # path, query, malformed request line, credential, or body.
        try:
            path = urlsplit(getattr(self, "path", "") or "").path
        except ValueError:
            path = ""
        if path not in (*STATIC_FILES, *API_ROUTES, *MEMORY_ROUTES, *chat.ROUTES, dispatch_control.PATH,
                        "/matrix/auth/login", "/matrix/auth/logout", "/matrix/auth/logout-all"):
            path = "unregistered"
        method = getattr(self, "command", "")
        if method not in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            method = "other"
        sys.stderr.write(f"{method} {path}\n")

    def _headers(self, status, ctype, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _json(self, status, payload, extra=None):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {"Referrer-Policy": "no-referrer", **(extra or {})}
        if status == 401:
            headers["WWW-Authenticate"] = 'Bearer realm="cyrene-matrix"'
        self._headers(status, "application/json; charset=utf-8", len(body), headers)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_login(self, status=200, message=""):
        body = login_page(message).encode("utf-8")
        csp = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        self._headers(status, "text/html; charset=utf-8", len(body), {"Content-Security-Policy": csp})
        if self.command != "HEAD":
            self.wfile.write(body)

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        return bool(host) and host in self.server.allowed_hosts

    def _origin_ok(self):
        origin = (self.headers.get("Origin") or "").strip()
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site not in {"same-origin", "same-site", "none"}:
            return False
        if origin.lower() == "null":
            # Referrer-Policy: no-referrer makes browsers send Origin: null on
            # same-origin form POSTs / some LAN HTTP fetches. Some browsers omit
            # Sec-Fetch-Site on non-HTTPS LAN origins, so allow empty site too;
            # cross-site signals are still rejected.
            return site in {"same-origin", "none", ""}
        if origin:
            try:
                host = (urlsplit(origin).hostname or "").lower()
            except ValueError:
                return False
            allowed_names = {h.rsplit(":", 1)[0] if h.count(":") == 1 else h for h in self.server.allowed_hosts}
            if host not in allowed_names and host + ":80" not in self.server.allowed_hosts and host + ":443" not in self.server.allowed_hosts:
                return False
        return True

    def _cookie_sid(self):
        raw = self.headers.get("Cookie") or ""
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return ""
        morsel = jar.get(COOKIE_NAME)
        return morsel.value if morsel else ""

    def _cookie_valid(self):
        return self.server.session_valid(self._cookie_sid())

    def _cookie_secure(self):
        # Never derive Secure from unverified proxy headers. HTTPS deployments
        # must explicitly set MATRIX_COOKIE_SECURE=1 after the TLS entry works.
        return bool(self.server.secure_cookie)

    def _cookie_header(self, sid, max_age):
        parts = [f"{COOKIE_NAME}={sid}", f"Max-Age={max_age}", "Path=/", "HttpOnly", "SameSite=Strict"]
        if self._cookie_secure():
            parts.append("Secure")
        return "; ".join(parts)

    def _log_origin_rejected(self):
        # Header values are untrusted and can themselves carry private text.
        sys.stderr.write("forbidden_origin\n")

    def _authenticated(self):
        if self.server.auth_revoked:
            return False
        header = self.headers.get("Authorization") or ""
        if header.startswith("Bearer "):
            supplied = header[7:].strip()
            if supplied and hmac.compare_digest(supplied, self.server.token):
                return True
        return self._cookie_valid()

    def _redirect(self, location, extra=None):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _handle_login(self):
        if not self._host_ok():
            sys.stderr.write("forbidden_host\n")
            self._json(403, {"ok": False, "error": "forbidden_host"})
            return
        if self.command in ("GET", "HEAD"):
            if not self._origin_ok():
                self._log_origin_rejected()
                self._json(403, {"ok": False, "error": "forbidden_origin"})
                return
            if self._cookie_valid():
                self._redirect("/")
            else:
                self._send_login(200)
            return
        if self.command != "POST":
            self._json(405, {"ok": False, "error": "method_not_allowed"})
            return
        # Always read the small form body before any early response, otherwise
        # an HTTP/1.1 keep-alive connection would parse the leftover body as the
        # next request line (manifesting as 501 Unsupported method token=...).
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if length <= 0 or length > 4096:
            self.close_connection = True
            self._send_login(400, "登录请求无效。")
            return
        raw = self.rfile.read(length).decode("utf-8", "ignore")
        if not self._origin_ok():
            self._log_origin_rejected()
            self._json(403, {"ok": False, "error": "forbidden_origin"})
            return
        values = parse_qs(raw, keep_blank_values=True)
        supplied = (values.get("token") or [""])[0].strip()
        self.server.refresh_token()
        status, sid = self.server.login_session(supplied)
        if status == 403:
            self._json(403, {"ok": False, "error": "auth_revoked"})
            return
        if status == 401:
            self._send_login(401, "令牌不正确，请再试一次。")
            return
        self._redirect("/", {"Set-Cookie": self._cookie_header(sid, SESSION_MAX_AGE)})

    def _handle_logout(self, all_sessions=False):
        if not self._host_ok():
            self._json(403, {"ok": False, "error": "forbidden_host"})
            return
        if not self._origin_ok():
            self._log_origin_rejected()
            self._json(403, {"ok": False, "error": "forbidden_origin"})
            return
        if self.command != "POST":
            self._json(405, {"ok": False, "error": "method_not_allowed"})
            return
        if all_sessions:
            if not self._authenticated():
                self._json(401, {"ok": False, "error": "authentication_required"})
                return
            self.server.revoke_all_sessions()
        else:
            self.server.revoke_session(self._cookie_sid())
        self._redirect("/", {"Set-Cookie": self._cookie_header("", 0)})

    def _static(self, path, head=False):
        rel = STATIC_FILES.get(path)
        if not rel:
            return False
        target = (self.server.static_dir / rel).resolve()
        try:
            target.relative_to(self.server.static_dir)
        except ValueError:
            return False
        if not target.is_file():
            return False
        data = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".js":
            ctype = "text/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        self._headers(200, ctype, len(data), {"Referrer-Policy": "no-referrer"})
        if not head:
            self.wfile.write(data)
        return True

    def _memory_origin_ok(self):
        # Bodies are more sensitive than the historical aggregate endpoint.
        # Browser cross-origin/same-site requests cannot use a different
        # allowed host or port. A no-Origin authenticated API client is valid.
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site not in {"same-origin", "none"}:
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if origin == "null":
            return site == "same-origin"
        try:
            parsed = urlsplit(origin)
            expected = urlsplit("//" + (self.headers.get("Host") or ""))
            if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
                return False
            # The actual backend is loopback-only HTTP. Permit local test
            # browsers, but a named remote HTTPS entry may not use HTTP.
            local_host = expected.hostname == "localhost" or _loopback_bind(expected.hostname or "")
            if parsed.scheme != "https" and not (parsed.scheme == "http" and local_host):
                return False
            default_port = 443 if parsed.scheme == "https" else 80
            return (parsed.hostname == expected.hostname and
                    (parsed.port or default_port) == (expected.port or default_port))
        except ValueError:
            return False

    def _memory_auth_generation(self):
        # Validate a credential and capture its authorization generation in
        # one critical section. Recheck after SQLite and before response.
        server = self.server
        header = self.headers.get("Authorization") or ""
        sid = self._cookie_sid()
        with server.session_lock:
            if server.auth_revoked:
                return None, 403, "auth_revoked"
            supplied = header[7:].strip() if header.startswith("Bearer ") else ""
            bearer_ok = False
            try:
                bearer_ok = bool(supplied) and hmac.compare_digest(supplied, server.token)
            except TypeError:
                pass
            cookie_ok = bool(sid) and server.sessions.get(sid, 0) > int(time.time())
            if not bearer_ok and not cookie_ok:
                return None, 401, "authentication_required"
            principal = server.cursor_principal("bearer", supplied) if bearer_ok else server.cursor_principal("cookie", sid)
            return (server.auth_generation, principal), 200, None

    def _memory_error(self, status, code):
        self._json(status, {"ok": False, "error": code})

    def _memory_json_body(self, maximum=MEMORY_MAX_BODY):
        lengths = self.headers.get_all("Content-Length", [])
        types = self.headers.get_all("Content-Type", [])
        if len(lengths) != 1 or len(types) != 1 or self.headers.get("Transfer-Encoding"):
            raise ValueError("invalid framing")
        if not lengths[0].isascii() or not lengths[0].isdigit():
            raise ValueError("invalid length")
        length = int(lengths[0])
        if not 0 < length <= maximum:
            raise ValueError("invalid length")
        if types[0].strip().lower() not in {"application/json", "application/json; charset=utf-8", "application/json;charset=utf-8"}:
            raise ValueError("invalid content type")
        # Limit stalled local proxy/body requests. Always close memory RPC
        # connections, including early failures with unread input.
        old_timeout = self.connection.gettimeout()
        self.connection.settimeout(3.0)
        try:
            raw = self.rfile.read(length)
        finally:
            self.connection.settimeout(old_timeout)
        if len(raw) != length:
            raise ValueError("incomplete body")
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys,
                            parse_constant=_invalid_json_constant)
        if not isinstance(result, dict):
            raise ValueError("object required")
        return result

    def _memory_records(self, center, body, auth):
        if not body.keys() <= MEMORY_SEARCH_KEYS | {"pagination", "cursor"}:
            raise ValueError("unknown filter")
        mode = body.pop("pagination", "offset")
        if mode == "offset":
            if "cursor" in body:
                raise ValueError("cursor requires cursor pagination")
            return center.records(**body)
        if mode != "cursor" or "page" in body:
            raise ValueError("invalid pagination")
        token = body.pop("cursor", None)
        filters = {**CURSOR_FILTER_DEFAULTS, **body}
        fingerprint = self.server.cursor_filter_fingerprint(filters)
        anchor = None if token is None else self.server.cursor_anchor(token, fingerprint, auth)
        result = center.records(**filters, cursor_mode=True, anchor=anchor)
        # The adapter frontier is trusted internal data, never a client field.
        # Deliberately strip it (and the useless offset page number).
        next_anchor = result.pop("next_anchor")
        result.pop("page", None)
        has_more = result.get("has_more")
        if type(has_more) is not bool or (has_more and not isinstance(next_anchor, dict)) or (not has_more and next_anchor is not None):
            raise RuntimeError("invalid internal cursor result")
        result["next_cursor"] = self.server.issue_cursor(next_anchor, fingerprint, auth) if has_more else None
        return result

    def _handle_chat(self, path):
        self.close_connection = True
        if not self._host_ok() or not self._memory_origin_ok():
            return self._memory_error(403, "forbidden_origin")
        auth, status, code = self._memory_auth_generation()
        if code:
            return self._memory_error(status, code)
        if self.path != path:
            return self._memory_error(400, "invalid_request")
        op = path.removeprefix(chat.PREFIX)
        if self.command != ("GET" if op == "status" else "POST"):
            return self._memory_error(405, "method_not_allowed")
        client = self.server.chat
        if client is None:
            if op == "status":
                return self._json(200, {"ok": True, "enabled": False})
            return self._memory_error(403, "chat_disabled")

        def authorized():
            self.server.refresh_token()
            return (self.server.secure_cookie and self.server.memory_owner_current()
                    and client.current() and self._memory_auth_generation()[0] == auth)

        if not authorized():
            return self._memory_error(403, "chat_revoked")
        if op == "status":
            return self._json(200, {"ok": True, "enabled": True})
        try:
            body = self._memory_json_body(65536)
            data = client.perform(op, body, auth, authorized)
        except chat.ChatError as exc:
            return self._memory_error(exc.status, exc.code)
        except (OSError, ValueError, RecursionError):
            return self._memory_error(400, "invalid_request")
        if not authorized():
            return self._memory_error(403, "chat_revoked")
        self._json(200, {"ok": True, **data})

    def _handle_memory_center(self, path):
        # Early response must not leave unread bytes on a keep-alive socket.
        self.close_connection = True
        if not self._host_ok():
            return self._memory_error(403, "forbidden_host")
        if not self._memory_origin_ok():
            self._log_origin_rejected()
            return self._memory_error(403, "forbidden_origin")
        generation, status, code = self._memory_auth_generation()
        if code:
            return self._memory_error(status, code)
        # No subject/filter text or identifiers belong in URLs, even for GET.
        if "?" in self.path or "#" in self.path:
            return self._memory_error(400, "invalid_request")
        expected_method = "GET" if path == MEMORY_CAPABILITIES else "POST"
        if self.command != expected_method:
            return self._memory_error(405, "method_not_allowed")
        if not self.server.memory_body_enabled:
            if path == MEMORY_CAPABILITIES:
                return self._json(200, {"ok": True, "enabled": False, "kinds": [], "categories": [], "sources": []})
            return self._memory_error(403, "memory_body_disabled")
        if not self.server.secure_cookie or not self.server.memory_owner_current():
            return self._memory_error(403, "memory_authorization_unavailable")
        try:
            center = self.server.memory_center
            if path == MEMORY_CAPABILITIES:
                result = {**center.capabilities(), "enabled": True, "cursor_pagination": True}
            else:
                body = self._memory_json_body()
                if path == MEMORY_SEARCH:
                    result = self._memory_records(center, body, generation)
                else:
                    if set(body) != {"kind", "id"}:
                        raise ValueError("invalid detail")
                    result = {"item": center.detail(body["kind"], body["id"])}
        except InvalidCursor:
            # An observed revoke during a slow cursor query is an auth
            # failure, not merely a pagination error. Otherwise keep malformed,
            # expired, evicted and mismatched tokens indistinguishable.
            if not self.server.memory_owner_current():
                return self._memory_error(403, "memory_authorization_unavailable")
            self.server.refresh_token()
            current, status, code = self._memory_auth_generation()
            if code:
                return self._memory_error(status, code)
            if current != generation:
                return self._memory_error(403, "memory_authorization_unavailable")
            return self._memory_error(400, "invalid_cursor")
        except (ValueError, UnicodeError, TimeoutError, RecursionError, TypeError):
            return self._memory_error(400, "invalid_request")
        except LookupError:
            return self._memory_error(404, "not_found")
        except (DataSourceUnavailable, sqlite3.Error):
            return self._memory_error(503, "data_source_unavailable")
        except Exception:
            return self._memory_error(500, "internal_error")
        # Serialize first, then check the fixed owner, revocation and token
        # generation immediately before the response delivery boundary.
        try:
            encoded = json.dumps({**result, "ok": True}, ensure_ascii=False,
                                 separators=(",", ":")).encode("utf-8")
        except (ValueError, TypeError, UnicodeError):
            return self._memory_error(500, "internal_error")
        if not self.server.memory_owner_current():
            return self._memory_error(403, "memory_authorization_unavailable")
        self.server.refresh_token()
        current_generation, status, code = self._memory_auth_generation()
        if code:
            return self._memory_error(status, code)
        if generation != current_generation:
            return self._memory_error(403, "memory_authorization_unavailable")
        self._headers(200, "application/json; charset=utf-8", len(encoded))
        self.wfile.write(encoded)

    def _handle_api(self, path):
        if not self._host_ok():
            self._json(403, {"ok": False, "error": "forbidden_host"})
            return
        if not self._origin_ok():
            self._log_origin_rejected()
            self._json(403, {"ok": False, "error": "forbidden_origin"})
            return
        if self.server.auth_revoked:
            self._json(403, {"ok": False, "error": "auth_revoked"})
            return
        if not self._authenticated():
            self._json(401, {"ok": False, "error": "authentication_required"})
            return
        if path in ("/matrix/api/thinker/activity", "/matrix/api/reflection/activity", "/matrix/api/dispatch/activity"):
            if self.path != path:
                return self._json(400, {"ok": False, "error": "invalid_request"})
            auth, status, code = self._memory_auth_generation()
            if code:
                return self._json(status, {"ok": False, "error": code})
        method = API_ROUTES.get(path)
        if not method:
            self._json(404, {"ok": False, "error": "not_found"})
            return
        try:
            payload = getattr(self.server.aggregator, method)()
        except DataSourceUnavailable as exc:
            self._json(503, {
                "ok": False, "demo": False, "error": "data_source_unavailable",
                "source": exc.source, "generated_at": _now(), "read_only": True,
            })
            return
        except Exception:
            self._json(500, {"ok": False, "error": "internal_error"})
            return
        if method in ("thinker_activity", "reflection_activity", "dispatch_activity"):
            self.server.refresh_token()
            if self._memory_auth_generation()[0] != auth:
                return self._json(403, {"ok": False, "error": "auth_revoked"})
        status = 503 if method == "health" and not payload.get("ok", False) else 200
        self._json(status, payload)

    def _dispatch(self, head=False):
        self.server.refresh_token()
        path = urlsplit(self.path).path
        if path == dispatch_control.PATH:
            return dispatch_control.handle(self)
        if path == "/matrix/auth/login":
            self._handle_login()
            return
        if path == "/matrix/auth/logout":
            self._handle_logout()
            return
        if path == "/matrix/auth/logout-all":
            self._handle_logout(all_sessions=True)
            return
        if path in chat.ROUTES:
            return self._handle_chat(path)
        if path in MEMORY_ROUTES:
            self._handle_memory_center(path)
            return
        if path.startswith("/matrix/api/"):
            if self.command not in ("GET", "HEAD"):
                self._json(405, {"ok": False, "error": "method_not_allowed"})
                return
            self._handle_api(path)
            return
        if self.command not in ("GET", "HEAD"):
            self._json(405, {"ok": False, "error": "method_not_allowed"})
            return
        if not self._host_ok():
            self._json(403, {"ok": False, "error": "forbidden_host"})
            return
        if not self._cookie_valid():
            if path in ("/", "/index.html"):
                self._send_login(200)
            else:
                self._json(401, {"ok": False, "error": "authentication_required"})
            return
        if not self._static(path, head=head):
            self._json(404, {"ok": False, "error": "not_found"})

    def do_GET(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch(head=True)

    def do_POST(self):
        self.server.refresh_token()
        path = urlsplit(self.path).path
        if path == dispatch_control.PATH:
            return dispatch_control.handle(self)
        if path == "/matrix/auth/login":
            self._handle_login()
        elif path == "/matrix/auth/logout":
            self._handle_logout()
        elif path == "/matrix/auth/logout-all":
            self._handle_logout(all_sessions=True)
        elif path in chat.ROUTES:
            self._handle_chat(path)
        elif path in MEMORY_ROUTES:
            self._handle_memory_center(path)
        else:
            self.close_connection = True
            self._json(405, {"ok": False, "error": "method_not_allowed"})

    def do_PUT(self):
        self.close_connection = True
        self._json(405, {"ok": False, "error": "method_not_allowed"})

    def do_DELETE(self):
        self.close_connection = True
        self._json(405, {"ok": False, "error": "method_not_allowed"})

    def do_PATCH(self):
        self.close_connection = True
        self._json(405, {"ok": False, "error": "method_not_allowed"})


def make_server(*, host, port, static_dir, aggregator, token, allowed_hosts=None,
                build_commit="unknown", token_file=None, secure_cookie=None,
                revoke_file=None, memory_body_enabled=False, chat_config=None, dispatch_control_dir=None):
    if allowed_hosts is None:
        actual = port
        allowed_hosts = [f"127.0.0.1:{actual}", f"localhost:{actual}"]
    server = MatrixServer((host, port), MatrixHandler, static_dir=static_dir,
                          aggregator=aggregator, token=token,
                          allowed_hosts=allowed_hosts, build_commit=build_commit,
                          token_file=token_file, secure_cookie=secure_cookie,
                          revoke_file=revoke_file, memory_body_enabled=memory_body_enabled, chat_config=chat_config,
                          dispatch_control_dir=dispatch_control_dir)
    if port == 0:
        actual = server.server_address[1]
        server.allowed_hosts = {f"127.0.0.1:{actual}", f"localhost:{actual}"}
    return server


def main(argv=None):
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Cyrene Matrix read-only server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18766)
    parser.add_argument("--static-dir", default=str(here.parent / "frontend"))
    parser.add_argument("--db-dir", default=os.environ.get("MATRIX_DB_DIR", "./data"))
    parser.add_argument("--prod-config", default=os.environ.get("MATRIX_PROD_CONFIG", "./cyrene.prod.json"))
    parser.add_argument("--deploy-commit-file", default=os.environ.get("MATRIX_DEPLOY_COMMIT_FILE", ""))
    parser.add_argument("--token-file", default=os.environ.get("MATRIX_TOKEN_FILE", str(Path.home() / ".local/state/cyrene-matrix/token")))
    parser.add_argument("--revoke-file", default=os.environ.get("MATRIX_REVOKE_FILE", ""))
    parser.add_argument("--allowed-hosts", default=os.environ.get("MATRIX_ALLOWED_HOSTS", ""))
    parser.add_argument("--build-commit", default=os.environ.get("MATRIX_BUILD_COMMIT", "unknown"))
    body_setting = os.environ.get("MATRIX_MEMORY_BODY_ENABLED", "0")
    if body_setting not in {"0", "1"}:
        parser.error("MATRIX_MEMORY_BODY_ENABLED must be 0 or 1")
    parser.add_argument("--memory-body-enabled", action="store_true", default=body_setting == "1",
                        help="Explicitly enable read-only memory text via trusted HTTPS proxy")
    args = parser.parse_args(argv)
    if args.memory_body_enabled and (not _secure_cookie_setting() or not _loopback_bind(args.host)):
        parser.error("Memory body requires MATRIX_COOKIE_SECURE=1 and literal IPv4 loopback bind")
    token_path = Path(args.token_file)
    token = load_or_create_token(token_path)
    # Env token wins and is fixed; otherwise watch the token file for rotation.
    watch_token_file = None if os.environ.get("MATRIX_ACCESS_TOKEN", "").strip() else token_path
    revoke_path = Path(args.revoke_file) if args.revoke_file.strip() else token_path.with_name(token_path.name + ".revoke")
    aggregator = MatrixAggregator(
        args.db_dir, args.prod_config,
        deploy_commit_file=args.deploy_commit_file or None,
        build_commit=args.build_commit,
        listen_host=args.host, listen_port=args.port,
    )
    allowed = None
    if args.allowed_hosts.strip():
        allowed = [x.strip().lower() for x in args.allowed_hosts.split(",") if x.strip()]
    server = make_server(host=args.host, port=args.port, static_dir=args.static_dir,
                         aggregator=aggregator, token=token, allowed_hosts=allowed,
                         build_commit=args.build_commit, token_file=watch_token_file,
                         revoke_file=revoke_path, memory_body_enabled=args.memory_body_enabled,
                         chat_config=os.environ.get("MATRIX_CHAT_CONFIG"),
                         dispatch_control_dir=os.environ.get("MATRIX_DISPATCH_CONTROL_DIR"))
    if args.port == 0:
        aggregator.listen_port = server.server_address[1]
    print(f"Matrix listening on http://{args.host}:{server.server_address[1]}/", flush=True)
    print(f"Token file: {args.token_file} (fixed across restarts)", flush=True)

    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
