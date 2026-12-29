"""Real loopback HTTP executor stub and its adapter (standard library only).

The stub listens on 127.0.0.1 with an ephemeral port and implements the same
capabilities/health/submit/status/cancel/result operations over JSON/HTTP.
It is a synthetic test double, not a production executor service.
"""
from __future__ import annotations

import copy
import json
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .adapters import DEFAULT_SUCCESS_REPORT, ExecutorAdapter
from .errors import AdapterError
from .models import require_id

_MAX_BODY = 64 * 1024


class _StubState:
    def __init__(self, executor_id: str, profile: dict[str, Any], behaviours: list[dict[str, Any]]) -> None:
        self.executor_id = executor_id
        self.profile = profile
        self.behaviours = behaviours
        self.behaviour_index = 0
        self.jobs: dict[str, dict[str, Any]] = {}
        self.by_key: dict[str, str] = {}
        self.lock = threading.Lock()
        self.counts = {
            "submit_calls": 0, "submit_acks": 0, "new_executions": 0,
            "status_calls": 0, "result_calls": 0, "cancel_calls": 0,
        }

    def next_behaviour(self) -> dict[str, Any]:
        if not self.behaviours:
            return {}
        index = min(self.behaviour_index, len(self.behaviours) - 1)
        self.behaviour_index += 1
        return copy.deepcopy(self.behaviours[index])

    def advance(self, job: dict[str, Any]) -> str:
        if job["state"] in ("succeeded", "failed", "cancelled"):
            return job["state"]
        sequence = job["sequence"]
        if sequence:
            state = sequence.pop(0)
            if state == "error":
                raise AdapterError("stub status failure")
            if state in ("succeeded", "failed"):
                job["state"] = state
                report = copy.deepcopy(job["behaviour"].get("result", DEFAULT_SUCCESS_REPORT))
                report["status"] = state
                if state == "failed":
                    report.setdefault("summary", "HTTP stub task failed.")
                    report.setdefault("failure_reason", "stub_failure")
                    report.setdefault("tests", [])
                job["result"] = report
                return state
            if state == "unknown":
                job["state"] = "unknown"
                return "unknown"
            return "running"
        job["state"] = "succeeded"
        report = copy.deepcopy(job["behaviour"].get("result", DEFAULT_SUCCESS_REPORT))
        report["status"] = "succeeded"
        job["result"] = report
        return "succeeded"


def _make_handler(state: _StubState):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AgentDispatchLoopbackStub/1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length < 0 or length > _MAX_BODY:
                raise ValueError("invalid body length")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("body must be a JSON object")
            return data

        def do_GET(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            if path == "/v1/health":
                self._send(200, {"executor_id": state.executor_id, "state": "online", "source": "loopback-http"})
                return
            if path == "/v1/capabilities":
                self._send(200, {
                    "executor_id": state.executor_id,
                    "platform": state.profile.get("platform", "loopback-http"),
                    "model": state.profile.get("model", "http-stub"),
                    "capabilities": list(state.profile.get("capabilities", ["text"])),
                    "tools": list(state.profile.get("tools", ["shell"])),
                    "adapter_kind": "loopback_http",
                })
                return
            parts = path.strip("/").split("/")
            if len(parts) in (3, 4) and parts[0] == "v1" and parts[1] == "jobs":
                job_id = parts[2]
                with state.lock:
                    job = state.jobs.get(job_id)
                    if job is None:
                        self._send(404, {"error": "unknown job"})
                        return
                    if len(parts) == 3:
                        state.counts["status_calls"] += 1
                        try:
                            value = state.advance(job)
                        except AdapterError as exc:
                            self._send(503, {"error": str(exc)})
                            return
                        self._send(200, {"job_id": job_id, "state": value})
                        return
                    if parts[3] == "result":
                        state.counts["result_calls"] += 1
                        try:
                            value = state.advance(job)
                        except AdapterError as exc:
                            self._send(503, {"error": str(exc)})
                            return
                        if value not in ("succeeded", "failed") or job["result"] is None:
                            self._send(409, {"error": "result not available", "state": value})
                            return
                        if job["behaviour"].get("result_error"):
                            self._send(503, {"error": "stub result lost"})
                            return
                        self._send(200, copy.deepcopy(job["result"]))
                        return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._read()
            except (ValueError, json.JSONDecodeError) as exc:
                self._send(400, {"error": str(exc)})
                return
            if path == "/v1/receipt":
                with state.lock:
                    key = body.get("idempotency_key")
                    job = state.jobs.get(state.by_key.get(key)) if isinstance(key, str) else None
                    if (not job or body.get("executor_id") != state.executor_id
                            or not body.get("attempt_id") or body["attempt_id"] != job["attempt_id"]):
                        self._send(404, {"error": "unknown receipt"})
                        return
                    self._send(200, {**job["receipt"], "executor_id": state.executor_id,
                                     "attempt_id": job["attempt_id"], "idempotency_key": key})
                return
            if path == "/v1/submit":
                with state.lock:
                    state.counts["submit_calls"] += 1
                    key = body.get("idempotency_key")
                    if not isinstance(key, str) or not key:
                        self._send(400, {"error": "missing idempotency_key"})
                        return
                    existing = state.by_key.get(key)
                    if existing is not None:
                        job = state.jobs[existing]
                        if job["attempt_id"] != body.get("attempt_id"):
                            self._send(409, {"error": "idempotency key bound to another attempt"})
                            return
                        self._send(200, copy.deepcopy(job["receipt"]))
                        return
                    behaviour = state.next_behaviour()
                    mode = behaviour.get("submit", "ok")
                    if mode == "raise":
                        self._send(503, {"error": "stub submit failed before acceptance"})
                        return
                    job_id = secrets.token_hex(12)
                    receipt = {"job_id": job_id, "state": "running", "accepted": True}
                    state.jobs[job_id] = {
                        "job_id": job_id, "attempt_id": body.get("attempt_id"),
                        "idempotency_key": key, "behaviour": behaviour,
                        "sequence": list(behaviour.get("status_sequence", [])),
                        "state": "running", "receipt": receipt, "result": None,
                    }
                    state.by_key[key] = job_id
                    state.counts["new_executions"] += 1
                    if mode == "lose_ack":
                        self._send(503, {"error": "stub submit acknowledgement lost", "job_created": True})
                        return
                    state.counts["submit_acks"] += 1
                    self._send(200, copy.deepcopy(receipt))
                return
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[0] == "v1" and parts[1] == "jobs" and parts[3] == "cancel":
                job_id = parts[2]
                with state.lock:
                    state.counts["cancel_calls"] += 1
                    job = state.jobs.get(job_id)
                    if job is None:
                        self._send(404, {"error": "unknown job"})
                        return
                    if job["state"] in ("succeeded", "failed", "cancelled"):
                        self._send(200, {"job_id": job_id, "confirmed": False, "detail": "already_terminal", "state": job["state"]})
                        return
                    if job["behaviour"].get("cancel_confirm", True):
                        job["state"] = "cancelled"
                        self._send(200, {"job_id": job_id, "confirmed": True, "detail": "cancelled", "state": "cancelled"})
                    else:
                        self._send(200, {"job_id": job_id, "confirmed": False, "detail": "cancel_unconfirmed", "state": job["state"]})
                return
            self._send(404, {"error": "not found"})

    return Handler


class LoopbackExecutorServer:
    """Runs the HTTP stub in a daemon thread on 127.0.0.1."""

    def __init__(self, executor_id: str, profile: dict[str, Any] | None = None, behaviours: list[dict[str, Any]] | None = None) -> None:
        self.executor_id = require_id(executor_id, "executor_id")
        self.state = _StubState(self.executor_id, dict(profile or {}), list(behaviours or []))
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, name=f"http-stub-{executor_id}", daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def stats(self) -> dict[str, int]:
        with self.state.lock:
            return dict(self.state.counts)

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2.0)


class LoopbackHttpAdapter(ExecutorAdapter):
    adapter_kind = "loopback_http"

    def __init__(self, executor_id: str, base_url: str, timeout: float = 2.0) -> None:
        self.executor_id = require_id(executor_id, "executor_id")
        if not isinstance(base_url, str) or not base_url.startswith("http://127.0.0.1:"):
            raise AdapterError("loopback HTTP adapter only accepts an http://127.0.0.1 URL")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read(500).decode("utf-8", "replace")
            raise AdapterError(f"HTTP executor returned {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AdapterError(f"HTTP executor unavailable: {exc}") from exc
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AdapterError("HTTP executor returned invalid JSON") from exc
        if not isinstance(value, dict):
            raise AdapterError("HTTP executor returned a non-object response")
        return value

    def capabilities(self, executor_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return self._request("GET", "/v1/capabilities")

    def health(self, executor_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return self._request("GET", "/v1/health")

    def lookup_receipt(self, executor_id: str, key: str, attempt_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("wrong executor")
        return self._request("POST", "/v1/receipt", {
            "executor_id": executor_id, "idempotency_key": key, "attempt_id": attempt_id,
        })

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        body = {
            "idempotency_key": request.get("idempotency_key"),
            "attempt_id": request.get("attempt_id"),
            "attempt_no": request.get("attempt_no"),
            "task": request.get("task"),
        }
        result = self._request("POST", "/v1/submit", body)
        if not result.get("accepted") or not isinstance(result.get("job_id"), str):
            raise AdapterError("HTTP executor did not acknowledge submit")
        return result

    def status(self, executor_id: str, job_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return self._request("GET", f"/v1/jobs/{urllib.parse.quote(job_id, safe='')}")

    def cancel(self, executor_id: str, job_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return self._request("POST", f"/v1/jobs/{urllib.parse.quote(job_id, safe='')}/cancel", {})

    def result(self, executor_id: str, job_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return self._request("GET", f"/v1/jobs/{urllib.parse.quote(job_id, safe='')}/result")
