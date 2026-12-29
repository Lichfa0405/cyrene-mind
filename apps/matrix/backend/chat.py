"""Optional single-owner adapter to Memory standalone. No model keys or local transcript."""
import http.client
import json
import os
import re
import secrets
import stat
import threading
import time
from pathlib import Path

PREFIX = "/matrix/api/chat/"
ROUTES = {PREFIX + op for op in ("status", "rooms", "new", "history", "send")}
MAX_RESPONSE = 1024 * 1024


class ChatError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def read_binding(path):
    with Path(path).open("rb") as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > 4096):
            raise ValueError("Chat binding must be a private file owned by Matrix")
        return json.loads(f.read(4097))


class MemoryChat:
    """Bound to one operator-approved Memory launch, never a client-supplied target."""
    def __init__(self, path, owner, matrix_token):
        self.path = Path(path).absolute()
        binding = read_binding(self.path)
        if (not isinstance(binding, dict) or set(binding) != {"owner_user_id", "port", "token"}
                or not isinstance(owner, str) or not owner.strip()
                or binding["owner_user_id"] != owner
                or type(binding["port"]) is not int or not 1 <= binding["port"] <= 65535
                or not isinstance(binding["token"], str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", binding["token"])
                or binding["token"] == matrix_token):
            raise ValueError("Invalid Memory launch binding")
        self.binding = binding
        self.invalid = threading.Event()
        self.lock = threading.Lock()
        self.rooms = {}
        self.pending = set()
        self.recent = {}

    def current(self):
        try:
            if read_binding(self.path) != self.binding:
                self.invalid.set()
        except (ValueError, OSError, RecursionError):
            self.invalid.set()
        return not self.invalid.is_set()

    def _call(self, session, text):
        conn = http.client.HTTPConnection("127.0.0.1", self.binding["port"], timeout=90)
        headers = {"Authorization": "Bearer " + self.binding["token"]}
        try:
            if text is None:
                conn.request("GET", "/api/history?session=" + session, headers=headers)
            else:
                data = json.dumps({"session": session, "text": text}, ensure_ascii=False).encode()
                headers["Content-Type"] = "application/json"
                conn.request("POST", "/api/chat", data, headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ChatError(502, "memory_rejected")
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ChatError(502, "response_too_large")
            payload = json.loads(raw.decode())
            if not isinstance(payload, dict):
                raise ValueError
            if text is not None:
                reply = payload.get("reply")
                if not isinstance(reply, str) or not reply.strip():
                    raise ValueError
                reply.encode()
                return {"reply": reply}
            rows = payload.get("history")
            if not isinstance(rows, list) or len(rows) > 32:
                raise ValueError
            history = []
            for row in rows:
                if (not isinstance(row, dict) or row.get("role") not in ("user", "assistant")
                        or not isinstance(row.get("content"), str)):
                    raise ValueError
                row["content"].encode()
                history.append({"role": row["role"], "content": row["content"]})
            return {"history": history}
        except (ValueError, RecursionError, OSError, http.client.HTTPException):
            raise ChatError(502, "memory_unavailable") from None
        finally:
            conn.close()

    def perform(self, op, body, auth, authorized):
        fields = {"rooms": set(), "new": set(), "history": {"room"},
                  "send": {"room", "text", "request_id"}}
        if op not in fields or set(body) != fields[op]:
            raise ChatError(400, "invalid_fields")
        now = time.monotonic()
        with self.lock:
            # Room handles are login-scoped and ephemeral. Upstream session IDs stay local.
            for key, (expiry, _) in list(self.rooms.items()):
                if expiry <= now:
                    del self.rooms[key]
            if auth not in self.rooms and len(self.rooms) >= 128:
                raise ChatError(429, "room_limit")
            rooms = self.rooms.setdefault(auth, (now + 86400, {}))[1]
            if op in ("rooms", "new"):
                if op == "new" or not rooms:
                    if len(rooms) >= 24:
                        raise ChatError(409, "room_limit")
                    rooms[secrets.token_hex(16)] = secrets.token_hex(16)
                return {"rooms": list(rooms)}
            room = body["room"]
            if type(room) is not str or room not in rooms:
                raise ChatError(404, "unknown_room")
            session = rooms[room]
            text = body.get("text")
            if op == "send":
                rid = body["request_id"]
                if (not isinstance(text, str) or not 0 < len(text.strip()) <= 8192
                        or text.strip().startswith("/") or not isinstance(rid, str)
                        or not re.fullmatch("[a-f0-9]{32}", rid)):
                    raise ChatError(400, "invalid_message")
                text = text.strip()
                text.encode()
                self.recent = {k: v for k, v in self.recent.items() if v > now}
                if (auth, rid) in self.recent or session in self.pending:
                    raise ChatError(409, "duplicate_or_busy")
                if len(self.recent) >= 4096 or len(self.pending) >= 8:
                    raise ChatError(429, "busy")
                self.recent[auth, rid] = now + 900
                self.pending.add(session)
        try:
            if not authorized():
                raise ChatError(403, "chat_revoked")
            return self._call(session, text)
        finally:
            if op == "send":
                with self.lock:
                    self.pending.discard(session)
