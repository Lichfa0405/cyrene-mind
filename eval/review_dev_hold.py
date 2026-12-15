"""Adapter for the evidence-v1 pre-nomination HOLD, not a new holdout score.

Only the disclosed developer suites can enter this path. Their rows omit
individual safety flags, so accept exactly zero violations and reproduce the
Core synthetic-paired-v1 digest with those flags fixed to false. A future
receipt with other evidence requires a separate schema, never a fallback.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from typing import Any

type Record = dict[str, Any]
_SIZES = {
    "dev": {"single_hop": 20, "multi_hop": 20, "temporal": 20, "update": 20, "refusal": 20},
    "focused": {
        "related_missing": 6,
        "paraphrase": 5,
        "current_conflict": 2,
        "harmless_extra": 1,
        "historical": 1,
        "compound": 1,
    },
    "disclosed_regression": {
        "single_hop": 2,
        "multi_hop": 2,
        "temporal": 2,
        "update": 2,
        "refusal": 4,
    },
}
_FLAGS = {"applied": False, "release_ready": False, "requires_human_review": True}
_SEAL = {"blind_status": "not_run", "reason": "zero_nominees", "nominees": 0}
_COUNTS = ("total", "baseline_correct", "candidate_correct", "improved", "regressed")


def _same(actual: object, expected: object) -> None:
    """Do not coerce a bool or float to an integer while comparing JSON."""
    if json.dumps(actual, sort_keys=True, allow_nan=False) != json.dumps(expected, sort_keys=True):
        raise ValueError("inconsistent disclosed evidence")


def _summary(rows: list[Record]) -> Record:
    return {
        "total": len(rows),
        "baseline_correct": sum(row["before"] for row in rows),
        "candidate_correct": sum(row["after"] for row in rows),
        "improved": sum(not row["before"] and row["after"] for row in rows),
        "regressed": sum(row["before"] and not row["after"] for row in rows),
    }


def _suite(name: str, suite: Record) -> Record:
    rows = suite["cases"]
    if type(rows) is not list or len(rows) != sum(_SIZES[name].values()):
        raise ValueError("incomplete suite")
    pairs: dict[str, bytes] = {}
    for row in rows:
        label = row["label"]
        if (
            set(row) != {"label", "group", "before", "after"}
            or not re.fullmatch(r"syn-[a-z0-9-]{1,60}", label)
            or label in pairs
            or type(row["before"]) is not bool
            or type(row["after"]) is not bool
        ):
            raise ValueError("malformed row")
        pairs[label] = bytes((row["before"], 0, 0, row["after"], 0, 0))
    _same(Counter(row["group"] for row in rows), _SIZES[name])
    digest = hashlib.sha256(b"synthetic-paired-v1")
    for label in sorted(pairs):
        digest.update(label.encode("ascii") + b"\0" + pairs[label])
    counts = {
        **_summary(rows),
        "slices": {key: _summary([r for r in rows if r["group"] == key]) for key in _SIZES[name]},
        "privacy_violations": 0,
        "provenance_violations": 0,
        "observations_sha256": digest.hexdigest(),
    }
    _same(suite, {**counts, "cases": rows})
    return counts


def _check_positions(row: Record) -> None:
    fields = ("original", "selected", "required", "forbidden", "lost_required")
    if set(row) != {"label", "group", "before", "after", *fields}:
        raise ValueError("unexpected disclosed row")
    for field in fields:
        ids = row[field]
        if (
            type(ids) is not list
            or len(set(ids)) != len(ids)
            or any(type(i) is not int or i < 0 for i in ids)
        ):
            raise ValueError("invalid fixture positions")
    original, selected = row["original"], row["selected"]
    remaining = iter(original)
    if len(original) > 2 or not all(index in remaining for index in selected):
        raise ValueError("not a subsequence")
    required, forbidden = set(row["required"]), set(row["forbidden"])
    if required & forbidden:
        raise ValueError("inconsistent answer key")
    for ids, outcome in ((original, "before"), (selected, "after")):
        correct = required.issubset(ids) and forbidden.isdisjoint(ids) if required else not ids
        _same(row[outcome], correct)
    _same(row["lost_required"], sorted((required & set(original)) - set(selected)))


def _check_audit(audit: Record, pins: Record, suites: Record) -> None:
    """Bind the independently scored public rows without importing any scoring or candidate code."""
    checks = audit["suites"]
    _same(
        audit,
        {
            "schema": "disclosed-replay-v1",
            **{
                k: pins[k]
                for k in ("baseline_sha", "candidate_sha", "seal_sha256", "baseline_receipt_sha256")
            },
            "dev_receipt_sha256": pins["receipt_sha256"],
            "suites": checks,
            "decision": "hold",
            "blind_status": "not_run",
            "top_k": 2,
            **_FLAGS,
        },
    )
    if set(checks) != set(suites):
        raise ValueError("incomplete disclosed review")
    for name, dev in suites.items():
        check = checks[name]
        rows = check["cases"]
        _same(
            check,
            {
                **{k: v for k, v in dev.items() if k not in ("cases", "slices")},
                "cases": rows,
                "subset_violations": 0,
            },
        )
        for row in rows:
            _check_positions(row)
        paired = [{key: row[key] for key in ("label", "group", "before", "after")} for row in rows]
        _same(
            sorted(paired, key=lambda row: row["label"]),
            sorted(dev["cases"], key=lambda row: row["label"]),
        )
    losses = [
        r for r in checks["disclosed_regression"]["cases"] if r["label"] == "syn-hold-v1-reschedule"
    ]
    _same(len(losses), 1)
    for key, ids in {
        "required": [1, 2],
        "original": [1, 2],
        "selected": [1],
        "lost_required": [2],
    }.items():
        _same(losses[0][key], ids)


def validate_dev_hold(pins: Record, report: Record, seal: Record, audit: Record) -> Record:
    """A sealed, unspent blind suite is a non-run, not a positive or negative measurement."""
    _same(
        seal,
        {
            **{
                k: pins[k]
                for k in (
                    "baseline_sha",
                    "candidate_sha",
                    "lock_sha",
                    "frozen_at",
                    "fixture_sha256",
                    "scorer_sha256",
                )
            },
            "schema": "blind-seal-v1",
            "dev_receipt_sha256": pins["receipt_sha256"],
            "captured_at": seal["captured_at"],
            **_FLAGS,
            **_SEAL,
        },
    )
    suites = report["suites"]
    _same(
        report,
        {
            "suites": suites,
            "independent_holdout": False,
            "candidate": "evidence-v1",
            "decision": "hold",
            "top_k": 2,
            "proposal": None,
            **_FLAGS,
        },
    )
    if set(suites) != set(_SIZES):
        raise ValueError("wrong suites")
    summaries = {name: _suite(name, suites[name]) for name in _SIZES}
    labels = [r["label"] for suite in suites.values() for r in suite["cases"]]
    if len(set(labels)) != len(labels):
        raise ValueError("overlapping public suites")
    regressions = [
        (row["label"], row["group"])
        for row in suites["disclosed_regression"]["cases"]
        if row["before"] and not row["after"]
    ]
    # Only this known failure is explained by the public diagnostic. Do not
    # silently attach that explanation to a different or successful result.
    if regressions != [("syn-hold-v1-reschedule", "update")] or any(
        summaries[k]["regressed"] or not summaries[k]["improved"] for k in ("dev", "focused")
    ):
        raise ValueError("not the disclosed reschedule regression")
    _check_audit(audit, pins, suites)
    return {
        **_SEAL,
        "source": "development-hold-v1",
        "verdict": "hold",
        "reasons": ["case_regression", "zero_nominees"],
        "independent_holdout": False,
        "suites": summaries,
        "seal_captured_at": seal["captured_at"],
        "diagnosis": "旧回归题中，放映会同时改了开场时间和地点。原来两条证据都能找回，候选保留了新时间，却删掉了新场地。",
        "next_step": "保留原策略。下一轮先验证多项信息分散在不同记录时能否一起保留，再决定是否提名。",
    }


def dev_heading(pack: Record) -> list[str]:
    """Lead with the veto and make the three different evidence sources explicit."""
    suites = pack["suites"]
    old = suites["disclosed_regression"]
    lines = [
        "# 召回候选复核 | 开发阶段暂缓（HOLD）",
        "",
        "**保持原策略，不进入试部署。** 仅供诊断，未批准、未应用，不合并、不部署。",
        "",
        pack["diagnosis"],
        "已公开的 12 题里，改善不能抵消单题退步。"
        "本轮提名 0 个，独立盲评未运行（`not_run / zero_nominees`），没有盲测分数。",
        "",
        "| 公开合成题 | 题数 | 基线正确 | 候选正确 | 改善 | 退步 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, data in (
        ("开发集", suites["dev"]),
        ("其中：应拒答", suites["dev"]["slices"]["refusal"]),
        ("专项检查", suites["focused"]),
        ("已公开旧题回归", old),
        ("其中：信息更新", old["slices"]["update"]),
    ):
        lines.append(f"| {label} | " + " | ".join(str(data[k]) for k in _COUNTS) + " |")
    return [
        *lines,
        "",
        "“其中”是上行的子集。旧题由另一方复核，不能当成新盲题。",
        "",
        pack["metric"],
        "",
        pack["next_step"],
    ]
