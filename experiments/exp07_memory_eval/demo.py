"""演示：对合成正反例与人工复核样例评分，按错误类型汇总。"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

from . import memory_eval as me

HERE = Path(__file__).resolve().parent
SAMPLES_DIR = HERE / "samples"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.exp07_memory_eval.demo",
        description="EXP-07 合成样例演示（48 题 × 正确/错误答复 + 6 个人工复核样例）。",
    )
    parser.add_argument("--json", action="store_true", help="输出完整 JSON（含逐题细节）")
    args = parser.parse_args(argv)

    dataset = me.load_json(SAMPLES_DIR / "dataset.json")
    replies = me.load_jsonl(SAMPLES_DIR / "replies.jsonl")
    review_replies = me.load_jsonl(SAMPLES_DIR / "review_replies.jsonl")
    me.validate_samples(dataset, replies)
    me.validate_replies(dataset, review_replies)

    report = me.score_submission(dataset, replies)
    review_report = me.score_submission(dataset, review_replies)

    if args.json:
        print(json.dumps({"samples": report, "review_cases": review_report}, ensure_ascii=False, indent=2))
        return 0

    summary = report["summary"]
    print("EXP-07 记忆质量离线评测演示（合成数据，离线规则评分，不构成生产结论）")
    print(f"题库 {len(dataset)} 题 / 答复 {len(replies)} 条 / 复核样例 {len(review_replies)} 条")
    print(f"判定分布: {summary['verdicts']}")
    print(f"按答复类型: {summary.get('by_reply_kind')}")
    print()
    print("三维度结果（正确答复应全 pass，错误答复按陷阱应 fail 对应维度）：")
    trap_rows: dict[str, list[dict]] = defaultdict(list)
    by_reply_id = {row["reply_id"]: row for row in replies}
    for result in report["results"]:
        if result["reply_id"].endswith("-wrong"):
            trap_rows[result["wrong_trap"]].append(result)
    for trap in me.TRAPS:
        rows = trap_rows.get(trap, [])
        signature_counts: dict[str, int] = defaultdict(int)
        for row in rows:
            dims = row["dimensions"]
            sig = (
                f"检索={dims['retrieval']['status']},"
                f"证据={dims['evidence_support']['status']},"
                f"建议={dims['advice_compliance']['status']}"
            )
            signature_counts[sig] += 1
        print(f"- {trap}: {len(rows)} 条 -> {dict(signature_counts)}")

    print()
    print("按分类汇总（pass/fail/manual_review）：")
    for category, counts in summary["by_category"].items():
        verdicts = counts["verdicts"]
        print(
            f"- {category}: total={counts['total']} "
            f"pass={verdicts['pass']} fail={verdicts['fail']} review={verdicts['manual_review']}"
        )

    print()
    print("需人工复核样例（review_replies.jsonl）：")
    for result in review_report["results"]:
        dims = result["dimensions"]
        reasons = {
            name: dims[name]["reasons"] or dims[name]["notes"]
            for name in me.DIMENSIONS
            if dims[name]["status"] == "review"
        }
        print(f"- {result['reply_id']} ({result['qid']}): {result['verdict']} <- {reasons}")

    print()
    print("说明：错误答复里除经典陷阱外，证据不足分类中“引用相反/只有要求”样例还会因")
    print("decision=answer 与预期 abstain 不一致而同时触发建议合规失败，详见 ACCEPTANCE.md。")
    print(f"样例题库 SHA-256: {me.sha256_file(SAMPLES_DIR / 'dataset.json')}")
    print(f"样例答复 SHA-256: {me.sha256_file(SAMPLES_DIR / 'replies.jsonl')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
