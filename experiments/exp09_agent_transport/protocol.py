"""EXP-09 统一执行器传输协议（submit/status/cancel/result）。

这个模块只定义**协议词汇与内存中的状态机**，不碰网络、不碰子进程、不碰真实任务。
两个执行器（本地 HTTP 替身、固定无害子进程替身）都实现同一个 ``ExecutorTransport``：

- ``submit(task) -> ack``：受理任务，必须做幂等键去重（同一幂等键返回同一记录）；
- ``status(job_id) -> status``：查询状态（不触发执行）；
- ``cancel(job_id) -> status``：请求取消（本地取消可能无法确认外部已停）；
- ``result(job_id) -> result | None``：取结果；结果未知时返回未知，绝不自动重派。

任务字段（任务书要求）：``job_id``、``attempt_id``、幂等键、截止时间、项目范围。
本模块不解释项目范围的含义（那是调度器/权限层的事），只原样携带。

边界：
- 不接收任意 shell 命令；执行器命令由**固定白名单构造**，不接受调用方拼接；
- 不访问用户工作目录；子进程替身只在临时目录里运行固定脚本；
- 不访问真实聊天、凭据、生产服务或付费模型；
- 不联网（HTTP 替身只监听 127.0.0.1）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

UTC = timezone(timedelta(0))

MAX_ID_LENGTH = 128
MAX_IDEMPOTENCY_KEY_LENGTH = 256


class TransportError(ValueError):
    """协议层错误（非法任务、未知 job、非法状态转移）。"""


class JobState(str, Enum):
    """传输层看到的任务状态。"""

    ACCEPTED = "accepted"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"  # 失联 / 无法确认外部状态；禁止自动重派


TERMINAL_STATES = frozenset(
    {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.TIMED_OUT}
)


def _check_id(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TransportError(f"{field_name} must be a non-blank string")
    if len(value) > MAX_ID_LENGTH:
        raise TransportError(f"{field_name} must be <= {MAX_ID_LENGTH} characters")
    if any(ch.isspace() for ch in value):
        raise TransportError(f"{field_name} must not contain whitespace")
    return value


def _check_utc(value: Any, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise TransportError(f"{field_name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise TransportError(f"{field_name} must be timezone-aware")
    if value.utcoffset() != timedelta(0):
        raise TransportError(f"{field_name} must be UTC")
    return value


@dataclass(frozen=True)
class TaskEnvelope:
    """一次任务传输信封。所有字段在构造时校验，之后不可变。"""

    job_id: str
    attempt_id: str
    idempotency_key: str
    deadline: datetime
    project_scope: str
    payload: str = ""

    def __post_init__(self) -> None:
        _check_id(self.job_id, "job_id")
        _check_id(self.attempt_id, "attempt_id")
        if not isinstance(self.idempotency_key, str) or not self.idempotency_key.strip():
            raise TransportError("idempotency_key must be a non-blank string")
        if len(self.idempotency_key) > MAX_IDEMPOTENCY_KEY_LENGTH:
            raise TransportError(
                f"idempotency_key must be <= {MAX_IDEMPOTENCY_KEY_LENGTH} characters"
            )
        _check_utc(self.deadline, "deadline")
        _check_id(self.project_scope, "project_scope")
        if not isinstance(self.payload, str):
            raise TransportError("payload must be a string")

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "idempotency_key": self.idempotency_key,
            "deadline": self.deadline.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "project_scope": self.project_scope,
            "payload": self.payload,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> TaskEnvelope:
        if not isinstance(raw, dict):
            raise TransportError("task must be an object")
        required = ("job_id", "attempt_id", "idempotency_key", "deadline", "project_scope")
        missing = [name for name in required if name not in raw]
        if missing:
            raise TransportError(f"task missing fields: {', '.join(missing)}")
        deadline_raw = raw["deadline"]
        if not isinstance(deadline_raw, str) or not deadline_raw:
            raise TransportError("deadline must be an ISO 8601 string")
        text = deadline_raw[:-1] + "+00:00" if deadline_raw[-1] in "Zz" else deadline_raw
        try:
            deadline = datetime.fromisoformat(text)
        except ValueError as exc:
            raise TransportError("deadline is not a valid ISO 8601 timestamp") from exc
        return cls(
            job_id=raw["job_id"],
            attempt_id=raw["attempt_id"],
            idempotency_key=raw["idempotency_key"],
            deadline=deadline,
            project_scope=raw["project_scope"],
            payload=raw.get("payload", ""),
        )


@dataclass(frozen=True)
class Ack:
    """提交受理回执。"""

    job_id: str
    attempt_id: str
    idempotency_key: str
    accepted: bool
    duplicate: bool
    state: JobState
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "idempotency_key": self.idempotency_key,
            "accepted": self.accepted,
            "duplicate": self.duplicate,
            "state": self.state.value,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class JobStatus:
    """状态查询回执。"""

    job_id: str
    attempt_id: str
    idempotency_key: str
    state: JobState
    progress: str = ""
    detail: str = ""
    updated_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "idempotency_key": self.idempotency_key,
            "state": self.state.value,
            "progress": self.progress,
            "detail": self.detail,
            "updated_at": (
                self.updated_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
                if self.updated_at is not None
                else None
            ),
        }


@dataclass(frozen=True)
class JobResult:
    """结果回执。状态未知时 ``known=False``，字段可空。"""

    job_id: str
    attempt_id: str
    idempotency_key: str
    known: bool
    state: JobState
    output: str = ""
    error: str = ""
    exit_code: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "idempotency_key": self.idempotency_key,
            "known": self.known,
            "state": self.state.value,
            "output": self.output,
            "error": self.error,
            "exit_code": self.exit_code,
        }


@dataclass
class _JobRecord:
    job_id: str
    attempt_id: str
    idempotency_key: str
    deadline: datetime
    project_scope: str
    state: JobState
    progress: str
    detail: str
    output: str
    error: str
    exit_code: int | None
    updated_at: datetime
    history: list[str] = field(default_factory=list)


class InMemoryJobTable:
    """两个替身共用的内存任务表：幂等去重、状态机、迟到结果标记。

    刻意不做自动重派：``result`` 在状态未知时只返回 ``known=False``，
    由调用方（调度器）决定下一步；这正是本实验要证明的约束。
    """

    def __init__(self) -> None:
        self._by_job: dict[str, _JobRecord] = {}
        self._by_idempotency: dict[str, str] = {}

    def lookup(self, job_id: str) -> _JobRecord | None:
        return self._by_job.get(job_id)

    def lookup_idempotency(self, key: str) -> _JobRecord | None:
        existing = self._by_idempotency.get(key)
        return self._by_job.get(existing) if existing is not None else None

    def create(self, task: TaskEnvelope, state: JobState = JobState.ACCEPTED) -> _JobRecord:
        existing = self.lookup_idempotency(task.idempotency_key)
        if existing is not None:
            return existing
        record = _JobRecord(
            job_id=task.job_id,
            attempt_id=task.attempt_id,
            idempotency_key=task.idempotency_key,
            deadline=task.deadline,
            project_scope=task.project_scope,
            state=state,
            progress="",
            detail="",
            output="",
            error="",
            exit_code=None,
            updated_at=datetime.now(UTC),
            history=[state.value],
        )
        self._by_job[task.job_id] = record
        self._by_idempotency[task.idempotency_key] = task.job_id
        return record

    def transition(self, record: _JobRecord, state: JobState, *, detail: str = "") -> None:
        if record.state in TERMINAL_STATES and state not in TERMINAL_STATES:
            raise TransportError(
                f"cannot transition terminal job {record.job_id} from "
                f"{record.state.value} to {state.value}"
            )
        record.state = state
        record.detail = detail
        record.updated_at = datetime.now(UTC)
        record.history.append(state.value)

    def ack(self, record: _JobRecord, *, duplicate: bool, accepted: bool, reason: str = "") -> Ack:
        return Ack(
            job_id=record.job_id,
            attempt_id=record.attempt_id,
            idempotency_key=record.idempotency_key,
            accepted=accepted,
            duplicate=duplicate,
            state=record.state,
            reason=reason,
        )

    def status(self, record: _JobRecord) -> JobStatus:
        return JobStatus(
            job_id=record.job_id,
            attempt_id=record.attempt_id,
            idempotency_key=record.idempotency_key,
            state=record.state,
            progress=record.progress,
            detail=record.detail,
            updated_at=record.updated_at,
        )

    def result(self, record: _JobRecord) -> JobResult:
        known = record.state not in (JobState.UNKNOWN,)
        return JobResult(
            job_id=record.job_id,
            attempt_id=record.attempt_id,
            idempotency_key=record.idempotency_key,
            known=known,
            state=record.state,
            output=record.output,
            error=record.error,
            exit_code=record.exit_code,
        )


def utc_now() -> datetime:
    return datetime.now(UTC)
