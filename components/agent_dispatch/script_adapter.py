"""Subprocess executor that runs only fixed, built-in scripts.

The adapter accepts no command, argument or working directory from task input.
Each job gets a private temporary directory under the configured root; the
process group is reaped and the directory removed on completion or cancel.
"""
from __future__ import annotations

import copy
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .adapters import LocalReceiptAdapter
from .builtin_scripts import ALLOWED
from .errors import AdapterError, ValidationError
from .models import require_id

_PACKAGE_PARENT = str(Path(__file__).resolve().parents[1])


class FixedScriptAdapter(LocalReceiptAdapter):
    adapter_kind = "fixed_script"

    def __init__(
        self,
        executor_id: str,
        root: str | Path,
        script: str = "ok",
        profile: dict[str, Any] | None = None,
    ) -> None:
        self.executor_id = require_id(executor_id, "executor_id")
        if script not in ALLOWED:
            raise ValidationError(f"script must be one of {sorted(ALLOWED)}")
        self.script = script
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.profile = dict(profile or {})
        self._jobs: dict[str, dict[str, Any]] = {}
        self._by_key: dict[str, str] = {}
        self.counts = {
            "submit_calls": 0, "submit_acks": 0, "new_executions": 0,
            "status_calls": 0, "result_calls": 0, "cancel_calls": 0,
        }

    def stats(self) -> dict[str, int]:
        return dict(self.counts)

    def capabilities(self, executor_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return {
            "executor_id": self.executor_id,
            "platform": self.profile.get("platform", "local-subprocess"),
            "model": self.profile.get("model", "fixed-script"),
            "capabilities": list(self.profile.get("capabilities", ["text"])),
            "tools": list(self.profile.get("tools", ["shell"])),
            "adapter_kind": self.adapter_kind,
        }

    def health(self, executor_id: str) -> dict[str, Any]:
        if executor_id != self.executor_id:
            raise AdapterError("unknown executor for adapter")
        return {"executor_id": self.executor_id, "state": "online", "source": "fixed-script"}

    def _env(self) -> dict[str, str]:
        return {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONPATH": _PACKAGE_PARENT,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
            "LANG": "C.UTF-8",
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
        existing = self._by_key.get(key)
        if existing is not None:
            job = self._jobs[existing]
            if job["attempt_id"] != request.get("attempt_id"):
                raise AdapterError("idempotency key bound to another attempt")
            return copy.deepcopy(job["receipt"])
        job_id = secrets.token_hex(12)
        job_dir = self.root / job_id
        job_dir.mkdir(mode=0o700)
        result_path = job_dir / "result.json"
        try:
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, built-in script name only
                [sys.executable, "-B", "-m", "agent_dispatch.builtin_scripts", self.script, str(result_path)],
                cwd=str(job_dir),
                env=self._env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise AdapterError(f"cannot start fixed script: {exc}") from exc
        receipt = {"job_id": job_id, "state": "running", "accepted": True}
        self._jobs[job_id] = {
            "job_id": job_id,
            "idempotency_key": key,
            "attempt_id": request.get("attempt_id"),
            "state": "running",
            "receipt": receipt,
            "result": None,
            "proc": proc,
            "job_dir": job_dir,
            "result_path": result_path,
            "started_mono": time.monotonic(),
            "cancel_called": False,
        }
        self._by_key[key] = job_id
        self.counts["new_executions"] += 1
        self.counts["submit_acks"] += 1
        return copy.deepcopy(receipt)

    def _cleanup_dir(self, job: dict[str, Any]) -> None:
        job_dir = job.get("job_dir")
        if job_dir is not None:
            shutil.rmtree(job_dir, ignore_errors=True)
            job["job_dir"] = None

    def _settle(self, job: dict[str, Any]) -> str:
        if job["state"] in ("succeeded", "failed", "cancelled"):
            self._cleanup_dir(job)
            return job["state"]
        proc: subprocess.Popen[bytes] = job["proc"]
        rc = proc.poll()
        if rc is None:
            return "running"
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
        report: dict[str, Any] | None = None
        result_path: Path | None = job.get("result_path")
        if result_path is not None and result_path.exists():
            try:
                loaded = json.loads(result_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    report = loaded
            except (OSError, ValueError):
                report = None
        elapsed_ms = max(0, int((time.monotonic() - job["started_mono"]) * 1000))
        if rc == 0 and report is not None and report.get("status") in ("succeeded", "failed"):
            report.setdefault("tests", [])
            report.setdefault("files", [])
            report.setdefault("artifacts", [])
            report.setdefault("duration_ms", elapsed_ms)
            job["result"] = report
            job["state"] = report["status"]
        elif rc == 0 and report is None:
            job["result"] = {
                "status": "failed",
                "summary": "fixed script exited 0 without a result file",
                "failure_reason": "missing_result_file",
                "tests": [], "files": [], "artifacts": [],
                "duration_ms": elapsed_ms,
            }
            job["state"] = "failed"
        else:
            if report is not None and report.get("status") == "failed":
                report.setdefault("tests", [])
                report.setdefault("files", [])
                report.setdefault("artifacts", [])
                report.setdefault("duration_ms", elapsed_ms)
                report.setdefault("failure_reason", f"exit_code_{rc}")
                job["result"] = report
            else:
                job["result"] = {
                    "status": "failed",
                    "summary": f"fixed script exited with code {rc}",
                    "failure_reason": f"exit_code_{rc}",
                    "tests": [], "files": [], "artifacts": [],
                    "duration_ms": elapsed_ms,
                }
            job["state"] = "failed"
        self._cleanup_dir(job)
        job["proc"] = None
        return job["state"]

    def status(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["status_calls"] += 1
        job = self._job(executor_id, job_id)
        return {"job_id": job_id, "state": self._settle(job)}

    def result(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["result_calls"] += 1
        job = self._job(executor_id, job_id)
        state = self._settle(job)
        if state not in ("succeeded", "failed") or job["result"] is None:
            raise AdapterError(f"result not available (state={state})")
        return copy.deepcopy(job["result"])

    def cancel(self, executor_id: str, job_id: str) -> dict[str, Any]:
        self.counts["cancel_calls"] += 1
        job = self._job(executor_id, job_id)
        state = self._settle(job)
        if state in ("succeeded", "failed", "cancelled"):
            return {"job_id": job_id, "confirmed": False, "detail": "already_terminal", "state": state}
        proc: subprocess.Popen[bytes] | None = job["proc"]
        if proc is None or proc.poll() is not None:
            state = self._settle(job)
            return {"job_id": job_id, "confirmed": False, "detail": "already_terminal", "state": state}
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired as exc:  # pragma: no cover - defensive
                raise AdapterError("fixed script process did not exit after SIGKILL") from exc
        job["state"] = "cancelled"
        job["proc"] = None
        job["result"] = None
        self._cleanup_dir(job)
        return {"job_id": job_id, "confirmed": True, "detail": "process_group_reaped", "state": "cancelled"}

    def cleanup_all(self) -> None:
        """Best-effort cleanup used by tests or graceful service shutdown."""
        for job in self._jobs.values():
            if job["state"] not in ("succeeded", "failed", "cancelled"):
                try:
                    self.cancel(self.executor_id, job["job_id"])
                except AdapterError:
                    self._cleanup_dir(job)
            else:
                self._cleanup_dir(job)
