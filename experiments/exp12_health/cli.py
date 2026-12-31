"""EXP-12 命令行入口：读取合成 JSONL 样本，输出健康摘要、异常时间线与恢复通知预览。

用法（仓库根目录）：
    python -m experiments.exp12_health.cli --input experiments/exp12_health/samples/scenarios/transient_jitter/input.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from .health import CHANNEL_LABELS, UNKNOWN, build_report
from .records import HealthConfig, parse_ts

DEFAULT_INPUT = Path(__file__).resolve().parent / "samples" / "scenarios" / "transient_jitter" / "input.jsonl"


def _read_lines(paths: Iterable[str]) -> list[str]:
    lines: list[str] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            for child in sorted(path.glob("*.jsonl")):
                lines.extend(child.read_text(encoding="utf-8").splitlines())
            continue
        lines.extend(path.read_text(encoding="utf-8").splitlines())
    return lines


def default_now(lines: Iterable[str]) -> datetime:
    """未指定 --now 时，以样本中最新的时间戳作为评估时刻（离线可复现）。"""

    latest: datetime | None = None
    for line in lines:
        text = line.strip()
        if not text:
            continue
        try:
            payload = json.loads(text)
            ts = parse_ts(payload.get("ts"))
        except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
            continue
        latest = ts if latest is None else max(latest, ts)
    return latest or datetime.now(UTC).replace(microsecond=0)


def render_text(report: dict) -> str:
    out: list[str] = []
    out.append(f"EXP-12 健康摘要 · 评估时刻 {report['generated_at']}")
    out.append(f"总体状态: {report['overall']}")
    for name, stats in report["channels"].items():
        label = CHANNEL_LABELS.get(name, name)
        out.append(
            f"  {label}({name}): 样本 {stats['sample_count']} · 有效结论 {stats['conclusive_samples']}"
            f" · 失败率 {stats['failure_rate'] if stats['failure_rate'] is not None else UNKNOWN}"
            f" · P50 {stats['p50_ms']} ms · P95 {stats['p95_ms']} ms"
        )
    queue = report["queue"]
    out.append(f"队列: 深度 latest={queue['latest_depth']} max={queue['max_depth']} 状态={queue['state']}")
    out.append(f"心跳: {report['heartbeat']['state']} (age={report['heartbeat']['age_seconds']})")
    out.append(f"异常原因计数: {report['reasons'] or '无'}")
    quarters = report["quarantined"]
    out.append(f"隔离样本: {quarters['total']} {quarters['by_reason']}")
    inc = report["incidents"]
    out.append(f"异常事件: 共 {inc['total']} · 未恢复 {inc['open']} · 已恢复 {inc['closed']}")
    for row in inc["timeline"]:
        out.append(
            f"  {row['id']} [{row['state']}] {row['target']}/{row['channel']} {row['reason']}"
            f" {row['first_seen']} → {row['closed_at'] or row['last_seen']} ({row['duration_seconds']}s)"
        )
    previews = report["recovery_previews"]
    if previews:
        out.append(f"恢复通知预览（未发送，共 {len(previews)} 条）:")
        for preview in previews:
            out.append(f"  {preview['title']}")
            out.append(f"  {preview['body']}")
    else:
        out.append("恢复通知预览: 无（没有已恢复事件）")
    for row in report.get("suppressed_previews", []):
        out.append(f"  已抑制 {row['incident_id']}: {row['suppress_reason']}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="EXP-12 服务健康与故障监测（离线、只读）")
    parser.add_argument("--input", action="append", help="JSONL 文件或目录，可重复")
    parser.add_argument("--now", help="评估时刻 ISO8601（默认取样本最新时间戳）")
    parser.add_argument("--out", help="写入 JSON 结果的文件路径")
    parser.add_argument("--text", action="store_true", help="同时打印可读摘要到 stderr")
    parser.add_argument("--stale-after", type=float, help="心跳过期阈值（秒）")
    parser.add_argument("--late-tolerance", type=float, help="迟到样本容忍（秒）")
    parser.add_argument("--backlog-threshold", type=int, help="队列堆积阈值")
    parser.add_argument("--merge-gap", type=float, help="异常合并间隔（秒）")
    parser.add_argument("--recovery-confirmations", type=int, help="恢复确认所需连续健康样本数")
    args = parser.parse_args(argv)

    paths = args.input or [str(DEFAULT_INPUT)]
    lines = _read_lines(paths)
    now = parse_ts(args.now) if args.now else default_now(lines)

    overrides = {
        "stale_after_s": args.stale_after,
        "late_tolerance_s": args.late_tolerance,
        "backlog_threshold": args.backlog_threshold,
        "merge_gap_s": args.merge_gap,
        "recovery_confirmations": args.recovery_confirmations,
    }
    config = HealthConfig(**{k: v for k, v in overrides.items() if v is not None})

    report = build_report(lines, now, config)
    # 严格合法 JSON：NaN / Infinity 一律不允许写出
    payload = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8")
        print(f"written: {out_path}", file=sys.stderr)
    else:
        print(payload)
    if args.text:
        print(render_text(report), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
