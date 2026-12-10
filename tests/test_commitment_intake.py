"""Issue #42 定向用例：从会话输入到可跨会话恢复的已确认承诺。

闭环：会话 A 记一句新输入 → 形成待确认候选 → 昔涟显式确认后写入带出处的承诺
→ 重开 Core 后会话 B 找回承诺与原出处。重复投递、重复确认、普通闲聊与主体隔离
都在这里验收。

写路径选的是**显式候选**那条：``enable_extraction`` 关闭时 ``record()`` 才会
采用调用方给出的承诺候选；打开时它会被提取器结果取代，连录入阶段都会自己抽
出承诺。所以打开提取开关时本用例在**写入前**就拒绝：录入入口
（``test_extraction_switch_...``）与确认入口
（``test_confirmation_is_rejected_before_writing_...``）都拒绝，且什么都不写。
召回路径打开 ranking + gate，走真实 SQLite 临时库；多条承诺的选条规则见
``test_two_commitments_...`` 与 ``test_topical_question_without_a_match_...``，
出处核对见 ``test_events_without_a_checkable_...``。

找回接口只认**显式确认过**的承诺：规则抽取落库的未确认 ``PROSPECTIVE`` 既不返回，
也挤不掉已确认承诺（``test_unconfirmed_record_cannot_crowd_out_...``、
``test_only_unconfirmed_records_return_nothing``），占满整个候选池也藏不住它
（``test_unconfirmed_records_filling_the_candidate_pool_...``）。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cyrene_mind.application.commitment import COMMITMENT_INTAKE_MARKER, CommitmentIntake
from cyrene_mind.application.extraction import MemoryExtractor
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.domain.models import EventEnvelope, MemoryKind, RecallQuery, SourceRef
from cyrene_mind.errors import NotFound, ValidationError
from cyrene_mind.runtime.composition import FixedClock, Runtime, build_runtime, full_pipeline

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
SUBJECT = "cyrene"
OTHER_SUBJECT = "someone-else"
PARTICIPANT = "user-42"
SESSION_A = "sess-a"
SESSION_B = "sess-b"
MESSAGE_A = "msg-a-1"
INPUT_TEXT = "下次我们继续核对导入结果"
SESSION_B_QUERY = "上次答应接着做什么？"
CHITCHAT_TEXT = "今天天气不错，随便聊聊"
EXTRACTION_TEXT = "我计划明天核对导入结果"
SECOND_TEXT = "下周我们复盘导出报表"
BACKUP_TEXT = "下次我们继续核对备份清单"
TOPIC_QUERY = "上次答应接着核对什么？"
UNRELATED_QUERY = "今天午饭吃什么？"
BICYCLE_QUERY = "上次答应修理自行车吗？"

CROWDING_TEXT = "我计划明天接着核对备份清单{:03d}"
"""挤占候选池的未确认记录正文：带计划时间词（会被抽成 PROSPECTIVE），并且与
``SESSION_B_QUERY`` 有词面重合，所以在仓库排序里分数高于已确认承诺。"""

#: 本单实际选定的路径：写路径保持关闭（显式候选被采纳），召回打开精排与出处闸门。
SELECTED_CONFIG = PipelineConfig(enable_ranking=True, enable_gate=True)


def _open_core(
    db_path: Path, *, config: PipelineConfig | None = None
) -> tuple[Runtime, CommitmentIntake]:
    runtime = build_runtime(
        db_path,
        config if config is not None else SELECTED_CONFIG,
        clock=FixedClock(NOW),
    )
    intake = CommitmentIntake(runtime.service, runtime.store, clock=FixedClock(NOW))
    return runtime, intake


def _record_session_a(
    intake: CommitmentIntake,
    *,
    text: str = INPUT_TEXT,
    message_id: str = MESSAGE_A,
    session_id: str = SESSION_A,
    idempotency_key: str = "session-a:1",
) -> EventEnvelope:
    return intake.record_input(
        subject_id=SUBJECT,
        participant_id=PARTICIPANT,
        session_id=session_id,
        message_id=message_id,
        text=text,
        occurred_at=NOW,
        idempotency_key=idempotency_key,
    )


def _record_unconfirmed_plan(
    db_path: Path, *, event_id: str, text: str, occurred_at: datetime
) -> str:
    """用提取全开的 Core 落一条**未经确认**的规则抽取 PROSPECTIVE，返回其 record_id。

    这是宿主同时开提取管线时会出现的记录：有 ``kind``、有出处，但没有
    ``confirmation`` 标记，谁也没确认过它。
    """
    with build_runtime(db_path, full_pipeline(), clock=FixedClock(NOW)) as runtime:
        outcome = runtime.service.record(
            event=EventEnvelope(
                event_id=event_id,
                subject_id=SUBJECT,
                event_type="chat.message",
                occurred_at=occurred_at,
                recorded_at=NOW,
                source_refs=(
                    SourceRef(
                        "chat",
                        f"msg-{event_id}",
                        session_id=SESSION_A,
                        message_id=f"msg-{event_id}",
                    ),
                ),
                payload={"text": text, "role": "user", "session_id": SESSION_A},
            ),
            idempotency_key=f"unconfirmed:{event_id}",
        )
        prospective = tuple(
            record for record in outcome.kept if record.kind is MemoryKind.PROSPECTIVE
        )
        assert len(prospective) == 1
        assert prospective[0].metadata.get("confirmation") is None
        return prospective[0].record_id


def _record_unconfirmed_plans(db_path: Path, *, count: int) -> tuple[str, ...]:
    """用提取全开的 Core 落 ``count`` 条未经确认的规则抽取 PROSPECTIVE。

    宿主同时开提取管线时，这种记录会成批出现：它们有 ``kind``、有出处，但没有
    ``confirmation`` 标记，谁也没确认过。返回它们的 record_id。
    """
    record_ids: list[str] = []
    with build_runtime(db_path, full_pipeline(), clock=FixedClock(NOW)) as runtime:
        for index in range(count):
            event_id = f"evt-unconfirmed-{index:03d}"
            outcome = runtime.service.record(
                event=EventEnvelope(
                    event_id=event_id,
                    subject_id=SUBJECT,
                    event_type="chat.message",
                    occurred_at=NOW + timedelta(minutes=index),
                    recorded_at=NOW,
                    source_refs=(
                        SourceRef(
                            "chat",
                            f"msg-{event_id}",
                            session_id=SESSION_A,
                            message_id=f"msg-{event_id}",
                        ),
                    ),
                    payload={
                        "text": CROWDING_TEXT.format(index),
                        "role": "user",
                        "session_id": SESSION_A,
                    },
                ),
                idempotency_key=f"unconfirmed:{event_id}",
            )
            prospective = tuple(
                record for record in outcome.kept if record.kind is MemoryKind.PROSPECTIVE
            )
            assert len(prospective) == 1
            assert prospective[0].metadata.get("confirmation") is None
            record_ids.append(prospective[0].record_id)
    return tuple(record_ids)


def test_session_a_input_keeps_original_words_and_trusted_subjects(tmp_path: Path) -> None:
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        event = _record_session_a(intake)
        stored = runtime.store.get_event(event.event_id)

        assert stored is not None
        assert stored.event_id == event.event_id
        assert stored.subject_id == SUBJECT
        assert stored.occurred_at == NOW
        assert stored.payload["text"] == INPUT_TEXT
        assert stored.payload["role"] == "user"
        assert stored.payload["session_id"] == SESSION_A
        assert stored.payload["participant_id"] == PARTICIPANT
        assert stored.payload["message_id"] == MESSAGE_A
        assert stored.payload["intake"] == COMMITMENT_INTAKE_MARKER
        # 两个主体都来自调用参数，消息正文里并不包含它们。
        assert SUBJECT not in INPUT_TEXT
        assert PARTICIPANT not in INPUT_TEXT

        ref = stored.source_refs[0]
        assert ref.source_system == "chat"
        assert ref.source_id == MESSAGE_A
        assert ref.session_id == SESSION_A
        assert ref.message_id == MESSAGE_A
        assert ref.content_hash == hashlib.sha256(INPUT_TEXT.encode("utf-8")).hexdigest()

        assert runtime.store.count_events() == 1
        assert runtime.store.count_memories() == 0
    finally:
        runtime.close()


def test_pending_candidate_is_invisible_until_confirmed(tmp_path: Path) -> None:
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        event = _record_session_a(intake)
        candidate = intake.propose(event.event_id)

        assert candidate.event_id == event.event_id
        assert candidate.subject_id == SUBJECT
        assert candidate.participant_id == PARTICIPANT
        assert candidate.session_id == SESSION_A
        assert candidate.message_id == MESSAGE_A
        assert candidate.text == INPUT_TEXT

        # 规则提取器对这句话一个候选都不给：承诺只能来自显式确认。
        assert MemoryExtractor().extract(event) == ()
        # 确认前按昔涟主体查不到任何有效承诺。
        assert intake.find_commitments(SUBJECT, SESSION_B_QUERY) == ()
        assert runtime.store.count_memories() == 0
    finally:
        runtime.close()


def test_confirmation_writes_one_prospective_record_with_provenance(tmp_path: Path) -> None:
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        event = _record_session_a(intake)
        candidate = intake.propose(event.event_id)
        confirmed = intake.confirm(candidate.candidate_id)

        assert confirmed.already_confirmed is False
        record = confirmed.record
        assert record.kind is MemoryKind.PROSPECTIVE
        assert record.subject_id == SUBJECT
        assert record.content == INPUT_TEXT
        assert record.metadata["participant_id"] == PARTICIPANT
        assert record.metadata["event_id"] == event.event_id
        assert record.metadata["session_id"] == SESSION_A
        assert record.metadata["confirmation"] == "explicit"

        origin_ref = record.source_refs[0]
        assert origin_ref.source_system == "event"
        assert origin_ref.source_id == event.event_id
        assert origin_ref.session_id == SESSION_A
        assert origin_ref.message_id == MESSAGE_A
        origin = runtime.store.get_event(origin_ref.source_id)
        assert origin is not None
        assert origin.payload["text"] == INPUT_TEXT
        assert origin.payload["participant_id"] == PARTICIPANT

        hits = intake.find_commitments(SUBJECT, SESSION_B_QUERY)
        assert [hit.memory.record_id for hit in hits] == [record.record_id]
        assert runtime.store.count_memories() == 1

        # 主体隔离：换一个主体查不到这条承诺。
        assert intake.find_commitments(OTHER_SUBJECT, SESSION_B_QUERY) == ()
    finally:
        runtime.close()


def test_reopened_core_finds_the_commitment_and_its_origin_in_session_b(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "core.db"
    runtime, intake = _open_core(db_path)
    event = _record_session_a(intake)
    candidate = intake.propose(event.event_id)
    confirmed = intake.confirm(candidate.candidate_id)
    runtime.close()

    reopened, session_b = _open_core(db_path)
    try:
        hits = session_b.find_commitments(SUBJECT, SESSION_B_QUERY)
        assert len(hits) == 1
        hit = hits[0]
        assert hit.memory.record_id == confirmed.record.record_id
        assert hit.memory.kind is MemoryKind.PROSPECTIVE
        assert hit.memory.content == INPUT_TEXT
        assert hit.source_refs

        origin = reopened.store.get_event(hit.source_refs[0].source_id)
        assert origin is not None
        assert origin.subject_id == SUBJECT
        assert origin.payload["text"] == INPUT_TEXT
        assert origin.payload["session_id"] == SESSION_A
        assert origin.payload["participant_id"] == PARTICIPANT
        assert origin.payload["message_id"] == MESSAGE_A

        assert reopened.store.count_events() == 1
        assert reopened.store.count_memories() == 1
    finally:
        reopened.close()


def test_sources_not_validated_by_this_use_case_are_rejected(tmp_path: Path) -> None:
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        with pytest.raises(NotFound):
            intake.propose("evt-missing")

        # 同一个事件类型、同样的话，但不由本用例记录：没有 intake 标记。
        foreign = EventEnvelope(
            event_id="evt-foreign",
            subject_id=SUBJECT,
            event_type="chat.message",
            occurred_at=NOW,
            recorded_at=NOW,
            source_refs=(SourceRef("chat", "msg-foreign", session_id=SESSION_A),),
            payload={
                "text": INPUT_TEXT,
                "role": "user",
                "session_id": SESSION_A,
                "participant_id": PARTICIPANT,
                "message_id": "msg-foreign",
            },
        )
        runtime.store.append_event(foreign, idempotency_key="foreign:1")

        with pytest.raises(ValidationError):
            intake.propose(foreign.event_id)
        with pytest.raises(ValidationError):
            intake.confirm("cand-never-proposed")

        assert runtime.store.count_memories() == 0
    finally:
        runtime.close()


def test_duplicate_delivery_and_duplicate_confirmation_converge(tmp_path: Path) -> None:
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        first = _record_session_a(intake)
        redelivered = _record_session_a(intake, idempotency_key="session-a:1-redelivery")
        assert redelivered.event_id == first.event_id

        assert (
            intake.propose(first.event_id).candidate_id
            == intake.propose(redelivered.event_id).candidate_id
        )
        candidate = intake.propose(first.event_id)

        once = intake.confirm(candidate.candidate_id)
        twice = intake.confirm(candidate.candidate_id)
        assert once.already_confirmed is False
        assert twice.already_confirmed is True
        assert twice.record.record_id == once.record.record_id

        # 换一个键重放同一次写入：存储层按 record_id 收敛，不会多写一条。
        event = runtime.store.get_event(first.event_id)
        assert event is not None
        runtime.service.record(
            memory=once.record, event=event, idempotency_key="replay:other-key"
        )

        assert runtime.store.count_events() == 1
        assert runtime.store.count_memories() == 1
        assert len(intake.find_commitments(SUBJECT, SESSION_B_QUERY)) == 1
    finally:
        runtime.close()


def test_duplicate_delivery_from_a_later_clock_still_yields_one_event(
    tmp_path: Path,
) -> None:
    """重放时 recorded_at 会变，所以重复投递必须先回查而不是再写一次。"""
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        first = _record_session_a(intake)
        later = CommitmentIntake(
            runtime.service,
            runtime.store,
            clock=FixedClock(NOW + timedelta(hours=1)),
        )
        again = _record_session_a(later, idempotency_key="session-a:1-later")

        assert again.event_id == first.event_id
        assert runtime.store.count_events() == 1
    finally:
        runtime.close()


def test_chitchat_is_recorded_as_an_event_but_yields_no_commitment(tmp_path: Path) -> None:
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        event = _record_session_a(
            intake, text=CHITCHAT_TEXT, message_id="msg-a-2", idempotency_key="session-a:2"
        )

        assert runtime.store.get_event(event.event_id) is not None
        assert MemoryExtractor().extract(event) == ()
        # 没有人确认，闲聊就只是事件，不产生任何有效承诺。
        assert intake.find_commitments(SUBJECT, SESSION_B_QUERY) == ()
        assert runtime.store.count_events() == 1
        assert runtime.store.count_memories() == 0
    finally:
        runtime.close()


def test_extraction_switch_is_rejected_before_writing_anything(tmp_path: Path) -> None:
    """提取开关打开时，一句计划会在确认前就变成有效承诺，所以写入前拒绝。"""
    runtime, intake = _open_core(tmp_path / "core.db", config=full_pipeline())
    try:
        probe = EventEnvelope(
            event_id="evt-probe",
            subject_id=SUBJECT,
            event_type="chat.message",
            occurred_at=NOW,
            recorded_at=NOW,
            source_refs=(
                SourceRef("chat", "msg-a-3", session_id=SESSION_A, message_id="msg-a-3"),
            ),
            payload={"text": EXTRACTION_TEXT, "role": "user"},
        )
        # 规则提取器确实会把这句抽成 PROSPECTIVE：放行就等于没确认先有承诺。
        assert [record.kind for record in MemoryExtractor().extract(probe)] == [
            MemoryKind.PROSPECTIVE
        ]

        with pytest.raises(ValidationError) as excinfo:
            _record_session_a(
                intake,
                text=EXTRACTION_TEXT,
                message_id="msg-a-3",
                idempotency_key="session-a:3",
            )
        assert "enable_extraction" in str(excinfo.value)

        # 拒绝发生在写入之前：事件零、承诺零。
        assert runtime.store.count_events() == 0
        assert runtime.store.count_memories() == 0
        assert intake.find_commitments(SUBJECT, SESSION_B_QUERY) == ()
    finally:
        runtime.close()


def test_confirmation_is_rejected_before_writing_when_extraction_is_on(
    tmp_path: Path,
) -> None:
    """关闭提取时录入，重开 Core 并开启提取后确认：写入前拒绝，承诺数量不变。"""
    db_path = tmp_path / "core.db"
    recorder, recorder_intake = _open_core(db_path)
    event = _record_session_a(recorder_intake)
    recorder.close()

    runtime, intake = _open_core(db_path, config=full_pipeline())
    try:
        candidate = intake.propose(event.event_id)
        before = (runtime.store.count_events(), runtime.store.count_memories())

        with pytest.raises(ValidationError) as excinfo:
            intake.confirm(candidate.candidate_id)
        assert "enable_extraction" in str(excinfo.value)

        # 拒绝发生在写入之前：事件数与承诺数都没动。
        assert before == (1, 0)
        assert (runtime.store.count_events(), runtime.store.count_memories()) == before
    finally:
        runtime.close()


def test_topical_question_without_a_match_returns_nothing(tmp_path: Path) -> None:
    """点了主题但没有一条对得上就回空，不拿备份清单那条来顶答。"""
    db_path = tmp_path / "core.db"
    runtime, intake = _open_core(db_path)
    event = _record_session_a(
        intake, text=BACKUP_TEXT, message_id="msg-a-2", idempotency_key="session-a:2"
    )
    intake.confirm(intake.propose(event.event_id).candidate_id)
    runtime.close()

    reopened, session_b = _open_core(db_path)
    try:
        assert reopened.store.count_memories() == 1

        # 明确点了主题（修理自行车），没有一条承诺对得上：回空。
        assert session_b.find_commitments(SUBJECT, BICYCLE_QUERY) == ()
        # 纯续问（整句只有框架词）沿用回退规则：回最近写入的那条。
        assert [
            hit.memory.content
            for hit in session_b.find_commitments(SUBJECT, SESSION_B_QUERY)
        ] == [BACKUP_TEXT]
    finally:
        reopened.close()


def test_unconfirmed_record_cannot_crowd_out_the_confirmed_commitment(
    tmp_path: Path,
) -> None:
    """未确认记录排第一、已确认记录排第二时，limit=1 仍要找回已确认那条。"""
    db_path = tmp_path / "core.db"
    runtime, intake = _open_core(db_path)
    event = _record_session_a(intake)
    confirmed = intake.confirm(intake.propose(event.event_id).candidate_id)
    runtime.close()

    # 同库再落一条未经确认的规则抽取 PROSPECTIVE，原话发生时间更晚 → 召回排第一。
    unconfirmed_id = _record_unconfirmed_plan(
        db_path,
        event_id="evt-unconfirmed",
        text=EXTRACTION_TEXT,
        occurred_at=NOW + timedelta(days=1),
    )

    reopened, session_b = _open_core(db_path)
    try:
        # 前置条件：召回自己按 limit=1 截断时，排在第一的正是那条未确认记录。
        raw = reopened.service.recall(
            RecallQuery(
                subject_id=SUBJECT,
                query=SESSION_B_QUERY,
                limit=1,
                kinds=(MemoryKind.PROSPECTIVE,),
            )
        )
        assert [hit.memory.record_id for hit in raw] == [unconfirmed_id]

        # 先过滤、再截断：limit=1 拿到的仍是那条已确认承诺。
        hits = session_b.find_commitments(SUBJECT, SESSION_B_QUERY, limit=1)
        assert [hit.memory.record_id for hit in hits] == [confirmed.record.record_id]
        assert hits[0].memory.content == INPUT_TEXT
        assert hits[0].memory.metadata["confirmation"] == "explicit"

        # 保住已有行为：重启后出处仍能回查；无关主题与另一主体照旧查不到。
        origin = reopened.store.get_event(hits[0].source_refs[0].source_id)
        assert origin is not None
        assert origin.payload["text"] == INPUT_TEXT
        assert session_b.find_commitments(SUBJECT, UNRELATED_QUERY) == ()
        assert session_b.find_commitments(OTHER_SUBJECT, SESSION_B_QUERY) == ()
    finally:
        reopened.close()


def test_only_unconfirmed_records_return_nothing(tmp_path: Path) -> None:
    """库里只有规则抽取的未确认 PROSPECTIVE 时，找回接口一律回空。"""
    db_path = tmp_path / "core.db"
    _record_unconfirmed_plan(
        db_path, event_id="evt-unconfirmed", text=EXTRACTION_TEXT, occurred_at=NOW
    )

    runtime, intake = _open_core(db_path)
    try:
        assert runtime.store.count_memories() >= 1

        # 点了主题、词面也重合，但没有确认标记就不算承诺。
        assert intake.find_commitments(SUBJECT, "核对导入结果") == ()
        # 纯接续问题的回退规则也只在已确认记录里回退。
        assert intake.find_commitments(SUBJECT, SESSION_B_QUERY) == ()
    finally:
        runtime.close()


def test_unconfirmed_records_filling_the_candidate_pool_cannot_hide_the_commitment(
    tmp_path: Path,
) -> None:
    """未确认记录塞满整个候选池（已确认承诺排第 129）时，limit=1 仍要找回它。"""
    db_path = tmp_path / "core.db"
    pool = PipelineConfig().candidate_pool
    runtime, intake = _open_core(db_path)
    event = _record_session_a(intake)
    confirmed = intake.confirm(intake.propose(event.event_id).candidate_id)
    runtime.close()

    unconfirmed_ids = _record_unconfirmed_plans(db_path, count=pool)

    reopened, session_b = _open_core(db_path)
    try:
        # 前置条件一：候选池宽度内全是未确认记录，一条已确认的都没有。
        pooled = reopened.store.recall(
            RecallQuery(
                subject_id=SUBJECT,
                query=SESSION_B_QUERY,
                limit=pool,
                kinds=(MemoryKind.PROSPECTIVE,),
            )
        )
        assert len(pooled) == pool
        assert {hit.memory.record_id for hit in pooled} == set(unconfirmed_ids)
        assert all(hit.memory.metadata.get("confirmation") is None for hit in pooled)

        # 前置条件二：窗口放宽到 pool+1，已确认承诺正好排在第 129 位。
        wider = reopened.store.recall(
            RecallQuery(
                subject_id=SUBJECT,
                query=SESSION_B_QUERY,
                limit=pool + 1,
                kinds=(MemoryKind.PROSPECTIVE,),
            )
        )
        assert [hit.memory.record_id for hit in wider][pool] == confirmed.record.record_id

        # 漏召成因：召回按候选池宽度取回时，已确认承诺已经不在候选里。
        through_service = reopened.service.recall(
            RecallQuery(
                subject_id=SUBJECT,
                query=SESSION_B_QUERY,
                limit=pool,
                kinds=(MemoryKind.PROSPECTIVE,),
            )
        )
        assert confirmed.record.record_id not in {
            hit.memory.record_id for hit in through_service
        }

        # 候选池截断前先排除未确认记录：limit=1 也找得回那条已确认承诺。
        hits = session_b.find_commitments(SUBJECT, SESSION_B_QUERY, limit=1)
        assert [hit.memory.record_id for hit in hits] == [confirmed.record.record_id]
        assert hits[0].memory.content == INPUT_TEXT
        assert hits[0].memory.metadata["confirmation"] == "explicit"

        # 保住已有行为：出处仍能回查；无关主题与另一主体照旧查不到。
        origin = reopened.store.get_event(hits[0].source_refs[0].source_id)
        assert origin is not None
        assert origin.payload["text"] == INPUT_TEXT
        assert session_b.find_commitments(SUBJECT, UNRELATED_QUERY) == ()
        assert session_b.find_commitments(OTHER_SUBJECT, SESSION_B_QUERY) == ()
    finally:
        reopened.close()


def test_two_commitments_pick_the_right_one_after_reopen(tmp_path: Path) -> None:
    """同一主体两条承诺：接续问题选对那条，无关问题回空。"""
    db_path = tmp_path / "core.db"
    runtime, intake = _open_core(db_path)
    earlier = _record_session_a(intake)
    later = intake.record_input(
        subject_id=SUBJECT,
        participant_id=PARTICIPANT,
        session_id=SESSION_A,
        message_id="msg-a-2",
        text=SECOND_TEXT,
        occurred_at=NOW + timedelta(days=1),
        idempotency_key="session-a:2",
    )
    for event in (earlier, later):
        intake.confirm(intake.propose(event.event_id).candidate_id)
    runtime.close()

    reopened, session_b = _open_core(db_path)
    try:
        assert reopened.store.count_memories() == 2

        # 纯接续问题：回最近一次确认的那条。
        assert [
            hit.memory.content
            for hit in session_b.find_commitments(SUBJECT, SESSION_B_QUERY)
        ] == [SECOND_TEXT]
        # 点了主题的接续问题：只回词面重合的那条。
        assert [
            hit.memory.content for hit in session_b.find_commitments(SUBJECT, TOPIC_QUERY)
        ] == [INPUT_TEXT]
        # 无关问题：空，不拿无关承诺凑数。
        assert session_b.find_commitments(SUBJECT, UNRELATED_QUERY) == ()
        # 主体隔离照旧。
        assert session_b.find_commitments(OTHER_SUBJECT, SESSION_B_QUERY) == ()
    finally:
        reopened.close()


def test_events_without_a_checkable_original_source_ref_are_rejected(
    tmp_path: Path,
) -> None:
    """只有录入标记不够：原始 chat 出处缺失或对不上，一律拒绝。"""
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        recorded = _record_session_a(intake)
        assert intake.propose(recorded.event_id).text == INPUT_TEXT

        digest = hashlib.sha256(INPUT_TEXT.encode("utf-8")).hexdigest()
        payload = {
            "text": INPUT_TEXT,
            "role": "user",
            "session_id": SESSION_A,
            "participant_id": PARTICIPANT,
            "message_id": MESSAGE_A,
            "intake": COMMITMENT_INTAKE_MARKER,
        }
        cases: dict[str, tuple[SourceRef, ...]] = {
            "no-refs": (),
            "wrong-message": (
                SourceRef(
                    "chat",
                    "msg-other",
                    content_hash=digest,
                    session_id=SESSION_A,
                    message_id="msg-other",
                ),
            ),
            "wrong-session": (
                SourceRef(
                    "chat",
                    MESSAGE_A,
                    content_hash=digest,
                    session_id="sess-other",
                    message_id=MESSAGE_A,
                ),
            ),
            "wrong-hash": (
                SourceRef(
                    "chat",
                    MESSAGE_A,
                    content_hash="0" * 64,
                    session_id=SESSION_A,
                    message_id=MESSAGE_A,
                ),
            ),
        }
        expected = {
            "no-refs": "SourceRef",
            "wrong-message": "message_id",
            "wrong-session": "session_id",
            "wrong-hash": "content_hash",
        }

        for name, refs in cases.items():
            event = EventEnvelope(
                event_id=f"evt-{name}",
                subject_id=SUBJECT,
                event_type="chat.message",
                occurred_at=NOW,
                recorded_at=NOW,
                source_refs=refs,
                payload=dict(payload),
            )
            runtime.store.append_event(event, idempotency_key=f"tampered:{name}")

            with pytest.raises(ValidationError) as excinfo:
                intake.propose(event.event_id)
            assert expected[name] in str(excinfo.value)

        assert runtime.store.count_memories() == 0
    finally:
        runtime.close()


def test_record_replay_with_the_same_key_is_a_no_op(tmp_path: Path) -> None:
    """冻结契约：同一个键重放同一份载荷无副作用。"""
    runtime, intake = _open_core(tmp_path / "core.db")
    try:
        event = _record_session_a(intake)
        outcome = runtime.service.record(event=event, idempotency_key="session-a:1")

        assert outcome.candidates == ()
        assert outcome.kept == ()
        assert runtime.store.count_events() == 1
    finally:
        runtime.close()
