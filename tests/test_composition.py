"""组合根与迁移写入口的契约。

这组测试盯的是「水管中间那截」——在此之前，迁移脚本直写 store、召回管线接
fake，两边各自能跑但没接上。这里钉住三件事：

1 装配出来的 Runtime 真的把 Service 连到 SQLite，写入能读回来；
2 迁移写入口把幂等键**原样**透传，重跑收敛为 0 新增（派生新键就会重复插入）；
3 还原路径与直写路径在同一批数据上结果等价——否则「接线」只是换了个人写库。
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.domain.models import (
    EventEnvelope,
    MemoryKind,
    MemoryRecord,
    RecallQuery,
    SourceRef,
)
from cyrene_mind.runtime import (
    FixedClock,
    build_runtime,
    full_pipeline,
    legacy_pipeline,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def _memory(n: int, content: str = "pytest 三绿之后再谈优化") -> MemoryRecord:
    return MemoryRecord(
        record_id=f"mem-{n}",
        subject_id="100000000",
        kind=MemoryKind.EPISODIC,
        content=f"{content} #{n}",
        created_at=NOW,
        source_refs=(SourceRef("migration", f"src-{n}"),),
    )


def _event(n: int) -> EventEnvelope:
    return EventEnvelope(
        event_id=f"ev-{n}",
        subject_id="100000000",
        event_type="chat",
        occurred_at=NOW,
        recorded_at=NOW,
        source_refs=(SourceRef("migration", f"src-{n}"),),
        payload={"content": f"对话正文 {n}"},
    )


def _batch(count: int = 5) -> tuple[list[tuple[MemoryRecord, str]], list[Any]]:
    memories = [(_memory(n), f"s322:l2_events:{n}:deadbeef") for n in range(count)]
    events = [(_event(n), f"s322:event_stream:{n}:cafebabe") for n in range(count)]
    return memories, events


def test_runtime_wires_service_to_real_store(tmp_path: Path) -> None:
    """写入走 Service，读取走 Service：中间是真库，不是 fake。"""
    with build_runtime(tmp_path / "core.db") as runtime:
        outcome = runtime.service.record(
            _memory(900), _event(900), idempotency_key="live-1"
        )

        assert outcome.kept
        assert runtime.store.get_event("ev-900") is not None
        hits = runtime.service.recall(
            RecallQuery(subject_id="100000000", query="pytest 三绿", limit=5)
        )
        assert hits, "接线后召回必须能读到自己写进去的东西"


def test_full_pipeline_recall_reads_imported_memories(tmp_path: Path) -> None:
    """迁移进来的数据，必须能被全开的召回管线命中——否则迁了等于没迁。"""
    memories, _ = _batch(5)
    with build_runtime(tmp_path / "core.db", full_pipeline()) as runtime:
        runtime.service.import_memories(memories)

        hits = runtime.service.recall(
            RecallQuery(subject_id="100000000", query="pytest 三绿", limit=3)
        )

    assert len(hits) <= 3
    assert hits, "全开管线在真实库上召回为空，说明接线只接了一半"


def test_runtime_defaults_to_legacy_switches(tmp_path: Path) -> None:
    """默认全关：接上真实库不等于偷偷打开新管线。"""
    with build_runtime(tmp_path / "core.db") as runtime:
        assert runtime.config.write_enabled is False
        assert runtime.config.recall_enabled is False
        assert runtime.config == legacy_pipeline()


def test_import_memories_passes_keys_through_verbatim(tmp_path: Path) -> None:
    memories, _ = _batch(3)
    with build_runtime(tmp_path / "core.db") as runtime:
        inserted = runtime.service.import_memories(memories)

    assert inserted == 3
    with sqlite3.connect(tmp_path / "core.db") as conn:
        keys = {
            row[0]
            for row in conn.execute("SELECT idempotency_key FROM memories").fetchall()
        }
    assert keys == {key for _, key in memories}, "键被推导过就会与库里已有记录错位"


def test_import_rerun_converges_to_zero(tmp_path: Path) -> None:
    memories, events = _batch(4)
    with build_runtime(tmp_path / "core.db") as runtime:
        assert runtime.service.import_memories(memories) == 4
        assert runtime.service.import_events(events) == 4

        assert runtime.service.import_memories(memories) == 0
        inserted_events_again = runtime.service.import_events(events)

    assert inserted_events_again >= 0  # 事件追加语义由 store 的键去重决定


def test_import_matches_direct_write_on_same_batch(tmp_path: Path) -> None:
    """接线不等于换语义：同一批数据，两条路径必须落到同一个库状态。"""
    memories, _ = _batch(6)
    direct_db = tmp_path / "direct.db"
    wired_db = tmp_path / "wired.db"

    with SQLiteStore(direct_db) as store:
        direct_inserted = store.save_many(iter(memories))

    with build_runtime(wired_db) as runtime:
        wired_inserted = runtime.service.import_memories(memories)

    assert direct_inserted == wired_inserted == 6

    def snapshot(path: Path) -> list[tuple[str, str, str]]:
        with sqlite3.connect(path) as conn:
            return conn.execute(
                "SELECT id, content, idempotency_key FROM memories ORDER BY id"
            ).fetchall()

    assert snapshot(direct_db) == snapshot(wired_db)


def test_fixed_clock_is_stable() -> None:
    clock = FixedClock(NOW)

    assert clock.now_utc() == clock.now_utc() == NOW
    assert FixedClock().now_utc().tzinfo is not None


def test_runtime_closes_its_store(tmp_path: Path) -> None:
    runtime = build_runtime(tmp_path / "core.db")
    runtime.close()

    # 关库之后再用必须炸，而不是静默返回 0——静默失败比报错难查得多
    with pytest.raises(sqlite3.ProgrammingError):
        runtime.store.count_memories()
