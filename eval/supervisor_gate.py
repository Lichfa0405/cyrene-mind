"""Read-only supervisor review card and an explicitly synthetic decision gate.

A fingerprint is a drift check, NOT a signature. No user-approval, apply or
deployment interface. See docs/SUPERVISOR_GATE.md for the trust boundary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from collections.abc import Sequence
from typing import Any

Record = dict[str, Any]
_TARGET = "fixture:scratch"
_INVALID = (KeyError, TypeError, ValueError, OverflowError, RecursionError)
_FAILED = (*_INVALID, OSError, subprocess.SubprocessError)


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("invalid_or_stale_supervisor_evidence")


def _digest(value: object) -> str:
    raw = json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _label(value: object) -> bool:
    return type(value) is str and bool(value.strip()) and value == value.strip()


def _identifier(value: object) -> bool:
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value) is not None


def _hash(value: object, size: int = 64) -> bool:
    return (
        type(value) is str
        and value != "0" * size
        and re.fullmatch(rf"[0-9a-f]{{{size}}}", value) is not None
    )


def _scope(files: object) -> bool:
    if type(files) is not list or not files:
        return False
    for path in files:
        if not _label(path) or not re.fullmatch(r"[A-Za-z0-9._/-]+", path):
            return False
        if any(part.casefold() in ("", ".", "..", ".git") for part in path.split("/")):
            return False
    return len(set(files)) == len(files)


def _check(task: Record, receipt: Record, review: Record) -> None:
    """Check the links; callers independently reproduce the underlying review."""
    _require(all(type(item) is dict for item in (task, receipt, review)))
    for item in (task, receipt, review):
        _require(_identifier(item["task_id"]) and item["task_id"] == task["task_id"])
        _require(type(item["version"]) is int and item["version"] == task["version"] > 0)
    _require(_label(task["defect"]))
    for items in (task["limits"], task["stop_conditions"]):
        _require(type(items) is list and bool(items) and all(_label(item) for item in items))
    _require(type(receipt["limits"]) is list and all(_label(item) for item in receipt["limits"]))
    _require(receipt["ticket_sha256"] == _digest(task))
    _require(review["receipt_sha256"] == _digest(receipt))
    _require(_hash(review["evidence_sha256"]))
    _require(_hash(task["base_sha"], 40) and task["base_sha"] == receipt["base_sha"])
    blocked = review["decision"] in ("hold", "no_go")
    _require(_hash(receipt["head_sha"], 40) or (blocked and receipt["head_sha"] is None))
    _require(blocked or receipt["head_sha"] != task["base_sha"])
    for key in ("patch_sha256", "log_sha256"):
        _require(_hash(receipt[key]) or (blocked and receipt[key] is None))
    _require(_scope(task["allowed_files"]))
    _require(_scope(receipt["changed_files"]) or (blocked and receipt["changed_files"] == []))
    _require(set(receipt["changed_files"]) <= set(task["allowed_files"]))
    _require(receipt["changed_files"] == sorted(receipt["changed_files"]))
    _require(_identifier(receipt["claim_id"]) and _identifier(receipt["executor_id"]))
    _require(_identifier(review["reviewer_id"]))
    _require(review["reviewer_id"].casefold() != receipt["executor_id"].casefold())
    _require(review["decision"] in ("approval_pending", "hold", "no_go"))
    _require(type(review["reasons"]) is list and all(_label(s) for s in review["reasons"]))
    _require(receipt["status"] in ("succeeded", "failed", "timeout", "cancelled"))
    _require(type(receipt["checks"]) is list and (blocked or bool(receipt["checks"])))
    seen = set()
    for check in receipt["checks"]:
        _require(type(check) is dict and set(check) == {"name", "exit_code"})
        _require(_label(check["name"]) and type(check["exit_code"]) is int)
        _require(check["name"] not in seen)
        seen.add(check["name"])
    if review["decision"] == "approval_pending":
        _require(receipt["status"] == "succeeded")
        _require(all(check["exit_code"] == 0 for check in receipt["checks"]))


def pending_gate(task: Record, receipt: Record, review: Record) -> Record:
    """Bind the actual execution and independent review, never a user's consent."""
    try:
        _check(task, receipt, review)
        body = {
            "schema": "supervisor-review-only-v1",
            "task_id": task["task_id"],
            "version": task["version"],
            "ticket_sha256": receipt["ticket_sha256"],
            "base_sha": task["base_sha"],
            "head_sha": receipt["head_sha"],
            "allowed_files": list(task["allowed_files"]),
            "changed_files": list(receipt["changed_files"]),
            "status": receipt["status"],
            "checks": [dict(check) for check in receipt["checks"]],
            "patch_sha256": receipt["patch_sha256"],
            "log_sha256": receipt["log_sha256"],
            "receipt_sha256": _digest(receipt),
            "review_sha256": _digest(review),
            "reviewer_id": review["reviewer_id"],
            "evidence_sha256": review["evidence_sha256"],
            "rollback_point": task["base_sha"],
            "decision": review["decision"],
            "actor": None,
            "target": None,
            "authorized": False,
            "applied": False,
            "release_ready": False,
            "requires_human_review": True,
        }
        return {"ok": True, **body, "fingerprint": _digest(body)}
    except _INVALID:
        raise ValueError("invalid_supervisor_review") from None


def gate_digest(
    task: Record,
    receipt: Record,
    review: Record,
    *,
    actor: str,
    decision: str,
    expires_at: int,
    target: str,
    rollback_point: str,
) -> str:
    """Hash the exact request and verdict; this helper grants no authority."""
    return _digest({
        "schema": "fixture-gate-v1",
        "task": task,
        "receipt": receipt,
        "review": review,
        "actor": actor,
        "decision": decision,
        "expires_at": expires_at,
        "target": target,
        "rollback_point": rollback_point,
    })


def fixture_gate(
    task: Record,
    receipt: Record,
    review: Record,
    *,
    actor: str,
    decision: str,
    expires_at: int,
    target: str = _TARGET,
) -> Record:
    """Build a test-only decision. Never accept a real ticket or runtime target."""
    try:
        _check(task, receipt, review)
        _require(task["task_id"].startswith("fixture-"))
        _require(receipt["claim_id"].startswith(("sqlite-", "fixture-")))
        _require(review["decision"] == "approval_pending")
        others = {receipt["executor_id"].casefold(), review["reviewer_id"].casefold()}
        _require(_identifier(actor) and actor.casefold() not in others)
        _require(decision in ("approved", "refused") and target == _TARGET)
        _require(type(expires_at) is int and time.time() < expires_at)
        fields: Record = {
            "actor": actor,
            "decision": decision,
            "expires_at": expires_at,
            "target": target,
            "rollback_point": task["base_sha"],
        }
        return {
            "fixture": True,
            "task_id": task["task_id"],
            "version": task["version"],
            **fields,
            "fingerprint": gate_digest(task, receipt, review, **fields),
        }
    except _INVALID:
        raise ValueError("invalid_fixture_decision") from None


def verify_fixture_gate(task: Record, receipt: Record, review: Record, gate: Record) -> bool:
    """Check a decision, including refusals. A valid refusal MUST still stop."""
    try:
        if type(gate) is not dict:
            return False
        expected = fixture_gate(
            task,
            receipt,
            review,
            actor=gate["actor"],
            decision=gate["decision"],
            target=gate["target"],
            expires_at=gate["expires_at"],
        )
        # Compare the complete JSON, including type distinctions like true vs 1.
        return _digest(expected) == _digest(gate)
    except _INVALID:
        return False


def run_fixture_demo() -> Record:
    """Only the built-in scratch case has a trial; no repo or other inputs."""
    from .supervisor_scratch import rehearse

    return rehearse()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--demo", action="store_true", required=True, help="仅演练内置合成样例")
    parser.parse_args(argv)
    try:
        report = run_fixture_demo()
        _require(report["ok"] is True)
    except _FAILED:
        print("阻断：合成演练未通过，不授权试用。", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
