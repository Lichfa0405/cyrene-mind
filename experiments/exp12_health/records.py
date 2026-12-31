"""EXP-12-Fix02 · 服务健康与故障监测 —— 输入解析与故障分类。

纯标准库、只读、离线。不连接任何真实主机，不发送任何消息。
Fix01 修改点：监测对象/通道/故障类型三元组、严格输入合法性校验、HTTP 4xx/5xx 判定。
Fix02 修改点：字段类型/范围校验（负值、错误类型、超大整数、溢出）、时间水位只在样本
合法性检查通过后推进，并按（监测对象, 通道）分别维护，互不污染。
Fix03 修改点：矛盾字段（ok=true 与非空 error 并存）隔离、HTTP 非 2xx 优先于空正文与 ok、
时间边界/时区换算溢出保护。

字段判定优先级（高 → 低，Fix03 明确写入文档）
1. 类型 / 范围非法            → 隔离（bad_type / bad_number / out_of_range）
2. 时间戳越界或换算溢出        → 隔离（out_of_range / malformed）
3. ok=true 且 error 非空       → 隔离（conflicting_state，既不算健康也不算失败）
4. 探针 HTTP 非 2xx           → 判错（4xx → probe_self_error，5xx → service_unreachable）
5. 探针 HTTP 2xx 且正文为空    → 无结论（empty_response）
6. 其余                       → 按 ok / error / 队列字段判定
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

# ---------------------------------------------------------------- 常量

HEARTBEAT = "heartbeat"
PROBE = "probe"
QUEUE = "queue"

CHAT = "chat"
BRIDGE = "bridge"
OPS = "ops"

# 监测对象（恢复判定按「对象 + 通道 + 故障类型」三元组独立跟踪）
TARGET_CHAT = "service:chat"
TARGET_BRIDGE = "service:bridge"
TARGET_QUEUE = "dispatcher:queue"

TARGETS = {
    HEARTBEAT: TARGET_CHAT,
    PROBE: TARGET_BRIDGE,
    QUEUE: TARGET_QUEUE,
}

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
QUARANTINE_MISSING_STATE = "missing_state"
QUARANTINE_BAD_NUMBER = "bad_number"
QUARANTINE_BAD_TYPE = "bad_type"
QUARANTINE_OUT_OF_RANGE = "out_of_range"
QUARANTINE_CONFLICTING_STATE = "conflicting_state"

QUARANTINE_KINDS: tuple[str, ...] = (
    QUARANTINE_MALFORMED,
    QUARANTINE_LATE,
    QUARANTINE_CLOCK_SKEW,
    QUARANTINE_FUTURE,
    QUARANTINE_MISSING_STATE,
    QUARANTINE_BAD_NUMBER,
    QUARANTINE_BAD_TYPE,
    QUARANTINE_OUT_OF_RANGE,
    QUARANTINE_CONFLICTING_STATE,
)

# 时间戳可接受范围（越界视为异常输入，避免边界运算溢出）
MIN_YEAR = 1970
MAX_YEAR = 2100

# 数值可表示范围（超出即隔离，避免超大整数/溢出把程序拖垮）
MAX_INTEGER = 2**63 - 1
MAX_QUEUE_DEPTH = 1_000_000_000
MAX_BODY_SIZE = 10_000_000_000
MAX_LATENCY_MS = 1_000_000_000.0
HTTP_STATUS_MIN = 100
HTTP_STATUS_MAX = 599


@dataclass(frozen=True)
class HealthConfig:
    """阈值与合并参数，全部可显式覆盖（便于测试与复现）。"""

    stale_after_s: float = 90.0        # 心跳超过此秒数未更新 → state_stale
    late_tolerance_s: float = 60.0     # 同通道乱序回退超过此秒数 → 迟到样本
    clock_skew_s: float = 300.0        # ts 领先评估时刻超过此秒数 → 时钟异常
    backlog_threshold: int = 50        # 队列深度达到该值 → queue_backlog
    merge_gap_s: float = 120.0         # 保留参数：同一事件的异常点展示聚合窗口
    recovery_confirmations: int = 2    # 连续健康样本达到该数 → 关闭该条件
    alert_grace_s: float = 60.0        # 恢复确认必须在最后一次异常后的该秒数内开始


@dataclass(frozen=True)
class Sample:
    """一条被接受的观测样本。"""

    index: int
    ts: datetime
    kind: str
    channel: str
    target: str
    ok: bool
    latency_ms: float | None
    latency_provided: bool
    error: str | None
    http_status: int | None
    body_size: int | None
    queue_depth: int | None
    dispatch_paused: bool | None
    verdict: str
    reason: str | None          # 主要故障原因（统计分桶用）
    reasons: tuple[str, ...]    # 这条样本触发的全部故障条件（停派 + 堆积可同时成立）


@dataclass(frozen=True)
class Quarantined:
    index: int
    why: str
    detail: str


@dataclass
class Incident:
    id: str
    target: str
    channel: str
    reason: str
    first_ts: datetime
    last_ts: datetime
    event_count: int = 1
    closed_at: datetime | None = None
    recovery_sample_index: int | None = None
    silent: bool = False
    seq: int = 0  # 创建序号，用于时间线稳定排序（同刻事件保持创建顺序）

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.target, self.channel, self.reason)

    @property
    def state(self) -> str:
        return "closed" if self.closed_at is not None else "open"


@dataclass
class QuarantineLog:
    """隔离区：按原因计数 + 明细（默认保留全部，展示时截断）。"""

    items: list[Quarantined] = field(default_factory=list)

    def add(self, index: int, why: str, detail: str) -> None:
        self.items.append(Quarantined(index, why, detail))

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for item in self.items:
            out[item.why] = out.get(item.why, 0) + 1
        return dict(sorted(out.items()))


# ---------------------------------------------------------------- 时间

def parse_ts(value: object) -> datetime:
    """解析 ISO8601 时间戳，统一为 UTC。失败抛 ValueError。"""

    if not isinstance(value, str) or not value.strip():
        raise ValueError("ts must be a non-empty string")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"bad ts: {exc}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    try:
        return dt.astimezone(UTC)
    except (OverflowError, ValueError) as exc:
        # 例如 9999-12-31T23:59:59+14:00 换成 UTC 会越过 datetime.max
        raise ValueError(f"ts overflow on utc conversion: {exc}") from exc


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------- 错误分类

_UNREACHABLE_CODES = (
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

_UNREACHABLE_HTTP = frozenset({0, 502, 503, 504})

_MESSAGE_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("database is locked", "db busy", "sqlite busy", "db_busy", "database_is_locked"), R_DB_BUSY),
    (("model timeout", "model_timeout", "llm timeout"), R_MODEL_TIMEOUT),
    (("session error", "session_error", "session corrupt", "session_corrupt"), R_SESSION_ERROR),
    (("dispatch paused", "dispatch_paused", "停派"), R_DISPATCH_PAUSED),
    (("connection refused", "connection reset", "timed out", "unreachable"), R_UNREACHABLE),
)


def _normalize_code(error: str) -> str:
    """错误串归一：小写、压缩空白、空格转下划线。"""

    collapsed = " ".join(error.lower().split())
    return collapsed.replace(" ", "_")


def classify_http(http_status: int | None) -> str | None:
    """HTTP 状态兜底判定：4xx 视为探针请求被拒，5xx 视为服务不可达。"""

    if http_status is None:
        return None
    if 400 <= http_status <= 499:
        return R_PROBE_SELF
    if http_status >= 500:
        return R_UNREACHABLE
    return None


def classify_error(error: str | None, http_status: int | None) -> str:
    """把错误串/HTTP 状态归一为故障原因。"""

    if error:
        code = _normalize_code(error)
        if code.startswith("probe_"):
            return R_PROBE_SELF
        if code in INCONCLUSIVE:
            return R_PROBE_SELF
        if code in (R_DB_BUSY, R_MODEL_TIMEOUT, R_SESSION_ERROR, R_DISPATCH_PAUSED):
            return code
        for candidate in _UNREACHABLE_CODES:
            if candidate == code:
                return R_UNREACHABLE
        for needles, reason in _MESSAGE_RULES:
            for needle in needles:
                if needle in code:
                    return reason
        by_status = classify_http(http_status)
        return by_status or R_UNREACHABLE
    if http_status is not None and http_status in _UNREACHABLE_HTTP:
        return R_UNREACHABLE
    return classify_http(http_status) or R_UNREACHABLE


# ---------------------------------------------------------------- 数值合法性

def _number_field(obj: dict[str, object], name: str) -> tuple[float | None, Quarantined | None]:
    """读取实数型字段：错误类型 / 非有限值 / 超出可表示范围都要隔离而不是崩溃。"""

    raw = obj.get(name)
    if raw is None:
        return None, None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None, Quarantined(0, QUARANTINE_BAD_TYPE, f"{name}={raw!r}")
    try:
        number = float(raw)
    except (OverflowError, ValueError):
        return None, Quarantined(0, QUARANTINE_BAD_NUMBER, f"{name}={raw!r} 超出浮点可表示范围")
    if not math.isfinite(number):
        return None, Quarantined(0, QUARANTINE_BAD_NUMBER, f"{name}={raw!r} 非有限值")
    return number, None


def _int_field(
    obj: dict[str, object], name: str, minimum: int, maximum: int
) -> tuple[int | None, Quarantined | None]:
    """读取整数型字段：类型错误、非整值、越界一律隔离。"""

    raw = obj.get(name)
    if raw is None:
        return None, None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None, Quarantined(0, QUARANTINE_BAD_TYPE, f"{name}={raw!r}")
    if isinstance(raw, float):
        if not math.isfinite(raw):
            return None, Quarantined(0, QUARANTINE_BAD_NUMBER, f"{name}={raw!r} 非有限值")
        if not raw.is_integer():
            return None, Quarantined(0, QUARANTINE_BAD_TYPE, f"{name}={raw!r} 不是整数")
        value = int(raw)
    else:
        value = raw
    if value < minimum or value > maximum:
        return None, Quarantined(
            0, QUARANTINE_OUT_OF_RANGE, f"{name}={value} 不在 [{minimum}, {maximum}] 内"
        )
    return value, None


def _bool_field(obj: dict[str, object], name: str) -> tuple[bool | None, Quarantined | None]:
    raw = obj.get(name)
    if raw is None:
        return None, None
    if not isinstance(raw, bool):
        return None, Quarantined(0, QUARANTINE_BAD_TYPE, f"{name}={raw!r} 不是布尔值")
    return raw, None


def _valid_latency(value: float | None) -> float | None:
    """负值（含 -1 哨兵）、NaN、Infinity 一律无效，禁止进入任何统计。"""

    if value is None or not math.isfinite(value) or value < 0:
        return None
    return value


def _reject_constant(name: str) -> object:
    raise ValueError(f"非法的 JSON 常量: {name}")


def loads_strict(text: str) -> object:
    """严格 JSON 解析：NaN / Infinity / -Infinity 直接判为非法。"""

    return json.loads(text, parse_constant=_reject_constant)


# ---------------------------------------------------------------- 状态字段解析

def _resolve_ok(
    kind: str,
    ok_flag: bool | None,
    error: str | None,
    http_status: int | None,
    depth: int | None,
    paused: bool | None,
) -> bool | None:
    """返回 True/False；返回 None 表示缺少必要状态信息（应隔离）。

    Fix03 优先级：探针的 HTTP 非 2xx 优先于显式 ok=true —— 503 不得漏判。
    """

    if kind == PROBE and http_status is not None and not 200 <= http_status < 300:
        return False
    if isinstance(ok_flag, bool):
        return ok_flag
    if error is not None:
        return False
    if kind == PROBE and http_status is not None:
        return True  # 2xx
    if kind == QUEUE and (depth is not None or paused is not None):
        return True
    return None


def _default_channel(kind: str, channel: object) -> str:
    if isinstance(channel, str) and channel.strip():
        return channel.strip().lower()
    if kind == PROBE:
        return BRIDGE
    if kind == QUEUE:
        return OPS
    return CHAT


def _default_target(kind: str, target: object) -> str:
    if isinstance(target, str) and target.strip():
        return target.strip().lower()
    return TARGETS[kind]


def iter_jsonl(lines: Iterable[str]) -> Iterable[tuple[int, object, str | None]]:
    for idx, line in enumerate(lines, start=1):
        text = line.strip()
        if not text:
            continue
        try:
            yield idx, loads_strict(text), None
        except (json.JSONDecodeError, ValueError) as exc:
            yield idx, None, f"invalid json: {exc}"


def read_samples(
    lines: Iterable[str],
    now: datetime,
    config: HealthConfig | None = None,
) -> tuple[list[Sample], QuarantineLog]:
    """把 JSONL 行解析为样本；无法使用的记录进入隔离区，不参与统计。

    Fix02：时间水位按（监测对象, 通道）分别维护，并且**只在样本通过全部合法性检查后**
    才推进——被隔离的样本不能挤掉后续有效样本。
    """

    cfg = config or HealthConfig()
    accepted: list[Sample] = []
    quarantine = QuarantineLog()
    watermark: dict[tuple[str, str], datetime] = {}
    try:
        horizon = now + timedelta(seconds=cfg.clock_skew_s)
    except OverflowError:  # 评估时刻已贴近 datetime.max
        horizon = datetime.max.replace(tzinfo=UTC)

    for index, obj, bad in iter_jsonl(lines):
        if bad is not None:
            quarantine.add(index, QUARANTINE_MALFORMED, bad)
            continue
        if not isinstance(obj, dict):
            quarantine.add(index, QUARANTINE_MALFORMED, "record is not an object")
            continue
        try:
            ts = parse_ts(obj.get("ts"))
        except (ValueError, TypeError) as exc:
            quarantine.add(index, QUARANTINE_MALFORMED, f"bad ts: {exc}")
            continue

        kind = obj.get("kind")
        if kind not in (HEARTBEAT, PROBE, QUEUE):
            quarantine.add(index, QUARANTINE_MALFORMED, f"unknown kind: {kind!r}")
            continue

        if ts.year < MIN_YEAR or ts.year > MAX_YEAR:
            quarantine.add(index, QUARANTINE_OUT_OF_RANGE, f"ts={iso(ts)} 超出可接受年份范围")
            continue
        if ts > horizon:
            quarantine.add(index, QUARANTINE_FUTURE, iso(ts) or "")
            continue

        raw_channel = obj.get("channel")
        raw_target = obj.get("target")
        for name, value in (("channel", raw_channel), ("target", raw_target)):
            if value is not None and not isinstance(value, str):
                quarantine.add(index, QUARANTINE_BAD_TYPE, f"{name}={value!r} 不是字符串")
                break
        else:
            channel = _default_channel(kind, raw_channel)
            target = _default_target(kind, raw_target)
            sample = _build_sample(index, ts, kind, channel, target, obj, cfg)
            if isinstance(sample, Quarantined):
                quarantine.add(sample.index, sample.why, sample.detail)
                continue

            key = (sample.target, sample.channel)
            seen = watermark.get(key)
            tolerance = timedelta(seconds=cfg.late_tolerance_s)
            if seen is not None and sample.ts < seen - tolerance:
                quarantine.add(
                    index,
                    QUARANTINE_LATE,
                    f"{iso(sample.ts)} < watermark {iso(seen)} on {sample.target}/{sample.channel}",
                )
                continue
            # 合法性检查全部通过后才推进时间水位
            watermark[key] = sample.ts if seen is None else max(seen, sample.ts)
            accepted.append(sample)

    return accepted, quarantine


def _build_sample(
    index: int,
    ts: datetime,
    kind: str,
    channel: str,
    target: str,
    obj: dict[str, object],
    cfg: HealthConfig,
) -> Sample | Quarantined:
    """逐字段校验；任何非法字段都返回隔离记录，绝不抛出异常。"""

    raw_error = obj.get("error")
    if raw_error is not None and not isinstance(raw_error, str):
        return Quarantined(index, QUARANTINE_BAD_TYPE, f"error={raw_error!r} 不是字符串")
    error = raw_error.strip() if isinstance(raw_error, str) and raw_error.strip() else None

    latency_raw = obj.get("latency_ms")
    latency, problem = _number_field(obj, "latency_ms")
    if problem is not None:
        return Quarantined(index, problem.why, problem.detail)
    if latency is not None and latency > MAX_LATENCY_MS:
        return Quarantined(
            index, QUARANTINE_OUT_OF_RANGE, f"latency_ms={latency} 超出 [{0}, {MAX_LATENCY_MS}]"
        )

    http_status, problem = _int_field(obj, "http_status", HTTP_STATUS_MIN, HTTP_STATUS_MAX)
    if problem is not None:
        return Quarantined(index, problem.why, problem.detail)

    body_size, problem = _int_field(obj, "body_size", 0, MAX_BODY_SIZE)
    if problem is not None:
        return Quarantined(index, problem.why, problem.detail)

    depth, problem = _int_field(obj, "queue_depth", 0, MAX_QUEUE_DEPTH)
    if problem is not None:
        return Quarantined(index, problem.why, problem.detail)

    paused, problem = _bool_field(obj, "dispatch_paused")
    if problem is not None:
        return Quarantined(index, problem.why, problem.detail)

    ok_flag, problem = _bool_field(obj, "ok")
    if problem is not None:
        return Quarantined(index, problem.why, problem.detail)

    if ok_flag is True and error is not None:
        # 矛盾输入：ok=true 与非空 error 并存，无法判定真实状态 → 隔离，
        # 既不作为健康/恢复证据，也不刷新有效心跳时间。
        return Quarantined(
            index,
            QUARANTINE_CONFLICTING_STATE,
            f"ok=true 但 error={error!r}，字段自相矛盾",
        )

    ok = _resolve_ok(kind, ok_flag, error, http_status, depth, paused)
    if ok is None:
        return Quarantined(
            index, QUARANTINE_MISSING_STATE, "缺少 ok / error / http_status 等状态字段"
        )

    verdict, reasons = _classify(kind, ok, error, http_status, body_size, depth, paused, cfg)

    return Sample(
        index=index,
        ts=ts,
        kind=kind,
        channel=channel,
        target=target,
        ok=ok,
        latency_ms=_valid_latency(latency),
        latency_provided=latency_raw is not None,
        error=error,
        http_status=http_status,
        body_size=body_size,
        queue_depth=depth,
        dispatch_paused=paused,
        verdict=verdict,
        reason=reasons[0] if reasons else None,
        reasons=reasons,
    )


def _classify(
    kind: str,
    ok: bool,
    error: str | None,
    http_status: int | None,
    body_size: int | None,
    depth: int | None,
    paused: bool | None,
    cfg: HealthConfig,
) -> tuple[str, tuple[str, ...]]:
    """返回 (裁决, 触发的全部故障原因)。

    Fix02：同一队列快照可以同时触发「停派保护」与「队列堆积」，两者分别建事件、分别恢复。
    """

    if kind == QUEUE:
        reasons: list[str] = []
        if paused:
            reasons.append(R_DISPATCH_PAUSED)
        if depth is not None and depth >= cfg.backlog_threshold:
            reasons.append(R_QUEUE_BACKLOG)
        if reasons:
            return V_FAILURE, tuple(reasons)
        if not ok:
            reason = classify_error(error, http_status)
            verdict = V_INCONCLUSIVE if reason in INCONCLUSIVE else V_FAILURE
            return verdict, (reason,)
        return V_HEALTHY, ()

    if kind == PROBE and http_status is not None and not 200 <= http_status < 300:
        # Fix03：非 2xx 优先于「空正文」与显式 ok=true，503 不会被漏判
        reason = classify_http(http_status) or classify_error(error, http_status)
        verdict = V_INCONCLUSIVE if reason in INCONCLUSIVE else V_FAILURE
        return verdict, (reason,)

    if not ok:
        reason = classify_error(error, http_status)
        verdict = V_INCONCLUSIVE if reason in INCONCLUSIVE else V_FAILURE
        return verdict, (reason,)

    if kind == PROBE and body_size == 0:
        # 探针 HTTP 2xx 但空正文：既非成功也非失败，只能算「无结论」
        return V_EMPTY, ()

    return V_HEALTHY, ()


def effective_latency(sample: Sample) -> float | None:
    """只有成功样本的有效延迟才进入分位数统计。"""

    if sample.verdict != V_HEALTHY:
        return None
    return _valid_latency(sample.latency_ms)
