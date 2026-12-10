"""回归：中文整句查询必须能打分，且候选不能被提前截断。

2026-12-05 影子实测暴露过一个组合故障：

1. 仓库按空白切词 → 一整句中文变成一个词 → 几乎不可能命中 → 分数全 0
2. 全 0 分时按 record_id 排序 → 召回结果等于「字典序前 N 条」，与问题无关
3. 仓库还按 query.limit 提前截断 → 精排只在被截断的那一小撮里挑

三个叠在一起，表现就是「Core 头三条全跑偏」。这里各钉一条测试。
"""

from __future__ import annotations

from datetime import UTC, datetime

from cyrene_mind.adapters.fakes import FakeEventRepository, FakeMemoryRepository
from cyrene_mind.domain.models import MemoryKind, MemoryRecord, RecallQuery, SourceRef
from cyrene_mind.domain.text import query_terms

SUBJECT = "100000000"
NOW = datetime(2026, 12, 5, 8, 0, tzinfo=UTC)


def _memory(record_id: str, content: str) -> MemoryRecord:
    return MemoryRecord(
        record_id=record_id,
        subject_id=SUBJECT,
        kind=MemoryKind.EPISODIC,
        content=content,
        created_at=NOW,
        confidence=0.8,
        source_refs=(
            SourceRef(source_system="l2_events", source_id=record_id),
        ),
    )


def test_chinese_sentence_is_tokenised_into_bigrams() -> None:
    """整句不能只切出一个词，否则永远匹配不到正文。"""
    terms = query_terms("派单交给agent")
    assert "派单" in terms
    assert "交给" in terms
    assert "agent" in terms


def test_chinese_query_hits_the_right_memory() -> None:
    """没有任何空格的中文长句，必须能命中相关的那条。"""
    repo = FakeMemoryRepository()
    repo.save_memory(
        _memory("m-agent", "用户决定搁置 dsh 开发安卓应用的计划，转向开发 agent-link 插件"),
        idempotency_key="k1",
    )
    repo.save_memory(
        _memory("m-led", "完成第2题流水灯烧录，板载双灯交替闪烁"),
        idempotency_key="k2",
    )

    hits = repo.recall(
        RecallQuery(subject_id=SUBJECT, query="我想把任务单交给agent去跑", limit=5)
    )

    assert hits[0].memory.record_id == "m-agent"
    assert hits[0].score > 0.0
    assert "matched" in hits[0].explanation


def test_matched_score_beats_id_order() -> None:
    """有命中时，id 字典序不许赢。"""
    repo = FakeMemoryRepository()
    repo.save_memory(_memory("a-first", "无关内容"), idempotency_key="k1")
    repo.save_memory(_memory("z-last", "派单交给 agent 处理"), idempotency_key="k2")

    hits = repo.recall(RecallQuery(subject_id=SUBJECT, query="派单交给 agent", limit=5))

    assert hits[0].memory.record_id == "z-last"


def test_repository_keeps_limit_contract() -> None:
    """仓库自身仍遵守 limit（契约不变），候选池由应用层放大。"""
    repo = FakeMemoryRepository()
    for index in range(5):
        repo.save_memory(_memory(f"m{index}", f"派单 第{index}条"), idempotency_key=f"k{index}")

    assert len(repo.recall(RecallQuery(subject_id=SUBJECT, query="派单", limit=2))) == 2
    assert len(repo.recall(RecallQuery(subject_id=SUBJECT, query="派单", limit=99))) == 5


def test_event_repository_unaffected() -> None:
    """顺手确认事件仓没有被这次改动波及。"""
    assert FakeEventRepository().get_event("nope") is None
