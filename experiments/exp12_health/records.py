"""EXP-12 · 服务健康与故障监测 —— 输入解析与故障分类。

纯标准库、只读、离线。不连接任何真实主机，不发送任何消息。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Sequence

# ---------------------------------------------------------------- 常量

HEARTBEAT = "heartbeat"
PROBE = "probe"
QUEUE = "queue"

CHAT = "chat"
BRIDGE = "bridge"
OPS = "ops"

# 故障原因（对外稳定标识，文档与测试均按此名引用）
R_UNREACHABLE = "service_unreachable"
R_DB_BUSY = "db_busy"
R_DISPATCH_PAUSED = "dispatch_paused"
R_MODEL_TIMEOUT = "model_timeout"
R_QUEUE_BACKLOG = "queue_backlog"
R_STATE_STALE = "state_stale"
R_PROBE_SELF = "probe_self_error"
R_SESSION_ERROR = "session_error"

REASONS: tuple[str, ...] = (
    R_UNREACHABLE,
    R_DB_BUSY,
    R_DISPATCH_PAUSED,
    R_MODEL_TIMEOUT,
    R_QUEUE_BACKLOG,
    R_STATE_STALE,
    R_PROBE_SELF,
    R_SESSION_ERROR,
)

# 判定为「无结论」的原因：既不算成功也不算失败，不进入失败率分母
INCONCLUSIVE = frozenset({R_PROBE_SELF})

# 样本裁决
V_HEALTHY = "healthy"
V_FAILURE = "failure"
V_EMPTY = "empty_response"      # 探针 HTTP 200 但无内容 → 未知
V_INCONCLUSIVE = "inconclusive" # 探针自身错误

QUARANTINE_MALFORMED = "malformed"
QUARANTINE_LATE = "late"
QUARANTINE_CLOCK_SKEW = "clock_skew"
QUARANTINE_FUTURE = "future_timestamp"


@dataclass(frozen=True)
class HealthConfig:
    """阈值与合并参数，全部可显式覆盖（便于测试与复现）。"""

    stale_after_s: float = 90.0        # 心跳超过此秒数未更新 → state_stale
    late_tolerance_s: float = 60.0     # 同通道乱序回退超过此秒数 → 迟到样本
    clock_skew_s: float = 300.0        # ts 领先评估时刻超过此秒数 → 时钟异常
    backlog_threshold: int = 50        # 队列深度达到该值 → queue_backlog
    merge_gap_s: float = 120.0         # 相邻异常间隔不超过此秒数 → 合并为同一事件
    recovery_confirmations: int = 2    # 连续健康样本达到该数 → 关闭告警
    alert_grace_s: float = 60.0        # 最后异常后仍处于该窗口内 → 仍视为未恢复


@dataclass(frozen=True)
class Sample:
    """一条被接受的观测样本。"""

    index: int
    ts: datetime
    kind: str
    channel: str
    ok: bool
    latency_ms: float | None
    error: str | None
    http_status: int | None
    body_size: int | None
    queue_depth: int | None
    dispatch_paused: bool | None
    verdict: str
    reason: str | None


@dataclass(frozen=True)
class Quarantined:
    index: int
    why: str
    detail: str


@dataclass(frozen=True)
class Event:
    ts: datetime
    reason: str
    channel: str
    index: int | None


@dataclass
class Incident:
    id: str
    first_ts: datetime
    last_ts: datetime
    reasons: list[str] = field(default_factory=list)
    channels: list[str] = field(default_factory=list)
    event_count: int = 0
    closed_at: datetime | None = None
    recovery_sample_index: int | None = None

    @property
    def state(self) -> str:
        return "closed" if self.closed_at is not None else "open"


# ---------------------------------------------------------------- 时间

def parse_ts(value: Any) -> datetime:
    """解析 ISO8601 时间戳，统一为 UTC。失败抛 ValueError。"""

    if not isinstance(value, str) or not value.strip():
        raise ValueError("ts must be a non-empty string")
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------- 错误分类

_UNREACHABLE_TOKENS = (
    "connection_refused",
    "connection_reset",
    "dns_failure",
    "dns_error",
    "econnrefused",
    "econnreset",
    "network_unreachable",
    "connect_timeout",
    "service_unreachable",
    "upstream_unavailable",
)

_UNREACHABLE_HTTP = frozenset({502, 503, 504, 0})

_MESSAGE_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("database is locked", "db busy", "sqlite busy", "db_busy", "database_is_locked"), R_DB_BUSY),
    (("model timeout", "model_timeout", "llm timeout"), R_MODEL_TIMEOUT),
    (("session error", "session_error", "session corrupt", "session_corrupt"), R_SESSION_ERROR),
    (("dispatch paused", "dispatch_paused", "停派"), R_DISPATCH_PAUSED),
    (("connection refused", "connection reset", "timed out", "unreachable"), R_UNREACHABLE),
)


def _normalize_token(error: str) -> str:
    """错误串归一：小写、去空白、空格转下划线。"""

    collapsed = " ".join(error.lower().split())
    return collapsed.replace(" ", "_")


def classify_error(error: str | None, http_status: int | None) -> str:
    """把错误串/HTTP 状态归一为故障原因。未知错误归为 service_unreachable 之外的自有桶。"""

    if error:
        code = _normalize_token(error)
        if code.startswith("probe_"):
            return R_PROBE_SELF
        if code in INCONCLUSIVE:
            return R_PROBE_SELF
        if code in (R_DB_BUSY, R_MODEL_TIMEOUT, R_SESSION_ERROR, R_DISPATCH_PAUSED):
            return code
        for candidate in _UNREACHABLE_TOKENS:
            if candidate == code:
                return R_UNREACHABLE
        for needles, reason in _MESSAGE_RULES:
            for needle in needles:
                if needle in code:
                    return reason
        return R_UNREACHABLE
    if http_status is not None and http_status in _UNREACHABLE_HTTP:
        return R_UNREACHABLE
    return R_UNREACHABLE


# ---------------------------------------------------------------- 解析

def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _valid_latency(value: float | None) -> float | None:
    """负值（含 -1 哨兵）一律视为无效，禁止进入任何统计。"""

    if value is None:
        return None
    if value < 0:
        return None
    return value


def _default_channel(kind: str, channel: Any) -> str:
    if isinstance(channel, str) and channel.strip():
        return channel.strip().lower()
    if kind == PROBE:
        return BRIDGE
    if kind == QUEUE:
        return OPS
    return CHAT


def iter_jsonl(lines: Iterable[str]) -> Iterable[tuple[int, Any, str | None]]:
    for idx, line in enumerate(lines, start=1):
        text = line.strip()
        if not text:
            continue
        try:
            yield idx, json.loads(text), None
        except json.JSONDecodeError as exc:
            yield idx, None, f"invalid json: {exc.msg}"


def read_samples(
    lines: Iterable[str],
    now: datetime,
    config: HealthConfig | None = None,
) -> tuple[list[Sample], list[Quarantined]]:
    """把 JSONL 行解析为样本；无法使用的记录进入隔离区，不参与统计。"""

    cfg = config or HealthConfig()
    accepted: list[Sample] = []
    quarantined: list[Quarantined] = []
    watermark: dict[str, datetime] = {}
    horizon = now + timedelta(seconds=cfg.clock_skew_s)

    for index, obj, bad in iter_jsonl(lines):
        if bad is not None:
            quarantined.append(Quarantined(index, QUARANTINE_MALFORMED, bad))
            continue
        if not isinstance(obj, dict):
            quarantined.append(Quarantined(index, QUARANTINE_MALFORMED, "record is not an object"))
            continue
        try:
            ts = parse_ts(obj.get("ts"))
        except (ValueError, TypeError) as exc:
            quarantined.append(Quarantined(index, QUARANTINE_MALFORMED, f"bad ts: {exc}"))
            continue

        kind = obj.get("kind")
        if kind not in (HEARTBEAT, PROBE, QUEUE):
            quarantined.append(Quarantined(index, QUARANTINE_MALFORMED, f"unknown kind: {kind!r}"))
            continue

        if ts > horizon:
            quarantined.append(Quarantined(index, QUARANTINE_FUTURE, iso(ts) or ""))
            continue
        if ts > now + timedelta(seconds=cfg.clock_skew_s):
            quarantined.append(Quarantined(index, QUARANTINE_CLOCK_SKEW, iso(ts) or ""))
            continue

        channel = _default_channel(kind, obj.get("channel"))
        seen = watermark.get(channel)
        if seen is not None and ts < seen - timedelta(seconds=cfg.late_tolerance_s):
            quarantined.append(
                Quarantined(index, QUARANTINE_LATE, f"{iso(ts)} < watermark {iso(seen)} on {channel}")
            )
            continue
        watermark[channel] = ts if seen is None else max(seen, ts)

        accepted.append(_build_sample(index, ts, kind, channel, obj, cfg))

    return accepted, quarantined


def _build_sample(
    index: int,
    ts: datetime,
    kind: str,
    channel: str,
    obj: dict[str, Any],
    cfg: HealthConfig,
) -> Sample:
    error = obj.get("error")
    error = error.strip() if isinstance(error, str) and error.strip() else None
    http_status = _as_int(obj.get("http_status"))
    body_size = _as_int(obj.get("body_size"))
    latency = _valid_latency(_as_number(obj.get("latency_ms")))
    depth = _as_int(obj.get("queue_depth"))
    paused_flag = obj.get("dispatch_paused")
    paused = bool(paused_flag) if isinstance(paused_flag, bool) else None
    ok_flag = obj.get("ok")
    ok = bool(ok_flag) if isinstance(ok_flag, bool) else (error is None)

    verdict = V_HEALTHY
    reason: str | None = None

    if kind == QUEUE:
        if paused:
            verdict, reason = V_FAILURE, R_DISPATCH_PAUSED
        elif depth is not None and depth >= cfg.backlog_threshold:
            verdict, reason = V_FAILURE, R_QUEUE_BACKLOG
        elif not ok:
            reason = classify_error(error, http_status)
            verdict = V_INCONCLUSIVE if reason in INCONCLUSIVE else V_FAILURE
    else:
        # 探针 HTTP 200 但空正文：既非成功也非失败，只能算「无结论」
        if kind == PROBE and ok and error is None and body_size == 0:
            verdict = V_EMPTY
        elif not ok:
            reason = classify_error(error, http_status)
            verdict = V_INCONCLUSIVE if reason in INCONCLUSIVE else V_FAILURE

    return Sample(
        index=index,
        ts=ts,
        kind=kind,
        channel=channel,
        ok=ok,
        latency_ms=latency,
        error=error,
        http_status=http_status,
        body_size=body_size,
        queue_depth=depth,
        dispatch_paused=paused,
        verdict=verdict,
        reason=reason,
    )


def effective_latency(sample: Sample) -> float | None:
    """只有成功样本的有效延迟才进入分位数统计。"""

    if sample.verdict != V_HEALTHY:
        return None
    return _valid_latency(sample.latency_ms)
