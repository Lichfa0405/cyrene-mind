"""EXP-09 命令行入口：跑场景对比矩阵并可选生成对照样例与报告。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .compare import outcomes_to_dict, render_matrix, run_all

PKG_DIR = Path(__file__).resolve().parent
DEFAULT_OUT_DIR = PKG_DIR / "samples"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.exp09_agent_transport.cli",
        description="EXP-09 Agent-Link 与 CLI 调度对比（模拟执行器，仅本地替身）",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUT_DIR),
        help="写出矩阵 JSON / Markdown 的目录（默认 samples/）",
    )
    parser.add_argument(
        "--format",
        choices=("both", "json", "table"),
        default="table",
        help="标准输出格式（默认 table）",
    )
    parser.add_argument("--no-files", action="store_true", help="不写文件，只打印")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    outcomes = run_all()
    matrix_md = render_matrix(outcomes)
    payload = outcomes_to_dict(outcomes)
    payload_json = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"

    if not args.no_files:
        out_dir = Path(args.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "comparison_matrix.md").write_text(matrix_md, encoding="utf-8", newline="\n")
        (out_dir / "comparison_results.json").write_text(
            payload_json, encoding="utf-8", newline="\n"
        )

    if args.format in ("table", "both"):
        sys.stdout.write(matrix_md)
    if args.format in ("json", "both"):
        sys.stdout.write(payload_json)
    return 0 if all(outcome.ok for outcome in outcomes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
