"""Stage 3 候选在时序问法下的实际返回结果（断言真实证据 ID）。

同一实体放四条合成记录：早班、晚班、被纠正的旧地点、纠正后的新地点。断言的是
**当前实现实际返回什么**，包括已知缺口，而不是期望中的理想行为。
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from cyrene_mind.adapters.sqlite_schema import create_schema_v1
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from eval.stage3_profile import stage3_pipeline_config


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


_ROWS = (
    ("e-early", "班会定在10月29日（周四）16:00 在教西开", "2026-10-25T09:00:00Z", None),
    ("e-late", "班会改到11月5日（周三）18:30 在教西开", "2026-11-01T09:00:00Z", None),
    ("e-old", "班会地点在教西二楼", "2026-10-20T09:00:00Z", "e-new"),
    ("e-new", "班会地点改到教东 301 教室", "2026-11-02T09:00:00Z", None),
)


def _service(tmp_path: Path) -> MemoryApplicationService:
    db_path = tmp_path / "temporal.sqlite"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        create_schema_v1(conn)
        for memory_id, content, created_at, superseded_by in _ROWS:
            conn.execute(
                "INSERT INTO memories (id, subject_id, kind, content, importance, "
                "created_at, superseded_by, idempotency_key, content_sha256, "
                "confidence, valid_from, valid_to, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    memory_id,
                    "tester",
                    "semantic",
                    content,
                    0.8,
                    created_at,
                    superseded_by,
                    f"fixture::{memory_id}",
                    hashlib.sha256(content.encode()).hexdigest(),
                    0.9,
                    None,
                    None,
                    "{}",
                ),
            )
            conn.execute(
                "INSERT INTO source_refs (memory_id, source_system, source_id, "
                "content_hash, session_id, message_id) VALUES (?, ?, ?, ?, ?, ?)",
                (memory_id, "fixture", memory_id, None, None, None),
            )
        conn.commit()
    finally:
        conn.close()
    base = PipelineConfig(
        enable_ranking=True,
        enable_gate=True,
        enable_budget=True,
        max_chars=3500,
        candidate_pool=128,
    )
    return MemoryApplicationService(
        SQLiteStore(db_path), _NoEvents(), config=stage3_pipeline_config(base)
    )


def _ids(service: MemoryApplicationService, query: str) -> list[str]:
    result = service.recall(RecallQuery(subject_id="tester", query=query, limit=4))
    return [hit.memory.record_id for hit in result]


def test_earliest_returns_corrected_and_old_together(tmp_path: Path) -> None:
    """「最早」实际返回：纠正后的新值排第 1，被纠正的旧值第 2，早晚班并列垫底。

    权重里没有新鲜度，时间方向无从判断；这条断言把现状钉住，避免误以为
    「最早」已经生效。
    """
    ids = _ids(_service(tmp_path), "最早一次班会在几点")
    assert ids == ["e-new", "e-old", "e-late", "e-early"]


def test_latest_same_ordering_as_earliest(tmp_path: Path) -> None:
    """「最近」与「最早」返回完全相同的顺序——这是纯关键词权重的已知边界。"""
    service = _service(tmp_path)
    assert _ids(service, "最近一次班会在几点") == _ids(service, "最早一次班会在几点")


def test_corrected_value_ranks_first(tmp_path: Path) -> None:
    """旧值纠正问法：纠正后的记录必须第 1，旧记录只能在后。"""
    ids = _ids(_service(tmp_path), "班会地点最后改到哪")
    assert ids[0] == "e-new"
    assert "e-old" in ids
    assert ids.index("e-old") > 0


def test_superseded_record_still_retrieved(tmp_path: Path) -> None:
    """已知缺口：被 supersede 的旧记录仍会进候选，未被检索层过滤掉。"""
    ids = _ids(_service(tmp_path), "班会地点最后改到哪")
    assert "e-old" in ids


@pytest.mark.parametrize("query", ["班会几点开", "班会几点开始"])
def test_generic_time_question_returns_all_four(tmp_path: Path, query: str) -> None:
    """不带时间限定的问法四条全给（同分并列），说明排序分不出早晚。"""
    assert len(_ids(_service(tmp_path), query)) == 4
