"""EXP-12 · 服务健康与故障监测 —— 统计、时间线与摘要输出。

只读取已解析的样本；不探测主机、不重启服务、不发送任何消息。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

from .records import (
    BRIDGE,
    CHAT,
    INCONCLUSIVE,
    OPS,
    QUARANTINE_LATE,
    QUARANTINE_MALFORMED,
    QUARANTINE_CLOCK_SKEW,
    QUARANTINE_FUTURE,
    REASONS,
    R_PROBE_SELF,
    R_STATE_STALE,
    V_EMPTY,
    V_FAILURE,
    V_HEALTHY,
    V_INCONCLUSIVE,
    Event,
    HealthConfig,
    Incident,
    Quarantined,
    Sample,
    effective_latency,
    iso,
    read_samples,
)

STATUS_HEALTHY = "healthy"
STATUS_RECOVERED = "recovered"
STATUS_DEGRADED = "degraded"
STATUS_CRITICAL = "critical"
STATUS_UNKNOWN = "unknown"

UNKNOWN = "unknown"

CHANNEL_LABELS = {CHAT: "聊天", BRIDGE: "桥接", OPS: "运维队列"}


# ------------------------------------------------------------ 分位数

def percentile(values: Sequence[float], q: float) -> float | None:
    """最近秩法分位数。空样本返回 None（对外显示 unknown），绝不用 -1 占位。"""

    if not values:
        return None
    ordered = sorted(values)
    rank = math.ceil((q / 100.0) * len(ordered))
    index = min(max(rank - 1, 0), len(ordered) - 1)
    return round(ordered[index], 3)


# ------------------------------------------------------------ 通道统计

@dataclass
class ChannelStats:
    channel: str
    healthy: int = 0
    failures: int = 0
    inconclusive: int = 0
    empty: int = 0
    invalid_latency: int = 0
    latencies: list[float] | None = None
    first_ts: datetime | None = None
    last_ts: datetime | None = None
    last_verdict: str | None = None
    reasons: dict[str, int] | None = None

    def add(self, sample: Sample) -> None:
        self.latencies = self.latencies if self.latencies is not None else []
        self.reasons = self.reasons if self.reasons is not None else {}
        self.first_ts = sample.ts if self.first_ts is None else min(self.first_ts, sample.ts)
        self.last_ts = sample.ts if self.last_ts is None else max(self.last_ts, sample.ts)
        self.last_verdict = sample.verdict

        if sample.verdict == V_HEALTHY:
            self.healthy += 1
            value = effective_latency(sample)
            if value is None:
                self.invalid_latency += 1
            else:
                self.latencies.append(value)
        elif sample.verdict == V_FAILURE:
            self.failures += 1
            if sample.reason:
                self.reasons[sample.reason] = self.reasons.get(sample.reason, 0) + 1
        elif sample.verdict == V_EMPTY:
            self.empty += 1
        else:
            self.inconclusive += 1
            if sample.reason:
                self.reasons[sample.reason] = self.reasons.get(sample.reason, 0) + 1

    @property
    def conclusive(self) -> int:
        """明确给出结论的样本数：失败率的分母，空响应与探针自身错误不计入。"""

        return self.healthy + self.failures

    @property
    def failure_rate(self) -> float | None:
        if self.conclusive == 0:
            return None
        return round(self.failures / self.conclusive, 4)

    def to_dict(self) -> dict[str, Any]:
        lat = self.latencies or []
        return {
            "channel": self.channel,
            "label": CHANNEL_LABELS.get(self.channel, self.channel),
            "sample_count": self.healthy + self.failures + self.empty + self.inconclusive,
            "conclusive_samples": self.conclusive,
            "healthy_samples": self.healthy,
            "failure_count": self.failures,
            "failure_rate": self.failure_rate,
            "empty_response_samples": self.empty,
            "inconclusive_samples": self.inconclusive,
            "invalid_latency_samples": self.invalid_latency,
            "latency_sample_count": len(lat),
            "p50_ms": percentile(lat, 50) if lat else UNKNOWN,
            "p95_ms": percentile(lat, 95) if lat else UNKNOWN,
            "first_seen": iso(self.first_ts),
            "last_seen": iso(self.last_ts),
            "reasons": dict(sorted((self.reasons or {}).items())),
        }


# ------------------------------------------------------------ 时间线

def build_events(samples: Sequence[Sample]) -> list[Event]:
    events = [
        Event(ts=s.ts, reason=s.reason, channel=s.channel, index=s.index)
        for s in samples
        if s.reason is not None
    ]
    events.sort(key=lambda e: (e.ts, e.index if e.index is not None else -1))
    return events


def merge_incidents(events: Sequence[Event], gap_s: float) -> list[Incident]:
    """相邻异常间隔不超过 gap_s 的合并为同一次事件。"""

    incidents: list[Incident] = []
    gap = timedelta(seconds=gap_s)
    current: Incident | None = None
    counter = 0
    for event in events:
        if current is not None and event.ts - current.last_ts <= gap:
            current.last_ts = max(current.last_ts, event.ts)
            current.event_count += 1
            if event.reason not in current.reasons:
                current.reasons.append(event.reason)
            if event.channel not in current.channels:
                current.channels.append(event.channel)
            continue
        counter += 1
        current = Incident(
            id=f"INC-{counter}",
            first_ts=event.ts,
            last_ts=event.ts,
            reasons=[event.reason],
            channels=[event.channel],
            event_count=1,
        )
        incidents.append(current)
    return incidents


def apply_recovery(
    incidents: Sequence[Incident],
    samples: Sequence[Sample],
    config: HealthConfig,
    now: datetime,
) -> None:
    """连续健康样本达到确认数即关闭事件；否则保持打开。"""

    ordered = sorted(samples, key=lambda s: (s.ts, s.index))
    need = max(1, config.recovery_confirmations)
    for incident in incidents:
        streak = 0
        for sample in ordered:
            if sample.ts < incident.last_ts:
                continue
            if sample.verdict == V_HEALTHY:
                streak += 1
                if streak >= need:
                    incident.closed_at = sample.ts
                    incident.recovery_sample_index = sample.index
                    break
            elif sample.verdict == V_FAILURE:
                streak = 0
        # 未恢复到确认数仍为 None：事件保持打开（持续故障），不自动结案


def apply_staleness(
    samples: Sequence[Sample],
    events: list[Event],
    config: HealthConfig,
    now: datetime,
) -> dict[str, Any]:
    """心跳过期检查。无任何心跳样本时状态为 unknown，不臆造故障。"""

    heartbeats = [s for s in samples if s.kind == "heartbeat"]
    if not heartbeats:
        return {"state": STATUS_UNKNOWN, "last_heartbeat": None, "age_seconds": None}

    last = max(s.ts for s in heartbeats)
    age = (now - last).total_seconds()
    if age <= config.stale_after_s:
        return {"state": "fresh", "last_heartbeat": iso(last), "age_seconds": round(age, 3)}

    stale_at = last + timedelta(seconds=config.stale_after_s)
    events.append(Event(ts=min(stale_at, now), reason=R_STATE_STALE, channel=CHAT, index=None))
    events.sort(key=lambda e: (e.ts, e.index if e.index is not None else -1))
    return {"state": "stale", "last_heartbeat": iso(last), "age_seconds": round(age, 3)}


# ------------------------------------------------------------ 队列

def queue_summary(samples: Sequence[Sample], config: HealthConfig) -> dict[str, Any]:
    rows = [s for s in samples if s.kind == "queue"]
    if not rows:
        return {
            "samples": 0,
            "latest_depth": None,
            "max_depth": None,
            "backlog_threshold": config.backlog_threshold,
            "dispatch_paused": None,
            "state": STATUS_UNKNOWN,
        }
    latest = max(rows, key=lambda s: (s.ts, s.index))
    depths = [s.queue_depth for s in rows if s.queue_depth is not None]
    paused = any(s.dispatch_paused for s in rows)
    return {
        "samples": len(rows),
        "latest_depth": latest.queue_depth,
        "max_depth": max(depths) if depths else None,
        "backlog_threshold": config.backlog_threshold,
        "dispatch_paused": paused,
        "state": "paused" if paused else STATUS_HEALTHY,
    }


# ------------------------------------------------------------ 整体判定

# 只说明探针自身有问题的事件，不计入服务健康告警
SELF_ONLY_REASONS = frozenset({R_PROBE_SELF})


def _service_incidents(incidents: Sequence[Incident]) -> list[Incident]:
    return [i for i in incidents if not set(i.reasons) <= SELF_ONLY_REASONS]


def overall_status(
    channels: dict[str, ChannelStats],
    incidents: Sequence[Incident],
    stale: dict[str, Any],
) -> str:
    conclusive = sum(c.conclusive for c in channels.values())
    if conclusive == 0:
        return STATUS_UNKNOWN
    service = _service_incidents(incidents)
    if any(i.state == "open" for i in service):
        return STATUS_CRITICAL
    if stale.get("state") == "stale":
        return STATUS_CRITICAL
    if service:
        return STATUS_RECOVERED
    return STATUS_HEALTHY


# ------------------------------------------------------------ 恢复通知预览

REASON_TEXT = {
    "service_unreachable": "服务不可达",
    "db_busy": "数据库忙",
    "dispatch_paused": "停派保护",
    "model_timeout": "模型超时",
    "queue_backlog": "队列堆积",
    "state_stale": "心跳过期",
    "probe_self_error": "探针自身错误",
    "session_error": "会话异常",
}


def render_recovery_preview(incident: Incident | None) -> dict[str, Any] | None:
    """只生成文本预览，绝不投递。dry_run 恒为 true。"""

    if incident is None or incident.closed_at is None:
        return None
    duration = (incident.closed_at - incident.first_ts).total_seconds()
    reason_text = "、".join(REASON_TEXT.get(r, r) for r in incident.reasons)
    channel_text = "、".join(CHANNEL_LABELS.get(c, c) for c in incident.channels)
    body = (
        f"服务已恢复。事件 {incident.id} 自 {iso(incident.first_ts)} 起持续 {duration:.0f} 秒，"
        f"涉及信道：{channel_text}；原因：{reason_text}。"
        f"恢复确认时间 {iso(incident.closed_at)}，连续健康样本已达标。"
        "本消息仅为预览，未发送到任何真实通道。"
    )
    return {
        "dry_run": True,
        "delivered": False,
        "delivery": {"performed": False, "reason": "preview_only_no_real_channel"},
        "incident_id": incident.id,
        "title": f"[EXP-12] 服务已恢复 · {incident.id}",
        "body": body,
        "first_seen": iso(incident.first_ts),
        "recovered_at": iso(incident.closed_at),
        "duration_seconds": round(duration, 3),
        "reasons": list(incident.reasons),
        "channels": list(incident.channels),
    }


# ------------------------------------------------------------ 汇总

def build_report(
    lines: Iterable[str],
    now: datetime,
    config: HealthConfig | None = None,
) -> dict[str, Any]:
    """主入口：输入 JSONL 行，输出健康摘要 + 异常时间线 + 恢复预览。"""

    cfg = config or HealthConfig()
    now = now.astimezone(timezone.utc)
    samples, quarantined = read_samples(lines, now, cfg)

    channels: dict[str, ChannelStats] = {}
    for sample in samples:
        channels.setdefault(sample.channel, ChannelStats(sample.channel)).add(sample)
    for name in (CHAT, BRIDGE):
        channels.setdefault(name, ChannelStats(name))

    events = build_events(samples)
    stale = apply_staleness(samples, events, cfg, now)
    incidents = merge_incidents(events, cfg.merge_gap_s)
    apply_recovery(incidents, samples, cfg, now)

    reason_counts = {r: 0 for r in REASONS}
    for event in events:
        reason_counts[event.reason] = reason_counts.get(event.reason, 0) + 1
    reason_counts = {k: v for k, v in reason_counts.items() if v > 0}

    closed = [i for i in incidents if i.closed_at is not None]
    open_ = [i for i in incidents if i.closed_at is None]
    latest_closed = max(closed, key=lambda i: i.closed_at) if closed else None

    quarantine_counts = {
        QUARANTINE_LATE: 0,
        QUARANTINE_MALFORMED: 0,
        QUARANTINE_CLOCK_SKEW: 0,
        QUARANTINE_FUTURE: 0,
    }
    for q in quarantined:
        quarantine_counts[q.why] = quarantine_counts.get(q.why, 0) + 1

    window = {
        "start": iso(min((s.ts for s in samples), default=None)),
        "end": iso(max((s.ts for s in samples), default=None)),
        "evaluated_at": iso(now),
    }

    return {
        "experiment": "EXP-12",
        "generated_at": iso(now),
        "window": window,
        "overall": overall_status(channels, incidents, stale),
        "config": {
            "stale_after_s": cfg.stale_after_s,
            "late_tolerance_s": cfg.late_tolerance_s,
            "backlog_threshold": cfg.backlog_threshold,
            "merge_gap_s": cfg.merge_gap_s,
            "recovery_confirmations": cfg.recovery_confirmations,
            "alert_grace_s": cfg.alert_grace_s,
        },
        "channels": {name: stats.to_dict() for name, stats in sorted(channels.items())},
        "queue": queue_summary(samples, cfg),
        "heartbeat": stale,
        "reasons": reason_counts,
        "incidents": {
            "total": len(incidents),
            "open": len(open_),
            "closed": len(closed),
            "timeline": [
                {
                    "id": i.id,
                    "state": i.state,
                    "first_seen": iso(i.first_ts),
                    "last_seen": iso(i.last_ts),
                    "closed_at": iso(i.closed_at),
                    "duration_seconds": round(
                        ((i.closed_at or i.last_ts) - i.first_ts).total_seconds(), 3
                    ),
                    "reasons": list(i.reasons),
                    "channels": list(i.channels),
                    "event_count": i.event_count,
                }
                for i in incidents
            ],
        },
        "quarantined": {
            "total": len(quarantined),
            "by_reason": {k: v for k, v in quarantine_counts.items() if v},
            "details": [
                {"line": q.index, "why": q.why, "detail": q.detail} for q in quarantined[:20]
            ],
        },
        "recovery_preview": render_recovery_preview(latest_closed),
        "notes": _notes(samples, channels, incidents, stale),
    }


def _notes(
    samples: Sequence[Sample],
    channels: dict[str, ChannelStats],
    incidents: Sequence[Incident],
    stale: dict[str, Any],
) -> list[str]:
    notes: list[str] = []
    if not samples:
        notes.append("没有可用样本，全部指标为 unknown。")
    for name, stats in sorted(channels.items()):
        if stats.conclusive == 0:
            notes.append(f"{name} 通道无有效样本，P50/P95 与失败率为 unknown。")
        if stats.invalid_latency:
            notes.append(f"{name} 通道有 {stats.invalid_latency} 条负值/缺测延迟，已排除出统计。")
    if stale.get("state") == "stale":
        notes.append("心跳已过期，最后一次心跳时间见 heartbeat.last_heartbeat。")
    open_ids = [i.id for i in _service_incidents(incidents) if i.closed_at is None]
    if open_ids:
        notes.append("未恢复事件：" + ", ".join(open_ids))
    return notes
