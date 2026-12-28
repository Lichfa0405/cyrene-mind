"""EXP-03 命令行入口：读取合成注册清单与任务需求，输出选择表与调度器 JSON。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .agent_catalog import (
    load_registry,
    load_task,
    render_json,
    render_table,
    select_candidates,
)

DEFAULT_REGISTRY = Path(__file__).resolve().parent / "samples" / "registry.json"
DEFAULT_TASK = Path(__file__).resolve().parent / "samples" / "task.json"


def _write_text(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.exp03_agent_catalog.cli",
        description="EXP-03 多 Agent 能力与额度目录（合成原型，仅建议，不派单）",
    )
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY), help="执行器注册清单 JSON")
    parser.add_argument("--task", default=str(DEFAULT_TASK), help="任务需求 JSON")
    parser.add_argument(
        "--format",
        choices=("both", "json", "table"),
        default="both",
        help="输出格式：both（默认，选择表+JSON）、json（仅调度器 JSON）、table（仅选择表）",
    )
    parser.add_argument("--output-json", default=None, help="将调度器 JSON 写入文件")
    parser.add_argument("--output-table", default=None, help="将选择表写入文件")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        registry = load_registry(args.registry)
        task = load_task(args.task)
        result = select_candidates(registry, task)
    except (ValueError, OverflowError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    json_text = render_json(result)
    table_text = render_table(result)

    try:
        if args.output_json:
            _write_text(args.output_json, json_text)
        if args.output_table:
            _write_text(args.output_table, table_text)
    except OSError as exc:
        print(f"error: cannot write output: {exc}", file=sys.stderr)
        return 2

    if args.format in ("table", "both"):
        sys.stdout.write(table_text)
        if args.format == "both":
            sys.stdout.write("\n")
    if args.format in ("json", "both"):
        sys.stdout.write(json_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
