"""Verify disclosed evidence and the no-run seal. Never import or run a candidate."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from .report import BASE, BASE_CLI, DEV_CLI, HEAD, SEAL, Row, digest, report

SAVED = "861dcef1d6842d726e0ecf6ab6b2ff0c23a263297e7795a1415ed9a3bd2b7b59"
_HERE = Path(__file__).parent


def _file(name: str, expected: str) -> Row:
    path = _HERE / name
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing regular receipt")
    raw = path.read_bytes()
    if digest(raw) != expected:
        raise ValueError("receipt digest mismatch")
    data: Row = json.loads(raw)
    return data


def verify() -> Row:
    """Check immutable file pins, old-case scoring and zero-nomination status."""
    base = _file("baseline_cycle.json", BASE_CLI)
    sealed = _file("blind_seal.json", SEAL)
    recorded = _file("disclosed_receipt.json", SAVED)
    if not (
        sealed["schema"] == "blind-seal-v1"
        and sealed["baseline_sha"] == BASE
        and sealed["candidate_sha"] == HEAD
        and sealed["dev_receipt_sha256"] == DEV_CLI
        and datetime.fromisoformat(sealed["frozen_at"])
        <= datetime.fromisoformat(sealed["captured_at"])
        and sealed["blind_status"] == "not_run"
        and sealed["reason"] == "zero_nominees"
        and sealed["nominees"] == 0
        and sealed["applied"] is sealed["release_ready"] is False
        and sealed["requires_human_review"] is True
    ):
        raise ValueError("expected the no-run seal")
    suites = recorded["suites"]
    if report({name: s["cases"] for name, s in suites.items()}) != recorded:
        raise ValueError("public receipt differs from recomputed observations")
    if (
        base["dev"]["unchanged"]["baseline_correct"] != suites["dev"]["baseline_correct"]
        or base["holdout"]["baseline_correct"] != suites["disclosed_regression"]["baseline_correct"]
        or base["decision"] != "hold"
    ):
        raise ValueError("#2 public baseline differs")
    return {
        "verified": True,
        "decision": recorded["decision"],
        "blind_status": sealed["blind_status"],
        "nominees": sealed["nominees"],
        "applied": False,
        "release_ready": False,
        "requires_human_review": True,
        "disclosed_receipt_sha256": SAVED,
        "suites": {
            name: {k: v for k, v in suite.items() if k != "cases"} for name, suite in suites.items()
        },
        "dropped_required": [
            {"label": row["label"], "indices": row["lost_required"]}
            for s in suites.values()
            for row in s["cases"]
            if row["lost_required"]
        ],
    }


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("verification only: no arguments")
    print(json.dumps(verify(), indent=2, sort_keys=True, allow_nan=False))
