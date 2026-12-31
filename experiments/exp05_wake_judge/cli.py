"""EXP-05 命令行入口：读取合成会话特征 JSON，打印四类建议与理由。

只读输入、只写标准输出/错误，不唤醒任何东西、不联网、不读系统时钟（计时只用于延迟统计）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .models import Case, FeatureError, parse_case, parse_dataset
from .rules import ClassifierUnavailable, classify_with, get_classifier

SAMPLES_DIR = Path(__file__).resolve().parent / "samples"


def _read_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FeatureError(f"无法读取输入文件 {path}：{exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise FeatureError(f"输入文件 {path} 不是合法 JSON：{exc}") from exc


def load_cases(path: Path) -> list[Case]:
    """支持两种输入：单个样本对象，或样本数组（样本集文件）。"""
    raw = _read_json(path)
    if isinstance(raw, list):
        return parse_dataset(raw)
    return [parse_case(raw)]


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m experiments.exp05_wake_judge.cli",
        description="EXP-05 轻量唤醒判断器：输出建议与理由，不执行唤醒。",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=SAMPLES_DIR / "single_case.json",
        help="合成会话特征 JSON（单个样本或样本数组）；默认 samples/single_case.json",
    )
    parser.add_argument(
        "--classifier",
        default="rule_baseline",
        help="分类器名称；当前仅 rule_baseline 可运行",
    )
    parser.add_argument(
        "--list-classifiers",
        action="store_true",
        help="列出真正可运行的分类器与占位模型",
    )
    args = parser.parse_args(argv)

    if args.list_classifiers:
        from .rules import _PLACEHOLDER_CLASSIFIERS, available_classifiers

        _print_json(
            {
                "available": list(available_classifiers()),
                "unavailable_placeholders": dict(_PLACEHOLDER_CLASSIFIERS),
            }
        )
        return 0

    try:
        classifier = get_classifier(args.classifier)
        cases = load_cases(args.input)
        judgements = [classify_with(classifier, case) for case in cases]
    except FeatureError as exc:
        print(f"输入错误：{exc}", file=sys.stderr)
        return 2
    except ClassifierUnavailable as exc:
        print(f"分类器不可用：{exc}", file=sys.stderr)
        return 3

    if len(judgements) == 1:
        _print_json(judgements[0].to_dict())
    else:
        _print_json([j.to_dict() for j in judgements])
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
