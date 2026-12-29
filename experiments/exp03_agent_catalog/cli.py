"""EXP-03 命令行入口：读取合成注册清单与任务需求，输出选择表与调度器 JSON。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent_catalog import (
    load_json,
    load_registry,
    load_task,
    render_json,
    render_table,
    select_candidates,
)
from .hints import enrich_selection, portfolio_summary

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
    parser.add_argument(
        "--enrich-hints",
        action="store_true",
        help="在调度器 JSON 的淘汰项中附加可行动提示（hints）；不改变判定与排序",
    )
    parser.add_argument(
        "--portfolio",
        action="store_true",
        help="输出整份注册清单的只读汇总（平台/能力/额度分布），不产出选择结果",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.portfolio:
            # 单一已验证读取：与 load_registry 共用 load_json（重复键/非法 JSON 一律拒绝），
            # 不重复读文件，也不读 task。
            registry_raw = load_json(args.registry, "registry")
            if not isinstance(registry_raw, dict):
                raise ValueError("registry: must be an object")
            result = portfolio_summary(registry_raw)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        registry = load_registry(args.registry)
        task = load_task(args.task)
        result = select_candidates(registry, task)
        if args.enrich_hints:
            result = enrich_selection(result)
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
