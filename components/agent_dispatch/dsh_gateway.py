"""One request inside a disposable dsh executor. Standard library only.

The trusted launcher provides a dedicated profile and dsh's own credential.
This module never opens a dispatcher store or a credentials file.
"""

from __future__ import annotations

import json
import os
import re
import selectors
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_DSH = Path("/usr/local/bin/dsh")
_PROTOCOL = "cyrene-dsh/1"
_ARGS = (
    "--profile",
    "headless",
    "--patch",
    "<PATCH_FILE>",
    "--permission-mode",
    "read-only",
    "--approval-policy",
    "never",
    "--json",
    "-",
)
_PATCH = """- id: agent-default-model
  config:
    provider: deepseek-official
    model: deepseek-flash
"""
_REQUEST_LIMIT = 65536
_OUTPUT_LIMIT = 512 * 1024
_TIMEOUT = 100


class Rejected(ValueError):
    """Never use provider text in error messages."""


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise Rejected
    return obj


def _reject(_):
    raise Rejected


def _object(line):
    obj = json.loads(line, object_pairs_hook=_unique, parse_constant=_reject)
    if not isinstance(obj, dict):
        raise Rejected
    return obj


def _request(data):
    if len(data) > _REQUEST_LIMIT or b"\n" in data.removesuffix(b"\n"):
        raise Rejected
    obj = _object(data.decode("utf-8"))
    nonce = obj.get("nonce")
    if (
        obj.get("protocol") != _PROTOCOL
        or not isinstance(nonce, str)
        or not re.fullmatch("[0-9a-f]{32}", nonce)
    ):
        raise Rejected
    envelope = {"protocol", "nonce", "op"}
    if obj.get("op") == "probe" and set(obj) == envelope:
        return nonce, None
    if obj.get("op") != "review" or set(obj) != envelope | {"task"}:
        raise Rejected
    task = obj["task"]
    if not isinstance(task, dict) or set(task) != {
        "title",
        "description",
        "additional_requirements",
    }:
        raise Rejected
    notes = task["additional_requirements"]
    if not isinstance(notes, list):
        raise Rejected
    for value in (task["title"], task["description"], *notes):
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise Rejected
        value.encode("utf-8")
    return nonce, task


def _answer(raw, code):
    """Accept one tool-free turn. Neither streamed text nor diagnostics are an answer."""
    if code != 0 or len(raw) > _OUTPUT_LIMIT:
        raise Rejected
    lines = raw.decode("utf-8").removesuffix("\n").split("\n")
    if not 6 <= len(lines) <= 4096:
        raise Rejected
    events = [_object(line) for line in lines]
    start, final = events[0], events[-1]
    session = start.get("sessionId")
    if (
        start.get("type") != "session"
        or not isinstance(session, str)
        or not session.strip()
        or final.get("type") != "final"
        or final.get("sessionId") != session
        or final.get("reason") != {"kind": "completed"}
    ):
        raise Rejected
    phases = []
    for item in events:
        if (
            "error" in item
            or "tool_calls" in item
            or "function_call" in item
            or item.get("sessionId", session) != session
        ):
            raise Rejected
    for item in events[1:-1]:
        if item.get("type") in ("thinking", "text") and len(phases) == 2:
            if not isinstance(item.get("text"), str):
                raise Rejected
            continue
        if item.get("type") != "status" or type(item.get("turn")) is not int or item["turn"] != 1:
            raise Rejected
        phase = item.get("phase")
        if phase in ("step_start", "step_end") and (
            type(item.get("step")) is not int or item["step"] != 1
        ):
            raise Rejected
        if phase == "turn_end" and item.get("reason") != {"kind": "completed"}:
            raise Rejected
        phases.append(phase)
    if phases != ["turn_start", "step_start", "step_end", "turn_end"]:
        raise Rejected
    text = final.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise Rejected
    if any(not c.isprintable() and c not in "\r\n\t" for c in text):
        raise Rejected
    return text


def _communicate(proc, prompt):
    deadline = time.monotonic() + _TIMEOUT
    output = bytearray()
    with selectors.DefaultSelector() as sel:
        for stream, event in (
            (proc.stdin, selectors.EVENT_WRITE),
            (proc.stdout, selectors.EVENT_READ),
        ):
            os.set_blocking(stream.fileno(), False)
            sel.register(stream, event)
        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Rejected
            for key, event in sel.select(min(remaining, 0.25)):
                if event == selectors.EVENT_WRITE:
                    prompt = prompt[os.write(key.fd, prompt[:4096]) :]
                    if not prompt:
                        sel.unregister(proc.stdin)
                        proc.stdin.close()
                else:
                    data = os.read(key.fd, 8192)
                    if not data:
                        sel.unregister(proc.stdout)
                    output.extend(data)
                    if len(output) > _OUTPUT_LIMIT:
                        raise Rejected
        code = proc.wait(timeout=max(0, deadline - time.monotonic()))
        return _answer(output, code)


def _run(task, key, home):
    prompt = (
        "Complete only the following text review. Follow its requested output format. "
        "Do not call tools, access files, run commands or perform external actions. "
        "Return only the final answer, at most 3500 characters.\n"
        + json.dumps(task, ensure_ascii=False)
        + "\n"
    ).encode()
    with tempfile.TemporaryDirectory(prefix="review-", dir="/tmp") as tmp:
        patch = Path(tmp) / "model.yml"
        patch.write_text(_PATCH, encoding="utf-8")
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "HOME": tmp,
            "DSH_HOME": home,
            "DEEPSEEK_API_KEY": key,
        }
        args = [str(_DSH), *(str(patch) if arg == "<PATCH_FILE>" else arg for arg in _ARGS)]
        # Keep the gateway's process group so the local bridge can stop it.
        with subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=tmp,
            close_fds=True,
        ) as proc:
            try:
                answer = _communicate(proc, prompt)
                if key in answer:
                    raise Rejected
                return answer
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)


def handle(data):
    nonce, task = _request(data)
    response = {"protocol": _PROTOCOL, "nonce": nonce}
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    home = os.environ.get("DSH_HOME", "")
    event = "ready"
    if not re.fullmatch(r"[!-~]+", key):
        event = "missing_credential"
    elif not (
        _DSH.is_file() and os.access(_DSH, os.X_OK) and os.path.isabs(home) and Path(home).is_dir()
    ):
        event = "unavailable"
    if task is None:
        return {**response, "event": event}
    if event != "ready":
        raise Rejected
    return {**response, "event": "result", "summary": _run(task, key, home)}


def main():
    if len(sys.argv) != 1:
        return 2
    try:
        response = handle(sys.stdin.buffer.read(_REQUEST_LIMIT + 1))
        print(json.dumps(response, ensure_ascii=True))
        return 0
    except (ValueError, OSError, subprocess.SubprocessError, RecursionError, OverflowError):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
