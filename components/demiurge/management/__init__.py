"""Offline management proposal v1. Only a trusted host may construct a view."""

import re
import sqlite3
from pathlib import Path

from ..runtime.reader import Reader
from ..runtime.synthetic import check_state, private_dir

_JOB = re.compile("[0-9a-f]{32}")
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


def _detail(row: dict) -> dict:
    data = _summary(row)
    result = row["result"]
    if result is None:
        if data["status"] == "completed":
            raise ValueError
        return {**data, "model_calls": None, "citation_count": None}
    # The job pointer alone cannot distinguish two runs by the same owner.
    attempts = row["attempts"]
    if (not attempts or attempts[-1]["attempt_no"] != data["attempt_no"]
            or attempts[-1]["run_id"] != row["run_id"]
            or result["run_id"] != row["run_id"]):
        raise ValueError
    sources = result["sources"]
    if not isinstance(sources, list) or not isinstance(result["final_refs"], list):
        raise ValueError
    refs = [source["ref"] for source in sources]
    if refs != result["final_refs"] or any(type(ref) is not str or not ref for ref in refs):
        raise ValueError
    if len(refs) != len(set(refs)):
        raise ValueError
    if data["status"] == "completed" and result["status"] != "completed":
        raise ValueError
    calls = result["model_calls"]
    return {**data, "model_calls": None if calls is None else _count(calls),
            "citation_count": len(refs)}


def _validate(root: Path) -> None:
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError
    private_dir(root)
    check_state(root)
    # SQLite can create WAL sidecars even for a read-only main file.
    with (root / "thinker.db").open("rb") as db:
        db.seek(18)  # File format write/read versions, after the page size.
        if db.read(2) != b"\x01\x01":
            raise ValueError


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
                _validate(root)
                self._reader = Reader(root)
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
            _validate(self._root)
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
