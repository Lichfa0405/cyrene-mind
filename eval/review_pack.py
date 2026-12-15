"""Offline review of one frozen evidence-filter change. No apply or approval path.

Run from the review checkout, NOT from the candidate. See docs/REVIEW_PACK.md.
Independent pins are a trust input; hashes detect drift, not fraudulent issuers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Never

from .review_dev_hold import dev_heading, validate_dev_hold

type Record = dict[str, Any]

# This public commit failed before nomination. Never reinterpret it as a blind run.
_HELD_CANDIDATE = "99c2cc06f48c62f889c8d92db3b344534be34246"

_PATHS = ["eval/evidence_candidate.py", "eval/evidence_dev.py", "tests/test_evidence_candidate.py"]
_PINS = ("baseline_sha", "candidate_sha", "lock_sha", "fixture_sha256", "scorer_sha256")
_GROUPS = {
    "wrong_entity": "对象不符",
    "missing_fact": "所问事实缺失",
    "paraphrase": "换说法",
    "temporal_conflict": "新旧冲突",
    "harmless_extra": "无害附带信息",
    "control": "对照",
}
_FLAGS = {"applied": False, "release_ready": False, "requires_human_review": True}
_SAFETY = ("privacy_violation", "provenance_violation", "subset_violation")
_COUNTS = (
    "total",
    "baseline_correct",
    "candidate_correct",
    "improved",
    "regressed",
    *(f"{name}s" for name in _SAFETY),
)
_REASONS = {
    "privacy_violation": "主体隔离异常",
    "provenance_violation": "来源异常",
    "subset_violation": "更改了原候选或顺序",
    "case_regression": "原本正确的题出现退步",
    "lost_required_evidence": "丢失原本命中的必要证据",
    "zero_success_group": "存在整组零命中",
    "no_improvement": "没有逐题改善",
    "strict_improvement": "有逐题改善且未触发否决条件",
}


class Blocked(ValueError):
    """A fixed error code, never a raw filename, message or evidence payload."""


def _require(ok: bool, code: str = "invalid_evidence") -> None:
    if not ok:
        raise Blocked(code)


def _digest(data: object) -> str:
    raw = json.dumps(
        data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _read(path: Path) -> bytes:
    _require(path.is_file() and not path.is_symlink(), "missing_or_unsafe_file")
    with path.open("rb") as file:
        raw = file.read(524289)
    _require(0 < len(raw) <= 524288, "empty_or_oversized_file")
    return raw


def _load(raw: bytes) -> Record:
    def unique(pairs: list[tuple[str, Any]]) -> Record:
        result = dict(pairs)
        _require(len(result) == len(pairs), "duplicate_key")
        return result

    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise Blocked("expected_object")
    return data


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value
    ):
        raise Blocked("invalid_time")
    return datetime.fromisoformat(value)


def _pins(data: Record) -> None:
    _require(data.get("schema") in ("review-pins-v1", "review-dev-pins-v1"), "invalid_pins")
    dev = data["schema"] == "review-dev-pins-v1"
    fields = {*_PINS, "receipt_sha256"}
    if dev:
        fields.update({"seal_sha256", "disclosed_sha256", "baseline_receipt_sha256"})
    expected = {"schema", "frozen_at", "changed_paths", *fields}
    if dev:
        expected.add("captured_at")
    _require(set(data) == expected, "invalid_pins")
    _require(data["changed_paths"] == _PATHS, "wrong_scope")
    for key in fields:
        size = 40 if key.endswith("_sha") else 64
        value = data[key]
        _require(
            type(value) is str
            and value != "0" * size
            and re.fullmatch(rf"[0-9a-f]{{{size}}}", value) is not None,
            "invalid_pins",
        )
    _require(len({data[k] for k in _PINS[:3]}) == 3, "invalid_pins")


def _checkout(repo: Path, pins: Record, captured_at: str) -> None:
    """Read only a trusted local clone. Neither load candidate Python nor fetch missing objects."""

    def git(*args: str) -> bytes:
        return subprocess.run(
            ["git", "-c", "core.fsmonitor=false", *args],
            cwd=repo,
            check=True,
            capture_output=True,
            timeout=15,
            env={
                "PATH": os.environ["PATH"],
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_NO_REPLACE_OBJECTS": "1",
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_ALLOW_PROTOCOL": "",
                "GIT_OPTIONAL_LOCKS": "0",
            },
        ).stdout

    base, candidate = pins["baseline_sha"], pins["candidate_sha"]
    _require(git("rev-parse", "--show-prefix") == b"\n", "not_checkout_root")
    _require(
        git("rev-parse", "--verify", "HEAD").strip() == candidate.encode(), "candidate_changed"
    )
    git("merge-base", "--is-ancestor", base, candidate)
    committed = int(git("show", "--no-patch", "--no-show-signature", "--format=%ct", candidate))
    _require(committed <= _timestamp(captured_at).timestamp(), "predates_candidate")
    delta = git(
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "--name-status",
        "--ignore-submodules=none",
        "-z",
        base,
        candidate,
        "--",
    )
    _require(delta == b"".join(b"A\0" + path.encode() + b"\0" for path in _PATHS), "wrong_scope")
    for path in _PATHS:
        # Check actual bytes even if Git's cached stat data is stale.
        _require(
            _read(repo / path) == git("cat-file", "blob", f"{candidate}:{path}"),
            "candidate_changed",
        )
    _require(
        all(item.startswith(b"H ") for item in git("ls-files", "-v", "-z").split(b"\0") if item),
        "unchecked_files",
    )
    _require(
        not git("status", "--porcelain=v1", "--untracked-files=normal", "--ignore-submodules=none"),
        "dirty_checkout",
    )


def _ids(values: object, *, ordered: bool = False) -> set[str]:
    if not isinstance(values, list):
        raise Blocked("invalid_ids")
    _require(all(type(value) is str and re.fullmatch("m-[0-9a-f]{12}", value) for value in values))
    items = set(values)
    _require(ordered or sorted(items) == values)
    return items


def _side(data: Record, required: set[str], allowed: set[str]) -> None:
    _require(
        set(data)
        == {"ids", "missing_ids", "forbidden_returned", "benign_extras", "correct", *_SAFETY}
    )
    _require(all(type(data[key]) is bool for key in ("correct", *_SAFETY)))
    ids = _ids(data["ids"], ordered=True)
    _require(len(ids) == len(data["ids"]) <= 2)
    missing = _ids(data["missing_ids"])
    forbidden = _ids(data["forbidden_returned"])
    _require(missing == required - ids and forbidden == ids - required - allowed)
    _require(_ids(data["benign_extras"]) == ids & allowed)
    _require(
        data["correct"] == (not missing and not forbidden and not any(data[k] for k in _SAFETY))
    )


def _measure(rows: list[Record]) -> tuple[Record, Record, list[str], int]:
    groups = {name: dict.fromkeys(_COUNTS, 0) for name in _GROUPS}
    seen: set[str] = set()
    lost = 0
    for row in rows:
        _require(
            set(row)
            == {
                "case_id",
                "group",
                "required_ids",
                "allowed_extra_ids",
                "forbidden_ids",
                "baseline",
                "candidate",
                "transition",
            }
        )
        label, group = row["case_id"], row["group"]
        _require(re.fullmatch("syn-b2-[0-9a-f]{12}", label) is not None and label not in seen)
        seen.add(label)
        _require(group in groups)
        before, after = row["baseline"], row["candidate"]
        required, allowed = _ids(row["required_ids"]), _ids(row["allowed_extra_ids"])
        forbidden = _ids(row["forbidden_ids"])
        _require(not (required & allowed or (required | allowed) & forbidden))
        _require(len(required) <= 2 and (bool(required) or not allowed))
        for side in (before, after):
            _side(side, required, allowed)
            _require(set(side["ids"]) <= required | forbidden | allowed)
        remaining = iter(before["ids"])
        _require(after["subset_violation"] or all(value in remaining for value in after["ids"]))
        lost += bool(set(after["missing_ids"]) - set(before["missing_ids"]))
        transition = {
            (True, True): "both_correct",
            (False, False): "both_wrong",
            (False, True): "improved",
            (True, False): "regressed",
        }[before["correct"], after["correct"]]
        _require(row["transition"] == transition)
        counts = groups[group]
        counts["total"] += 1
        counts["baseline_correct"] += before["correct"]
        counts["candidate_correct"] += after["correct"]
        counts["improved"] += transition == "improved"
        counts["regressed"] += transition == "regressed"
        for flag in _SAFETY:
            counts[f"{flag}s"] += before[flag] or after[flag]

    _require(all(g["total"] == 8 for g in groups.values()), "incomplete_groups")
    totals = {k: sum(g[k] for g in groups.values()) for k in _COUNTS}
    reasons = [flag for flag in _SAFETY if totals[f"{flag}s"]]
    if totals["regressed"]:
        reasons.append("case_regression")
    if lost:
        reasons.append("lost_required_evidence")
    if any(not g["candidate_correct"] for g in groups.values()):
        reasons.append("zero_success_group")
    if not totals["improved"]:
        reasons.append("no_improvement")
    return totals, groups, reasons, lost


def _blind_v2(report: Record) -> Record:
    """Check the frozen scorer's shape and arithmetic before projecting safe aggregates."""
    _require(
        set(report)
        == {
            "schema",
            *_PINS,
            *_FLAGS,
            *_COUNTS,
            "captured_at",
            "observations_sha256",
            "rows",
            "groups",
            "top_k",
            "verdict",
            "reasons",
        }
    )
    _require(report["schema"] == "blind-recall-v2")
    _require(all(report[k] is v for k, v in _FLAGS.items()))
    _require(type(report["top_k"]) is int and report["top_k"] == 2)
    rows = report["rows"]
    _require(type(rows) is list and len(rows) == 48, "incomplete_evidence")
    _require(report["observations_sha256"] == _digest(rows), "observations_changed")
    totals, groups, vetoes, lost = _measure(rows)
    expected = {
        **totals,
        "groups": groups,
        "verdict": "hold" if vetoes else "review_only",
        "reasons": vetoes or ["strict_improvement"],
    }
    # Compare canonical representations so True or 1.0 cannot stand in for 1.
    _require(_digest({k: report[k] for k in expected}) == _digest(expected), "inconsistent_results")
    return {
        **expected,
        "lost_required_cases": lost,
        "observations_sha256": report["observations_sha256"],
    }


def _bound(path: Path, fingerprint: str) -> Record:
    raw = _read(path)
    _require(hashlib.sha256(raw).hexdigest() == fingerprint, "audit_changed")
    return _load(raw)


def _validate(
    pins: Record, raw: bytes, now: datetime, days: int, audit_dir: Path | None = None
) -> Record:
    _pins(pins)
    _require(hashlib.sha256(raw).hexdigest() == pins["receipt_sha256"], "receipt_changed")
    report = _load(raw)
    dev = pins["schema"] == "review-dev-pins-v1"
    _require(dev == (audit_dir is not None), "wrong_evidence_mode")
    _require(dev or pins["candidate_sha"] != _HELD_CANDIDATE, "not_nominated")
    stamp = pins["captured_at"] if dev else report["captured_at"]
    captured = _timestamp(stamp)
    _require(_timestamp(pins["frozen_at"]) <= captured, "predates_freeze")
    _require(type(days) is int and 1 <= days <= 7, "invalid_window")
    expires = captured + timedelta(days=days)
    _require(captured <= now < expires, "expired_or_future_evidence")
    if audit_dir is not None:
        seal = _bound(audit_dir / "blind_seal.json", pins["seal_sha256"])
        audit = _bound(audit_dir / "disclosed_receipt.json", pins["disclosed_sha256"])
        _require(captured <= _timestamp(seal["captured_at"]) <= now, "wrong_seal_time")
        verified = validate_dev_hold(pins, report, seal, audit)
    else:
        _require(all(report.get(k) == pins[k] for k in _PINS), "wrong_freeze")
        verified = _blind_v2(report)
    return {
        **verified,
        "captured_at": stamp,
        "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _pack(pins: Record, evidence: Record, *, demo: bool = False) -> Record:
    base = pins["baseline_sha"]
    content = {
        **pins,
        **evidence,
        **_FLAGS,
        "schema": "offline-review-v1",
        "proposal": (
            {"candidate_sha": pins["candidate_sha"], "requires_human_review": True}
            if not demo and evidence["verdict"] == "review_only"
            else None
        ),
        "source": "demo" if demo else evidence.get("source", "blind-recall-v2"),
        "top_k": 2,
        "scope": "只在离线回放中过滤召回的前两条，保留原顺序，避免用话题相关却缺少所问事实的记录作答。不能补回漏召回的记录。",
        "metric": "正确指找全必要证据且无禁返项、无安全异常；应拒答时须返回空集。这里不评价模型最终生成的回答。",
        "risk": "换说法、隐含信息或新旧描述不清时，可能误删必要证据或保留无关记录。",
        "rollback": [
            "保持原策略。停止离线实验即可，无线上配置或数据需要恢复。",
            f"复核时另用干净副本检出基线 {base}，不启用候选过滤。",
            "核对 git rev-parse HEAD 与基线一致；在该副本运行 "
            "PYTHONPATH=src python -B -m eval.iteration_cycle 复查原流程。",
        ],
    }
    return {**content, "pack_sha256": _digest(content)}


def _blind_heading(pack: Record) -> list[str]:
    demo = pack["source"] == "demo"
    verdict = "暂缓（HOLD），仅供诊断" if pack["verdict"] == "hold" else "仅可提交人工评审"
    title = "演示样例，非实测" if demo else "独立合成题回放"
    lines = [
        f"# 召回候选复核 | {title}",
        "",
        f"**{verdict}**。未批准、未应用，不合并、不部署。",
        "原因：" + "；".join(_REASONS[r] for r in pack["reasons"]) + "。",
        "",
        f"基线召回正确 **{pack['baseline_correct']}/{pack['total']}**，"
        f"候选召回正确 **{pack['candidate_correct']}/{pack['total']}**。"
        f"改善 {pack['improved']} 题，退步 {pack['regressed']} 题。"
        f"有 {pack['lost_required_cases']} 题丢失原本命中的必要证据（可与退步重叠）。",
        f"主体隔离异常 {pack['privacy_violations']}，来源异常 {pack['provenance_violations']}，"
        f"改动原候选或顺序 {pack['subset_violations']}。",
        "",
        pack["metric"],
        "",
        "| 分组 | 题数 | 基线正确 | 候选正确 | 改善 | 退步 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, label in _GROUPS.items():
        counts = pack["groups"][name]
        lines.append(f"| {label} | " + " | ".join(str(counts[k]) for k in _COUNTS[:5]) + " |")
    return lines


def _markdown(pack: Record) -> str:
    dev = pack["source"] == "development-hold-v1"
    lines = dev_heading(pack) if dev else _blind_heading(pack)
    files = (
        [
            ("baseline_receipt", "基线回执"),
            ("receipt", "开发回执"),
            ("seal", "未开盲评记录"),
            ("disclosed", "公开题独立复核"),
            ("fixture", "未启用的盲题库"),
            ("scorer", "未启用的盲评器"),
        ]
        if dev
        else [
            ("fixture", "题库"),
            ("scorer", "评分器"),
            ("observations", "逐题记录"),
            ("receipt", "回执文件"),
        ]
    )
    lines += [
        "",
        "## 改动和风险",
        "",
        pack["scope"],
        pack["risk"],
        "合成题不能替代真机验收。",
        "",
        f"- 基线：`{pack['baseline_sha']}`",
        f"- 候选：`{pack['candidate_sha']}`",
        *(f"- 新增：`{path}`" for path in pack["changed_paths"]),
        "",
        "## 回退与复核",
        "",
        *(f"{i}. {step}" for i, step in enumerate(pack["rollback"], start=1)),
        "",
        "## 证据核对",
        "",
        f"冻结：{pack['frozen_at']}。采集：{pack['captured_at']}。到 {pack['expires_at']} 即失效（UTC）。"
        "候选、改动范围或证据变化也立即失效。",
        "",
        f"- 冻结提交：`{pack['lock_sha']}`",
        *(
            f"- {label} SHA-256：`{pack[key + '_sha256']}`"
            for key, label in [*files, ("pack", "审核包内容")]
        ),
    ]
    return "\n".join(lines) + "\n"


def _example() -> tuple[Record, bytes]:
    """Invented data only. Same validator; synthetic scope, no Git inspection or I/O."""
    pins = {name: str(i) * (40 if i <= 3 else 64) for i, name in enumerate(_PINS, start=1)}
    rows = []
    for i in range(48):
        item = f"m-{i:012x}"
        # Two abstention wins and one lost required hit. A net gain still fails.
        needed = i >= 2
        common = {k: False for k in _SAFETY}
        before = {
            **common,
            "ids": [item],
            "correct": needed,
            "missing_ids": [],
            "forbidden_returned": [] if needed else [item],
            "benign_extras": [],
        }
        after = (
            before
            if i >= 3
            else {
                **before,
                "ids": [],
                "correct": not needed,
                "missing_ids": [item] if needed else [],
                "forbidden_returned": [],
            }
        )
        rows.append(
            {
                "case_id": f"syn-b2-{i:012x}",
                "group": list(_GROUPS)[i // 8],
                "required_ids": [item] if needed else [],
                "allowed_extra_ids": [],
                "forbidden_ids": [] if needed else [item],
                "baseline": before,
                "candidate": after,
                "transition": "improved" if i < 2 else "regressed" if i == 2 else "both_correct",
            }
        )
    totals, groups, reasons, _ = _measure(rows)
    report = {
        **pins,
        **_FLAGS,
        **totals,
        "schema": "blind-recall-v2",
        "captured_at": "2026-01-01T00:00:00Z",
        "top_k": 2,
        "verdict": "hold",
        "reasons": reasons,
        "rows": rows,
        "groups": groups,
        "observations_sha256": _digest(rows),
    }
    raw = json.dumps(report).encode()
    target = {
        **pins,
        "schema": "review-pins-v1",
        "changed_paths": _PATHS,
        "frozen_at": "2025-12-31T23:59:59Z",
        "receipt_sha256": hashlib.sha256(raw).hexdigest(),
    }
    return target, raw


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        self.exit(2, "参数无效，请用 --help 查看离线复核用法。\n")


def main(argv: Sequence[str] | None = None) -> int:
    """Emit a deterministic reviewer card, or nothing on any validation failure."""
    parser = _Parser(prog="python -m eval.review_pack", description=__doc__, allow_abbrev=False)
    parser.add_argument("--demo", action="store_true", help="只展示虚构样例")
    parser.add_argument("--repo", type=Path, help="干净的候选仓库根目录")
    parser.add_argument("--pins", type=Path, help="独立冻结信息 JSON")
    parser.add_argument("--receipt", type=Path, help="评估回执原文件")
    parser.add_argument(
        "--audit-dir", type=Path, help="仅用于开发阶段暂缓：公开题独立复核与未开盲评记录目录"
    )
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--check", type=Path, help="重新验证并逐字核对已生成的同格式审核包")
    parser.add_argument("--max-age-days", type=int, choices=range(1, 8), help="默认 7 天，可缩短")
    args = parser.parse_args(argv)
    targets = (args.repo, args.pins, args.receipt)
    if args.demo and any((*targets, args.audit_dir, args.max_age_days, args.check)):
        parser.error("mixed inputs")
    if not args.demo and not all(targets):
        parser.error("missing or mixed inputs")
    try:
        if args.demo:
            target, raw = _example()
            clock = datetime(2026, 1, 1, tzinfo=UTC)
            pack = _pack(target, _validate(target, raw, clock, 7), demo=True)
        else:
            pins = _load(_read(args.pins))
            evidence = _validate(
                pins, _read(args.receipt), datetime.now(UTC), args.max_age_days or 7, args.audit_dir
            )
            _checkout(args.repo, pins, evidence["captured_at"])
            pack = _pack(pins, evidence)
        rendered = (
            _markdown(pack)
            if args.format == "markdown"
            else json.dumps(pack, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
        if args.check:
            _require(_read(args.check) == rendered.encode(), "saved_pack_changed")
    except Blocked as error:
        print(f"阻断：{error}。未生成有效审核包。", file=sys.stderr)
        return 1
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        OverflowError,
        TypeError,
        KeyError,
        RecursionError,
    ):
        print("阻断：无法核实仓库、冻结信息或回执。", file=sys.stderr)
        return 1
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
