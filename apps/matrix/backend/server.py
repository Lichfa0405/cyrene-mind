"""Independent Matrix HTTP server: static frontend + authenticated read-only API."""
from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
from pathlib import Path
import secrets
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

try:
    from .aggregator import DataSourceUnavailable, MatrixAggregator
except ImportError:  # direct execution: python3 apps/matrix/backend/server.py
    from aggregator import DataSourceUnavailable, MatrixAggregator


STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/matrix.js": "matrix.js",
    "/matrix.css": "matrix.css",
    "/landscape.js": "landscape.js",
    "/snapshot.js": "snapshot.js",
}

API_ROUTES = {
    "/matrix/api/overview": "overview",
    "/matrix/api/memory": "memory",
    "/matrix/api/tasks/summary": "tasks_summary",
    "/matrix/api/reflection/summary": "reflection_summary",
    "/matrix/api/runtime": "runtime",
    "/matrix/api/health": "health",
}


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def load_or_create_token(token_file: Path) -> str:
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
                 allowed_hosts, build_commit="unknown"):
        super().__init__(address, handler)
        self.static_dir = Path(static_dir).resolve()
        self.aggregator = aggregator
        self.token = token
        self.allowed_hosts = set(allowed_hosts)
        self.build_commit = build_commit
        self.started_at = time.time()


class MatrixHandler(BaseHTTPRequestHandler):
    server_version = "CyreneMatrix/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Deliberately avoid logging query strings or credentials.
        path = urlsplit(self.path).path if getattr(self, "path", None) else "-"
        sys.stderr.write("%s %s\n" % (self.command, path))

    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if status == 401:
            self.send_header("WWW-Authenticate", 'Bearer realm="cyrene-matrix"')
        if self.command == "HEAD":
            self.end_headers()
        else:
            self.end_headers()
            self.wfile.write(body)

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        return bool(host) and host in self.server.allowed_hosts

    def _origin_ok(self):
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            try:
                host = (urlsplit(origin).hostname or "").lower()
            except ValueError:
                return False
            allowed_names = {h.rsplit(":", 1)[0] if h.count(":") == 1 else h for h in self.server.allowed_hosts}
            if host not in allowed_names and host + ":80" not in self.server.allowed_hosts and host + ":443" not in self.server.allowed_hosts:
                return False
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site not in {"same-origin", "same-site", "none"}:
            return False
        return True

    def _authenticated(self):
        header = self.headers.get("Authorization") or ""
        if not header.startswith("Bearer "):
            return False
        supplied = header[7:].strip()
        return bool(supplied) and hmac.compare_digest(supplied, self.server.token)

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
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        if not head:
            self.wfile.write(data)
        return True

    def _handle_api(self, path):
        if not self._host_ok():
            self._json(403, {"ok": False, "error": "forbidden_host"})
            return
        if not self._origin_ok():
            self._json(403, {"ok": False, "error": "forbidden_origin"})
            return
        if not self._authenticated():
            self._json(401, {"ok": False, "error": "authentication_required"})
            return
        method = API_ROUTES.get(path)
        if not method:
            self._json(404, {"ok": False, "error": "not_found"})
            return
        try:
            payload = getattr(self.server.aggregator, method)()
        except DataSourceUnavailable as exc:
            payload = {
                "ok": False,
                "demo": False,
                "error": "data_source_unavailable",
                "source": exc.source,
                "generated_at": _now(),
                "read_only": True,
            }
            self._json(503, payload)
            return
        except Exception:
            self._json(500, {"ok": False, "error": "internal_error"})
            return
        status = 200
        if method == "health" and not payload.get("ok", False):
            status = 503
        self._json(status, payload)

    def _dispatch(self, head=False):
        path = urlsplit(self.path).path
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
        if not self._static(path, head=head):
            self._json(404, {"ok": False, "error": "not_found"})

    def do_GET(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch(head=True)

    def do_POST(self):
        self._json(405, {"ok": False, "error": "method_not_allowed"})

    def do_PUT(self):
        self._json(405, {"ok": False, "error": "method_not_allowed"})

    def do_DELETE(self):
        self._json(405, {"ok": False, "error": "method_not_allowed"})

    def do_PATCH(self):
        self._json(405, {"ok": False, "error": "method_not_allowed"})


def make_server(*, host, port, static_dir, aggregator, token, allowed_hosts=None,
                build_commit="unknown"):
    if allowed_hosts is None:
        actual = port
        allowed_hosts = [
            f"127.0.0.1:{actual}", f"localhost:{actual}",
            "cyrene-mind.ego093.cn", "cyrene-mind.ego093.cn:80", "cyrene-mind.ego093.cn:443",
        ]
    server = MatrixServer((host, port), MatrixHandler, static_dir=static_dir,
                          aggregator=aggregator, token=token,
                          allowed_hosts=allowed_hosts, build_commit=build_commit)
    # fix default localhost allowlists when port was ephemeral (0)
    if port == 0:
        actual = server.server_address[1]
        server.allowed_hosts = {
            f"127.0.0.1:{actual}", f"localhost:{actual}",
            "cyrene-mind.ego093.cn", "cyrene-mind.ego093.cn:80", "cyrene-mind.ego093.cn:443",
        }
    return server


def main(argv=None):
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Cyrene Matrix read-only server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18766)
    parser.add_argument("--static-dir", default=str(here.parent / "frontend"))
    parser.add_argument("--db-dir", default=os.environ.get("MATRIX_DB_DIR", "/root/cyrene-prod/data"))
    parser.add_argument("--prod-config", default=os.environ.get("MATRIX_PROD_CONFIG", "/root/cyrene-prod/app/cyrene.prod.json"))
    parser.add_argument("--deploy-commit-file", default=os.environ.get("MATRIX_DEPLOY_COMMIT_FILE", "/root/cyrene-prod/app/DEPLOYED_COMMIT.txt"))
    parser.add_argument("--token-file", default=os.environ.get("MATRIX_TOKEN_FILE", str(Path.home() / ".local/state/cyrene-matrix/token")))
    parser.add_argument("--allowed-hosts", default=os.environ.get("MATRIX_ALLOWED_HOSTS", ""))
    parser.add_argument("--build-commit", default=os.environ.get("MATRIX_BUILD_COMMIT", "unknown"))
    args = parser.parse_args(argv)
    token = load_or_create_token(Path(args.token_file))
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
                         build_commit=args.build_commit)
    if args.port == 0:
        aggregator.listen_port = server.server_address[1]
    print(f"Matrix listening on http://{args.host}:{server.server_address[1]}/", flush=True)
    print(f"Token file: {args.token_file}", flush=True)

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
