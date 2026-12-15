"""Rebuild the published #4 CLI summary from public, position-only case rows."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

BASE = "5ae06a21ce5c83fd98fa7d8bc1bbe705d00587f9"
HEAD = "99c2cc06f48c62f889c8d92db3b344534be34246"
BASE_CLI = "24f2a22ef1b7f1492eef0d9337edd2bf36061457adf1c1d33b5dc6fd0bbdcac1"
DEV_CLI = "9ab33d358d70ce0d5359f1371b7bbe3ae44fdf5c4830baf69e374997548aef3f"
SEAL = "42a3629dcb2afb33c8fb099f78661fc3ea585851f07160414fa1c21c408921d1"
SIZES = {"dev": 100, "focused": 16, "disclosed_regression": 12}
type Row = dict[str, Any]


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def positions(items: list[int]) -> list[int]:
    if type(items) is not list or any(type(i) is not int or i < 0 for i in items):
        raise ValueError("invalid evidence positions")
    if len(set(items)) != len(items):
        raise ValueError("duplicate evidence positions")
    return items


def check_row(row: Row) -> None:
    """Verify the index-level scoring and the filter-only contract."""
    original, selected = positions(row["original"]), positions(row["selected"])
    required, forbidden = set(positions(row["required"])), set(positions(row["forbidden"]))
    if required & forbidden or len(required) > 2 or len(original) > 2:
        raise ValueError("inconsistent evidence")
    if selected != [i for i in original if i in selected]:
        raise ValueError("not an ordered subset")

    def correct(seq: list[int]) -> bool:
        return required.issubset(seq) and forbidden.isdisjoint(seq) if required else not seq

    if row["before"] is not correct(original) or row["after"] is not correct(selected):
        raise ValueError("inconsistent case result")
    if row["lost_required"] != sorted((set(original) - set(selected)) & required):
        raise ValueError("inconsistent removal report")


def _counts(rows: Sequence[Row]) -> dict[str, int]:
    return {
        "total": len(rows),
        "baseline_correct": sum(r["before"] for r in rows),
        "candidate_correct": sum(r["after"] for r in rows),
        "improved": sum(not r["before"] and r["after"] for r in rows),
        "regressed": sum(r["before"] and not r["after"] for r in rows),
    }


def _suite(name: str, rows: list[Row]) -> Row:
    if len(rows) != SIZES[name] or len({r["label"] for r in rows}) != len(rows):
        raise ValueError("missing or duplicate public case")
    # replay.py rejects the entire run before publication if any audit fails.
    # Reconstruct the exact six flags per case used by #2's paired-v1 digest.
    checksum = hashlib.sha256(b"synthetic-paired-v1")
    for row in sorted(rows, key=lambda r: r["label"]):
        check_row(row)
        checksum.update(row["label"].encode("ascii") + b"\0")
        checksum.update(bytes((row["before"], 0, 0, row["after"], 0, 0)))
    return {
        **_counts(rows),
        "privacy_violations": 0,
        "provenance_violations": 0,
        "subset_violations": 0,
        "observations_sha256": checksum.hexdigest(),
        "cases": rows,
    }


def _cli_suite(suite: Row) -> Row:
    rows = suite["cases"]
    return {
        **{k: v for k, v in suite.items() if k not in ("cases", "subset_violations")},
        "cases": [{k: r[k] for k in ("label", "group", "before", "after")} for r in rows],
        "slices": {
            group: _counts([r for r in rows if r["group"] == group])
            for group in sorted({r["group"] for r in rows})
        },
    }


def report(cases: dict[str, list[Row]]) -> Row:
    """Only accept a full, clean disclosure reproducing the separately captured CLI."""
    if set(cases) != set(SIZES):
        raise ValueError("expected three public suites")
    suites = {name: _suite(name, rows) for name, rows in cases.items()}
    eligible = not any(s["regressed"] for s in suites.values()) and all(
        suites[name]["improved"] > 0 for name in ("dev", "focused")
    )
    summary = {
        "decision": "nominate" if eligible else "hold",
        "applied": False,
        "release_ready": False,
        "requires_human_review": True,
        "top_k": 2,
    }
    reconstructed = {
        **summary,
        "candidate": "evidence-v1",
        "independent_holdout": False,
        "proposal": None,
        "suites": {k: _cli_suite(v) for k, v in suites.items()},
    }
    raw = (json.dumps(reconstructed, sort_keys=True, indent=2) + "\n").encode()
    if digest(raw) != DEV_CLI or eligible:
        raise ValueError("public #4 CLI mismatch")
    return {
        "schema": "disclosed-replay-v1",
        "baseline_sha": BASE,
        "candidate_sha": HEAD,
        "baseline_receipt_sha256": BASE_CLI,
        "dev_receipt_sha256": DEV_CLI,
        "seal_sha256": SEAL,
        "blind_status": "not_run",
        **summary,
        "suites": suites,
    }
