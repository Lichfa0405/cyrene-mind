"""EXP-09 统一执行器传输协议（submit/status/cancel/result）· Fix02。

⚠️ 说明：本实验**未取得 Agent-Link 源码**。下文“Agent-Link 式”只是指
“本地 loopback HTTP 替身”这一传输形态，不构成对真实 Agent-Link 协议或实现的结论。

协议词汇与内存状态机，不碰网络、不碰子进程、不碰真实任务。两个执行器
（本地 HTTP 替身、固定无害子进程替身）实现同一组操作。

身份与幂等（Fix01 / Fix02）：
- **幂等键绑定任务身份**：同一个幂等键 + 不同的 job_id / attempt_id /
  project_scope / payload / deadline 一律 **拒绝**（`TransportError`），不会
  返回旧记录冒充成功；
- **job_id 不可覆盖**：同一 job_id 已存在（尤其 UNKNOWN 等历史状态）时，
  用新幂等键提交一律拒绝，不能借新键重置历史；
- **attempt 合法创建条件**：`attempt_id = f"{attempt_no}"`，首尝试 `attempt_no=1`。
  只有前一次尝试处于终态或 UNKNOWN 时，才允许以 ≥ 上次 attempt_no + 1 的
  新 attempt 提交（重派/继续由调度器显式发起，**绝不自动**）；
- **attempt 幂等索引（Fix02）**：每一次 attempt 的幂等键与其完整身份同步登记；
  新 attempt 的原样重放返回 duplicate、不增加执行次数；跨项目/跨任务复用键
  一律拒绝；旧键仍能查到它第一次提交的那次尝试；
- **终态不可变**：SUCCEEDED / FAILED / CANCELLED / TIMED_OUT 一旦到达不可
  再转移、不可被迟到结果改写；UNKNOWN 也不可被结果改写（`known=False`）。

运行时（Fix01 / Fix02）：
- 两种 transport 都实现真实运行截止时间：提交前已过截止 → 拒收；
  运行中越过截止 → 回收进程并标 `TIMED_OUT`；
- **所有结果结算入口先检查截止时间（Fix02）**：`settle_deadline` 在任何
  状态/结果/取消结算前调用；超时后未轮询就收到结果，也仍须 `TIMED_OUT`；
  迟到结果绑定 `job_id` + 具体 `attempt_id`，旧尝试结果不得污染新尝试。
- SUBTLE：`lost_contact` 与 `unknown` 是“通知信息失联”，不是超时。

边界：不接收任意 shell 命令；不访问用户工作目录；不联网（HTTP 仅 127.0.0.1）；
不接触真实聊天、凭据、生产服务或付费模型。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any

UTC = timezone(timedelta(0))

MAX_ID_LENGTH = 128
MAX_IDEMPOTENCY_KEY_LENGTH = 256


class TransportError(ValueError):
    """协议层错误（非法任务、未知 job、非法状态转移、幂等冲突）。"""


class JobState(StrEnum):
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
FINAL_STATES = TERMINAL_STATES | frozenset({JobState.UNKNOWN})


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
    attempt_no: int = 1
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
        if not isinstance(self.attempt_no, int) or isinstance(self.attempt_no, bool):
            raise TransportError("attempt_no must be an integer")
        if self.attempt_no < 1:
            raise TransportError("attempt_no must be >= 1")
        if not isinstance(self.payload, str):
            raise TransportError("payload must be a string")

    @property
    def identity(self) -> tuple[str, str, str, str, str]:
        """任务身份元组：同幂等键必须对应完全相同的身份。"""
        return (
            self.job_id,
            self.attempt_id,
            self.project_scope,
            self.payload,
            self.deadline.astimezone(UTC).isoformat(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "attempt_id": self.attempt_id,
            "idempotency_key": self.idempotency_key,
            "deadline": self.deadline.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "project_scope": self.project_scope,
            "attempt_no": self.attempt_no,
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
            attempt_no=raw.get("attempt_no", 1),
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
class JobRecord:
    """内存任务记录。Fix01 后由 InMemoryJobTable 统一管理身份。"""

    job_id: str
    attempt_id: str
    idempotency_key: str
    deadline: datetime
    project_scope: str
    attempt_no: int
    payload: str
    state: JobState
    progress: str = ""
    detail: str = ""
    output: str = ""
    error: str = ""
    exit_code: int | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    history: list[str] = field(default_factory=list)

    @property
    def identity(self) -> tuple[str, str, str, str, str]:
        return (
            self.job_id,
            self.attempt_id,
            self.project_scope,
            self.payload,
            self.deadline.astimezone(UTC).isoformat(),
        )


class InMemoryJobTable:
    """两个替身共用的内存任务表：身份绑定、幂等、终态不可变。

    任何“重派”都必须由调用方显式构造新 attempt 并再次 submit；本表只做
    合法性校验，不自动产生新尝试。
    """

    def __init__(self) -> None:
        # 每个 job_id 保留**当前**尝试记录；旧尝试按 (job_id, attempt_id) 留档
        self._by_job: dict[str, JobRecord] = {}
        self._by_attempt: dict[tuple[str, str], JobRecord] = {}
        # 幂等键 -> 记录：每次 attempt 创建时同步登记（Fix02：覆盖第 2、3 次尝试）
        # 幂等键 -> 记录（不同 job_id 的同键重复要能被识别为冲突）
        self._by_idempotency: dict[str, JobRecord] = {}
        # 每个 job 最近一次提交的身份 + attempt_no，用于拒绝“新键覆盖历史”
        self._latest_identity: dict[str, tuple[tuple[str, str, str, str, str], int]] = {}

    # --- 查询 ---------------------------------------------------------
    def lookup(self, job_id: str) -> JobRecord | None:
        return self._by_job.get(job_id)

    def lookup_attempt(self, job_id: str, attempt_id: str) -> JobRecord | None:
        return self._by_attempt.get((job_id, attempt_id))

    def lookup_idempotency(self, key: str) -> JobRecord | None:
        return self._by_idempotency.get(key)

    def all_jobs(self) -> dict[str, JobRecord]:
        return dict(self._by_job)

    # --- 提交 ---------------------------------------------------------
    def submit_record(self, task: TaskEnvelope) -> tuple[JobRecord | None, Ack]:
        """校验并创建记录；返回 (new_record | existing | None, ack)。

        - 幂等键命中：身份完全一致 → duplicate ack；不一致 → 拒绝（异常）。
        - job_id 已存在：只有“显式的新 attempt”（见 _attempt_allowed）才能覆盖，
          且必须用**新的幂等键**；否则拒绝。
        - 其余情况：新 job，创建。
        """
        existing_same_key = self._by_idempotency.get(task.idempotency_key)
        if existing_same_key is not None:
            if existing_same_key.identity != task.identity:
                raise TransportError(
                    "idempotency key conflict: same key, different task identity"
                )
            if existing_same_key.attempt_no != task.attempt_no:
                raise TransportError(
                    "idempotency key conflict: same key, different attempt_no"
                )
            return existing_same_key, self.ack(
                existing_same_key, duplicate=True, accepted=True, reason="idempotent"
            )

        existing_job = self._by_job.get(task.job_id)
        if existing_job is not None and existing_job.attempt_id == task.attempt_id:
            # 同 job + 同 attempt 但用了新的幂等键：拒绝，不得覆盖历史记录
            raise TransportError(
                "attempt_id already exists for this job; use a new attempt_no "
                "and a new idempotency key to submit another attempt"
            )
        if existing_job is not None:
            latest = self._latest_identity.get(task.job_id)
            previous_attempt = latest[1] if latest is not None else existing_job.attempt_no
            allowed = self._attempt_allowed(existing_job, task, previous_attempt)
            if not allowed:
                raise TransportError(
                    "job_id already exists; new attempt only allowed in a different "
                    "idempotency key after the previous attempt is terminal/unknown "
                    "and attempt_no increases"
                )
            # 记录历史，便于审计；旧记录引用仍可读
            self._latest_identity[task.job_id] = (task.identity, task.attempt_no)
            record = self._new_record(task)
            self._register(record)
            self._by_job[task.job_id] = record
            return record, self.ack(record, duplicate=False, accepted=True)

        record = self._new_record(task)
        self._register(record)
        self._by_job[task.job_id] = record
        self._latest_identity[task.job_id] = (task.identity, task.attempt_no)
        return record, self.ack(record, duplicate=False, accepted=True)

    def _register(self, record: JobRecord) -> None:
        """登记一次 attempt 的幂等键与按 attempt 的索引（Fix02）。"""
        self._by_attempt[(record.job_id, record.attempt_id)] = record
        self._by_idempotency[record.idempotency_key] = record

    def _attempt_allowed(
        self, existing: JobRecord, task: TaskEnvelope, previous_attempt: int
    ) -> bool:
        """明确 attempt 的合法创建条件。"""
        # 必须使用新的幂等键（上面的幂等命中分支已经处理了同键情况）
        # 前一次尝试必须已到终态或 UNKNOWN（不能覆盖仍在运行的尝试）
        if existing.state not in FINAL_STATES:
            return False
        # attempt_no 必须递增
        if task.attempt_no <= previous_attempt:
            return False
        # 同一 job_id 的重派必须保持项目范围一致，防止跨项目串单
        return task.project_scope == existing.project_scope

    def _new_record(self, task: TaskEnvelope) -> JobRecord:
        return JobRecord(
            job_id=task.job_id,
            attempt_id=task.attempt_id,
            idempotency_key=task.idempotency_key,
            deadline=task.deadline,
            project_scope=task.project_scope,
            attempt_no=task.attempt_no,
            payload=task.payload,
            state=JobState.ACCEPTED,
            history=[JobState.ACCEPTED.value],
        )

    # --- 状态转移 -----------------------------------------------------
    def transition(self, record: JobRecord, state: JobState, *, detail: str = "") -> None:
        if record.state in FINAL_STATES:
            raise TransportError(
                f"cannot transition final job {record.job_id} from "
                f"{record.state.value} to {state.value}"
            )
        if state is JobState.TIMED_OUT and record.state is JobState.SUCCEEDED:
            raise TransportError("cannot timeout a succeeded job")
        record.state = state
        record.detail = detail
        record.updated_at = datetime.now(UTC)
        record.history.append(state.value)

    def transition_to_final(
        self, record: JobRecord, state: JobState, *, detail: str = ""
    ) -> bool:
        """尝试把记录置为终态；若已是终态则返回 False 且不改写。"""
        if record.state in FINAL_STATES:
            return False
        self.transition(record, state, detail=detail)
        return True

    def mark_unknown(self, record: JobRecord, *, detail: str = "") -> None:
        if record.state in FINAL_STATES:
            return
        record.state = JobState.UNKNOWN
        record.detail = detail
        record.updated_at = datetime.now(UTC)
        record.history.append(JobState.UNKNOWN.value)

    # --- 回执构造 -----------------------------------------------------
    def ack(self, record: JobRecord, *, duplicate: bool, accepted: bool, reason: str = "") -> Ack:
        return Ack(
            job_id=record.job_id,
            attempt_id=record.attempt_id,
            idempotency_key=record.idempotency_key,
            accepted=accepted,
            duplicate=duplicate,
            state=record.state,
            reason=reason,
        )

    def status(self, record: JobRecord) -> JobStatus:
        return JobStatus(
            job_id=record.job_id,
            attempt_id=record.attempt_id,
            idempotency_key=record.idempotency_key,
            state=record.state,
            progress=record.progress,
            detail=record.detail,
            updated_at=record.updated_at,
        )

    def result(self, record: JobRecord) -> JobResult:
        known = record.state is not JobState.UNKNOWN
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

    # --- 截止时间结算（Fix02） ----------------------------------------
    def settle_deadline(self, record: JobRecord) -> bool:
        """所有结果结算入口的公共前置：越过 deadline 的未终态任务标 TIMED_OUT。

        返回 True 表示本次调用把记录结算成了 TIMED_OUT。终态（含 UNKNOWN）
        一律不动，保证终态不可变。
        """
        if record.state in FINAL_STATES:
            return False
        if utc_now() > record.deadline:
            self.transition_to_final(
                record, JobState.TIMED_OUT, detail="deadline exceeded while running"
            )
            return record.state is JobState.TIMED_OUT
        return False


def utc_now() -> datetime:
    return datetime.now(UTC)
