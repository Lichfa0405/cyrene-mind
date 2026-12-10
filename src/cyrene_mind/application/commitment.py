"""承诺录入用例：一句会话输入 → 待确认候选 → 显式确认后写入带出处的承诺。

本单（issue #42）只交付这一条闭环，所以这里刻意不做自然语言泛化：写入的承诺
正文就是用户的原话，出处由 :class:`SourceRef` 指回那条已落库的事件。

闭环的四步
----------
1. :meth:`CommitmentIntake.record_input` —— 会话 A 记一句新输入。主体与参与者
   都由**可信调用参数**给出，消息正文只当内容，不从中解析任何身份；
2. :meth:`CommitmentIntake.propose` —— 从已落库事件推导一条**待确认**候选。
   候选只存在于进程内，不写库，所以确认前按主体查不到任何有效承诺；
3. :meth:`CommitmentIntake.confirm` —— 显式确认入口。确认后才写一条
   ``PROSPECTIVE`` 记录，且记录必须真的被写进去（见下面的「提取开关」）；
4. :meth:`CommitmentIntake.find_commitments` —— 会话 B 重开 Core 后按主体找回
   承诺，出处用冻结的 :class:`EventRepository` 端口回查原始事件。

提取开关（``PipelineConfig.enable_extraction``）
------------------------------------------------
``MemoryApplicationService.record()`` 在 ``enable_extraction=True`` 时**忽略调用方
显式给出的候选**，候选一律来自提取器；关闭时显式候选才是可信载荷。本用例只支持
后者，所以在 :meth:`record_input` 里就**写入前拒绝**：开着提取开关时，一句
「我计划明天核对导入结果」会被规则抽成 ``PROSPECTIVE`` 直接落库，等于没等昔涟
确认就有了有效承诺。拒绝发生在任何写入之前，事件与记忆都是零。
:meth:`confirm` 同样在**写入前**拒绝：开关中途被打开时，那条路径会忽略已确认的
候选、改从事件里自己抽，承诺数量可能因此变化，所以这次确认什么都不写。

出处核对
--------
只有本用例记下的事件能进确认入口，而且必须**核得动**：事件要带原始
``chat`` :class:`SourceRef`，其 ``message_id``、``session_id`` 与正文哈希都要和
payload 对得上。只有录入标记、缺原始出处（或三者对不上）的事件一律拒绝。

接续选条
--------
:meth:`find_commitments` 只返回**显式确认过**的承诺（``metadata["confirmation"]
== "explicit"``）。规则抽取器写下的 ``PROSPECTIVE`` 候选没有确认标记，即使 kind
相同也不算承诺。顺序是**先过滤、再截断**：候选池截断发生在召回内部，所以这一趟
的扫描窗口与字符预算都不设上限，未确认记录先被滤掉，之后才由本用例截断到候选池
宽度与调用方的 ``limit`` —— 否则未确认记录占满候选池（默认 128 条）时，排在第 129
条的已确认承诺连精排都进不去，``limit=1`` 只能返回空。

选条规则只覆盖本单场景，不做自然语言泛化：

1. 问题点到了主题，且与某条承诺正文有词面重合 → 只返回重合的那几条；
2. 问题点到了主题，但一条都对不上 → 返回空。不拿别的承诺顶答：
   「上次答应修理自行车吗？」不能拿备份清单那条来回答；
3. 纯接续问题（整句只由接续/疑问框架词组成，如「上次答应接着做什么？」）
   → 沿用回退规则，返回该主体最近写入的一条承诺（按记录 ``created_at``，
   即原话发生时间；本单不要求按确认时间排序）；
4. 其余问题 → 返回空。

重复投递为什么先读后写
----------------------
事件的 ``recorded_at`` 取自时钟。同一句输入被投递两次时，若第二次仍走
``record()``，指纹里的 ``recorded_at`` 可能已经变了，存储层会判成 ``Conflict``
而不是幂等重放。所以 :meth:`record_input` 先按确定性 ``event_id`` 回查：这条
输入已经由本用例记过就直接返回，不再进写入路径。
"""

from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final

from cyrene_mind.application.pipeline import RecordOutcome
from cyrene_mind.application.ports import Clock, EventRepository
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    RecallHit,
    RecallQuery,
    SourceRef,
)
from cyrene_mind.domain.text import keyword_score, query_terms
from cyrene_mind.errors import Conflict, CyreneError, NotFound, StorageError, ValidationError

__all__ = [
    "COMMITMENT_EVENT_TYPE",
    "COMMITMENT_INTAKE_MARKER",
    "CONFIRMED_CONFIDENCE",
    "CommitmentCandidate",
    "CommitmentIntake",
    "ConfirmedCommitment",
]

COMMITMENT_EVENT_TYPE: Final = "chat.message"
"""事件类型：会话里的一句用户输入。"""

COMMITMENT_INTAKE_MARKER: Final = "commitment_intake"
"""payload 里的标记，用来识别「这条事件是本用例记的」。"""

CONFIRMED_CONFIDENCE: Final = 0.9
"""昔涟显式确认过的承诺置信度。规则抽取的候选最高只有 0.8。"""

_UNBOUNDED_SCAN: Final = sys.maxsize
"""找回承诺那一趟的「不设上限」取值（扫描窗口与字符预算）。

候选池截断发生在召回内部：仓库按 ``limit`` 切片，应用层再按 ``limit`` 切片，
预算阶段还会丢块。只要其中任何一步先发生，未确认记录就能把已确认承诺挤出窗口
（默认候选池 128 条全被未确认记录占满时，第 129 条的承诺连精排都进不去）。所以
这一趟把窗口和预算都放到不设上限，等确认过滤做完再由本用例自己截断。
"""

_PAYLOAD_TEXT_KEYS: Final = ("text", "participant_id", "session_id", "message_id")

_FRAME_TOKENS: Final = (
    "是不是",
    "有没有",
    "能不能",
    "可不可以",
    "上次",
    "上回",
    "之前",
    "接着",
    "继续",
    "答应",
    "承诺",
    "接下来",
    "下次",
    "什么",
    "哪儿",
    "哪里",
    "我们",
    "你",
    "我",
    "的",
    "了",
    "是",
    "做",
    "要",
    "还",
    "再",
    "有",
    "没",
    "吗",
    "呢",
    "么",
)
"""接续/疑问框架词；整句只由它们组成才算「纯接续问题」。"""

_PURE_CONTINUATION_RE: Final = re.compile(
    r"^[\s，,。.！!？?]*"
    + "(?:"
    + "|".join(re.escape(token) for token in _FRAME_TOKENS)
    + ")+"
    r"[\s，,。.！!？?]*$"
)
"""纯接续问题：整句只有框架词。点了主题的问题不匹配它。"""


@dataclass(frozen=True, slots=True)
class CommitmentCandidate:
    """一条待确认的承诺候选；只存在于进程内，从不落库。"""

    candidate_id: str
    subject_id: str
    participant_id: str
    event_id: str
    session_id: str
    message_id: str
    text: str
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class ConfirmedCommitment:
    """一次确认的结果；``already_confirmed`` 标记这次调用是重复确认。"""

    candidate_id: str
    record: MemoryRecord
    already_confirmed: bool = False


class CommitmentIntake:
    """从会话输入到带出处承诺的应用层用例。"""

    def __init__(
        self,
        service: MemoryApplicationService,
        events: EventRepository,
        *,
        clock: Clock | None = None,
    ) -> None:
        self._service = service
        self._events = events
        self._clock = clock
        self._pending: dict[str, CommitmentCandidate] = {}
        self._confirmed: dict[str, ConfirmedCommitment] = {}

    # --- 1) 会话输入 ------------------------------------------------------

    def record_input(
        self,
        *,
        subject_id: str,
        participant_id: str,
        session_id: str,
        message_id: str,
        text: str,
        occurred_at: datetime,
        idempotency_key: str,
    ) -> EventEnvelope:
        """记录一句用户输入，返回落库后的事件。

        ``subject_id``（昔涟主体）与 ``participant_id``（说话的用户）都由调用方
        给出，``text`` 只作为内容保存。同一句输入重复投递只产生一条事件。

        提取开关开着时在**写入前**拒绝：那条路径会自己从事件里抽候选，承诺会在
        确认之前落库，本用例无法保证「确认前零承诺」。
        """
        for name, value in (
            ("subject_id", subject_id),
            ("participant_id", participant_id),
            ("session_id", session_id),
            ("message_id", message_id),
            ("text", text),
            ("idempotency_key", idempotency_key),
        ):
            if not value.strip():
                raise ValidationError(f"{name} must not be blank")

        if self._service.config.enable_extraction:
            raise ValidationError(
                "CommitmentIntake needs the explicit-candidate write path, but "
                "PipelineConfig.enable_extraction is on: record() ignores the "
                "caller-supplied candidate and derives its own from the event, "
                "so a plan sentence would become a commitment before it is "
                "confirmed. Rebuild Core with enable_extraction=False; "
                "nothing was written."
            )

        event_id = _event_id(subject_id, participant_id, session_id, message_id, text)
        existing = self._events.get_event(event_id)
        if existing is not None:
            problem = _intake_problem(existing)
            if problem is not None:
                raise Conflict(
                    f"event id {event_id!r} is already used by another writer: {problem}"
                )
            return existing

        event = EventEnvelope(
            event_id=event_id,
            subject_id=subject_id,
            event_type=COMMITMENT_EVENT_TYPE,
            occurred_at=occurred_at,
            recorded_at=self._now(),
            source_refs=(
                SourceRef(
                    source_system="chat",
                    source_id=message_id,
                    content_hash=_sha256(text),
                    session_id=session_id,
                    message_id=message_id,
                ),
            ),
            payload={
                "text": text,
                "role": "user",
                "session_id": session_id,
                "participant_id": participant_id,
                "message_id": message_id,
                "intake": COMMITMENT_INTAKE_MARKER,
            },
        )
        self._service.record(event=event, idempotency_key=idempotency_key)
        return event

    # --- 2) 待确认候选 ----------------------------------------------------

    def propose(self, event_id: str) -> CommitmentCandidate:
        """从已落库事件推导一条待确认候选，并把它挂到进程内待确认表。

        事件必须由 :meth:`record_input` 记下，否则显式拒绝：未经本用例校验的
        来源不允许进入确认入口。
        """
        event = self._events.get_event(event_id)
        if event is None:
            raise NotFound(f"event {event_id!r} not found")
        _require_intake_event(event)
        candidate = _candidate_from(event)
        self._pending[candidate.candidate_id] = candidate
        return candidate

    # --- 3) 显式确认 ------------------------------------------------------

    def confirm(
        self, candidate_id: str, *, idempotency_key: str | None = None
    ) -> ConfirmedCommitment:
        """确认一条候选，写入带出处的 ``PROSPECTIVE`` 承诺。

        重复确认是幂等的：同一个 ``candidate_id`` 第二次确认直接返回已写入的
        记录（``already_confirmed=True``），不会再写一条。

        提取开关开着时在**写入前**拒绝：那条路径会忽略确认过的候选、改从事件
        里自己抽，承诺数量可能因此变化，所以这次确认什么都不写。
        """
        if self._service.config.enable_extraction:
            raise ValidationError(
                "confirm() needs the explicit-candidate write path, but "
                "PipelineConfig.enable_extraction is on: record() ignores the "
                "confirmed candidate and derives its own from the event, so the "
                "commitment count could change. Nothing was written; rebuild "
                "Core with enable_extraction=False and confirm again."
            )

        done = self._confirmed.get(candidate_id)
        if done is not None:
            return replace(done, already_confirmed=True)

        candidate = self._pending.get(candidate_id)
        if candidate is None:
            raise ValidationError(
                f"candidate {candidate_id!r} was not validated by CommitmentIntake; "
                "call propose() on an event recorded through record_input() first"
            )

        event = self._events.get_event(candidate.event_id)
        if event is None:
            raise NotFound(f"event {candidate.event_id!r} not found")
        _require_intake_event(event)

        record = _commitment_record(candidate, event)
        key = (
            idempotency_key
            if idempotency_key is not None
            else f"commitment-confirm:{candidate.candidate_id}"
        )
        outcome = self._service.record(memory=record, event=event, idempotency_key=key)
        if record not in outcome.kept:
            raise _not_kept(record, outcome)

        confirmed = ConfirmedCommitment(
            candidate_id=candidate.candidate_id, record=record, already_confirmed=False
        )
        self._confirmed[candidate.candidate_id] = confirmed
        return confirmed

    # --- 4) 找回 ----------------------------------------------------------

    def find_commitments(
        self, subject_id: str, query: str, *, limit: int = 10
    ) -> tuple[RecallHit, ...]:
        """按主体找回**已显式确认**的承诺，并按本单的接续规则选条。

        只有 :meth:`confirm` 写下的记录才算承诺（``metadata["confirmation"] ==
        "explicit"``）。规则抽取器写下的 ``PROSPECTIVE`` 候选没有确认标记，
        即使 kind 相同也不算承诺，一律不返回。

        顺序固定为**先过滤、再截断**：候选池截断发生在召回内部（仓库按 ``limit``
        切片），所以这一趟把扫描窗口与字符预算都放到不设上限（``_UNBOUNDED_SCAN``），
        未确认记录在这里先被滤掉，之后才由本用例截断到候选池宽度、再截断到调用方的
        ``limit``。否则未确认记录一旦占满候选池（默认 128 条），排在第 129 条的已确认
        承诺连精排都进不去，``limit=1`` 只能返回空。

        选条规则（只覆盖本单场景）：

        1. 问题点到了主题且有词面重合 → 只返回重合的那几条；
        2. 问题点到了主题但一条都对不上 → 返回空，不拿别的承诺顶答；
        3. 纯接续问题（整句只有框架词）→ 回退到最近写入的那条承诺；
        4. 其余问题 → 返回空。
        """
        if limit < 1:
            raise ValidationError("limit must be >= 1")

        hits = tuple(
            self._service.recall(
                RecallQuery(
                    subject_id=subject_id,
                    query=query,
                    limit=_UNBOUNDED_SCAN,
                    kinds=(MemoryKind.PROSPECTIVE,),
                ),
                max_chars=_UNBOUNDED_SCAN,
            )
        )
        confirmed = tuple(
            hit for hit in hits if hit.memory.metadata.get("confirmation") == "explicit"
        )
        # 过滤之后才截断到候选池宽度：未确认记录不再占用候选池名额。
        pool = max(limit, self._service.config.candidate_pool)
        candidates = confirmed[:pool]
        terms = query_terms(query)
        matched = tuple(
            hit for hit in candidates if keyword_score(hit.memory.content, terms)[1]
        )
        if matched:
            return matched[:limit]
        if not candidates or _PURE_CONTINUATION_RE.match(query) is None:
            return ()
        latest = min(
            candidates,
            key=lambda hit: (-hit.memory.created_at.timestamp(), hit.memory.record_id),
        )
        return (latest,)

    # --- internals --------------------------------------------------------

    def _now(self) -> datetime:
        if self._clock is not None:
            return self._clock.now_utc()
        return datetime.now(UTC)


# --- helpers ---------------------------------------------------------------


def _intake_problem(event: EventEnvelope) -> str | None:
    """Return why ``event`` cannot be a commitment source, or ``None`` if it can."""
    payload = event.payload
    if event.event_type != COMMITMENT_EVENT_TYPE:
        return f"event_type {event.event_type!r} is not {COMMITMENT_EVENT_TYPE!r}"
    if payload.get("intake") != COMMITMENT_INTAKE_MARKER:
        return "payload was not written by CommitmentIntake.record_input()"
    if not event.subject_id.strip():
        return "subject_id is blank"
    for key in _PAYLOAD_TEXT_KEYS:
        value = payload.get(key)
        if not isinstance(value, str) or not value.strip():
            return f"payload {key!r} is missing or blank"
    return None


def _require_intake_event(event: EventEnvelope) -> None:
    problem = _intake_problem(event) or _provenance_problem(event)
    if problem is not None:
        raise ValidationError(
            f"event {event.event_id!r} is not a validated commitment source: {problem}"
        )


def _provenance_problem(event: EventEnvelope) -> str | None:
    """Return why ``event``'s original source cannot be checked, or ``None``.

    只有录入标记不够：事件必须带原始 ``chat`` 出处，且它的 ``message_id``、
    ``session_id`` 与正文哈希都要和 payload 对得上，否则出处核不动。
    """
    payload = event.payload
    message_id = str(payload["message_id"])
    session_id = str(payload["session_id"])
    expected_hash = _sha256(str(payload["text"]))
    chat_refs = tuple(ref for ref in event.source_refs if ref.source_system == "chat")
    if not chat_refs:
        return "event carries the intake marker but no original chat SourceRef"
    for ref in chat_refs:
        if (ref.message_id, ref.session_id, ref.content_hash) == (
            message_id,
            session_id,
            expected_hash,
        ):
            return None
    first = chat_refs[0]
    mismatches: list[str] = []
    if first.message_id != message_id:
        mismatches.append(f"message_id {first.message_id!r} != payload {message_id!r}")
    if first.session_id != session_id:
        mismatches.append(f"session_id {first.session_id!r} != payload {session_id!r}")
    if first.content_hash != expected_hash:
        mismatches.append(
            f"content_hash {first.content_hash!r} != sha256 of the recorded text"
        )
    return "no chat SourceRef matches the recorded input: " + "; ".join(mismatches)


def _candidate_from(event: EventEnvelope) -> CommitmentCandidate:
    payload = event.payload
    text = str(payload["text"])
    participant_id = str(payload["participant_id"])
    return CommitmentCandidate(
        candidate_id=_candidate_id(event.event_id, event.subject_id, participant_id, text),
        subject_id=event.subject_id,
        participant_id=participant_id,
        event_id=event.event_id,
        session_id=str(payload["session_id"]),
        message_id=str(payload["message_id"]),
        text=text,
        occurred_at=event.occurred_at,
    )


def _commitment_record(candidate: CommitmentCandidate, event: EventEnvelope) -> MemoryRecord:
    """Build the confirmed commitment: original words plus a ref back to the event."""
    refs: list[SourceRef] = [
        SourceRef(
            source_system="event",
            source_id=event.event_id,
            content_hash=_sha256(candidate.text),
            session_id=candidate.session_id,
            message_id=candidate.message_id,
        )
    ]
    for ref in event.source_refs:
        if ref not in refs:
            refs.append(ref)
    metadata: dict[str, Any] = {
        "rule": "commitment_confirmed",
        "confirmation": "explicit",
        "candidate_id": candidate.candidate_id,
        "event_id": event.event_id,
        "participant_id": candidate.participant_id,
        "session_id": candidate.session_id,
        "message_id": candidate.message_id,
    }
    return MemoryRecord(
        record_id=_record_id(candidate.candidate_id),
        subject_id=candidate.subject_id,
        kind=MemoryKind.PROSPECTIVE,
        content=candidate.text,
        created_at=candidate.occurred_at,
        source_refs=tuple(refs),
        confidence=CONFIRMED_CONFIDENCE,
        metadata=metadata,
    )


def _not_kept(record: MemoryRecord, outcome: RecordOutcome) -> CyreneError:
    """Explain why the explicit candidate did not reach storage."""
    failures = tuple(
        failure
        for failure in outcome.write_failures
        if failure.memory.record_id == record.record_id
    )
    if failures:
        return StorageError(failures[0].message, retryable=failures[0].retryable)
    return ValidationError(
        "explicit commitment candidate was not written "
        f"(record_id={record.record_id!r}, "
        f"candidates={[item.record_id for item in outcome.candidates]}, "
        f"dropped={[item.record_id for item in outcome.dropped]}, "
        f"rejected_no_refs={[item.record_id for item in outcome.rejected_no_refs]}, "
        f"extraction_error={outcome.extraction_error!r}). "
        "With PipelineConfig.enable_extraction on, record() ignores the "
        "caller-supplied candidate and derives its own; this use case needs the "
        "explicit-candidate path."
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _event_id(
    subject_id: str, participant_id: str, session_id: str, message_id: str, text: str
) -> str:
    """Derive a deterministic event id so the same input maps to one event."""
    digest = _digest(
        "commitment-intake", subject_id, participant_id, session_id, message_id, text
    )
    return f"evt-{digest[:24]}"


def _candidate_id(event_id: str, subject_id: str, participant_id: str, text: str) -> str:
    digest = _digest("commitment-candidate", event_id, subject_id, participant_id, text)
    return f"cand-{digest[:24]}"


def _record_id(candidate_id: str) -> str:
    return f"mem-{_digest('commitment-record', candidate_id)[:24]}"
