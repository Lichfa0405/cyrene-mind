"""EXP-12-Fix01 · 服务健康与故障监测 —— 统计、条件状态机与摘要输出。

Fix01 修改点：
- 故障按「监测对象 + 通道 + 故障类型」三元组独立跟踪与恢复；
- 按 (时间戳, 输入序号) 稳定顺序处理，已确认恢复的事件再次发生建立新事件；
- alert_grace_s 落实为恢复确认窗口（含 silent 观测中断标记）；
- 恢复通知逐个对应具体事件，仍在故障中的对象不生成自身恢复通知。

只读取已解析的样本；不探测主机、不重启服务、不发送任何消息。
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .records import (
    BRIDGE,
    CHAT,
    HEARTBEAT,
    OPS,
    QUARANTINE_KINDS,
    R_PROBE_SELF,
    R_STATE_STALE,
    V_EMPTY,
    V_FAILURE,
    V_HEALTHY,
    HealthConfig,
    Incident,
    QuarantineLog,
    Sample,
    effective_latency,
    iso,
    read_samples,
)

STATUS_HEALTHY = "healthy"
STATUS_RECOVERED = "recovered"
STATUS_CRITICAL = "critical"
STATUS_UNKNOWN = "unknown"

UNKNOWN = "unknown"

CHANNEL_LABELS = {CHAT: "聊天", BRIDGE: "桥接", OPS: "运维队列"}

# 只说明探针自身有问题的原因，不计入服务健康告警
SELF_ONLY_REASONS = frozenset({R_PROBE_SELF})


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
    latencies: list[float] = field(default_factory=list)
    reasons: dict[str, int] = field(default_factory=dict)
    first_ts: datetime | None = None
    last_ts: datetime | None = None

    def add(self, sample: Sample) -> None:
        self.first_ts = sample.ts if self.first_ts is None else min(self.first_ts, sample.ts)
        self.last_ts = sample.ts if self.last_ts is None else max(self.last_ts, sample.ts)

        if sample.verdict == V_HEALTHY:
            self.healthy += 1
            value = effective_latency(sample)
            if value is not None:
                self.latencies.append(value)
            elif sample.latency_provided:
                # 只统计「给了但无效」的延迟（-1 / NaN / 负数）；没给不算无效
                self.invalid_latency += 1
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
        lat = self.latencies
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
            "reasons": dict(sorted(self.reasons.items())),
        }


# ------------------------------------------------------------ 条件状态机

@dataclass
class Condition:
    """一个处于打开状态的故障条件：(对象, 通道, 原因) → 事件。"""

    incident: Incident
    kind: str            # 能解除该条件的样本类型（心跳/探针/队列快照）
    streak: int = 0      # 连续健康样本数
    progress_ts: datetime = field(default_factory=lambda: datetime.now(UTC))


class Monitor:
    """按 (目标, 通道, 原因) 独立跟踪故障与恢复的状态机。"""

    def __init__(self, config: HealthConfig) -> None:
        self.config = config
        self.incidents: list[Incident] = []
        self.open: dict[tuple[str, str, str], Condition] = {}
        self.last_heartbeat: dict[str, datetime] = {}
        self.last_observation: dict[tuple[str, str], datetime] = {}
        self._counter = 0

    # -- 辅助 --------------------------------------------------------

    def _new_incident(
        self, ts: datetime, target: str, channel: str, reason: str, kind: str
    ) -> Condition:
        self._counter += 1
        incident = Incident(
            id=f"INC-{self._counter}",
            target=target,
            channel=channel,
            reason=reason,
            first_ts=ts,
            last_ts=ts,
        )
        self.incidents.append(incident)
        condition = Condition(incident=incident, kind=kind, progress_ts=ts)
        self.open[incident.key] = condition
        return condition

    def check_staleness(self, moment: datetime) -> None:
        """心跳过期检查：只由新的有效心跳解除，其它样本一律不算恢复证据。"""

        for target, last in self.last_heartbeat.items():
            deadline = last + timedelta(seconds=self.config.stale_after_s)
            if moment <= deadline:
                continue
            key = (target, CHAT, R_STATE_STALE)
            if key in self.open:
                continue
            self._new_incident(deadline, target, CHAT, R_STATE_STALE, HEARTBEAT)

    # -- 主流程 ------------------------------------------------------

    def feed(self, sample: Sample) -> None:
        self.last_observation[(sample.target, sample.channel)] = sample.ts

        if sample.reason is not None:
            self._on_failure(sample)
        elif sample.verdict == V_HEALTHY:
            self._on_healthy(sample)

    def _on_failure(self, sample: Sample) -> None:
        key = (sample.target, sample.channel, sample.reason or "")
        condition = self.open.get(key)
        if condition is None:
            # 已确认恢复的事件再次发生 → 建立新事件
            self._new_incident(sample.ts, sample.target, sample.channel, sample.reason or "", sample.kind)
        else:
            condition.incident.last_ts = max(condition.incident.last_ts, sample.ts)
            condition.incident.event_count += 1
            condition.streak = 0
            condition.progress_ts = sample.ts
        for other_key, other in self.open.items():
            if other_key != key and other_key[:2] == key[:2]:
                other.streak = 0

    def _on_healthy(self, sample: Sample) -> None:
        if sample.kind == HEARTBEAT:
            previous = self.last_heartbeat.get(sample.target)
            self.last_heartbeat[sample.target] = (
                sample.ts if previous is None else max(previous, sample.ts)
            )

        grace = timedelta(seconds=self.config.alert_grace_s)
        for key in list(self.open):
            condition = self.open[key]
            if key[0] != sample.target or key[1] != sample.channel:
                continue
            # 恢复证据必须来自同一类观测：普通心跳不能解除停派保护/队列堆积，
            # 心跳过期也只能由新的有效心跳解除。
            if condition.kind != sample.kind:
                continue
            if sample.ts - condition.progress_ts > grace:
                condition.streak = 0  # 确认超时，旧确认作废
            condition.streak += 1
            condition.progress_ts = sample.ts
            if condition.streak >= max(1, self.config.recovery_confirmations):
                condition.incident.closed_at = sample.ts
                condition.incident.recovery_sample_index = sample.index
                del self.open[key]

    # -- 收尾 --------------------------------------------------------

    def mark_silent(self, now: datetime) -> None:
        """最后一次异常后 alert_grace_s 内没有任何观测 → 记为观测中断，仍保持打开。"""

        grace = timedelta(seconds=self.config.alert_grace_s)
        for (target, channel, _reason), condition in self.open.items():
            seen = self.last_observation.get((target, channel)) or condition.incident.last_ts
            condition.incident.silent = (now - seen) > grace


def timeline(monitor: Monitor) -> list[Incident]:
    return list(monitor.incidents)


def current_streaks(monitor: Monitor) -> dict[str, dict[str, Any]]:
    """打开条件的对象/通道/原因与当前恢复进度（只读快照）。"""

    return {
        incident.id: {
            "target": incident.target,
            "channel": incident.channel,
            "reason": incident.reason,
            "recovery_streak": monitor.open[incident.key].streak
            if incident.key in monitor.open
            else None,
        }
        for incident in monitor.incidents
        if incident.closed_at is None
    }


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


def heartbeat_summary(samples: Sequence[Sample], config: HealthConfig, now: datetime) -> dict[str, Any]:
    valid = [s for s in samples if s.kind == HEARTBEAT and s.verdict == V_HEALTHY]
    if not valid:
        return {"state": STATUS_UNKNOWN, "last_heartbeat": None, "age_seconds": None}
    last = max(s.ts for s in valid)
    age = (now - last).total_seconds()
    return {
        "state": "fresh" if age <= config.stale_after_s else "stale",
        "last_heartbeat": iso(last),
        "age_seconds": round(age, 3),
    }


# ------------------------------------------------------------ 整体判定

def _service_incidents(incidents: Sequence[Incident]) -> list[Incident]:
    return [i for i in incidents if i.reason not in SELF_ONLY_REASONS]


def overall_status(
    channels: dict[str, ChannelStats],
    incidents: Sequence[Incident],
    heartbeat: dict[str, Any],
) -> str:
    conclusive = sum(c.conclusive for c in channels.values())
    if conclusive == 0:
        return STATUS_UNKNOWN
    service = _service_incidents(incidents)
    if any(i.closed_at is None for i in service):
        return STATUS_CRITICAL
    if heartbeat.get("state") == "stale":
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


def render_recovery_preview(incident: Incident) -> dict[str, Any] | None:
    """只生成文本预览，绝不投递。dry_run 恒为 true。"""

    if incident.closed_at is None:
        return None
    duration = (incident.closed_at - incident.first_ts).total_seconds()
    reason_text = REASON_TEXT.get(incident.reason, incident.reason)
    channel_text = CHANNEL_LABELS.get(incident.channel, incident.channel)
    body = (
        f"{incident.target} 已恢复（事件 {incident.id}）。"
        f"故障类型：{reason_text}（{incident.reason}）；通道：{channel_text}。"
        f"起于 {iso(incident.first_ts)}，恢复确认于 {iso(incident.closed_at)}，持续 {duration:.0f} 秒，"
        f"期间记录 {incident.event_count} 个异常点。"
        "本消息仅为预览，未发送到任何真实通道。"
    )
    return {
        "dry_run": True,
        "delivered": False,
        "delivery": {"performed": False, "reason": "preview_only_no_real_channel"},
        "incident_id": incident.id,
        "target": incident.target,
        "channel": incident.channel,
        "reason": incident.reason,
        "title": f"[EXP-12] {incident.target} 已恢复 · {incident.id}",
        "body": body,
        "first_seen": iso(incident.first_ts),
        "recovered_at": iso(incident.closed_at),
        "duration_seconds": round(duration, 3),
        "reasons": [incident.reason],
        "channels": [incident.channel],
    }


def build_previews(incidents: Sequence[Incident]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """给每个已恢复事件生成预览；仍在故障中的对象不生成自身恢复通知。"""

    failing_targets = {i.target for i in incidents if i.closed_at is None}
    previews: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    for incident in incidents:
        if incident.closed_at is None:
            continue
        if incident.target in failing_targets:
            suppressed.append(
                {
                    "incident_id": incident.id,
                    "target": incident.target,
                    "channel": incident.channel,
                    "reason": incident.reason,
                    "suppressed": True,
                    "suppress_reason": "target_still_failing",
                }
            )
            continue
        preview = render_recovery_preview(incident)
        if preview is not None:
            previews.append(preview)
    return previews, suppressed


# ------------------------------------------------------------ 汇总

def build_report(
    lines: Iterable[str],
    now: datetime,
    config: HealthConfig | None = None,
) -> dict[str, Any]:
    """主入口：输入 JSONL 行，输出健康摘要 + 异常时间线 + 恢复通知预览。"""

    cfg = config or HealthConfig()
    now = now.astimezone(UTC)
    samples, quarantine = read_samples(lines, now, cfg)
    ordered = sorted(samples, key=lambda s: (s.ts, s.index))

    monitor = Monitor(cfg)
    for sample in ordered:
        monitor.check_staleness(sample.ts)
        monitor.feed(sample)
    monitor.check_staleness(now)
    monitor.mark_silent(now)

    incidents = timeline(monitor)
    channels: dict[str, ChannelStats] = {}
    for sample in samples:
        channels.setdefault(sample.channel, ChannelStats(sample.channel)).add(sample)
    for name in (CHAT, BRIDGE):
        channels.setdefault(name, ChannelStats(name))

    heartbeat = heartbeat_summary(samples, cfg, now)
    previews, suppressed = build_previews(incidents)

    reason_counts: dict[str, int] = {}
    for sample in samples:
        if sample.reason is not None:
            reason_counts[sample.reason] = reason_counts.get(sample.reason, 0) + 1
    for incident in incidents:
        if incident.reason == R_STATE_STALE:
            # 心跳过期是计算出来的异常点，没有对应样本，这里补进原因计数
            reason_counts[R_STATE_STALE] = reason_counts.get(R_STATE_STALE, 0) + incident.event_count
    reason_counts = dict(sorted(reason_counts.items()))

    closed = [i for i in incidents if i.closed_at is not None]
    open_ = [i for i in incidents if i.closed_at is None]

    return {
        "experiment": "EXP-12",
        "revision": "Fix01",
        "generated_at": iso(now),
        "window": {
            "start": iso(min((s.ts for s in samples), default=None)),
            "end": iso(max((s.ts for s in samples), default=None)),
            "evaluated_at": iso(now),
        },
        "overall": overall_status(channels, incidents, heartbeat),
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
        "heartbeat": heartbeat,
        "reasons": reason_counts,
        "incidents": {
            "total": len(incidents),
            "open": len(open_),
            "closed": len(closed),
            "timeline": [
                {
                    "id": i.id,
                    "state": i.state,
                    "target": i.target,
                    "channel": i.channel,
                    "reason": i.reason,
                    "first_seen": iso(i.first_ts),
                    "last_seen": iso(i.last_ts),
                    "closed_at": iso(i.closed_at),
                    "duration_seconds": round(
                        ((i.closed_at or i.last_ts) - i.first_ts).total_seconds(), 3
                    ),
                    "event_count": i.event_count,
                    "silent": i.silent,
                }
                for i in incidents
            ],
            "recovery_progress": current_streaks(monitor),
        },
        "quarantined": _quarantined_block(quarantine),
        "recovery_previews": previews,
        "recovery_preview": previews[-1] if previews else None,
        "suppressed_previews": suppressed,
        "notes": _notes(samples, channels, incidents, heartbeat, quarantine),
    }


def _quarantined_block(quarantine: QuarantineLog) -> dict[str, Any]:
    counts = quarantine.counts()
    by_reason = {kind: counts.get(kind, 0) for kind in QUARANTINE_KINDS if counts.get(kind)}
    return {
        "total": len(quarantine.items),
        "by_reason": by_reason,
        "details": [
            {"line": q.index, "why": q.why, "detail": q.detail} for q in quarantine.items[:20]
        ],
    }


def _notes(
    samples: Sequence[Sample],
    channels: dict[str, ChannelStats],
    incidents: Sequence[Incident],
    heartbeat: dict[str, Any],
    quarantine: QuarantineLog,
) -> list[str]:
    notes: list[str] = []
    if not samples:
        notes.append("没有可用样本，全部指标为 unknown。")
    for name, stats in sorted(channels.items()):
        if stats.conclusive == 0:
            notes.append(f"{name} 通道无有效样本，P50/P95 与失败率为 unknown。")
        if stats.invalid_latency:
            notes.append(f"{name} 通道有 {stats.invalid_latency} 条负值/缺测延迟，已排除出统计。")
    if heartbeat.get("state") == "stale":
        notes.append("心跳已过期，最后一次有效心跳时间见 heartbeat.last_heartbeat。")
    open_ids = [i.id for i in _service_incidents(incidents) if i.closed_at is None]
    if open_ids:
        notes.append("未恢复事件：" + ", ".join(open_ids))
    silent = [i.id for i in incidents if i.closed_at is None and i.silent]
    if silent:
        notes.append("观测中断（alert_grace_s 内无样本）：" + ", ".join(silent))
    if quarantine.items:
        notes.append(f"隔离样本 {len(quarantine.items)} 条，未参与任何统计。")
    return notes


__all__ = [
    "CHANNEL_LABELS",
    "Monitor",
    "UNKNOWN",
    "build_previews",
    "build_report",
    "percentile",
    "queue_summary",
    "render_recovery_preview",
]
