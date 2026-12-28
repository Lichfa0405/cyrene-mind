"""Offline management proposal v1. Only a trusted host may construct a view."""

import re
import sqlite3
from pathlib import Path

from ..runtime.reader import Reader
from ..runtime.synthetic import check_state, private_dir

_JOB = re.compile("[0-9a-f]{32}")
# JobStore._end commits these job and attempt states together. A review
# keeps the run interrupted because the outcome of dispatch is unknown.
_SETTLED_RUN = {
    "completed": "completed", "insufficient": "insufficient", "failed": "failed",
    "timed_out": "timed_out", "interrupted": "interrupted", "review": "interrupted",
}
_STATES = frozenset({
    "queued", "running", "cancelling", "cancelled", "completed", "failed",
    "insufficient", "timed_out", "interrupted", "review",
})
_FIELDS = {"status": set(), "jobs": {"page"}, "detail": {"job_id"}}


def _count(value: int) -> int:
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError
    return value


def _state(value: str) -> str:
    if value not in _STATES:
        raise ValueError
    return value


def _summary(row: dict) -> dict:
    if not _JOB.fullmatch(row["job_id"]):
        raise ValueError
    return {"job_id": row["job_id"], "status": _state(row["status"]),
            "attempt_no": _count(row["attempt_no"])}


def _check_states(state: str, attempt: str, run: str) -> None:
    if state in _SETTLED_RUN:
        if attempt != state or run != _SETTLED_RUN[state]:
            raise ValueError
        return
    if state == "running":
        # The archive can finish before the worker commits the job outcome.
        valid = {"accepted", "running", "cancelled", *_SETTLED_RUN.values()}
        if attempt != "running" or run not in valid:
            raise ValueError
        return
    # A cancellation preserves an already terminal failure. Cancelling
    # after review or interruption also keeps the old attempt intact.
    if state == "cancelled" and attempt in ("review", "interrupted") and run == "interrupted":
        return
    expected = {"cancelling": "running", "cancelled": "cancelled"}
    if state not in expected or attempt != expected[state]:
        raise ValueError
    if run not in ("failed", "timed_out", "interrupted", "cancelled"):
        raise ValueError


def _detail(row: dict) -> dict:
    data = _summary(row)
    attempts = row["attempts"]
    number = data["attempt_no"]
    if attempts:
        if not number or _count(attempts[-1]["attempt_no"]) != number:
            raise ValueError
    elif number:
        raise ValueError
    result = row["result"]
    if result is None:
        if row["run_id"] is not None or data["status"] not in ("queued", "cancelled"):
            raise ValueError
        # A confirmed retry clears the run pointer but retains the previous
        # attempt. It may be cancelled before the worker claims it again.
        if attempts and attempts[-1]["status"] not in ("review", "interrupted"):
            raise ValueError
        return {**data, "model_calls": None, "citation_count": None}
    # The job pointer alone cannot distinguish two runs by the same owner.
    if (not attempts or attempts[-1]["run_id"] != row["run_id"]
            or result["run_id"] != row["run_id"]):
        raise ValueError
    _check_states(data["status"], attempts[-1]["status"], result["status"])
    sources = result["sources"]
    if not isinstance(sources, list) or not isinstance(result["final_refs"], list):
        raise ValueError
    refs = [source["ref"] for source in sources]
    if refs != result["final_refs"] or any(type(ref) is not str or not ref for ref in refs):
        raise ValueError
    if len(refs) != len(set(refs)):
        raise ValueError
    calls = result["model_calls"]
    return {**data, "model_calls": None if calls is None else _count(calls),
            "citation_count": len(refs)}


def _validate(root: Path) -> tuple[int, int]:
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError
    private_dir(root)
    return check_state(root, rollback_only=True)


def _valid(request: dict) -> bool:
    if type(request) is not dict or any(type(k) is not str for k in request):
        return False
    op = request.get("op")
    if type(op) is not str or op not in _FIELDS or request.keys() - {"op"} - _FIELDS[op]:
        return False
    if op == "detail":
        key = request.get("job_id")
        return type(key) is str and _JOB.fullmatch(key) is not None
    page = request.get("page", 1)
    return type(page) is int and 1 <= page <= 1_000_000


class OfflineView:
    """Local synthetic owner only. Discard the view to revoke access."""

    def __init__(self, root: Path, *, enabled: bool = False) -> None:
        self._enabled = enabled is True
        self._reader = None
        self._root = root
        if self._enabled:
            try:
                identity = _validate(root)
                reader = Reader(root)
                if reader.archive.identity != identity:
                    raise ValueError("archive changed")
                self._reader = reader
            except (ValueError, OSError, RuntimeError, AttributeError, TypeError):
                # Never lazily bind an initially missing or rejected archive.
                self._reader = None

    def query(self, request: dict) -> dict:
        """Return only versioned, allowlisted data or a static error code."""
        if not self._enabled:
            return {"v": 1, "error": "policy_denied"}
        if not _valid(request):
            return {"v": 1, "error": "validation"}
        reader = self._reader
        if reader is None:
            return {"v": 1, "error": "unavailable"}
        try:
            if _validate(self._root) != reader.archive.identity:
                raise ValueError("archive changed")
            if request["op"] == "status":
                data = {"counts": {_state(k): _count(v) for k, v in reader.stats().items()}}
            elif request["op"] == "jobs":
                page = request.get("page", 1)
                data = {"page": page, "jobs": [_summary(r) for r in reader.list(page=page)]}
            else:
                try:
                    row = reader.detail(request["job_id"])
                except KeyError as exc:
                    if exc.args == ("job_id",):
                        return {"v": 1, "error": "not_found"}
                    raise
                data = _detail(row)
            return {"v": 1, "data": data}
        except (sqlite3.Error, OSError, ValueError, TypeError, LookupError,
                RuntimeError, AttributeError, OverflowError):
            return {"v": 1, "error": "unavailable"}
