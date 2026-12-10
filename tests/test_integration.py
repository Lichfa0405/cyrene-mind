"""Stage 2 端到端验收：record → recall → get_profile，边界全部落在 Fake 上。

本文件不再是骨架。S2-02 的 Fake 仓库与 S2-03 的 ``MemoryApplicationService``
合入后，原先的 ``@pytest.mark.skip`` 已全部换成真断言；``pytest -q -rs`` 应当
0 skipped。断言按冻结契约 v1（``17_Core契约冻结_v1_20261203.md``）写死，实现与
契约不一致时改实现或走 Contract Owner，不要改这里的期望值。

覆盖清单：

* record → recall → get_profile 三条路径贯通；
* 空查询、超长内容、重复 ``idempotency_key``、非 UTC 时间、confidence 越界；
* 同 key 换载荷 → ``Conflict``，且不留半写；
* 缺 ``source_refs`` 的召回结果不输出（不变量第 7 条）；
* Shadow 关闭时不执行比对，且不影响旧链路；
* 补强：用只去重、不检查载荷的仓储桩单独验证 service 层的组合幂等判断
  （见 ``tests/support_repos.py``）：即使仓储不判载荷，service 也会抛
  ``Conflict``。

Shadow 的宿主边界（真实会话里只比对不落库）不在本文件断言：它依赖运行中的
AstrBot 宿主，由 ``tools/s2_rollback_check.sh`` 与 ``docs/STAGE2_ACCEPTANCE.md``
的 DoD 5 人工核对覆盖。本文件只验 Shadow Adapter 的纯逻辑边界。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from importlib import import_module
from types import ModuleType
from typing import Any

import pytest
from support_repos import DedupOnlyEventRepository, DedupOnlyMemoryRepository

from cyrene_mind.adapters.astrbot_shadow import AstrBotShadowAdapter
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    ProfileSnapshot,
    RecallHit,
    RecallQuery,
    SourceRef,
)
from cyrene_mind.errors import Conflict, NotFound, ValidationError

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
SUBJECT = "cyrene"
KEY = "idem-1"
FIRST_CONTENT = "prefers concise summaries"
SECOND_CONTENT = "prefers verbose essays"
# 200_000 字符：验证「超长内容」不进截断路径，写入与召回都不应改写正文字符串。
LONG_CONTENT = "记忆" * 100_000

SOURCE_REF = SourceRef(source_system="chat_jsonl", source_id="msg-1", message_id="msg-1")
NAIVE_TS = datetime(2026, 1, 1)  # noqa: DTZ001 - 故意给 naive，用于验证拒绝
OFFSET_TS = datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=8)))  # noqa: DTZ001 - 非 UTC 偏移


def _memory(
    *,
    record_id: str = "m-1",
    content: str = FIRST_CONTENT,
    created_at: datetime = NOW,
    confidence: float = 0.8,
    source_refs: tuple[SourceRef, ...] | None = None,
) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id=SUBJECT,
        kind=MemoryKind.SEMANTIC,
        content=content,
        created_at=created_at,
        confidence=confidence,
        source_refs=(SOURCE_REF,) if source_refs is None else source_refs,
    )


def _event(
    *,
    event_id: str = "e-1",
    occurred_at: datetime = NOW,
    recorded_at: datetime = NOW,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id,
        subject_id=SUBJECT,
        event_type="chat.message",
        occurred_at=occurred_at,
        recorded_at=recorded_at,
        source_refs=(SOURCE_REF,),
        payload={"text": "帮我把上周的结论压缩成三行"},
    )


def _profile(*, version: int = 3) -> ProfileSnapshot:
    return ProfileSnapshot(
        subject_id=SUBJECT,
        version=version,
        attributes={"tone": "concise", "language": "zh"},
        updated_at=NOW,
    )


def _astrbot_message(*, content: str = FIRST_CONTENT) -> dict[str, object]:
    """一条能映射成 EventEnvelope 的最小 AstrBot 消息。"""
    return {
        "session_id": SUBJECT,
        "sender_id": "u-1",
        "sender_name": "阿娓",
        "content": content,
        "timestamp": NOW,
        "message_type": "FriendMessage",
    }


@dataclass
class Core:
    """一次验收用到的内核三件套。"""

    service: Any
    memories: Any
    events: Any


class _RecordingRecallService:
    """只记录 recall 调用次数的替身，用来证明 shadow 关闭时不会碰 Core。"""

    def __init__(self) -> None:
        self.queries: list[RecallQuery] = []

    def recall(self, query: RecallQuery) -> tuple[RecallHit, ...]:
        self.queries.append(query)
        return ()


def _fakes() -> ModuleType:
    try:
        return import_module("cyrene_mind.adapters.fakes")
    except ImportError as exc:  # pragma: no cover - 只在 S2-02 未合入时触发
        pytest.fail(f"缺少 S2-02 的 Fake 适配器（cyrene_mind.adapters.fakes）：{exc}")


def _preset_profile(memories: Any, profile: ProfileSnapshot) -> None:
    """把 ProfileSnapshot 预置进 FakeMemoryRepository。

    S2-02 没有冻结 Fake 的内部入口，这里按常见命名探测，并在预置后回读自证。
    接口对不上时只改这一个函数，其他用例不感知；这也是本文件唯一与 S2-02
    内部实现耦合的地方（契约层只认 `MemoryRepository.get_profile`）。
    """
    for name in ("seed_profile", "set_profile", "preset_profile"):
        hook = getattr(memories, name, None)
        if callable(hook):
            hook(profile)
            break
    else:
        try:
            memories.profile = profile
        except (AttributeError, TypeError):
            pytest.fail(
                "FakeMemoryRepository 没有可识别的 ProfileSnapshot 预置入口"
                "（试过 seed_profile / set_profile / preset_profile / profile 属性）；"
                "请按 S2-02 实际 API 调整 _preset_profile()。"
            )

    if memories.get_profile(profile.subject_id) != profile:
        pytest.fail(
            "ProfileSnapshot 预置未生效：get_profile() 没有返回预置快照；"
            "请按 S2-02 实际 API 调整 _preset_profile()。"
        )


@pytest.fixture()
def core() -> Core:
    fakes = _fakes()
    try:  # S2-02 若支持构造时注入快照，这一路最省事
        memories = fakes.FakeMemoryRepository(profile=_profile())
    except TypeError:
        memories = fakes.FakeMemoryRepository()
        _preset_profile(memories, _profile())
    events = fakes.FakeEventRepository()
    service = MemoryApplicationService(memories=memories, events=events)
    return Core(service=service, memories=memories, events=events)


# --- 主路径贯通 -----------------------------------------------------------


def test_record_recall_profile_roundtrip(core: Core) -> None:
    """一条消息落成 Event + Memory 后，三条路径能串起来。"""
    memory = _memory(record_id="m-1", content="用户偏好中文简短回答")
    core.service.record(memory, _event(event_id="e-1"), idempotency_key=KEY)

    hits = core.service.recall(RecallQuery(subject_id=SUBJECT, query="简短回答", limit=5))
    assert len(hits) == 1
    hit = hits[0]
    assert hit.memory.record_id == "m-1"
    assert hit.memory.content == memory.content
    assert 0.0 <= hit.score <= 1.0
    assert hit.explanation.strip(), "explanation 必须人可读（契约 v1 §3 RecallHit）"
    # 不变量 7：召回必须带 source_refs，缺失即实现缺陷（ADR-0002 裁决一）
    assert hit.source_refs, "命中缺少 source_refs"
    assert hit.source_refs == memory.source_refs

    assert core.events.get_event("e-1") is not None, "record 必须先落 Event"

    profile = core.service.get_profile(SUBJECT)
    assert profile.subject_id == SUBJECT
    assert profile.version == 3
    assert profile.attributes["tone"] == "concise"


def test_get_profile_missing_raises_not_found(core: Core) -> None:
    """服务层把 Port 的 None 翻成 NotFound，不把 None 漏给调用方。"""
    with pytest.raises(NotFound):
        core.service.get_profile("nobody")


# --- 边界：空查询 ---------------------------------------------------------


def test_recall_on_empty_store_returns_empty_tuple(core: Core) -> None:
    """空库召回返回空元组，不是 None，也不抛错。"""
    assert core.service.recall(RecallQuery(subject_id=SUBJECT, query="任何东西")) == ()


def test_recall_with_blank_query_does_not_raise(core: Core) -> None:
    """空 query 字符串：契约没禁止，匹配策略归 S2-03，但不得崩、不得返回 None。"""
    core.service.record(_memory(), _event(), idempotency_key=KEY)
    hits = core.service.recall(RecallQuery(subject_id=SUBJECT, query=""))
    assert isinstance(hits, tuple)


# --- 边界：超长内容 -------------------------------------------------------


def test_long_content_roundtrip_is_not_truncated(core: Core) -> None:
    """20 万字符正文原样入库、原样召回，不在 Core 里被截断。"""
    core.service.record(
        _memory(record_id="m-long", content=LONG_CONTENT),
        _event(event_id="e-long"),
        idempotency_key="idem-long",
    )
    hits = core.service.recall(RecallQuery(subject_id=SUBJECT, query="记忆", limit=5))
    assert [hit.memory.record_id for hit in hits] == ["m-long"]
    assert len(hits[0].memory.content) == len(LONG_CONTENT)
    assert hits[0].memory.content == LONG_CONTENT


# --- 边界：幂等 -----------------------------------------------------------


def test_repeated_idempotency_key_is_idempotent(core: Core) -> None:
    """同 key 同载荷重复提交 = 无副作用（不变量 8）。"""
    memory, event = _memory(), _event()
    core.service.record(memory, event, idempotency_key="idem-dup")
    core.service.record(memory, event, idempotency_key="idem-dup")

    hits = core.service.recall(RecallQuery(subject_id=SUBJECT, query="concise"))
    assert [hit.memory.record_id for hit in hits] == ["m-1"], "重复提交不应产生第二条记忆"


def test_same_key_with_different_payload_raises_conflict(core: Core) -> None:
    """同 key 换载荷抛 Conflict，且不允许一边去重一边补写（STAGE2_PLAN §4.4 决策 2）。"""
    core.service.record(
        _memory(content=FIRST_CONTENT), _event(event_id="e-1"), idempotency_key="idem-conflict"
    )

    with pytest.raises(Conflict):
        core.service.record(
            _memory(record_id="m-2", content=SECOND_CONTENT),
            _event(event_id="e-2"),
            idempotency_key="idem-conflict",
        )

    hits = core.service.recall(RecallQuery(subject_id=SUBJECT, query="prefers"))
    assert [hit.memory.content for hit in hits] == [FIRST_CONTENT], "冲突后不得留下第二份载荷"
    # key 没有被烧掉：原载荷重试仍应幂等通过
    core.service.record(
        _memory(content=FIRST_CONTENT), _event(event_id="e-1"), idempotency_key="idem-conflict"
    )
    assert len(core.service.recall(RecallQuery(subject_id=SUBJECT, query="prefers"))) == 1


# --- 边界：时间必须 UTC ---------------------------------------------------


@pytest.mark.parametrize(
    "created_at",
    [pytest.param(NAIVE_TS, id="naive"), pytest.param(OFFSET_TS, id="utc+8")],
)
def test_non_utc_memory_timestamp_rejected(core: Core, created_at: datetime) -> None:
    """非 UTC 时间在 DTO 层就被拒（决策 1：校验归 DTO，不靠服务层二次翻译）。"""
    with pytest.raises(ValidationError):
        core.service.record(_memory(created_at=created_at), _event(), idempotency_key=KEY)
    assert core.service.recall(RecallQuery(subject_id=SUBJECT, query="concise")) == ()


@pytest.mark.parametrize(
    "recorded_at",
    [pytest.param(NAIVE_TS, id="naive"), pytest.param(OFFSET_TS, id="utc+8")],
)
def test_non_utc_event_timestamp_rejected(core: Core, recorded_at: datetime) -> None:
    """Event 的两个时间戳同样必须 UTC；离线补录不得伪造发生时间。"""
    with pytest.raises(ValidationError):
        core.service.record(_memory(), _event(recorded_at=recorded_at), idempotency_key=KEY)
    assert core.service.recall(RecallQuery(subject_id=SUBJECT, query="concise")) == ()


# --- 边界：confidence -----------------------------------------------------


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_confidence_out_of_range_rejected(core: Core, confidence: float) -> None:
    with pytest.raises(ValidationError):
        core.service.record(_memory(confidence=confidence), _event(), idempotency_key=KEY)
    assert core.service.recall(RecallQuery(subject_id=SUBJECT, query="concise")) == ()


def test_confidence_bounds_are_inclusive(core: Core) -> None:
    """0.0 与 1.0 是合法值，边界不许写成开区间。"""
    core.service.record(
        _memory(record_id="m-0", confidence=0.0), _event(event_id="e-0"), idempotency_key="idem-a"
    )
    core.service.record(
        _memory(record_id="m-1", confidence=1.0), _event(event_id="e-1"), idempotency_key="idem-b"
    )
    hits = core.service.recall(RecallQuery(subject_id=SUBJECT, query="concise", limit=10))
    assert {hit.memory.record_id for hit in hits} == {"m-0", "m-1"}


# --- 不变量 7：缺 source_refs 的召回结果不输出 -----------------------------


def test_recall_hit_without_source_refs_is_not_output(core: Core) -> None:
    """Shadow 比对时，缺 source_refs 的命中被丢弃且计数（ADR-0002 裁决一）。"""
    core.service.record(
        _memory(record_id="m-ref", content="concise summaries from chat"),
        _event(event_id="e-ref"),
        idempotency_key="k-ref",
    )
    core.service.record(
        _memory(
            record_id="m-noref",
            content="concise summaries with no source",
            source_refs=(),
        ),
        _event(event_id="e-noref"),
        idempotency_key="k-noref",
    )
    adapter = AstrBotShadowAdapter(core.service, enabled=True)

    diff = adapter.compare(_astrbot_message(content="concise summaries"), ["legacy answer"])

    assert diff is not None
    assert diff.shadow == ("concise summaries from chat",), "只有带 source_refs 的命中能输出"
    assert diff.dropped_missing_source_refs == 1
    assert adapter.failure_counts() == {"total": 0}


# --- Shadow 关闭：不比对、不影响旧链路 ------------------------------------


def test_shadow_disabled_does_not_compare_or_touch_legacy() -> None:
    """默认关闭时 compare() 直接返回 None，不调用 Core，也不改动旧候选。"""
    stub = _RecordingRecallService()
    adapter = AstrBotShadowAdapter(stub)  # 不传 enabled，默认即关闭
    legacy = ["legacy answer"]

    assert adapter.enabled is False
    assert adapter.compare(_astrbot_message(), legacy) is None
    assert stub.queries == [], "shadow 关闭时不得调用 Core recall"
    assert legacy == ["legacy answer"], "shadow 不得改写旧链路的候选"
    assert adapter.failure_counts() == {"total": 0}


# --- 补强：service 层组合幂等判断 -----------------------------------------


def test_service_detects_conflict_without_store_support() -> None:
    """补强：即使仓储不检查载荷，service 自己也会拦下同 key 换载荷。

    使用 ``tests/support_repos.py`` 的仓储桩：只按 key 去重、从不检查载荷。
    第二次提交用同一个 ``idempotency_key``、不同的 Memory 载荷；仓储会静默
    忽略，但 ``MemoryApplicationService`` 在写入前就比对已绑定的载荷，抛
    ``Conflict``，第二份载荷不会落库。

    这证明「同 key 换载荷 → Conflict」不再依赖 Repository 的语义，而是 service
    层独立的组合幂等判断（S3-00 补上了 S2-05b 记录的缺口）。
    """
    service = MemoryApplicationService(
        memories=DedupOnlyMemoryRepository(),
        events=DedupOnlyEventRepository(),
    )
    first = _memory(record_id="m-1", content=FIRST_CONTENT)
    second = _memory(record_id="m-2", content=SECOND_CONTENT)
    event = _event(event_id="e-1")

    service.record(first, event, idempotency_key="idem-stub")
    with pytest.raises(Conflict):
        service.record(second, event, idempotency_key="idem-stub")

    hits = service.recall(RecallQuery(subject_id=SUBJECT, query="", limit=10))
    assert [hit.memory.record_id for hit in hits] == ["m-1"]
    assert hits[0].memory.content == FIRST_CONTENT
