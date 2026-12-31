"""生成 EXP-12 全部合成样例（自建数据，离线、可复现）。

运行：
    python experiments/exp12_health/samples/build_samples.py
输出：samples/scenarios/<name>/input.jsonl 与 case.json

Fix01 追加了独立恢复、事件顺序、输入合法性、通知一致性的反例场景。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

BASE = datetime(2026, 12, 30, 0, 0, 0, tzinfo=UTC)
OUT = Path(__file__).resolve().parent / "scenarios"


def ts(offset: int) -> str:
    return (BASE + timedelta(seconds=offset)).isoformat().replace("+00:00", "Z")


def hb(offset: int, ok: bool = True, latency: int | None = 100, error: str | None = None) -> dict:
    return {
        "ts": ts(offset),
        "kind": "heartbeat",
        "channel": "chat",
        "ok": ok,
        "latency_ms": latency,
        "error": error,
    }


def probe(
    offset: int,
    ok: bool = True,
    latency: int | None = 80,
    error: str | None = None,
    http_status: int | None = 200,
    body_size: int | None = 64,
) -> dict:
    return {
        "ts": ts(offset),
        "kind": "probe",
        "channel": "bridge",
        "ok": ok,
        "latency_ms": latency,
        "error": error,
        "http_status": http_status,
        "body_size": body_size,
    }


def queue(offset: int, depth: int, paused: bool = False) -> dict:
    return {
        "ts": ts(offset),
        "kind": "queue",
        "channel": "ops",
        "queue_depth": depth,
        "dispatch_paused": paused,
    }


def write(
    name: str,
    records: list,
    now: int | None = None,
    options: dict | None = None,
    raw_lines: list[str] | None = None,
) -> None:
    """now=None 时取「最后一条样本 + 30 秒」作为评估时刻，避免样例被误判为心跳过期。"""

    if now is None:
        stamps = [datetime.fromisoformat(r["ts"].replace("Z", "+00:00")) for r in records]
        now = int((max(stamps) - BASE).total_seconds()) + 30
    folder = OUT / name
    folder.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, ensure_ascii=False) for r in records]
    lines.extend(raw_lines or [])
    (folder / "input.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    case = {"now": ts(now), "options": options or {}}
    (folder / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    # 1) HTTP 200 但空正文：无结论，指标必须为 unknown
    write(
        "http_empty_state",
        [probe(o, ok=True, latency=None, error=None, http_status=200, body_size=0) for o in (0, 10, 20, 30, 40)],
    )

    # 2) 会话异常 + 恢复（可关闭告警）
    write(
        "error_session",
        [
            hb(0, latency=100),
            hb(10, latency=110),
            hb(20, ok=False, latency=None, error="session_error"),
            hb(30, ok=False, latency=None, error="session_error"),
            hb(40, ok=False, latency=None, error="session_error"),
            hb(50, latency=120),
            hb(60, latency=130),
            hb(70, latency=110),
            hb(80, latency=115),
        ],
    )

    # 3) 全失败：失败率 1.0，分位数 unknown
    write("all_failed", [hb(o, ok=False, latency=None, error="connection_refused") for o in range(0, 60, 10)])

    # 4) 过期心跳：最后心跳远早于评估时刻
    write("stale_heartbeat", [hb(o, latency=100) for o in (0, 10, 20, 30, 40)], now=3600)

    # 5) 迟到样本：乱序回退超过容忍度，应被隔离
    records = [hb(0, latency=100), hb(30, latency=110), hb(60, latency=120), hb(90, latency=130)]
    records.append(hb(10, latency=105))  # 最后到达，水位已是 +90 → 迟到
    write("late_samples", records)

    # 6) 短暂抖动：同条件两次异常合并为一个事件，恢复后关闭告警并出恢复预览
    write(
        "transient_jitter",
        [
            hb(0, latency=100),
            hb(10, latency=104),
            hb(20, ok=False, latency=None, error="model_timeout"),
            hb(30, latency=98),
            hb(40, latency=101),
            hb(50, ok=False, latency=None, error="model_timeout"),
            hb(60, latency=111),
            hb(70, latency=109),
            hb(80, latency=120),
            hb(90, latency=130),
        ],
    )

    # 7) 持续故障：无健康样本，事件保持打开，无恢复预览
    sustained = [hb(0, latency=100), hb(10, latency=100)]
    sustained += [hb(o, ok=False, latency=None, error="connection_refused") for o in range(20, 130, 10)]
    write("sustained_failure", sustained)

    # 8) 探针自身错误：不算服务失败，也不触发服务告警
    write(
        "probe_self_error",
        [probe(o, ok=False, latency=None, error="probe_config_error", http_status=None, body_size=None) for o in (0, 10, 20, 30, 40)]
        + [hb(o, latency=100) for o in (50, 60, 70, 80)],
    )

    # 9) 无效延迟：-1 为哨兵值，绝不进入分位数统计
    write(
        "invalid_latency",
        [hb(0, latency=100), hb(10, latency=-1), hb(20, latency=200), hb(30, latency=-1), hb(40, latency=300)],
    )

    # 10) 分类覆盖：数据库忙 / 队列堆积 / 停派保护 / 桥接正常 + 队列自行恢复
    write(
        "taxonomy_queue",
        [
            hb(0, ok=False, latency=None, error="database is locked"),
            hb(10, ok=False, latency=None, error="database is locked"),
            queue(20, 12),
            queue(30, 80),
            queue(40, 80, paused=True),
            probe(50, ok=True, latency=40),
            hb(50, latency=100),
            probe(60, ok=True, latency=45),
            hb(60, latency=110),
            queue(70, 6),
            queue(80, 4),
        ],
    )

    # ---------------------------------------------------------- Fix01 反例

    # 11) 跨对象独立恢复：聊天一直健康，桥接故障不得被聊天心跳解除
    write(
        "independence_cross_object",
        [
            probe(0, ok=True, latency=40),
            hb(0, latency=100),
            probe(10, ok=False, latency=None, error="connection_refused", http_status=503, body_size=None),
            hb(10, latency=100),
            probe(20, ok=False, latency=None, error="connection_refused", http_status=503, body_size=None),
            hb(20, latency=100),
            hb(30, latency=100),
            hb(40, latency=100),
            hb(50, latency=100),
        ],
    )

    # 12) 普通心跳不能解除停派保护 / 队列堆积
    write(
        "queue_needs_queue_sample",
        [
            queue(0, 10),
            hb(0, latency=100),
            queue(10, 90),
            queue(20, 90, paused=True),
            hb(30, latency=100),
            hb(40, latency=100),
            hb(50, latency=100),
            hb(60, latency=100),
        ],
    )

    # 13) 心跳过期只能由新的有效心跳解除（桥接样本再健康也不算恢复证据）
    write(
        "stale_needs_heartbeat",
        [
            hb(0, latency=100),
            hb(10, latency=100),
            hb(20, latency=100),
            probe(120, ok=True, latency=30),
            probe(130, ok=True, latency=30),
            probe(140, ok=True, latency=30),
            hb(300, latency=100),
            hb(310, latency=100),
        ],
    )

    # 14) 已确认恢复的事件再次发生 → 建立新事件
    write(
        "reopen_after_recovery",
        [
            hb(0, ok=False, latency=None, error="model_timeout"),
            hb(10, latency=100),
            hb(20, latency=100),
            hb(30, ok=False, latency=None, error="model_timeout"),
            hb(40, latency=100),
            hb(50, latency=100),
        ],
    )

    # 15) 同时间戳顺序：故障前的健康样本不得用于恢复
    write(
        "same_ts_order",
        [
            hb(0, latency=100),
            hb(10, latency=105),
            hb(10, ok=False, latency=None, error="service_unreachable"),
            hb(20, latency=110),
        ],
    )

    # 16) alert_grace_s 边界：确认窗口刚好够用 → 可恢复
    write(
        "grace_boundary",
        [
            hb(0, latency=100),
            hb(20, ok=False, latency=None, error="model_timeout"),
            hb(80, latency=100),
            hb(140, latency=100),
        ],
        options={"alert_grace_s": 60.0, "recovery_confirmations": 2},
    )

    # 17) alert_grace_s 超窗：确认间隔超过窗口 → 计数清零，保持打开
    write(
        "grace_expired",
        [
            hb(0, latency=100),
            hb(20, ok=False, latency=None, error="model_timeout"),
            hb(81, latency=100),
            hb(200, latency=100),
        ],
        options={"alert_grace_s": 60.0, "recovery_confirmations": 2},
    )

    # 18) 输入合法性：缺 ok 的 5xx/4xx、缺状态字段、NaN、Infinity
    bad_lines = [
        '{"ts": "' + ts(40) + '", "kind": "heartbeat", "channel": "chat", "ok": true, "latency_ms": NaN}',
        '{"ts": "' + ts(50) + '", "kind": "heartbeat", "channel": "chat", "ok": true, "latency_ms": 1e999}',
    ]
    write(
        "input_validity",
        [
            probe(0, ok=False, latency=None, error="connection_refused", http_status=None, body_size=None),
            hb(0, latency=100),
            {"ts": ts(10), "kind": "probe", "channel": "bridge", "http_status": 500},
            {"ts": ts(14), "kind": "probe", "channel": "bridge", "http_status": 404},
            {"ts": ts(16), "kind": "probe", "channel": "bridge"},
            hb(10, latency=100),
        ],
        raw_lines=bad_lines,
    )

    # 19) 通知一致性：同对象仍有未恢复故障 → 已恢复事件的预览被抑制
    write(
        "notify_suppressed",
        [
            hb(0, ok=False, latency=None, error="db_busy"),
            hb(10, latency=100),
            hb(20, latency=100),
            hb(30, ok=False, latency=None, error="model_timeout"),
            hb(40, ok=False, latency=None, error="model_timeout"),
            hb(50, latency=100),
        ],
    )

    # 20) 两个对象各自独立恢复：两条恢复通知各指向自己的事件
    write(
        "notify_two_objects",
        [
            hb(0, ok=False, latency=None, error="db_busy"),
            hb(10, latency=100),
            hb(20, latency=100),
            probe(0, ok=True, latency=40),
            probe(10, ok=False, latency=None, error="connection_refused", http_status=503, body_size=None),
            probe(20, ok=False, latency=None, error="connection_refused", http_status=503, body_size=None),
            probe(30, ok=True, latency=40),
            probe(40, ok=True, latency=40),
        ],
    )


    # ---------------------------------------------------------- Fix02 反例

    # 21) 队列当前状态取自最新观测：历史停派不影响当前状态
    write(
        "queue_latest_observation",
        [
            queue(0, 10, paused=True),
            hb(0, latency=100),
            queue(20, 5),
            hb(20, latency=100),
            queue(40, 3),
            hb(40, latency=100),
        ],
    )

    # 22) 堆积时必须显示 backlog，不能显示 healthy
    write(
        "queue_backlog_visible",
        [
            queue(0, 90),
            hb(0, latency=100),
            queue(10, 95),
            hb(10, latency=100),
        ],
    )

    # 23) 停派解除但堆积仍持续：两个事件各自独立恢复
    write(
        "queue_pause_lifted_backlog_remains",
        [
            queue(0, 90, paused=True),
            hb(0, latency=100),
            queue(20, 95),
            hb(20, latency=100),
            queue(40, 92),
            hb(40, latency=100),
        ],
    )

    # 24) 堆积解除但仍停派
    write(
        "queue_backlog_cleared_pause_remains",
        [
            queue(0, 90, paused=True),
            hb(0, latency=100),
            queue(20, 5, paused=True),
            hb(20, latency=100),
            queue(40, 3, paused=True),
            hb(40, latency=100),
        ],
    )

    # 25) 字段类型 / 范围校验：负数、错误类型、超大整数、越界
    bad_number_lines = [
        '{"ts": "' + ts(200) + '", "kind": "queue", "channel": "ops", "queue_depth": '
        "99999999999999999999999999}",
        '{"ts": "' + ts(210) + '", "kind": "heartbeat", "channel": "chat", "ok": true, '
        '"latency_ms": 1e400}',
    ]
    write(
        "invalid_fields",
        [
            hb(0, latency=100),
            {"ts": ts(10), "kind": "queue", "channel": "ops", "queue_depth": -1},
            {"ts": ts(20), "kind": "queue", "channel": "ops", "queue_depth": "80"},
            {"ts": ts(30), "kind": "queue", "channel": "ops", "dispatch_paused": 1},
            {"ts": ts(40), "kind": "probe", "channel": "bridge", "http_status": 999},
            {"ts": ts(50), "kind": "probe", "channel": "bridge", "body_size": -5, "ok": True},
            {"ts": ts(60), "kind": "probe", "channel": "bridge", "ok": "yes"},
            hb(70, latency=100),
        ],
        raw_lines=bad_number_lines,
    )

    # 26) 被隔离的样本不得推进时间水位，后续有效样本不能被丢掉
    write(
        "watermark_after_validation",
        [
            hb(0, latency=100),
            {"ts": ts(400), "kind": "heartbeat", "channel": "chat", "ok": "yes"},
            hb(100, ok=False, latency=None, error="service_unreachable"),
        ],
    )

    # 27) 同通道不同监测对象的水位互不污染
    write(
        "watermark_cross_target",
        [
            {"ts": ts(0), "kind": "heartbeat", "channel": "chat", "target": "service:chat",
             "ok": True, "latency_ms": 100},
            {"ts": ts(400), "kind": "heartbeat", "channel": "chat", "target": "service:chat-b",
             "ok": True, "latency_ms": 100},
            {"ts": ts(100), "kind": "heartbeat", "channel": "chat", "target": "service:chat",
             "ok": False, "latency_ms": None, "error": "service_unreachable"},
        ],
    )

    # 28) 多对象心跳状态分别计算，最新心跳不能掩盖其他对象过期
    write(
        "stale_multi_object",
        [
            {"ts": ts(0), "kind": "heartbeat", "channel": "chat", "target": "service:chat-b",
             "ok": True, "latency_ms": 100},
            {"ts": ts(280), "kind": "heartbeat", "channel": "chat", "target": "service:chat",
             "ok": True, "latency_ms": 100},
        ],
        now=300,
    )

    # 29) 过期事件使用真实对象与通道，不硬编码 chat
    write(
        "stale_custom_channel",
        [
            {"ts": ts(0), "kind": "heartbeat", "channel": "chat-ops", "target": "service:chat",
             "ok": True, "latency_ms": 100},
            {"ts": ts(280), "kind": "heartbeat", "channel": "chat", "target": "service:chat",
             "ok": True, "latency_ms": 100},
        ],
        now=300,
    )

    # 30) 时间线按实际发生时刻排序（含计算产生的过期事件）
    write(
        "timeline_sorted",
        [
            hb(0, latency=100),
            hb(200, ok=False, latency=None, error="model_timeout"),
        ],
    )

    # 31) 无效样本不得作为恢复证据
    write(
        "invalid_as_recovery",
        [
            hb(0, ok=False, latency=None, error="service_unreachable"),
            {"ts": ts(10), "kind": "heartbeat", "channel": "chat", "ok": "true"},
            {"ts": ts(20), "kind": "heartbeat", "channel": "chat", "ok": True, "latency_ms": 1e400},
        ],
    )


    # ---------------------------------------------------------- Fix03 反例

    # 32) 矛盾输入：ok=true 与非空 error 并存 → 隔离，不作健康/恢复证据，不刷新心跳
    write(
        "conflicting_ok_error",
        [
            hb(0, latency=100),
            hb(10, ok=False, latency=None, error="connection_refused"),
            {"ts": ts(20), "kind": "heartbeat", "channel": "chat", "ok": True,
             "latency_ms": 100, "error": "connection_refused"},
            {"ts": ts(30), "kind": "heartbeat", "channel": "chat", "ok": True,
             "latency_ms": 100, "error": "model_timeout"},
        ],
    )

    # 33) HTTP 状态矩阵：非 2xx 优先于空正文与显式 ok；200 空正文仍为无结论
    write(
        "http_status_matrix",
        [
            probe(0, ok=True, latency=10, error=None, http_status=401, body_size=64),
            probe(5, ok=True, latency=10, error=None, http_status=403, body_size=0),
            probe(10, ok=True, latency=None, error=None, http_status=429, body_size=0),
            probe(15, ok=True, latency=None, error=None, http_status=500, body_size=64),
            probe(20, ok=True, latency=None, error=None, http_status=503, body_size=0),
            probe(25, ok=True, latency=None, error=None, http_status=200, body_size=0),
            probe(30, ok=True, latency=30, error=None, http_status=200, body_size=64),
        ],
    )

    # 34) 故障交替：明确故障中断普通服务故障的连续健康确认
    write(
        "fault_alternation",
        [
            hb(0, ok=False, latency=None, error="model_timeout"),
            hb(10, latency=100),
            hb(20, ok=False, latency=None, error="db_busy"),
            hb(30, latency=100),
            hb(40, latency=100),
        ],
    )

    # 35) 连续健康样本达成恢复确认（对照基线）
    write(
        "consecutive_health",
        [
            hb(0, ok=False, latency=None, error="service_unreachable"),
            hb(10, latency=100),
            hb(20, latency=100),
        ],
    )

    # 36) 时间边界与 UTC 换算溢出：异常时间戳不得拖垮整份报告
    ts_overflow_lines = [
        '{"ts": "9999-12-31T23:59:59+14:00", "kind": "heartbeat", "channel": "chat", "ok": true, '
        '"latency_ms": 100}',
        '{"ts": "0001-01-01T00:00:00Z", "kind": "heartbeat", "channel": "chat", "ok": true, '
        '"latency_ms": 100}',
        '{"ts": "9999-12-31T23:59:59-14:00", "kind": "heartbeat", "channel": "chat", "ok": true, '
        '"latency_ms": 100}',
    ]
    write(
        "ts_overflow",
        [hb(0, latency=100), hb(10, latency=120)],
        now=40,
        raw_lines=ts_overflow_lines,
    )

    print(f"written scenarios under {OUT}")


if __name__ == "__main__":
    main()
