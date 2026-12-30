"""B04 one-shot operator bridge. The host gateway, not dsh-run, speaks this protocol."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import selectors
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from .errors import DispatchError
from .management import ProjectDesk
from .models import require_id
from .pull import _READ, PullAdapter
from .service import AgentDispatchService

_GATEWAY = Path("/usr/local/libexec/cyrene-dsh-bridge")
_PROTOCOL = "cyrene-dsh/1"
_LIMIT = 65536
_PROBE_SECONDS = 10
_RUN_SECONDS = 120


class _Abort(Exception):
    pass


class _Store(AgentDispatchService):
    """Open a pinned existing desk. A mistyped path must not create a store."""

    def __init__(self, desk):
        self.desk = desk
        super().__init__(str(desk.path))

    def _initialize_store(self):
        pass

    def _connect(self):
        return self.desk.connect(write=True)


class _Bridge(PullAdapter):
    def __init__(self, desk, executor):
        self.scope = (desk.scope[0], require_id(executor, "executor"), desk.scope[1])
        self.service = _Store(desk)

    def _blocked(self, db, row):
        blocked = super()._blocked(db, row)
        if blocked:
            return blocked
        profile = self._profile(db)
        if profile["platform"] != "dsh" or "text_review" not in json.loads(profile["capabilities"]):
            return "wrong_profile"
        order = self.service.desk._inspect(db, row["task_id"])
        if order["executor"] != self.scope[1] or order["profile"] != "text_review":
            return "wrong_order"
        return None

    def offered(self, attempt):
        with closing(self.service.desk.connect()) as db:
            db.execute("BEGIN")
            row = db.execute(
                _READ + " AND j.attempt_id=? AND j.state='queued'", (*self.scope, attempt)
            ).fetchone()
            return row is not None and not self._blocked(db, row)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise _Abort
    return obj


def _decode(data, nonce, probe):
    lines = data.decode("utf-8").split("\n")
    if not lines[-1]:
        lines.pop()
    if not 1 <= len(lines) <= (1 if probe else 65):
        raise _Abort
    for index, line in enumerate(lines):
        obj = json.loads(line, object_pairs_hook=_unique)
        if (
            not isinstance(obj, dict)
            or obj.get("protocol") != _PROTOCOL
            or obj.get("nonce") != nonce
        ):
            raise _Abort
        event = obj.get("event")
        if probe:
            if set(obj) != {"protocol", "nonce", "event"} or event not in (
                "ready",
                "missing_credential",
                "unavailable",
            ):
                raise _Abort
            return event
        if index < len(lines) - 1:
            if event != "progress" or set(obj) != {"protocol", "nonce", "event"}:
                raise _Abort
            continue
        if event != "result" or set(obj) != {"protocol", "nonce", "event", "summary"}:
            raise _Abort
        answer = obj["summary"]
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 4000:
            raise _Abort
        if any(not c.isprintable() and c not in "\r\n\t" for c in answer):
            raise _Abort
        return answer
    raise _Abort


def _stop_group(proc):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        if sig == signal.SIGTERM:
            time.sleep(0.05)
    proc.wait(timeout=2)


def _encode(task, nonce):
    probe = task is None
    request = {"protocol": _PROTOCOL, "nonce": nonce, "op": "probe" if probe else "review"}
    if not probe:
        request["task"] = task
    data = json.dumps(request, ensure_ascii=False, allow_nan=False).encode() + b"\n"
    if len(data) > _LIMIT:
        raise _Abort
    return data


def _review(task):
    return {key: task[key] for key in ("title", "description", "additional_requirements")}


def _fits(task):
    try:
        _encode(_review(task), "0" * 32)
    except (_Abort, ValueError):
        return False
    return True


def _exchange(task, stopped):
    probe = task is None
    nonce = secrets.token_hex(16)
    data = _encode(task, nonce)
    deadline = time.monotonic() + (_PROBE_SECONDS if probe else _RUN_SECONDS)
    with (
        tempfile.TemporaryDirectory(prefix="b04-", dir="/tmp") as cwd,
        selectors.DefaultSelector() as sel,
    ):
        if stopped():
            raise _Abort
        proc = subprocess.Popen(
            [str(_GATEWAY)],
            cwd=cwd,
            start_new_session=True,
            close_fds=True,
            env={"HOME": cwd, "LANG": "C.UTF-8", "PATH": os.defpath},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        output = bytearray()
        try:
            for stream, mode in [
                (proc.stdin, selectors.EVENT_WRITE),
                (proc.stdout, selectors.EVENT_READ),
            ]:
                os.set_blocking(stream.fileno(), False)
                sel.register(stream, mode)
            check_at = 0
            while True:
                if time.monotonic() >= check_at:
                    if stopped():
                        raise _Abort
                    check_at = time.monotonic() + 0.15
                if time.monotonic() >= deadline:
                    raise _Abort
                if not sel.get_map() and proc.poll() is not None:
                    # A helper that left children running cannot attest completion.
                    try:
                        os.killpg(proc.pid, 0)
                    except ProcessLookupError:
                        break
                    raise _Abort
                for key, mode in sel.select(0.05):
                    if mode == selectors.EVENT_WRITE:
                        data = data[os.write(key.fd, data[:4096]) :]
                        if not data:
                            sel.unregister(proc.stdin)
                            proc.stdin.close()
                    else:
                        chunk = os.read(key.fd, 8192)
                        if not chunk:
                            sel.unregister(proc.stdout)
                        output.extend(chunk)
                        if len(output) > _LIMIT:
                            raise _Abort
            if proc.returncode != 0 or stopped():
                raise _Abort
            return _decode(output, nonce, probe)
        finally:
            proc.stdin.close()
            proc.stdout.close()
            # The group can outlive its leader, even when all pipes are closed.
            _stop_group(proc)


_ERRORS = (
    DispatchError,
    OSError,
    ValueError,
    sqlite3.Error,
    subprocess.SubprocessError,
    _Abort,
    RecursionError,
    TypeError,
    KeyError,
)


def _installed():
    return (
        sys.platform.startswith("linux")
        and _GATEWAY.is_file()
        and not _GATEWAY.is_symlink()
        and os.access(_GATEWAY, os.X_OK)
        and all(
            p.stat().st_uid == 0 and not p.stat().st_mode & 0o022
            for p in [_GATEWAY, *_GATEWAY.parents]
        )
    )


def run(path, subject, project, executor, attempt):
    """One explicit attempt only. Never auto-select another job on error."""
    try:
        require_id(attempt, "attempt")
        if not _installed():
            return {"state": "not_claimed", "reason": "gateway_unavailable"}
        bridge = _Bridge(ProjectDesk(path, subject, project), executor)
        if not bridge.offered(attempt):
            return {"state": "not_claimed", "reason": "no_offer"}
        readiness = _exchange(None, lambda: False)
        if readiness != "ready":
            return {"state": "not_claimed", "reason": readiness}
    except _ERRORS:
        return {"state": "not_claimed", "reason": "preflight_failed"}
    try:
        claim = bridge.claim(attempt=attempt, accept=_fits)
        if not claim["claimed"]:
            return {"state": "not_claimed", "reason": "no_offer"}
    except _ERRORS:
        return {"state": "unconfirmed", "reason": "claim_unconfirmed"}
    job, token = claim["job_id"], claim["token"]
    try:
        task = _review(claim["task"])
        answer = _exchange(task, lambda: bridge.worker("check", job, token)["stop"])
        return bridge.worker("finish", job, token, {"status": "succeeded", "summary": answer})
    except _ERRORS:
        try:
            bridge.abandon(job, token)
        except _ERRORS:
            return {"state": "unconfirmed", "reason": "settlement_unconfirmed"}
        return {"state": "unconfirmed", "reason": "execution_unconfirmed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("db", "subject", "project", "executor", "approve-attempt"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    result = run(args.db, args.subject, args.project, args.executor, args.approve_attempt)
    print(json.dumps(result))
    return 0 if result["state"] == "succeeded" else 2


if __name__ == "__main__":
    sys.exit(main())
