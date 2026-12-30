"""Opt-in Matrix control plane. Only the trusted host can resolve session handles."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from pathlib import Path

if __package__:
    from .dispatch_view import _scope, _tag
else:
    from dispatch_view import _scope, _tag

PATH = "/matrix/api/dispatch/desk"
FIELDS = {
    "ping": set(),
    "list": {"offset"},
    "detail": {"order"},
    "create": {"profile", "executor", "title", "description", "key"},
    "pause": {"ticket"},
    "resume": {"ticket"},
    "cancel": {"ticket"},
    "assign": {"ticket", "executor"},
    "append": {"ticket", "text"},
    "approve": {"ticket"},
    "rework": {"ticket", "text"},
}


class ControlError(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


class Desk:
    def __init__(self, aggregator, directory):
        from agent_dispatch.errors import DispatchError
        from agent_dispatch.management import ProjectDesk

        self.error = DispatchError
        self.agg = aggregator
        root = Path(directory)
        scope = _scope(aggregator)
        if not root.is_absolute() or not scope or not self._enabled():
            raise ValueError("explicit dispatch controls and scope required")
        data = aggregator.db_dir.resolve()
        root = root.resolve(strict=True)
        if root == data or root in data.parents or data in root.parents:
            raise ValueError("use a dedicated dispatch directory")
        self.api = ProjectDesk(root / "agent_dispatch.db", *scope)
        self.handles = OrderedDict()
        self.lock = threading.Lock()
        self.invalid = False
        aggregator.order_desk = self

    def _enabled(self):
        cfg = json.loads(self.agg.prod_config.read_text(encoding="utf8"))
        return cfg.get("matrix_order_management") is True

    def current(self):
        try:
            valid = self._enabled() and _scope(self.agg) == self.api.scope and self.api.current()
        except (OSError, ValueError, TypeError, AttributeError):
            valid = False
        with self.lock:
            if not valid:
                self.invalid = True
                self.handles.clear()
            return not self.invalid

    def _issue(self, auth, kind, value):
        with self.lock:
            while len(self.handles) >= 2048:
                self.handles.popitem(last=False)
            handle = secrets.token_urlsafe(24)
            self.handles[handle] = (auth, kind, time.monotonic() + 600, value)
            return handle

    def _resolve(self, auth, kind, handle):
        with self.lock:
            item = self.handles.get(handle)
            if not item or item[0] != auth or item[1] != kind or item[2] <= time.monotonic():
                raise ControlError(409, "stale_handle")
            return item[3]

    def _tag(self, kind, value):
        return _tag(self.agg.dispatch_key, kind, value)

    def perform(self, body, auth, authorized):
        op = body.get("op")
        if not isinstance(op, str) or op not in FIELDS or set(body) != {"op", *FIELDS[op]}:
            raise ControlError(400, "invalid_request")
        for key, value in body.items():
            if key != "offset":
                if not isinstance(value, str):
                    raise ControlError(400, "invalid_request")
                value.encode("utf8")
        if op == "ping":
            return {}
        if op == "list":
            offset = body["offset"]
            if type(offset) is not int or offset % 100 or not 0 <= offset <= 1000000:
                raise ControlError(400, "invalid_request")
            data = self.api.listing(offset)
            agents = [
                {
                    "tag": self._tag("executor", eid),
                    "handle": self._issue(auth, "agent", eid),
                    "profiles": profiles,
                }
                for eid, profiles in data["agents"].items()
            ]
            orders = [
                {
                    "tag": self._tag("task", r["task_id"]),
                    "order": self._issue(auth, "order", r["task_id"]),
                    "title": r["title"],
                    "state": r["status"],
                }
                for r in data["orders"]
            ]
            return {"agents": agents, "orders": orders, "more": data["more"]}
        if op == "detail":
            tid = self._resolve(auth, "order", body["order"])
            item = self.api.inspect(tid)
            ticket = self._issue(auth, "ticket", (tid, item.pop("version")))
            item["tag"] = self._tag("task", item.pop("task"))
            item["executor"] = self._tag("executor", item["executor"])
            return {**item, "ticket": ticket}
        args = {k: body[k] for k in FIELDS[op]}
        if "executor" in args:
            args["executor"] = self._resolve(auth, "agent", args["executor"])
        if "ticket" in args:
            args["task"], args["version"] = self._resolve(auth, "ticket", args.pop("ticket"))
        result = self.api.apply(op, authorized=authorized, **args)
        return {"tag": self._tag("task", result["task"]), "replayed": result["replayed"]}


def handle(h):
    h.close_connection = True
    s = h.server
    if h.command != "POST":
        return h._memory_error(405, "method_not_allowed")
    if h.path != PATH or h.headers.get_all("X-Matrix-Desk") != ["1"]:
        return h._memory_error(400, "invalid_request")
    if (
        not h._host_ok()
        or len(h.headers.get_all("Host", [])) != 1
        or len(h.headers.get_all("Origin", [])) != 1
        or not h.headers.get("Origin", "").strip()
        or not h._memory_origin_ok()
    ):
        return h._memory_error(403, "forbidden_origin")
    if h.headers.get_all("Authorization") or len(h.headers.get_all("Cookie", [])) != 1:
        return h._memory_error(401, "cookie_required")
    auth, status, code = h._memory_auth_generation()
    if code:
        return h._memory_error(status, code)
    desk = s.order_desk
    if desk is None:
        return h._memory_error(403, "desk_disabled")

    def authorized():
        s.refresh_token()
        return s.secure_cookie and desk.current() and h._memory_auth_generation()[0] == auth

    try:
        body = h._memory_json_body(32768)
        if not authorized():
            return h._memory_error(403, "desk_revoked")
        result = desk.perform(body, auth, authorized)
    except ControlError as exc:
        return h._memory_error(exc.status, exc.code)
    except desk.error:
        if not authorized():
            return h._memory_error(403, "desk_revoked")
        return h._memory_error(409, "order_conflict")
    except (ValueError, TypeError, RecursionError, UnicodeError):
        return h._memory_error(400, "invalid_request")
    except (OSError, sqlite3.Error, KeyError, IndexError, AttributeError):
        return h._memory_error(503, "desk_unavailable")
    if not authorized():
        return h._memory_error(403, "desk_revoked")
    return h._json(200, {"ok": True, **result})
