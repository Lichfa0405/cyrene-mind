"""EXP-02 命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

from experiments.exp02_usage_ledger.usage_ledger import (
    ValidationError,
    build_ledger_from_paths,
    render_text,
)

DEFAULT_SAMPLES = Path(__file__).resolve().parent / "samples"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.exp02_usage_ledger.cli",
        description="EXP-02 usage ledger (offline synthetic prototype)",
    )
    parser.add_argument("--receipts", default=str(DEFAULT_SAMPLES / "receipts.jsonl"))
    parser.add_argument("--rates", default=str(DEFAULT_SAMPLES / "rates.json"))
    parser.add_argument("--budgets", default=str(DEFAULT_SAMPLES / "budgets.json"))
    parser.add_argument("--no-budgets", action="store_true", help="不加载预算表")
    parser.add_argument("--format", choices=("json", "text"), default="json")
    parser.add_argument("--output", default=None, help="将结果写入 UTF-8 文件而非标准输出")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    budgets_path = None if args.no_budgets else args.budgets
    try:
        report = build_ledger_from_paths(args.receipts, args.rates, budgets_path)
    except ValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.format == "json":
        rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    else:
        rendered = render_text(report)
    if args.output is not None:
        try:
            Path(args.output).write_text(rendered, encoding="utf-8", newline="\n")
        except OSError as exc:
            print(f"error: 无法写入输出文件: {exc}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
