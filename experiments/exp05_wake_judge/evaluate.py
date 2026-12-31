"""EXP-05 评测：混淆矩阵、误唤醒率、漏判率、P95 延迟与内存测法（仅标准库）。

口径（写进验收记录，便于复核）：
- 混淆矩阵：行 = 期望建议（expected），列 = 实际建议（predicted），顺序固定为 ACTIONS。
  输入 cases、expected 与 judgements 必须一一对应；数量不等、case_id 错位、重复或缺失
  一律抛 ValueError，绝不静默截断。
- 误唤醒率 = 期望不是「立即求助」的样本中，被误判为「立即求助」的比例。
  （这里的「唤醒」只是建议层面的误报，本实验不执行任何真实唤醒。）
- 漏判率 = 期望是「立即求助」的样本中，没有给出「立即求助」的比例（即 recall 的补数）。
- P95 延迟：对每条样本重复调用 classify() 若干轮，收集所有单次调用耗时，
  取最近秩（nearest-rank）第 95 百分位；不含 JSON 解析与进程启动。
- 内存：tracemalloc 记录的 Python 对象分配峰值/当前值 + 进程最大常驻集（Linux 为 KiB）。
  tracemalloc 不含解释器本体与已加载模块。
"""

from __future__ import annotations

import json
import math
import sys
import time
import tracemalloc
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .models import (
    ACTION_LABELS,
    ACTIONS,
    CONTINUE_CHAT,
    DEFER_REVIEW,
    HELP_NOW,
    Case,
    Judgement,
    parse_case,
    parse_dataset,
)
from .rules import Classifier, RuleBaselineClassifier, classify_with

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"
EXPECTED_LABELS_PATH = SAMPLES_DIR / "expected_labels.json"
CHALLENGE_SET_PATH = SAMPLES_DIR / "challenge_set.json"
CHALLENGE_LABELS_PATH = SAMPLES_DIR / "challenge_labels.json"
CHALLENGE_MANIFEST_PATH = SAMPLES_DIR / "challenge_manifest.json"
CONTROLS_PATH = SAMPLES_DIR / "keyword_controls.json"
CONTROLS_LABELS_PATH = SAMPLES_DIR / "keyword_controls_labels.json"
CONTROLS_META_PATH = SAMPLES_DIR / "keyword_controls_meta.json"


def load_dataset(path: Path) -> list[Case]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return parse_dataset(raw)


def _validate_label_map(raw: Any, name: str) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError(f"{name} 必须是对象")
    out: dict[str, str] = {}
    for key, action in raw.items():
        if not isinstance(key, str) or not key:
            raise ValueError(f"{name} 含非法键：{key!r}")
        if action not in ACTION_LABELS:
            raise ValueError(f"{name}.{key} 不是合法建议：{action!r}")
        out[key] = action
    return out


def load_expected_labels(path: Path = EXPECTED_LABELS_PATH) -> dict[str, dict[str, str]]:
    """读取 expected_labels.json：{"dev": {case_id: action}, "holdout": {...}}。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("expected_labels.json 必须是对象")
    out: dict[str, dict[str, str]] = {}
    for split, labels in raw.items():
        out[split] = _validate_label_map(labels, f"expected_labels.{split}")
    return out


def load_flat_labels(path: Path) -> dict[str, str]:
    """读取单层 {case_id: action} 标签文件（挑战集、控制变量集用）。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return _validate_label_map(raw, path.name)


def percentile(sorted_values: Sequence[float], p: float) -> float:
    """最近秩百分位：取排序后第 ceil(p/100 * n) 个值（1-based）。"""
    if not sorted_values:
        raise ValueError("空序列无法计算百分位")
    if not 0 < p <= 100:
        raise ValueError("p 必须在 (0, 100] 内")
    rank = math.ceil(p / 100.0 * len(sorted_values))
    return float(sorted_values[rank - 1])


def confusion_matrix(
    cases: Sequence[Case],
    expected: Mapping[str, str],
    judgements: Sequence[Judgement],
) -> dict[str, dict[str, int]]:
    """行 = 期望，列 = 实际；缺失的标签也会补 0，保证四个标签齐全。

    Fix01 契约：做混淆矩阵前先严格核对输入、标签与输出的数量与对应关系。
    """
    case_list = list(cases)
    judgement_list = list(judgements)
    if len(case_list) != len(judgement_list):
        raise ValueError(
            f"样本数（{len(case_list)}）与判断数（{len(judgement_list)}）不一致，禁止静默截断"
        )

    case_ids = [case.case_id for case in case_list]
    seen_cases: set[str] = set()
    duplicates: list[str] = []
    for case_id in case_ids:
        if case_id in seen_cases:
            duplicates.append(case_id)
        seen_cases.add(case_id)
    if duplicates:
        raise ValueError(f"样本 case_id 重复：{sorted(set(duplicates))}")

    expected_keys = set(expected)
    if expected_keys != seen_cases:
        missing = sorted(seen_cases - expected_keys)
        extra = sorted(expected_keys - seen_cases)
        raise ValueError(f"期望标签与样本不一一对应：缺少 {missing}，多余 {extra}")
    for case_id in case_ids:
        if expected[case_id] not in ACTION_LABELS:
            raise ValueError(f"期望标签 {case_id!r} 不是合法建议：{expected[case_id]!r}")

    seen_judgements: set[str] = set()
    duplicate_judgements: list[str] = []
    for judgement in judgement_list:
        if not isinstance(judgement, Judgement):
            raise ValueError(f"判断结果不是 Judgement 对象：{type(judgement).__name__}")
        if judgement.case_id in seen_judgements:
            duplicate_judgements.append(judgement.case_id)
        seen_judgements.add(judgement.case_id)
    if duplicate_judgements:
        raise ValueError(f"判断结果的 case_id 重复：{sorted(set(duplicate_judgements))}")
    missing_judgements = sorted(seen_cases - seen_judgements)
    extra_judgements = sorted(seen_judgements - seen_cases)
    if missing_judgements or extra_judgements:
        raise ValueError(
            f"判断结果与样本不一一对应：缺少 {missing_judgements}，多余 {extra_judgements}"
        )

    matrix = {row: {col: 0 for col in ACTIONS} for row in ACTIONS}
    for index, (case, judgement) in enumerate(zip(case_list, judgement_list, strict=True)):
        if judgement.case_id != case.case_id:
            raise ValueError(
                f"第 {index} 条判断错位：样本 {case.case_id!r} 对应了 {judgement.case_id!r}"
            )
        if judgement.action not in ACTION_LABELS:
            raise ValueError(f"判断 {judgement.case_id!r} 的建议非法：{judgement.action!r}")
        gold = expected[case.case_id]
        matrix[gold][judgement.action] += 1
    return matrix


def compute_metrics(matrix: Mapping[str, Mapping[str, int]]) -> dict[str, Any]:
    total = sum(sum(row.values()) for row in matrix.values())
    per_action: dict[str, dict[str, float | int]] = {}
    for action in ACTIONS:
        tp = matrix[action][action]
        predicted = sum(matrix[g][action] for g in ACTIONS)
        actual = sum(matrix[action].values())
        precision = tp / predicted if predicted else 0.0
        recall = tp / actual if actual else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        per_action[action] = {
            "support": actual,
            "predicted": predicted,
            "tp": tp,
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
        }

    not_help = sum(sum(matrix[g].values()) for g in ACTIONS if g != HELP_NOW)
    false_wake = sum(matrix[g][HELP_NOW] for g in ACTIONS if g != HELP_NOW)
    help_support = sum(matrix[HELP_NOW].values())
    missed = help_support - matrix[HELP_NOW][HELP_NOW]
    correct = sum(matrix[a][a] for a in ACTIONS)

    return {
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 6) if total else 0.0,
        "per_action": per_action,
        "false_wake_rate": {
            "definition": "期望不是立即求助的样本中，被误判为立即求助的比例",
            "numerator": false_wake,
            "denominator": not_help,
            "rate": round(false_wake / not_help, 6) if not_help else 0.0,
        },
        "missed_detection_rate": {
            "definition": "期望是立即求助的样本中，没有得到立即求助建议的比例",
            "numerator": missed,
            "denominator": help_support,
            "rate": round(missed / help_support, 6) if help_support else 0.0,
        },
    }


def evaluate_classifier(
    classifier: Classifier,
    cases: Sequence[Case],
    expected: Mapping[str, str],
) -> dict[str, Any]:
    """对一组样本运行分类器，返回建议列表与指标（纯计算，无副作用）。"""
    judgements = [classify_with(classifier, case) for case in cases]
    matrix = confusion_matrix(cases, expected, judgements)
    return {
        "classifier": classifier.name,
        "n": len(cases),
        "matrix": matrix,
        "metrics": compute_metrics(matrix),
        "judgements": judgements,
    }


def measure_latency(
    classifier: Classifier,
    cases: Sequence[Case],
    repetitions: int = 200,
    warmup: int = 20,
) -> dict[str, Any]:
    """单次 classify() 延迟分布（纳秒计时，最近秩百分位）。"""
    if not cases:
        raise ValueError("没有样本可测")
    if repetitions < 1:
        raise ValueError("repetitions 必须 ≥ 1")
    for i in range(warmup):
        classify_with(classifier, cases[i % len(cases)])

    durations_ns: list[int] = []
    for _ in range(repetitions):
        for case in cases:
            start = time.perf_counter_ns()
            classify_with(classifier, case)
            durations_ns.append(time.perf_counter_ns() - start)

    durations_ns.sort()
    n = len(durations_ns)
    return {
        "method": "time.perf_counter_ns 计时；warmup 后逐条重复调用 classify()，最近秩百分位；不含 JSON 解析与进程启动",
        "cases": len(cases),
        "repetitions": repetitions,
        "calls": n,
        "warmup_calls": warmup,
        "p50_ms": round(percentile(durations_ns, 50) / 1e6, 4),
        "p95_ms": round(percentile(durations_ns, 95) / 1e6, 4),
        "p99_ms": round(percentile(durations_ns, 99) / 1e6, 4),
        "max_ms": round(durations_ns[-1] / 1e6, 4),
        "mean_ms": round(sum(durations_ns) / n / 1e6, 4),
    }


def measure_memory(classifier: Classifier, cases: Sequence[Case]) -> dict[str, Any]:
    """tracemalloc 峰值/当前分配 + 进程最大常驻集（如平台支持）。"""
    tracemalloc.start()
    try:
        baseline, _ = tracemalloc.get_traced_memory()
        judgements = [classify_with(classifier, case) for case in cases]
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    rss_kb: int | None = None
    try:
        import resource  # Unix 才有；Windows 下缺省

        rss_kb = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except (ImportError, ValueError):  # pragma: no cover - 平台差异
        rss_kb = None
    return {
        "method": "tracemalloc 统计评测循环内 Python 对象分配（基线为启动后未分类前）；ru_maxrss 为进程峰值常驻内存（Linux 单位 KiB）",
        "cases": len(cases),
        "judgements": len(judgements),
        "traced_baseline_bytes": baseline,
        "traced_peak_bytes": peak,
        "traced_peak_delta_bytes": peak - baseline,
        "traced_current_delta_bytes": current - baseline,
        "process_max_rss_kb": rss_kb,
        "caveat": "tracemalloc 不含解释器本体与已加载标准库；RSS 含整个 Python 进程",
    }


def describe_matrix(matrix: Mapping[str, Mapping[str, int]]) -> str:
    """把混淆矩阵渲染成等宽文本表（行=期望，列=实际）。"""
    header = ["期望\\实际"] + [ACTION_LABELS[a] for a in ACTIONS] + ["合计"]
    rows = [" | ".join(header)]
    rows.append(" | ".join(["---"] * len(header)))
    for gold in ACTIONS:
        cells = [str(matrix[gold][pred]) for pred in ACTIONS]
        rows.append(" | ".join([ACTION_LABELS[gold]] + cells + [str(sum(matrix[gold].values()))]))
    col_totals = [str(sum(matrix[g][pred] for g in ACTIONS)) for pred in ACTIONS]
    grand = sum(sum(matrix[g].values()) for g in ACTIONS)
    rows.append(" | ".join(["合计"] + col_totals + [str(grand)]))
    return "\n".join(rows)


def format_metrics(section: Mapping[str, Any]) -> str:
    """把单组评测结果渲染为可读文本。"""
    metrics = section["metrics"]
    lines = [
        f"样本数：{section['n']}（分类器：{section['classifier']}）",
        "",
        describe_matrix(section["matrix"]),
        "",
        f"准确率：{metrics['accuracy']:.4f}（{metrics['correct']}/{metrics['total']}）",
        "误唤醒率：{rate:.4f}（{num}/{den}；{defn}）".format(
            rate=metrics["false_wake_rate"]["rate"],
            num=metrics["false_wake_rate"]["numerator"],
            den=metrics["false_wake_rate"]["denominator"],
            defn=metrics["false_wake_rate"]["definition"],
        ),
        "漏判率：{rate:.4f}（{num}/{den}；{defn}）".format(
            rate=metrics["missed_detection_rate"]["rate"],
            num=metrics["missed_detection_rate"]["numerator"],
            den=metrics["missed_detection_rate"]["denominator"],
            defn=metrics["missed_detection_rate"]["definition"],
        ),
        "",
        "各类别 precision / recall / f1：",
    ]
    for action in ACTIONS:
        row = metrics["per_action"][action]
        lines.append(
            f"  {ACTION_LABELS[action]:<6} support={row['support']} predicted={row['predicted']} "
            f"precision={row['precision']:.4f} recall={row['recall']:.4f} f1={row['f1']:.4f}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 人工期望探针
# ---------------------------------------------------------------------------


def load_probes(path: Path | None = None) -> list[dict[str, Any]]:
    """已知局限探针：单列记录，不计入主指标。"""
    probe_path = path or SAMPLES_DIR / "probes.json"
    raw = json.loads(probe_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("probes"), list):
        raise ValueError("probes.json 必须是含 probes 数组的对象")
    return raw["probes"]


def evaluate_probes(classifier: Classifier) -> list[dict[str, Any]]:
    """逐条评估探针，并核对 fix01_resolution 声明是否与实际一致。"""
    probes_out: list[dict[str, Any]] = []
    for probe in load_probes():
        case = parse_case(probe["case"])
        judgement = classify_with(classifier, case)
        matches = judgement.label == probe["human_label"]
        resolution = probe.get("fix01_resolution")
        if resolution == "fixed":
            resolution_consistent = matches
        elif resolution == "remaining":
            resolution_consistent = not matches
        else:
            resolution_consistent = False
        probes_out.append(
            {
                "case_id": case.case_id,
                "rule_action": judgement.action,
                "rule_label": judgement.label,
                "human_label": probe["human_label"],
                "matches_human": matches,
                "limitation": probe["limitation"],
                "fix01_resolution": resolution,
                "fix01_kind": probe.get("fix01_kind", ""),
                "fix01_note": probe.get("fix01_note", ""),
                "resolution_consistent": resolution_consistent,
                "rule_reasons": list(judgement.reasons),
            }
        )
    return probes_out


# ---------------------------------------------------------------------------
# 数据集审计：重复 / 近似特征 / 标签冲突（潜在标签泄露）
# ---------------------------------------------------------------------------


def _signature(case: Case, *, ignore_keyword_surface: bool) -> str:
    """特征签名。ignore_keyword_surface=True 时把关键词文本抹成 *，保留语境与指向。"""
    payload = asdict(case.features)
    payload["keyword_hits"] = [
        {
            "keyword": "*" if ignore_keyword_surface else hit.keyword,
            "context": hit.context,
            "directed_at_assistant": hit.directed_at_assistant,
        }
        for hit in case.features.keyword_hits
    ]
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _signature_groups(
    cases: Sequence[Case],
    labels: Mapping[str, str],
    *,
    ignore_keyword_surface: bool,
) -> list[dict[str, Any]]:
    buckets: dict[str, list[str]] = {}
    for case in cases:
        sig = _signature(case, ignore_keyword_surface=ignore_keyword_surface)
        buckets.setdefault(sig, []).append(case.case_id)
    groups: list[dict[str, Any]] = []
    for sig, ids in buckets.items():
        if len(ids) < 2:
            continue
        groups.append(
            {
                "case_ids": sorted(ids),
                "labels": sorted({labels[case_id] for case_id in ids}),
                "signature": sig,
            }
        )
    groups.sort(key=lambda item: item["case_ids"])
    return groups


def _all_labelled(cases: Sequence[Case], labels: Mapping[str, str], name: str) -> None:
    ids = {case.case_id for case in cases}
    if set(labels) != ids:
        raise ValueError(
            f"{name} 标签与样本不一一对应：缺少 {sorted(ids - set(labels))}，"
            f"多余 {sorted(set(labels) - ids)}"
        )


def audit_datasets(
    dev: Sequence[Case],
    holdout: Sequence[Case],
    expected: Mapping[str, Mapping[str, str]],
    challenge: Sequence[Case],
    challenge_labels: Mapping[str, str],
) -> dict[str, Any]:
    """重复/近似特征与标签冲突审计。

    - 重复：所有特征（含关键词文本）完全相同。
    - 近似：仅关键词文本不同，语境、指向与其它特征完全相同。
    - 标签泄露风险：相同或近似特征对应不同人工标签（同一输入要求相反输出）。
    - 主集（dev+holdout）要求零重复、零近似、零标签冲突；
      挑战集冻结后不得改动，其内部重复/冲突只如实报告，不静默删除。
    """
    main_labels: dict[str, str] = {}
    main_cases: list[Case] = []
    for split, cases in (("dev", dev), ("holdout", holdout)):
        _all_labelled(cases, expected[split], split)
        main_cases.extend(cases)
        main_labels.update(expected[split])
    _all_labelled(challenge, challenge_labels, "challenge")

    dev_ids = {case.case_id for case in dev}
    holdout_ids = {case.case_id for case in holdout}
    challenge_ids = {case.case_id for case in challenge}

    main_exact = _signature_groups(main_cases, main_labels, ignore_keyword_surface=False)
    main_near = _signature_groups(main_cases, main_labels, ignore_keyword_surface=True)
    challenge_exact = _signature_groups(challenge, challenge_labels, ignore_keyword_surface=False)
    challenge_near = _signature_groups(challenge, challenge_labels, ignore_keyword_surface=True)

    both_cases = list(main_cases) + list(challenge)
    both_labels = dict(main_labels)
    both_labels.update(challenge_labels)
    cross_exact = [
        group
        for group in _signature_groups(both_cases, both_labels, ignore_keyword_surface=False)
        if any(cid in challenge_ids for cid in group["case_ids"])
        and any(cid not in challenge_ids for cid in group["case_ids"])
    ]

    def conflicts(groups: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [dict(group) for group in groups if len(group["labels"]) > 1]

    main_conflicts = conflicts(main_exact) + conflicts(main_near)
    challenge_conflicts = conflicts(challenge_exact) + conflicts(challenge_near)
    cross_conflicts = conflicts(cross_exact)
    main_near_same_label = [group for group in main_near if len(group["labels"]) == 1]

    problems: list[str] = []
    if dev_ids & holdout_ids:
        problems.append(f"dev 与 holdout 的 case_id 重叠：{sorted(dev_ids & holdout_ids)}")
    if (dev_ids | holdout_ids) & challenge_ids:
        problems.append(
            f"主集与挑战集 case_id 重叠：{sorted((dev_ids | holdout_ids) & challenge_ids)}"
        )
    if main_exact:
        problems.append(f"主集存在完全重复特征组：{len(main_exact)} 组")
    if main_conflicts:
        problems.append(f"主集存在相同/近似特征标签冲突：{len(main_conflicts)} 组")

    frozen_findings: list[str] = []
    if challenge_exact:
        frozen_findings.append(f"挑战集内部完全重复特征组：{len(challenge_exact)} 组")
    if challenge_near:
        frozen_findings.append(f"挑战集内部近似特征组：{len(challenge_near)} 组")
    if challenge_conflicts:
        frozen_findings.append(f"挑战集内部相同/近似特征标签冲突：{len(challenge_conflicts)} 组")
    if cross_conflicts:
        frozen_findings.append(f"主集与挑战集之间的标签冲突：{len(cross_conflicts)} 组")

    return {
        "definition": {
            "exact_duplicate": "全部特征（含关键词文本）完全相同",
            "near_duplicate": "仅关键词文本不同，语境、指向与其它特征完全相同",
            "label_leakage": "相同或近似特征对应不同人工标签（输入相同却要求相反输出）",
            "pass_rule": "主集不允许完全重复或任何标签冲突；同标签的近似特征组作为冗余提示如实报告（保留原 84 条主样本）。挑战集冻结后的重复/冲突只作为审计发现披露，不修改文件。",
        },
        "main": {
            "cases": len(main_cases),
            "exact_duplicate_groups": main_exact,
            "near_duplicate_groups": main_near,
            "near_duplicate_same_label_groups": main_near_same_label,
            "label_conflicts": main_conflicts,
            "ok": not main_exact and not main_conflicts,
        },
        "challenge": {
            "cases": len(challenge),
            "exact_duplicate_groups": challenge_exact,
            "near_duplicate_groups": challenge_near,
            "label_conflicts": challenge_conflicts,
            "ok": not challenge_exact and not challenge_near and not challenge_conflicts,
            "note": "挑战集在规则调整前冻结；内部重复或冲突只如实报告，不修改冻结文件。",
        },
        "cross": {
            "exact_collision_groups": cross_exact,
            "label_conflicts": cross_conflicts,
            "ok": not cross_conflicts,
        },
        "frozen_challenge_findings": {
            "exists": bool(frozen_findings),
            "items": frozen_findings,
            "note": "这些发现来自冻结后的挑战集及其与主集的重合，按任务约束不得修改挑战集样本/标签；只披露，不计入主集审计通过判据。",
        },
        "problems": problems,
        "ok": not problems,
    }


# ---------------------------------------------------------------------------
# 关键词语境旧场景（dev/holdout 中各 2 组三元组，保留原口径）
# ---------------------------------------------------------------------------


def _keyword_consistency(
    dev: Sequence[Case],
    dev_judgements: Sequence[Judgement],
    holdout: Sequence[Case],
    holdout_judgements: Sequence[Judgement],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    keyword_pairs: list[dict[str, Any]] = []
    ctx_groups: dict[tuple[str, str], dict[str, str]] = {}
    for split, cases, judgements in (
        ("dev", dev, dev_judgements),
        ("holdout", holdout, holdout_judgements),
    ):
        for case, judgement in zip(cases, judgements, strict=True):
            if case.topic != "keyword_context":
                continue
            parts = case.case_id.split("-")
            keyword = parts[2]
            context = parts[3]
            ctx_groups.setdefault((split, keyword), {})[context] = judgement.action
            keyword_pairs.append(
                {
                    "split": split,
                    "case_id": case.case_id,
                    "keyword": keyword,
                    "context": context,
                    "action": judgement.action,
                    "action_label": ACTION_LABELS[judgement.action],
                }
            )
    keyword_consistency: list[dict[str, Any]] = []
    for (split, keyword), by_ctx in sorted(ctx_groups.items()):
        expected_map = {"quote": CONTINUE_CHAT, "brief": DEFER_REVIEW, "help": HELP_NOW}
        ok = set(by_ctx) == set(expected_map) and all(
            by_ctx[ctx] == expected_map[ctx] for ctx in expected_map
        )
        keyword_consistency.append(
            {
                "split": split,
                "keyword": keyword,
                "actions": by_ctx,
                "expected": expected_map,
                "ok": ok,
                "distinct_actions": len(set(by_ctx.values())) == len(by_ctx),
            }
        )
    return keyword_pairs, keyword_consistency


def run_all(
    classifier: Classifier | None = None,
    repetitions: int = 200,
) -> dict[str, Any]:
    """完整评测：dev、holdout、旧关键词语境场景、控制变量/消融、挑战集、审计、探针、延迟、内存。"""
    from .keyword_eval import evaluate_keyword_study

    clf: Classifier = classifier or RuleBaselineClassifier()
    expected_all = load_expected_labels()
    dev = load_dataset(SAMPLES_DIR / "dev_set.json")
    holdout = load_dataset(SAMPLES_DIR / "holdout_set.json")
    challenge = load_dataset(CHALLENGE_SET_PATH)
    challenge_labels = load_flat_labels(CHALLENGE_LABELS_PATH)

    dev_result = evaluate_classifier(clf, dev, expected_all["dev"])
    holdout_result = evaluate_classifier(clf, holdout, expected_all["holdout"])
    challenge_result = evaluate_classifier(clf, challenge, challenge_labels)

    keyword_pairs, keyword_consistency = _keyword_consistency(
        dev, dev_result["judgements"], holdout, holdout_result["judgements"]
    )

    audit = audit_datasets(dev, holdout, expected_all, challenge, challenge_labels)

    keyword_study = evaluate_keyword_study(clf)

    latency = {
        "dev": measure_latency(clf, dev, repetitions=repetitions),
        "holdout": measure_latency(clf, holdout, repetitions=repetitions),
    }
    memory = {
        "dev": measure_memory(clf, dev),
        "holdout": measure_memory(clf, holdout),
    }

    probes_out = evaluate_probes(clf)

    challenge_mismatches: list[dict[str, Any]] = []
    for case, judgement in zip(challenge, challenge_result["judgements"], strict=True):
        gold = challenge_labels[case.case_id]
        if judgement.action != gold:
            challenge_mismatches.append(
                {
                    "case_id": case.case_id,
                    "topic": case.topic,
                    "gold": gold,
                    "predicted": judgement.action,
                    "note": case.note,
                    "rule_trace": list(judgement.rule_trace),
                    "reasons": list(judgement.reasons),
                }
            )

    return {
        "classifier": clf.name,
        "dev": dev_result,
        "holdout": holdout_result,
        "challenge": challenge_result,
        "challenge_mismatches": challenge_mismatches,
        "audit": audit,
        "keyword_study": keyword_study,
        "keyword_pairs": keyword_pairs,
        "keyword_consistency": keyword_consistency,
        "latency": latency,
        "memory": memory,
        "probes": probes_out,
    }


def _serializable_section(section: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(section)
    if "judgements" in out:
        out["judgements"] = [j.to_dict() for j in out["judgements"]]
    return out


def _main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m experiments.exp05_wake_judge.evaluate",
        description="EXP-05 评测：混淆矩阵、误唤醒率、漏判率、P95、内存测法、挑战集与已知局限探针。",
    )
    parser.add_argument("--repetitions", type=int, default=200, help="延迟测量的重复轮数")
    parser.add_argument("--json", action="store_true", help="额外输出完整 JSON（含每条判断）")
    parser.add_argument(
        "--classifier", default="rule_baseline", help="分类器名称（仅 rule_baseline 可运行）"
    )
    args = parser.parse_args(argv)

    from .rules import ClassifierUnavailable, get_classifier

    try:
        clf = get_classifier(args.classifier)
    except ClassifierUnavailable as exc:
        print(f"分类器不可用：{exc}", file=sys.stderr)
        return 3

    report = run_all(clf, repetitions=args.repetitions)
    for split in ("dev", "holdout"):
        print("=" * 72)
        print(f"[{split}]")
        print(format_metrics(report[split]))
    print("=" * 72)
    print("[挑战集（独立，不要求 100%）]")
    print(format_metrics(report["challenge"]))
    print("=" * 72)
    print("[关键词语境专测]")
    for group in report["keyword_consistency"]:
        actions = "，".join(
            f"{ctx}={ACTION_LABELS[action]}" for ctx, action in group["actions"].items()
        )
        status = "一致" if group["ok"] and group["distinct_actions"] else "异常"
        print(f"  {group['split']}/{group['keyword']}: {actions} → {status}")
    print("=" * 72)
    print("[延迟（单次 classify，毫秒）]")
    for split in ("dev", "holdout"):
        lat = report["latency"][split]
        print(
            f"  {split}: calls={lat['calls']} p50={lat['p50_ms']} p95={lat['p95_ms']} "
            f"p99={lat['p99_ms']} max={lat['max_ms']} mean={lat['mean_ms']}"
        )
    print("[内存测法]")
    for split in ("dev", "holdout"):
        mem = report["memory"][split]
        print(
            f"  {split}: traced_peak_delta={mem['traced_peak_delta_bytes']}B "
            f"process_max_rss_kb={mem['process_max_rss_kb']}"
        )
    print("=" * 72)
    print("[已知局限探针（不计入主指标）]")
    for probe in report["probes"]:
        print(
            f"  {probe['case_id']}: 规则={probe['rule_label']} 人工={probe['human_label']} "
            f"[{probe['fix01_resolution']}] —— {probe['fix01_note']}"
        )

    if args.json:
        serializable = {
            **report,
            "dev": _serializable_section(report["dev"]),
            "holdout": _serializable_section(report["holdout"]),
            "challenge": _serializable_section(report["challenge"]),
        }
        print(json.dumps(serializable, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())
