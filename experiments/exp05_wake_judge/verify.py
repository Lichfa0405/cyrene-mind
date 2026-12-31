"""EXP-05-Fix01 一条命令复验入口（仅标准库、离线、无副作用）。

运行：
    python -X utf8 -m experiments.exp05_wake_judge.verify

依次执行：
  1. 运行 test_wake_judge 全部单元测试（含契约反例、199/200/201、材料内外求助、探针）
  2. 数据集自检：主集 84 条按主题拆分、不重叠、标签一一对应（同主题分层评测）
  3. 挑战集自检：≥30 条、8 类、文件 SHA-256 与冻结清单一致（挑战集指标不参与通过判据）
  4. 规则基线在开发集与留出集上的混淆矩阵 / 误唤醒率 / 漏判率
  5. 旧关键词语境专测：同一关键词在引用 / 任务书 / 真实求助下建议必须不同
  6. 控制变量对照（65 条）与关键词消融归因
  7. 挑战集单独评测：如实输出混淆矩阵与失败案例，不要求 100%
  8. 数据集审计：重复 / 近似特征 / 标签冲突
  9. 确定性、P95 延迟、内存测法
 10. 7 条已知局限探针逐项状态（fixed / remaining）
 11. 命令行入口冒烟（--list-classifiers 与默认单样本）
退出码 0 表示全部通过（挑战集误判本身不导致失败）。
"""

from __future__ import annotations

import hashlib
import json
import sys
import unittest
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .evaluate import (
    CHALLENGE_LABELS_PATH,
    CHALLENGE_MANIFEST_PATH,
    CHALLENGE_SET_PATH,
    EXPECTED_LABELS_PATH,
    SAMPLES_DIR,
    format_metrics,
    load_dataset,
    load_expected_labels,
    load_flat_labels,
    run_all,
)
from .keyword_eval import load_controls, validate_controls
from .models import ACTION_LABELS, CHALLENGE_TOPICS, MAIN_TOPICS
from .rules import RuleBaselineClassifier

MIN_SAMPLES = 60
MIN_CHALLENGE = 30
MIN_CONTROLS = 65
EXPECTED_PROBE_COUNT = 7
EXPECTED_FIXED_PROBES = 3
EXPECTED_REMAINING_PROBES = 4
REQUIRED_TOPICS = MAIN_TOPICS


def check_dataset() -> dict[str, Any]:
    """主数据集自检：数量、主题覆盖、同主题拆分不重叠、标签与样本一一对应。

    说明：dev/holdout 是「同主题分层评测」——两个拆分覆盖同样 7 个主题，
    不是独立分布测试；独立分布与风险场景由 samples/challenge_set.json 另行承担。
    """
    expected = load_expected_labels(EXPECTED_LABELS_PATH)
    dev = load_dataset(SAMPLES_DIR / "dev_set.json")
    holdout = load_dataset(SAMPLES_DIR / "holdout_set.json")

    problems: list[str] = []
    total = len(dev) + len(holdout)
    if total < MIN_SAMPLES:
        problems.append(f"总样本数 {total} < {MIN_SAMPLES}")
    dev_ids = {c.case_id for c in dev}
    holdout_ids = {c.case_id for c in holdout}
    if dev_ids & holdout_ids:
        problems.append(f"dev 与 holdout 的 case_id 重叠：{sorted(dev_ids & holdout_ids)}")
    if set(expected) != {"dev", "holdout"}:
        problems.append(f"expected_labels 的分组应为 dev/holdout，实际 {sorted(expected)}")
    for split, cases in (("dev", dev), ("holdout", holdout)):
        ids = {c.case_id for c in cases}
        labels = set(expected.get(split, {}))
        if ids != labels:
            problems.append(
                f"{split} 样本与标签不一一对应：缺少标签 {sorted(ids - labels)}，"
                f"多余标签 {sorted(labels - ids)}"
            )
        for topic in REQUIRED_TOPICS:
            if sum(1 for c in cases if c.topic == topic) == 0:
                problems.append(f"{split} 缺少主题 {topic}")

    topics_dev = Counter(c.topic for c in dev)
    topics_holdout = Counter(c.topic for c in holdout)
    return {
        "evaluation_design": "同主题分层评测（dev/holdout 覆盖相同 7 个主题，非独立分布留出）",
        "dev": len(dev),
        "holdout": len(holdout),
        "total": total,
        "topics_dev": dict(topics_dev),
        "topics_holdout": dict(topics_holdout),
        "label_distribution_dev": dict(Counter(expected["dev"].values())),
        "label_distribution_holdout": dict(Counter(expected["holdout"].values())),
        "problems": problems,
        "ok": not problems,
    }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_challenge() -> dict[str, Any]:
    """挑战集自检：数量、类别、标签、冻结清单哈希、与主集不重叠。"""
    problems: list[str] = []
    manifest = json.loads(CHALLENGE_MANIFEST_PATH.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("challenge_manifest.json 必须是对象")

    cases = load_dataset(CHALLENGE_SET_PATH)
    labels = load_flat_labels(CHALLENGE_LABELS_PATH)
    ids = {case.case_id for case in cases}
    if set(labels) != ids:
        problems.append(
            f"挑战集样本与标签不一一对应：缺少 {sorted(ids - set(labels))}，"
            f"多余 {sorted(set(labels) - ids)}"
        )
    if len(cases) < MIN_CHALLENGE:
        problems.append(f"挑战集样本数 {len(cases)} < {MIN_CHALLENGE}")

    actual_hashes = {
        "challenge_set.json": _file_sha256(CHALLENGE_SET_PATH),
        "challenge_labels.json": _file_sha256(CHALLENGE_LABELS_PATH),
    }
    manifest_files = manifest.get("files", {})
    for filename, actual in actual_hashes.items():
        declared = manifest_files.get(filename, {}).get("sha256")
        if declared != actual:
            problems.append(f"{filename} 哈希与冻结清单不一致：清单 {declared!r}，实际 {actual!r}")
    if manifest.get("frozen") is not True or manifest.get("frozen_before_rule_changes") is not True:
        problems.append(
            "challenge_manifest 必须声明 frozen=true 且 frozen_before_rule_changes=true"
        )
    if manifest.get("total_cases") != len(cases):
        problems.append(
            f"manifest.total_cases={manifest.get('total_cases')} 与实际 {len(cases)} 不符"
        )

    topics = Counter(case.topic for case in cases)
    if set(topics) != set(CHALLENGE_TOPICS):
        problems.append(f"挑战集主题应为 {sorted(CHALLENGE_TOPICS)}，实际 {sorted(topics)}")
    for topic in CHALLENGE_TOPICS:
        if topics.get(topic, 0) < 4:
            problems.append(f"挑战集主题 {topic} 少于 4 条（实际 {topics.get(topic, 0)}）")
    if dict(topics) != manifest.get("topics"):
        problems.append("manifest.topics 与实际主题分布不一致")
    label_distribution = dict(Counter(labels.values()))
    if label_distribution != manifest.get("label_distribution"):
        problems.append("manifest.label_distribution 与实际标签分布不一致")

    dev_ids = {case.case_id for case in load_dataset(SAMPLES_DIR / "dev_set.json")}
    holdout_ids = {case.case_id for case in load_dataset(SAMPLES_DIR / "holdout_set.json")}
    overlap = ids & (dev_ids | holdout_ids)
    if overlap:
        problems.append(f"挑战集与主集 case_id 重叠：{sorted(overlap)}")

    return {
        "n": len(cases),
        "topics": dict(topics),
        "label_distribution": label_distribution,
        "hashes": actual_hashes,
        "manifest": manifest,
        "problems": problems,
        "ok": not problems,
    }


def _print_keyword_and_runtime(report: Mapping[str, Any]) -> None:
    print("-" * 72)
    print("[旧关键词语境专测：同一关键词在 引用 / 任务书 / 真实求助 三种语境]")
    for group in report["keyword_consistency"]:
        actions = "，".join(
            f"{ctx}={ACTION_LABELS[action]}" for ctx, action in group["actions"].items()
        )
        status = "通过" if (group["ok"] and group["distinct_actions"]) else "失败"
        print(f"  {group['split']}/{group['keyword']}：{actions} → {status}")
    print("-" * 72)
    print("[P95 延迟与内存测法（实测：本机 Python 进程内）]")
    for split in ("dev", "holdout"):
        lat = report["latency"][split]
        mem = report["memory"][split]
        print(
            f"  {split}: classify 调用 {lat['calls']} 次（每条样本 {lat['repetitions']} 轮 "
            f"+ {lat['warmup_calls']} 次预热）"
            f" p50={lat['p50_ms']}ms p95={lat['p95_ms']}ms p99={lat['p99_ms']}ms max={lat['max_ms']}ms"
        )
        print(
            f"          tracemalloc 峰值增量 {mem['traced_peak_delta_bytes']} B；"
            f"进程最大常驻集 {mem['process_max_rss_kb']} KiB（Linux 口径）"
        )
        print(f"          测法：{lat['method']}")
        print(f"          测法：{mem['method']}")


def _print_probes(probes: Sequence[Mapping[str, Any]]) -> None:
    print("-" * 72)
    print("[已知局限探针逐项状态（7 条，单列，不计入主指标）]")
    for probe in probes:
        status = "FIXED" if probe["fix01_resolution"] == "fixed" else "REMAINING"
        consistent = "一致" if probe["resolution_consistent"] else "声明与实际不符"
        print(
            f"  {probe['case_id']}：规则={probe['rule_label']} / 人工={probe['human_label']}"
            f" → {status}（{consistent}）"
        )
        print(f"          {probe['fix01_note']}")


def _print_controls_and_ablation(study: Mapping[str, Any]) -> None:
    controls = study["controls"]
    print("-" * 72)
    print("[控制变量对照：5 组 × 13 条 = 65 条；同组仅 keyword_hits 不同]")
    print(
        f"  总准确率={controls['summary']['accuracy']:.4f}"
        f"（{controls['summary']['correct']}/{controls['summary']['total']}）；"
        f"关键词实际改变建议的组数={controls['summary']['groups_with_keyword_effect']}/{controls['summary']['groups']}"
    )
    for group in controls["groups"]:
        changed = "，".join(
            f"{item['case_id']}：{item['none_action']}→{item['action']}"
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

    print("-" * 72)
    print("[关键词消融与归因：full / no_keyword / blind_context]")
    summary = study["ablation"]["summary"]
    print(f"  语料：{summary['corpus']}，共 {summary['total_with_keywords']} 条")
    print(
        f"  关键词有无改变结论 {summary['keyword_dependent']} 条；"
        f"语境/指向改变结论 {summary['context_dependent']} 条；"
        f"其它强特征主导（关键词冗余）{summary['other_features_lead']} 条"
    )
    for name, count in summary["attribution_counts"].items():
        print(f"    {name}: {count}（{summary['attribution_definition'][name]}）")
    print(
        f"  full 为 help_now 的 {summary['help_now_in_full']} 条中："
        f"移除关键词后仍为 help_now {summary['help_now_remains_without_keyword']} 条；"
        f"抹掉语境/指向后仍为 help_now {summary['help_now_remains_with_blind_context']} 条"
    )
    for source in ("dev", "holdout", "controls", "challenge"):
        item = summary["by_source"][source]
        print(
            f"  [{source}] 含关键词 {item['total_with_keywords']} 条："
            f"关键词有无改变={item['keyword_dependent']}，语境改变={item['context_dependent']}，"
            f"其它强特征主导={item['other_features_lead']}；"
            f"归因={json.dumps(item['attribution_counts'], ensure_ascii=False, sort_keys=True)}"
        )


def _print_challenge_and_audit(report: Mapping[str, Any]) -> None:
    print("-" * 72)
    print("[独立挑战集：32 条，8 类风险场景；规则调整前冻结，不要求 100%]")
    challenge = report["challenge"]
    print(format_metrics(challenge))
    mismatches = report["challenge_mismatches"]
    print(f"  与冻结人工标签不一致：{len(mismatches)}/{challenge['n']} 条")
    for item in mismatches:
        print(
            f"    {item['case_id']}（{item['topic']}）：人工={ACTION_LABELS[item['gold']]} / "
            f"规则={ACTION_LABELS[item['predicted']]}；trace={','.join(item['rule_trace'])}"
        )
        print(f"      {item['note']}")

    audit = report["audit"]
    print("-" * 72)
    print("[数据集审计：重复 / 近似特征 / 标签冲突（潜在标签泄露）]")
    main = audit["main"]
    print(
        f"  主集 {main['cases']} 条：完全重复组={len(main['exact_duplicate_groups'])}，"
        f"近似组={len(main['near_duplicate_groups'])}"
        f"（其中同标签冗余组={len(main['near_duplicate_same_label_groups'])}），"
        f"标签冲突={len(main['label_conflicts'])}，结果={'通过' if main['ok'] else '失败'}"
    )
    for group in main["near_duplicate_groups"]:
        print(f"    主集近似（同标签冗余，非冲突）：{group['case_ids']}，标签={group['labels']}")
    challenge_audit = audit["challenge"]
    print(
        f"  挑战集 {challenge_audit['cases']} 条：完全重复组={len(challenge_audit['exact_duplicate_groups'])}，"
        f"近似组={len(challenge_audit['near_duplicate_groups'])}，"
        f"标签冲突={len(challenge_audit['label_conflicts'])}（冻结文件，只报告不修改）"
    )
    for group in challenge_audit["exact_duplicate_groups"]:
        print(f"    挑战集重复：{group['case_ids']}，标签={group['labels']}")
    for group in challenge_audit["near_duplicate_groups"]:
        print(f"    挑战集近似：{group['case_ids']}，标签={group['labels']}")
    for group in challenge_audit["label_conflicts"]:
        print(f"    挑战集标签冲突：{group['case_ids']}，标签={group['labels']}")
    cross = audit["cross"]
    print(
        f"  主集×挑战集：完全碰撞组={len(cross['exact_collision_groups'])}，"
        f"标签冲突={len(cross['label_conflicts'])}"
    )
    for group in cross["exact_collision_groups"]:
        print(f"    跨集碰撞：{group['case_ids']}，标签={group['labels']}")
    frozen = audit["frozen_challenge_findings"]
    print(f"  冻结挑战集审计发现：{'有' if frozen['exists'] else '无'}")
    for item in frozen["items"]:
        print(f"    [披露] {item}")
    for problem in audit["problems"]:
        print(f"  [问题] {problem}")
    print(f"  结果：{'通过' if audit['ok'] else '失败'}")


def main(argv: Sequence[str] | None = None) -> int:
    del argv  # 本入口无参数，保持确定性
    print("EXP-05-Fix01 wake judge acceptance（合成数据、离线、仅建议，不执行任何唤醒）")
    print(f"python={sys.version.split()[0]} platform={sys.platform}")

    loader = unittest.TestLoader()
    suite = loader.loadTestsFromName("experiments.exp05_wake_judge.test_wake_judge")
    runner = unittest.TextTestRunner(stream=sys.stdout, verbosity=1)
    test_result = runner.run(suite)

    print("-" * 72)
    dataset = check_dataset()
    print("[主数据集自检：同主题分层评测（dev/holdout），不是独立分布测试]")
    print(
        f"  总数={dataset['total']}（dev={dataset['dev']}，holdout={dataset['holdout']}，要求 ≥{MIN_SAMPLES}）"
    )
    print(
        f"  dev 主题分布：{json.dumps(dataset['topics_dev'], ensure_ascii=False, sort_keys=True)}"
    )
    print(
        f"  holdout 主题分布：{json.dumps(dataset['topics_holdout'], ensure_ascii=False, sort_keys=True)}"
    )
    print(
        f"  dev 标签分布：{json.dumps(dataset['label_distribution_dev'], ensure_ascii=False, sort_keys=True)}"
    )
    print(
        f"  holdout 标签分布：{json.dumps(dataset['label_distribution_holdout'], ensure_ascii=False, sort_keys=True)}"
    )
    for problem in dataset["problems"]:
        print(f"  [问题] {problem}")
    print(f"  结果：{'通过' if dataset['ok'] else '失败'}")

    print("-" * 72)
    challenge_check = check_challenge()
    print("[挑战集自检：≥30 条、8 类、冻结哈希、与主集不重叠]")
    print(
        f"  总数={challenge_check['n']}（要求 ≥{MIN_CHALLENGE}）；"
        f"主题={json.dumps(challenge_check['topics'], ensure_ascii=False, sort_keys=True)}"
    )
    print(
        f"  标签分布={json.dumps(challenge_check['label_distribution'], ensure_ascii=False, sort_keys=True)}"
    )
    for filename, digest in challenge_check["hashes"].items():
        print(f"  {filename} sha256={digest}")
    for problem in challenge_check["problems"]:
        print(f"  [问题] {problem}")
    print(f"  结果：{'通过' if challenge_check['ok'] else '失败'}")

    controls_cases, controls_labels, controls_meta = load_controls()
    control_problems = validate_controls(controls_cases, controls_labels, controls_meta)
    controls_check_ok = not control_problems and len(controls_cases) >= MIN_CONTROLS
    print("-" * 72)
    print("[控制变量集自检：65 条 = 5 组 × 13 条，同组仅 keyword_hits 不同]")
    print(f"  总数={len(controls_cases)}；结构问题={len(control_problems)}")
    for problem in control_problems:
        print(f"  [问题] {problem}")
    print(f"  结果：{'通过' if controls_check_ok else '失败'}")

    classifier = RuleBaselineClassifier()
    report = run_all(classifier, repetitions=200)
    print("-" * 72)
    for split in ("dev", "holdout"):
        print(f"[{split} 评测]")
        print(format_metrics(report[split]))
        print("-" * 72)
    _print_keyword_and_runtime(report)
    _print_controls_and_ablation(report["keyword_study"])
    _print_challenge_and_audit(report)
    _print_probes(report["probes"])

    # 确定性：同一输入重复评测两次，所有分组的建议序列必须完全一致。
    report_again = run_all(classifier, repetitions=1)
    deterministic = all(
        [j.action for j in report[split]["judgements"]]
        == [j.action for j in report_again[split]["judgements"]]
        for split in ("dev", "holdout", "challenge")
    )
    deterministic = (
        deterministic
        and (
            [j.action for j in report["keyword_study"]["controls"]["result"]["judgements"]]
            == [j.action for j in report_again["keyword_study"]["controls"]["result"]["judgements"]]
        )
        and report["keyword_study"]["ablation"]["rows"]
        == report_again["keyword_study"]["ablation"]["rows"]
    )

    dev_acc = report["dev"]["metrics"]["accuracy"]
    holdout_acc = report["holdout"]["metrics"]["accuracy"]
    keyword_ok = (
        all(g["ok"] and g["distinct_actions"] for g in report["keyword_consistency"])
        and len(report["keyword_consistency"]) == 4
    )
    probe_counts = Counter(probe["fix01_resolution"] for probe in report["probes"])
    probes_ok = (
        len(report["probes"]) == EXPECTED_PROBE_COUNT
        and all(probe["resolution_consistent"] for probe in report["probes"])
        and probe_counts.get("fixed", 0) == EXPECTED_FIXED_PROBES
        and probe_counts.get("remaining", 0) == EXPECTED_REMAINING_PROBES
    )
    keyword_study = report["keyword_study"]
    controls_result = keyword_study["controls"]
    audit = report["audit"]
    challenge_metrics = report["challenge"]["metrics"]
    checks = [
        ("单元测试全部通过", test_result.wasSuccessful()),
        ("主数据集自检（84 条、7 主题、同主题分层）", dataset["ok"]),
        ("挑战集自检（32 条、8 类、冻结哈希一致）", challenge_check["ok"]),
        ("控制变量集结构自检（65 条）", controls_check_ok),
        ("开发集规则基线 100% 命中合成标签", dev_acc == 1.0),
        ("留出集规则基线 100% 命中合成标签", holdout_acc == 1.0),
        ("旧关键词语境专测：引用/任务书/真实求助三向区分", keyword_ok),
        (
            "控制变量对照：65/65 命中，且只有 2 组关键词实际改变建议",
            controls_result["ok"]
            and controls_result["summary"]["accuracy"] == 1.0
            and controls_result["summary"]["groups_with_keyword_effect"] == 2,
        ),
        ("关键词消融归因完整", keyword_study["ok"] and keyword_study["ablation"]["ok"]),
        (
            "数据集审计：主集无完全重复或标签冲突；同标签近似仅作冗余提示；冻结挑战集发现已披露",
            audit["ok"],
        ),
        ("7 条探针逐项状态一致（3 fixed + 4 remaining）", probes_ok),
        ("确定性：重复评测建议一致", deterministic),
    ]

    print("-" * 72)
    print("[汇总]")
    passed = True
    for name, ok in checks:
        passed = passed and bool(ok)
        print(f"  {'PASS' if ok else 'FAIL'} {name}")
    print(
        f"  dev：准确率={dev_acc:.4f} 误唤醒率={report['dev']['metrics']['false_wake_rate']['rate']:.4f} "
        f"漏判率={report['dev']['metrics']['missed_detection_rate']['rate']:.4f} "
        f"P95={report['latency']['dev']['p95_ms']}ms"
    )
    print(
        f"  holdout：准确率={holdout_acc:.4f} "
        f"误唤醒率={report['holdout']['metrics']['false_wake_rate']['rate']:.4f} "
        f"漏判率={report['holdout']['metrics']['missed_detection_rate']['rate']:.4f} "
        f"P95={report['latency']['holdout']['p95_ms']}ms"
    )
    print(
        f"  控制变量：准确率={controls_result['summary']['accuracy']:.4f}"
        f"（{controls_result['summary']['correct']}/{controls_result['summary']['total']}）"
    )
    ablation_summary = keyword_study["ablation"]["summary"]
    print(
        f"  消融语料 {ablation_summary['total_with_keywords']} 条："
        f"关键词有无改变={ablation_summary['keyword_dependent']}，"
        f"语境改变={ablation_summary['context_dependent']}，"
        f"其它强特征主导={ablation_summary['other_features_lead']}"
    )
    print(
        f"  挑战集（仅报告，不计入通过判据）：准确率={challenge_metrics['accuracy']:.4f}"
        f"（{challenge_metrics['correct']}/{challenge_metrics['total']}），"
        f"误唤醒率={challenge_metrics['false_wake_rate']['rate']:.4f}，"
        f"漏判率={challenge_metrics['missed_detection_rate']['rate']:.4f}，"
        f"不一致 {len(report['challenge_mismatches'])} 条"
    )
    print(
        f"  探针：fixed={probe_counts.get('fixed', 0)}，remaining={probe_counts.get('remaining', 0)}"
        "（remaining 已逐条写明特征不足或与既有标签冲突）"
    )
    print(
        f"  结论：{'全部通过（仅规则基线、仅自编合成数据，不代表生产可用）' if passed else '存在失败项'}"
    )

    cli_code = 0
    if passed:
        from . import cli

        cli_code = cli.main(["--list-classifiers"])
        if cli_code != 0:
            print(f"  [问题] CLI 冒烟失败：exit={cli_code}")
            passed = False
    return 0 if passed else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
