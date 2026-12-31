"""命令行入口：读取题库与答复，输出逐题判定、人工复核项与汇总报告。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import memory_eval as me

HERE = Path(__file__).resolve().parent
DEFAULT_DATASET = HERE / "samples" / "dataset.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.exp07_memory_eval.score",
        description="EXP-07 记忆质量离线评测评分器（规则原型，仅用标准库）。",
    )
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET), help="题库 JSON 路径")
    parser.add_argument("--replies", required=True, help="实际答复 JSONL 路径")
    parser.add_argument("--json-out", default="", help="可选：写出机器可读报告 JSON")
    parser.add_argument("--markdown-out", default="", help="可选：写出人读报告 Markdown")
    parser.add_argument("--no-stdout", action="store_true", help="不把 Markdown 打到 stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        dataset = me.load_json(args.dataset)
        replies = me.load_jsonl(args.replies)
        me.validate_dataset(dataset)
        me.validate_replies(dataset, replies)
        report = me.score_submission(dataset, replies, validate=False)
    except me.ValidationError as exc:
        print(f"输入校验失败: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"读取或解析失败: {exc}", file=sys.stderr)
        return 2

    markdown = me.render_markdown(report)
    if args.json_out:
        me.write_json(args.json_out, report)
    if args.markdown_out:
        Path(args.markdown_out).write_text(markdown, encoding="utf-8", newline="\n")
    if not args.no_stdout:
        print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
