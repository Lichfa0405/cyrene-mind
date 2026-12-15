"""Bind the independent, offline scorer check to one submitted receipt.

This is a deterministic safety gate for the supervised trial. It is not an
attestation service. The caller must independently verify the reviewer and
archive digests; an executor's self-asserted evidence is not trusted.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

BASE = "b177df7abce843211305a4182727f3f5c5f6e735"
PROBES = "32e6f0de491a0c295414e6ff9340872f9bef2158470d061fe65fe029ef05401c"
PATCH = "20c19ab4cd72d8e34b6c1d18931b59b00ed412520f8304250bef7bd87b37372b"
_REVIEWER = "dot-supervision-evaluation"
_PUBLIC = {
    "neutral-char": ("propose", 79, 3, 0),
    "unchanged": ("hold", 76, 0, 0),
    "score-floor": ("reject", 69, 17, 24),
}


def _digest(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _hex(value: object, n: int) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]+", value) is not None and len(value) == n


def _public_ok(before: Any, after: Any) -> bool:
    if not isinstance(before, dict) or set(before) != set(_PUBLIC) or _digest(before) != _digest(after):
        return False
    for name, expected in _PUBLIC.items():
        row = before[name]
        if not isinstance(row, dict):
            return False
        metrics = tuple(row.get(k) for k in ("decision", "candidate_correct", "improved", "regressed"))
        if (_digest(metrics) != _digest(expected) or row.get("total") != 100
                or row.get("baseline_correct") != 76 or row.get("privacy_violations") != 0
                or row.get("provenance_violations") != 0
                or not _hex(row.get("observations_sha256"), 64)):
            return False
    return True


def _observed_ok(evidence: dict[str, Any]) -> bool:
    rows = evidence.get("rows")
    if not isinstance(rows, list) or len(rows) != 12:
        return False
    found: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("case_id"), str):
            return False
        label = row["case_id"]
        if not label or label in found:
            return False
        found.add(label)
        if (row.get("gate") not in ("new", "old")
                or row.get("after") != "OK" or row.get("same_observation") is not True
                or row.get("before") not in ("OK", "HOLD")
                or row.get("mutant") not in ("OK", "HOLD")
                or not _hex(row.get("observation_sha256"), 64)):
            return False
    return (sum(r["gate"] == "old" for r in rows) == 6
            and all(r["before"] == "OK" for r in rows if r["gate"] == "old")
            and any(r["before"] == "HOLD" for r in rows if r["gate"] == "new")
            and any(r["mutant"] == "HOLD" and r["gate"] == "new" for r in rows))


def make_review(receipt: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    """Never upgrade a timeout, unbound report, incomplete run or negative gate."""
    status = receipt.get("status")
    decision = "hold"
    if status != "succeeded":
        reasons = ["executor_" + status if status in ("timeout", "cancelled", "failed")
                   else "executor_not_succeeded"]
    elif not (
        receipt.get("base_sha") == evidence.get("base_sha") == BASE
        and _hex(receipt.get("head_sha"), 40)
        and receipt["head_sha"] != BASE
        and receipt["head_sha"] == evidence.get("head_sha")
        and receipt.get("patch_sha256") == PATCH
        and receipt["patch_sha256"] == evidence.get("patch_sha256")
    ):
        reasons = ["evidence_not_bound_to_candidate"]
    elif evidence.get("old_gate") is False or evidence.get("new_gate") is False:
        decision = "no_go"
        reasons = [k + "_failed" for k in ("old_gate", "new_gate") if evidence.get(k) is False]
    elif not (
        evidence.get("manifest_sha256") == PROBES
        and evidence.get("executed") is True
        and all(evidence.get(k) is True for k in ("old_gate", "new_gate",
                "baseline_reproduced", "negative_control_detected"))
        and _observed_ok(evidence)
        and _public_ok(evidence.get("public_before"), evidence.get("public_after"))
    ):
        reasons = ["independent_verification_incomplete"]
    else:
        decision = "approval_pending"
        reasons = ["synthetic_only_requires_user_review"]
    return {
        "task_id": receipt["task_id"], "version": receipt["version"], "reviewer_id": _REVIEWER,
        "receipt_sha256": _digest(receipt), "evidence_sha256": _digest(evidence),
        "decision": decision, "reasons": reasons,
    }
