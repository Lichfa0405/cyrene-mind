"""Executor adapter interface and standard-library stand-ins.

Adapters are intentionally minimal: ``capabilities``, ``health``, ``submit``,
``status``, ``cancel`` and ``result``. They receive only the minimal task
payload built by the service, never host credentials or arbitrary commands.
"""
from __future__ import annotations

import copy
import json
import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .errors import AdapterError, ValidationError
from .models import require_id, require_text

REPORT_FIELDS = {
    "status", "summary", "commit_sha", "pr_url", "files", "tests",
    "failure_reason", "artifacts", "duration_ms",
}
DEFAULT_SUCCESS_REPORT: dict[str, Any] = {
    "status": "succeeded",
    "summary": "Synthetic task completed.",
    "commit_sha": None,
    "pr_url": None,
    "files": ["result.txt"],
    "tests": [{"name": "unit", "exit_code": 0}],
    "failure_reason": None,
    "artifacts": [],
    "duration_ms": 12,
}


class ExecutorAdapter:
    """Protocol-style base class. Subclasses implement the six operations."""

    adapter_kind = "base"

    def capabilities(self, executor_id: str) -> dict[str, Any]:
        raise NotImplementedError

    def health(self, executor_id: str) -> dict[str, Any]:
        raise NotImplementedError

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def status(self, executor_id: str, job_id: str) -> dict[str, Any]:
        raise NotImplementedError

    def cancel(self, executor_id: str, job_id: str) -> dict[str, Any]:
        raise NotImplementedError

    def result(self, executor_id: str, job_id: str) -> dict[str, Any]:
        raise NotImplementedError


def _json_clone(value: Any) -> Any:
    return json.loads(json.dumps(value))


class LocalReceiptAdapter(ExecutorAdapter):
    """Optional read-only recovery. A cache miss never creates a job."""

    def lookup_receipt(self, executor_id: str, key: str, attempt_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("wrong executor")
        job = self._jobs.get(self._by_key.get(key))
        if not job or job["attempt_id"] != attempt_id or job["idempotency_key"] != key:
            raise AdapterError("unknown receipt")
        return {**job["receipt"], "attempt_id": attempt_id, "executor_id": executor_id,
                "idempotency_key": key}


class SyntheticAdapter(LocalReceiptAdapter):
    """Deterministic in-process executor for tests and the demo.

    Every distinct ``idempotency_key`` creates at most one job/execution.
    Replays return the original receipt. Behaviour is configured per new job
    from ``behaviours`` (a list consumed in order, the last one repeats).
    Behaviour keys understood here:

    - ``submit``: ``"ok"``, ``"raise"`` (fails before accepting) or
      ``"lose_ack"`` (accepts/executes, then raises: result is unknown).
    - ``status_sequence``: states returned by successive ``status`` calls;
      one of ``running``, ``succeeded``, ``failed``, ``cancelled``, ``unknown``
      or ``error`` (raises ``AdapterError``).
    - ``result``: report dict used for succeeded jobs.
    - ``result_error``: when true, ``result`` raises ``AdapterError`` (lost).
    - ``cancel_confirm``: whether ``cancel`` confirms the stop.
    """

    adapter_kind = "synthetic"

    def __init__(
        self,
        executor_id: str,
        profile: dict[str, Any] | None = None,
        behaviours: list[dict[str, Any]] | None = None,
        *,
        on_submit: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.executor_id = require_id(executor_id, "executor_id")
        self.profile = dict(profile or {})
        self.behaviours = list(behaviours or [])
        self.on_submit = on_submit
        self._jobs: dict[str, dict[str, Any]] = {}
        self._by_key: dict[str, str] = {}
        self._behaviour_index = 0
        self.counts = {
            "submit_calls": 0, "submit_acks": 0, "new_executions": 0,
            "status_calls": 0, "result_calls": 0, "cancel_calls": 0,
        }

    def stats(self) -> dict[str, int]:
        return dict(self.counts)

    def _next_behaviour(self) -> dict[str, Any]:
        if not self.behaviours:
            return {}
        index = min(self._behaviour_index, len(self.behaviours) - 1)
        self._behaviour_index += 1
        return _json_clone(self.behaviours[index])

    def capabilities(self, executor_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return {
            "executor_id": self.executor_id,
            "platform": self.profile.get("platform", "synthetic"),
            "model": self.profile.get("model", "synthetic-model"),
            "capabilities": list(self.profile.get("capabilities", ["text"])),
            "tools": list(self.profile.get("tools", ["shell"])),
            "adapter_kind": self.adapter_kind,
        }

    def health(self, executor_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return {
            "executor_id": self.executor_id,
            "state": "online",
            "source": "synthetic-adapter",
        }

    def _job(self, executor_id: str, job_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        job = self._jobs.get(job_id)
        if job is None:
            raise AdapterError(f"unknown job '{job_id}'")
        return job

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        self.counts["submit_calls"] += 1
        key = request.get("idempotency_key")
        if not isinstance(key, str) or not key:
            raise AdapterError("missing idempotency key")
        if self.on_submit is not None:
            self.on_submit(request)
        existing = self._by_key.get(key)
        if existing is not None:
            job = self._jobs[existing]
            if job["attempt_id"] != request.get("attempt_id"):
                raise AdapterError("idempotency key bound to another attempt")
            return copy.deepcopy(job["receipt"])
        behaviour = self._next_behaviour()
        mode = behaviour.get("submit", "ok")
        if mode == "raise":
            raise AdapterError("synthetic submit failed before acceptance")
        job_id = secrets.token_hex(12)
        receipt = {"job_id": job_id, "state": "running", "accepted": True}
        job = {
            "job_id": job_id,
            "idempotency_key": key,
            "attempt_id": request.get("attempt_id"),
            "attempt_no": request.get("attempt_no"),
            "task_id": (request.get("task") or {}).get("task_id"),
            "behaviour": behaviour,
            "sequence": list(behaviour.get("status_sequence", [])),
            "state": "running",
            "receipt": receipt,
            "result": None,
            "cancel_confirmed": False,
        }
        self._jobs[job_id] = job
        self._by_key[key] = job_id
        self.counts["new_executions"] += 1
        if mode == "lose_ack":
            raise AdapterError("synthetic submit acknowledgement lost")
        self.counts["submit_acks"] += 1
        return copy.deepcopy(receipt)

    def _advance(self, job: dict[str, Any]) -> str:
        if job["state"] in ("succeeded", "failed", "cancelled"):
            return job["state"]
        sequence = job["sequence"]
        if sequence:
            state = sequence.pop(0)
            if state == "error":
                raise AdapterError("synthetic status query failed")
            if state == "unknown":
                job["state"] = "unknown"
                return "unknown"
            if state in ("succeeded", "failed", "cancelled"):
                job["state"] = state
                if state == "succeeded":
                    job["result"] = _json_clone(job["behaviour"].get("result", DEFAULT_SUCCESS_REPORT))
                    job["result"]["status"] = "succeeded"
                elif state == "failed":
                    report = _json_clone(job["behaviour"].get("result", {}))
                    report["status"] = "failed"
                    report.setdefault("summary", "Synthetic task failed.")
                    report.setdefault("failure_reason", "synthetic_failure")
                    report.setdefault("tests", [])
                    job["result"] = report
                return state
            return "running"
        # No scripted sequence: finish after this poll.
        job["state"] = "succeeded"
        job["result"] = _json_clone(job["behaviour"].get("result", DEFAULT_SUCCESS_REPORT))
        job["result"]["status"] = "succeeded"
        return "succeeded"

    def status(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["status_calls"] += 1
        job = self._job(executor_id, job_id)
        state = self._advance(job)
        return {"job_id": job_id, "state": state}

    def cancel(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["cancel_calls"] += 1
        job = self._job(executor_id, job_id)
        if job["state"] in ("succeeded", "failed", "cancelled"):
            return {"job_id": job_id, "confirmed": False, "detail": "already_terminal", "state": job["state"]}
        confirm = job["behaviour"].get("cancel_confirm", True)
        if confirm:
            job["state"] = "cancelled"
            job["cancel_confirmed"] = True
            return {"job_id": job_id, "confirmed": True, "detail": "cancelled", "state": "cancelled"}
        return {"job_id": job_id, "confirmed": False, "detail": "cancel_unconfirmed", "state": job["state"]}

    def result(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["result_calls"] += 1
        job = self._job(executor_id, job_id)
        state = self._advance(job)
        if state not in ("succeeded", "failed"):
            raise AdapterError(f"result not available (state={state})")
        if job["behaviour"].get("result_error"):
            raise AdapterError("synthetic result lost")
        return _json_clone(job["result"])


class ManualHandoffAdapter(LocalReceiptAdapter):
    """Human handoff: export a minimal task sheet, import receipt/result.

    A task is never shown as running until an explicit acceptance receipt has
    been imported. No arbitrary command, external working directory or secret
    path is accepted; all files live under the configured private directory.
    """

    adapter_kind = "manual_handoff"

    def __init__(self, executor_id: str, root: str | Path, profile: dict[str, Any] | None = None) -> None:
        self.executor_id = require_id(executor_id, "executor_id")
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.profile = dict(profile or {})
        self._jobs: dict[str, dict[str, Any]] = {}
        self._by_key: dict[str, str] = {}
        self.counts = {
            "submit_calls": 0, "submit_acks": 0, "new_executions": 0,
            "status_calls": 0, "result_calls": 0, "cancel_calls": 0,
            "receipts_imported": 0, "results_imported": 0,
        }

    def stats(self) -> dict[str, int]:
        return dict(self.counts)

    def _path(self, name: str) -> Path:
        if "/" in name or "\\" in name or name.startswith(".") or not name:
            raise ValidationError("invalid handoff file name")
        return self.root / name

    def capabilities(self, executor_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return {
            "executor_id": self.executor_id,
            "platform": self.profile.get("platform", "manual"),
            "model": self.profile.get("model", "human"),
            "capabilities": list(self.profile.get("capabilities", ["text"])),
            "tools": list(self.profile.get("tools", [])),
            "adapter_kind": self.adapter_kind,
        }

    def health(self, executor_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return {"executor_id": self.executor_id, "state": "online", "source": "manual"}

    def submit(self, request: dict[str, Any]) -> dict[str, Any]:
        self.counts["submit_calls"] += 1
        key = request.get("idempotency_key")
        if not isinstance(key, str) or not key:
            raise AdapterError("missing idempotency key")
        existing = self._by_key.get(key)
        if existing is not None:
            job = self._jobs[existing]
            if job["attempt_id"] != request.get("attempt_id"):
                raise AdapterError("idempotency key bound to another attempt")
            return copy.deepcopy(job["receipt"])
        job_id = secrets.token_hex(12)
        task = request.get("task")
        if not isinstance(task, dict):
            raise AdapterError("missing minimal task payload")
        sheet = {
            "handoff_version": 1,
            "job_id": job_id,
            "executor_id": self.executor_id,
            "attempt_id": request.get("attempt_id"),
            "attempt_no": request.get("attempt_no"),
            "idempotency_key": key,
            "task": task,
            "instructions": "Import an acceptance receipt before any work; then import a result report.",
        }
        path = self._path(f"{job_id}.task.json")
        path.write_text(json.dumps(sheet, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        os.chmod(path, 0o600)
        receipt = {"job_id": job_id, "state": "awaiting_acceptance", "accepted": True}
        self._jobs[job_id] = {
            "job_id": job_id,
            "idempotency_key": key,
            "attempt_id": request.get("attempt_id"),
            "state": "awaiting_acceptance",
            "receipt": receipt,
            "result": None,
            "accepted_by": None,
        }
        self._by_key[key] = job_id
        self.counts["submit_acks"] += 1
        # Not counted as an execution until an acceptance receipt is imported.
        return copy.deepcopy(receipt)

    def _job(self, executor_id: str, job_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        job = self._jobs.get(job_id)
        if job is None:
            raise AdapterError(f"unknown job '{job_id}'")
        return job

    def import_receipt(self, job_id: str, *, accepted: bool, operator: str) -> dict[str, Any]:
        operator = require_text(operator, "operator", max_len=120)
        job = self._job(self.executor_id, job_id)
        if job["state"] != "awaiting_acceptance":
            raise ValidationError(f"job is not awaiting acceptance (state={job['state']})")
        if not isinstance(accepted, bool):
            raise ValidationError("accepted must be a boolean")
        receipt = {
            "job_id": job_id,
            "accepted": accepted,
            "operator": operator,
            "idempotency_key": job["idempotency_key"],
        }
        path = self._path(f"{job_id}.receipt.json")
        path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        os.chmod(path, 0o600)
        self.counts["receipts_imported"] += 1
        if accepted:
            job["state"] = "running"
            job["accepted_by"] = operator
            self.counts["new_executions"] += 1
        else:
            job["state"] = "failed"
            job["result"] = {
                "status": "failed",
                "summary": "Handoff declined by operator.",
                "failure_reason": "handoff_declined",
                "tests": [],
                "files": [],
                "artifacts": [],
                "duration_ms": 0,
            }
        return {"job_id": job_id, "state": job["state"], "accepted": accepted}

    def import_result(self, job_id: str, report: dict[str, Any], *, operator: str) -> dict[str, Any]:
        operator = require_text(operator, "operator", max_len=120)
        job = self._job(self.executor_id, job_id)
        if job["state"] not in ("running", "succeeded", "failed"):
            raise ValidationError(f"job has not been accepted (state={job['state']})")
        if job["state"] in ("succeeded", "failed"):
            if job["result"] == report:
                return {"job_id": job_id, "state": job["state"], "replayed": True}
            raise ValidationError("job already has a different result (terminal)")
        if not isinstance(report, dict):
            raise ValidationError("report must be an object")
        unknown = sorted(set(report) - REPORT_FIELDS)
        if unknown:
            raise ValidationError(f"report: unknown field(s): {', '.join(unknown)}")
        clean = _json_clone(report)
        clean.setdefault("status", "succeeded")
        if clean["status"] not in ("succeeded", "failed"):
            raise ValidationError("report.status must be 'succeeded' or 'failed'")
        clean.setdefault("summary", "")
        clean.setdefault("tests", [])
        clean.setdefault("files", [])
        clean.setdefault("artifacts", [])
        clean.setdefault("duration_ms", 0)
        if clean["status"] == "failed":
            clean.setdefault("failure_reason", "handoff_failed")
        path = self._path(f"{job_id}.result.json")
        stored = {"job_id": job_id, "operator": operator, "report": clean}
        path.write_text(json.dumps(stored, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        os.chmod(path, 0o600)
        job["result"] = clean
        job["state"] = clean["status"]
        self.counts["results_imported"] += 1
        return {"job_id": job_id, "state": job["state"]}

    def status(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["status_calls"] += 1
        job = self._job(executor_id, job_id)
        return {"job_id": job_id, "state": job["state"]}

    def cancel(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["cancel_calls"] += 1
        job = self._job(executor_id, job_id)
        if job["state"] in ("succeeded", "failed", "cancelled"):
            return {"job_id": job_id, "confirmed": False, "detail": "already_terminal", "state": job["state"]}
        if job["state"] == "awaiting_acceptance":
            job["state"] = "cancelled"
            return {"job_id": job_id, "confirmed": True, "detail": "withdrawn_before_acceptance", "state": "cancelled"}
        return {"job_id": job_id, "confirmed": False, "detail": "awaiting_external_confirmation", "state": job["state"]}

    def result(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["result_calls"] += 1
        job = self._job(executor_id, job_id)
        if job["state"] not in ("succeeded", "failed") or job["result"] is None:
            raise AdapterError(f"result not available (state={job['state']})")
        return _json_clone(job["result"])
