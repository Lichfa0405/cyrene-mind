"""EXP-05-Fix01 关键词专项评测：控制变量对照 + 关键词消融与归因（仅标准库）。

两部分：
1. 控制变量对照（65 条，5 组 × 13 条）：
   每组固定除 keyword_hits 之外的全部特征；同组 13 条 = 1 条无关键词基线
   + 6 种语境（user_request / quote / task_brief / third_party / history_log / unknown）
   × 指向助手（false / true）。因此同一组内建议的任何变化都只能归因于关键词及其语境。
2. 关键词消融：
   语料 = dev + holdout + 控制变量 + 挑战集中 keyword_hits 非空的样本。
   三个变体：full（原样）/ no_keyword（移除全部关键词命中）/
   blind_context（保留关键词文本，但语境改为 unknown、指向改为 false）。
   归因四组合：
     - other_features：full == no_keyword == blind_context，结论由其它强特征主导（关键词冗余）；
     - keyword_presence_only：full != no_keyword 且 full == blind_context；
     - context_only：full == no_keyword 且 full != blind_context；
     - keyword_and_context：full != no_keyword 且 full != blind_context。

可运行：
    python -X utf8 -m experiments.exp05_wake_judge.keyword_eval
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from .evaluate import (
    CHALLENGE_LABELS_PATH,
    CHALLENGE_SET_PATH,
    CONTROLS_LABELS_PATH,
    CONTROLS_META_PATH,
    CONTROLS_PATH,
    SAMPLES_DIR,
    evaluate_classifier,
    format_metrics,
    load_dataset,
    load_expected_labels,
    load_flat_labels,
)
from .models import (
    ACTIONS,
    KEYWORD_CONTEXTS,
    Case,
    blur_keyword_context,
    case_with_features,
    drop_keyword_hits,
)
from .rules import Classifier, RuleBaselineClassifier, classify_with

CONTEXTS = tuple(KEYWORD_CONTEXTS)
DIRECTED_SUFFIX = {False: "n", True: "d"}
ATTRIBUTION_CATEGORIES = (
    "other_features",
    "keyword_presence_only",
    "context_only",
    "keyword_and_context",
)
ATTRIBUTION_LABELS = {
    "other_features": "其它强特征主导（关键词冗余）",
    "keyword_presence_only": "仅关键词有无改变结论（语境无关）",
    "context_only": "仅语境/指向改变结论（关键词有无不改变）",
    "keyword_and_context": "关键词有无与语境/指向都改变结论",
}


def load_controls() -> tuple[list[Case], dict[str, str], dict[str, Any]]:
    cases = load_dataset(CONTROLS_PATH)
    labels = load_flat_labels(CONTROLS_LABELS_PATH)
    meta = json.loads(CONTROLS_META_PATH.read_text(encoding="utf-8"))
    if not isinstance(meta, dict):
        raise ValueError("keyword_controls_meta.json 必须是对象")
    return cases, labels, meta


def _group_key(case_id: str) -> str:
    parts = case_id.split("-")
    return parts[1] if len(parts) >= 3 else ""


def validate_controls(
    cases: Sequence[Case],
    labels: Mapping[str, str],
    meta: Mapping[str, Any],
) -> list[str]:
    """控制变量集自检：数量、分组、特征固定、变体齐全、标签一一对应。"""
    problems: list[str] = []
    if len(cases) != 65:
        problems.append(f"控制变量集应为 65 条，实际 {len(cases)}")
    ids = {case.case_id for case in cases}
    if set(labels) != ids:
        problems.append(
            f"控制变量标签与样本不一一对应：缺少 {sorted(ids - set(labels))}，"
            f"多余 {sorted(set(labels) - ids)}"
        )
    if any(case.topic != "keyword_control" for case in cases):
        problems.append("控制变量集所有样本 topic 必须为 keyword_control")

    baselines = meta.get("baselines")
    if not isinstance(baselines, list) or len(baselines) != 5:
        problems.append("meta.baselines 必须是 5 组的数组")
        return problems
    if meta.get("total_cases") != 65:
        problems.append("meta.total_cases 必须为 65")

    expected_signatures_except_hits: dict[str, str] = {}
    grouped: dict[str, list[Case]] = {}
    for case in cases:
        grouped.setdefault(_group_key(case.case_id), []).append(case)

    if set(grouped) != {"b1", "b2", "b3", "b4", "b5"}:
        problems.append(f"控制变量分组应为 b1..b5，实际 {sorted(grouped)}")

    for baseline in baselines:
        key = baseline.get("key")
        if not isinstance(key, str) or key not in grouped:
            problems.append(f"meta 基线 key 非法或缺少样本：{key!r}")
            continue
        group = grouped[key]
        if len(group) != 13:
            problems.append(f"{key} 组应为 13 条，实际 {len(group)}")
        expected_ids = set(baseline.get("case_ids", []))
        actual_ids = {case.case_id for case in group}
        if expected_ids != actual_ids:
            problems.append(f"{key} 组 case_ids 与 meta 不一致")

        fixed_payloads: set[str] = set()
        shapes: Counter[tuple[str, bool, bool]] = Counter()
        for case in group:
            features = case.features
            payload = {
                "messages_in_window": features.messages_in_window,
                "user_messages": features.user_messages,
                "assistant_messages": features.assistant_messages,
                "addressed_to_assistant": features.addressed_to_assistant,
                "direct_question": features.direct_question,
                "explicit_help_request": features.explicit_help_request,
                "urgent_markers": features.urgent_markers,
                "user_frustration": features.user_frustration,
                "failure_streak": features.failure_streak,
                "task_brief_chars": features.task_brief_chars,
                "quoted_chars": features.quoted_chars,
                "history_lookup": features.history_lookup,
                "casual_chat_signals": features.casual_chat_signals,
                "context_complete": features.context_complete,
            }
            fixed_payloads.add(
                json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            none_case = case.case_id.endswith("-none")
            if none_case:
                if features.keyword_hits:
                    problems.append(f"{case.case_id} 是无关键词基线，但 keyword_hits 非空")
                shapes[("none", False, False)] += 1
                continue
            parts = case.case_id.split("-")
            if len(parts) != 4 or parts[2] not in CONTEXTS or parts[3] not in ("n", "d"):
                problems.append(f"{case.case_id} 命名不符合 ctl-<组>-<语境>-<n|d>")
                continue
            context, suffix = parts[2], parts[3]
            directed = suffix == "d"
            if len(features.keyword_hits) != 1:
                problems.append(f"{case.case_id} 应恰有 1 个关键词命中")
                continue
            hit = features.keyword_hits[0]
            if hit.context != context or hit.directed_at_assistant is not directed:
                problems.append(f"{case.case_id} 的关键词语境/指向与 case_id 不一致")
            if hit.keyword != baseline.get("keyword"):
                problems.append(f"{case.case_id} 的关键词文本与基线声明不一致")
            shapes[(context, directed, True)] += 1

        if len(fixed_payloads) != 1:
            problems.append(f"{key} 组除 keyword_hits 外的特征不固定（{len(fixed_payloads)} 种）")
        expected_shapes: dict[tuple[str, bool, bool], int] = {("none", False, False): 1}
        for context in CONTEXTS:
            for directed in (False, True):
                expected_shapes[(context, directed, True)] = 1
        if dict(shapes) != expected_shapes:
            problems.append(f"{key} 组变体不齐全：实际 {sorted(shapes.items())}")
        expected_signatures_except_hits[key] = next(iter(fixed_payloads), "")

    return problems


def evaluate_controls(
    classifier: Classifier,
    cases: Sequence[Case] | None = None,
    labels: Mapping[str, str] | None = None,
    meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """运行 65 条控制变量对照，并逐组汇总「改动关键词后建议是否变化」。"""
    if cases is None or labels is None or meta is None:
        loaded_cases, loaded_labels, loaded_meta = load_controls()
        cases = loaded_cases if cases is None else cases
        labels = loaded_labels if labels is None else labels
        meta = loaded_meta if meta is None else meta

    problems = validate_controls(cases, labels, meta)
    result = evaluate_classifier(classifier, cases, labels)
    cases_by_id = {case.case_id: case for case in cases}
    judgements_by_id = {j.case_id: j for j in result["judgements"]}

    groups: list[dict[str, Any]] = []
    baselines = meta.get("baselines", []) if isinstance(meta, Mapping) else []
    for baseline in baselines:
        key = baseline["key"]
        case_ids = list(baseline["case_ids"])
        group_cases = [cases_by_id[cid] for cid in case_ids if cid in cases_by_id]
        none_ids = [cid for cid in case_ids if cid.endswith("-none")]
        none_action = (
            judgements_by_id[none_ids[0]].action
            if none_ids and none_ids[0] in judgements_by_id
            else None
        )
        variants: dict[str, str] = {}
        changed: list[dict[str, Any]] = []
        for cid in case_ids:
            if cid not in judgements_by_id:
                continue
            action = judgements_by_id[cid].action
            variants[cid] = action
            if not cid.endswith("-none") and none_action is not None and action != none_action:
                changed.append(
                    {
                        "case_id": cid,
                        "keyword_hits": [
                            hit.to_dict() for hit in cases_by_id[cid].features.keyword_hits
                        ],
                        "none_action": none_action,
                        "action": action,
                    }
                )
        gold_map = {cid: labels.get(cid) for cid in case_ids}
        correct = sum(
            1 for cid in case_ids if cid in judgements_by_id and variants[cid] == gold_map[cid]
        )
        groups.append(
            {
                "key": key,
                "name": baseline.get("name", key),
                "label": baseline.get("label", ""),
                "keyword": baseline.get("keyword", ""),
                "n": len(group_cases),
                "none_action": none_action,
                "variants": variants,
                "changed_vs_none": changed,
                "keyword_changed_any": bool(changed),
                "distinct_actions": sorted(set(variants.values()), key=ACTIONS.index),
                "correct": correct,
                "accuracy": round(correct / len(group_cases), 6) if group_cases else 0.0,
                "ok": correct == len(group_cases),
            }
        )

    all_ok = not problems and result["metrics"]["accuracy"] == 1.0 and all(g["ok"] for g in groups)
    return {
        "result": result,
        "groups": groups,
        "problems": problems,
        "ok": all_ok,
        "summary": {
            "total": len(cases),
            "correct": result["metrics"]["correct"],
            "accuracy": result["metrics"]["accuracy"],
            "groups": len(groups),
            "groups_with_keyword_effect": sum(1 for g in groups if g["keyword_changed_any"]),
        },
    }


# ---------------------------------------------------------------------------
# 关键词消融与归因
# ---------------------------------------------------------------------------


def load_ablation_corpus() -> list[dict[str, Any]]:
    """汇总 dev + holdout + 控制变量 + 挑战集中 keyword_hits 非空的样本。"""
    expected = load_expected_labels()
    sources: list[tuple[str, Sequence[Case], Mapping[str, str]]] = []
    sources.append(("dev", load_dataset(SAMPLES_DIR / "dev_set.json"), expected["dev"]))
    sources.append(("holdout", load_dataset(SAMPLES_DIR / "holdout_set.json"), expected["holdout"]))
    controls, control_labels, _ = load_controls()
    sources.append(("controls", controls, control_labels))
    sources.append(
        ("challenge", load_dataset(CHALLENGE_SET_PATH), load_flat_labels(CHALLENGE_LABELS_PATH))
    )

    corpus: list[dict[str, Any]] = []
    for source, cases, labels in sources:
        for case in cases:
            if not case.features.keyword_hits:
                continue
            corpus.append({"source": source, "case": case, "gold": labels[case.case_id]})
    return corpus


def _attribution(
    full_action: str, no_keyword_action: str, blind_action: str
) -> tuple[bool, bool, str]:
    keyword_dependent = full_action != no_keyword_action
    context_dependent = full_action != blind_action
    if not keyword_dependent and not context_dependent:
        category = "other_features"
    elif keyword_dependent and not context_dependent:
        category = "keyword_presence_only"
    elif not keyword_dependent and context_dependent:
        category = "context_only"
    else:
        category = "keyword_and_context"
    return keyword_dependent, context_dependent, category


def _summarize_ablation_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    attribution_counts = {name: 0 for name in ATTRIBUTION_CATEGORIES}
    for row in rows:
        attribution_counts[row["attribution"]] += 1
    no_keyword_changes = Counter(
        f"{row['full']}->{row['no_keyword']}" for row in rows if row["full"] != row["no_keyword"]
    )
    blind_changes = Counter(
        f"{row['full']}->{row['blind_context']}"
        for row in rows
        if row["full"] != row["blind_context"]
    )
    help_rows = [row for row in rows if row["full"] == "help_now"]
    return {
        "total_with_keywords": len(rows),
        "keyword_dependent": sum(1 for row in rows if row["keyword_dependent"]),
        "context_dependent": sum(1 for row in rows if row["context_dependent"]),
        "other_features_lead": attribution_counts["other_features"],
        "attribution_counts": attribution_counts,
        "no_keyword_action_changes": dict(sorted(no_keyword_changes.items())),
        "blind_context_action_changes": dict(sorted(blind_changes.items())),
        "full_action_counts": dict(sorted(Counter(row["full"] for row in rows).items())),
        "full_gold_correct": sum(1 for row in rows if row["full"] == row["gold"]),
        "help_now_in_full": len(help_rows),
        "help_now_remains_without_keyword": sum(
            1 for row in help_rows if row["no_keyword"] == "help_now"
        ),
        "help_now_remains_with_blind_context": sum(
            1 for row in help_rows if row["blind_context"] == "help_now"
        ),
    }


def run_ablation(classifier: Classifier) -> dict[str, Any]:
    corpus = load_ablation_corpus()
    rows: list[dict[str, Any]] = []
    for item in corpus:
        case: Case = item["case"]
        feature_variants = (
            ("full", case),
            ("no_keyword", case_with_features(case, drop_keyword_hits(case.features))),
            ("blind_context", case_with_features(case, blur_keyword_context(case.features))),
        )
        actions: dict[str, str] = {}
        for variant_name, variant_case in feature_variants:
            actions[variant_name] = classify_with(classifier, variant_case).action
        keyword_dependent, context_dependent, category = _attribution(
            actions["full"], actions["no_keyword"], actions["blind_context"]
        )
        rows.append(
            {
                "case_id": case.case_id,
                "source": item["source"],
                "topic": case.topic,
                "gold": item["gold"],
                "full": actions["full"],
                "no_keyword": actions["no_keyword"],
                "blind_context": actions["blind_context"],
                "keyword_dependent": keyword_dependent,
                "context_dependent": context_dependent,
                "attribution": category,
                "attribution_label": ATTRIBUTION_LABELS[category],
            }
        )

    by_source: dict[str, dict[str, Any]] = {}
    for source in ("dev", "holdout", "controls", "challenge"):
        source_rows = [row for row in rows if row["source"] == source]
        by_source[source] = _summarize_ablation_rows(source_rows)

    summary = _summarize_ablation_rows(rows)
    summary["by_source"] = by_source
    summary["corpus"] = "dev + holdout + keyword_controls + challenge 中 keyword_hits 非空的样本"
    summary["variants"] = {
        "full": "原始特征",
        "no_keyword": "drop_keyword_hits：移除全部关键词命中，其它特征不变",
        "blind_context": "blur_keyword_context：保留关键词文本，语境改 unknown、指向改 false",
    }
    summary["attribution_definition"] = ATTRIBUTION_LABELS
    return {
        "summary": summary,
        "rows": rows,
        "ok": len(rows) == summary["total_with_keywords"]
        and sum(summary["attribution_counts"].values()) == len(rows),
    }


def evaluate_keyword_study(classifier: Classifier) -> dict[str, Any]:
    """控制变量对照 + 消融归因，供 run_all / verify 调用。"""
    controls = evaluate_controls(classifier)
    ablation = run_ablation(classifier)
    return {
        "controls": controls,
        "ablation": ablation,
        "ok": controls["ok"] and ablation["ok"],
    }


def _print_controls(controls: Mapping[str, Any]) -> None:
    print("=" * 72)
    print("[关键词语境控制变量对照（65 条 = 5 组 × 13 条）]")
    print(format_metrics(controls["result"]))
    print("逐组：")
    for group in controls["groups"]:
        changed = "，".join(
            f"{item['case_id']}: {item['none_action']}->{item['action']}"
            for item in group["changed_vs_none"]
        )
        changed_text = changed if changed else "无（关键词未改变任何建议）"
        print(
            f"  {group['name']}（{group['label']}，关键词「{group['keyword']}」）"
            f" 无关键词={group['none_action']}；变化：{changed_text}；"
            f"准确率={group['accuracy']:.4f}（{group['correct']}/{group['n']}）"
        )
    for problem in controls["problems"]:
        print(f"  [问题] {problem}")
    print(f"  结果：{'通过' if controls['ok'] else '失败'}")


def _print_ablation(ablation: Mapping[str, Any]) -> None:
    summary = ablation["summary"]
    print("=" * 72)
    print("[关键词消融与归因]")
    print(f"  语料：{summary['corpus']}，共 {summary['total_with_keywords']} 条")
    print(
        "  归因：关键词有无改变结论 {kd} 条；语境/指向改变结论 {cd} 条；"
        "其它强特征主导（关键词冗余）{other} 条".format(
            kd=summary["keyword_dependent"],
            cd=summary["context_dependent"],
            other=summary["other_features_lead"],
        )
    )
    for name in ATTRIBUTION_CATEGORIES:
        print(f"    {name}: {summary['attribution_counts'][name]}（{ATTRIBUTION_LABELS[name]}）")
    print(
        "  full 为 help_now 的 {total} 条中：移除关键词后仍为 help_now {no_kw} 条；"
        "抹掉语境/指向后仍为 help_now {blind} 条".format(
            total=summary["help_now_in_full"],
            no_kw=summary["help_now_remains_without_keyword"],
            blind=summary["help_now_remains_with_blind_context"],
        )
    )
    print(
        "  移除关键词后的建议变化："
        + json.dumps(summary["no_keyword_action_changes"], ensure_ascii=False, sort_keys=True)
    )
    print(
        "  抹掉语境/指向后的建议变化："
        + json.dumps(summary["blind_context_action_changes"], ensure_ascii=False, sort_keys=True)
    )
    for source in ("dev", "holdout", "controls", "challenge"):
        item = summary["by_source"][source]
        print(
            f"  [{source}] 含关键词 {item['total_with_keywords']} 条："
            f"关键词有无改变={item['keyword_dependent']}，语境改变={item['context_dependent']}，"
            f"其它强特征主导={item['other_features_lead']}；"
            f"归因={json.dumps(item['attribution_counts'], ensure_ascii=False, sort_keys=True)}"
        )


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    classifier = RuleBaselineClassifier()
    study = evaluate_keyword_study(classifier)
    _print_controls(study["controls"])
    _print_ablation(study["ablation"])
    print("=" * 72)
    print(f"结论：{'通过' if study['ok'] else '存在失败项'}")
    return 0 if study["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
