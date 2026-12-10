"""Stage 3 排序候选：边界 + 真实召回链路验证。

关键约束：
* 候选不得改动生产默认值（``PipelineConfig().recall_weights`` 与 ``DEFAULT_WEIGHTS``）
* 必须显式传入已开启精排的 base，否则拒绝——避免「设了权重却走旧路径」
* 通过真实 ``MemoryApplicationService.recall()`` 验证有效权重确实落到 1/0/0，
  且「最早 / 最新 / 旧值纠正（中性）」三类时间意图不会把新鲜度重新拉回来
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import fields
from pathlib import Path

import pytest

from cyrene_mind.adapters.sqlite_schema import create_schema_v1
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.recall import DEFAULT_WEIGHTS, RecallWeights, classify_intent
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from eval.stage3_profile import STAGE3_RECALL_WEIGHTS, stage3_pipeline_config


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


def _stage3_base() -> PipelineConfig:
    return PipelineConfig(
        enable_ranking=True,
        enable_gate=True,
        enable_budget=True,
        max_chars=3500,
        candidate_pool=128,
    )


def _build_store(tmp_path: Path) -> SQLiteStore:
    db_path = tmp_path / "stage3.sqlite"
    conn = sqlite3.connect(str(db_path))
    rows = [
        ("m-boot", "dsh 冷启动实测 8 秒，75 秒内零重启，早先版本会反复重启"),
        ("m-room", "10月29日16:00 开班会，地点在教西，微积分辅导在班会结束后"),
        ("m-port", "对外 3080 由唤醒代理接管，容器后端退到隐藏端口 3090"),
    ]
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        create_schema_v1(conn)
        for memory_id, content in rows:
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
                    "2026-12-01T00:00:00Z",
                    None,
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
    return SQLiteStore(db_path)


def test_stage3_weights_are_keyword_only() -> None:
    assert STAGE3_RECALL_WEIGHTS == RecallWeights(keyword=1.0, freshness=0.0, vector=0.0)


def test_default_config_is_untouched() -> None:
    """候选不得改变生产默认值：既不设 recall_weights，也不动融合权重。"""
    assert PipelineConfig().recall_weights is None
    assert (
        DEFAULT_WEIGHTS.keyword,
        DEFAULT_WEIGHTS.freshness,
        DEFAULT_WEIGHTS.vector,
    ) == (0.45, 0.25, 0.30)


def test_requires_explicit_base() -> None:
    with pytest.raises(TypeError):
        stage3_pipeline_config()  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        stage3_pipeline_config(None)  # type: ignore[arg-type]


def test_rejects_base_without_ranking() -> None:
    """默认构造的 PipelineConfig 未开精排，必须拒绝，避免权重静默失效。"""
    assert PipelineConfig().enable_ranking is False
    with pytest.raises(ValueError):
        stage3_pipeline_config(PipelineConfig())


def test_stage3_config_only_changes_weights() -> None:
    base = _stage3_base()
    candidate = stage3_pipeline_config(base)
    assert candidate.recall_weights == STAGE3_RECALL_WEIGHTS
    for field in fields(PipelineConfig):
        if field.name == "recall_weights":
            continue
        assert getattr(candidate, field.name) == getattr(base, field.name)


def test_stage3_config_does_not_mutate_base() -> None:
    base = _stage3_base()
    stage3_pipeline_config(base)
    assert base.recall_weights is None


def test_effective_weights_through_real_recall(tmp_path: Path) -> None:
    """真实 service.recall() 上确认有效权重就是 1/0/0，且命中期望记忆。"""
    service = MemoryApplicationService(
        _build_store(tmp_path), _NoEvents(), config=stage3_pipeline_config(_stage3_base())
    )
    result = service.recall(
        RecallQuery(subject_id="tester", query="dsh 冷启动要多久", limit=3)
    )
    weights = result.stats.effective_weights
    assert weights.keyword == pytest.approx(1.0)
    assert weights.freshness == pytest.approx(0.0)
    assert weights.vector == pytest.approx(0.0)
    assert [hit.memory.record_id for hit in result][0] == "m-boot"


@pytest.mark.parametrize(
    ("query", "expected_intent"),
    [
        ("最早那次 dsh 冷启动要多久", "earliest"),
        ("最近一次班会在几点", "latest"),
        ("班会最后定在几点", "neutral"),
    ],
)
def test_intent_does_not_restore_freshness(
    tmp_path: Path, query: str, expected_intent: str
) -> None:
    """最早 / 最新 / 旧值纠正三类意图都不得把新鲜度权重拉回来。"""
    assert classify_intent(query).value == expected_intent
    service = MemoryApplicationService(
        _build_store(tmp_path), _NoEvents(), config=stage3_pipeline_config(_stage3_base())
    )
    result = service.recall(RecallQuery(subject_id="tester", query=query, limit=3))
    weights = result.stats.effective_weights
    assert weights.keyword == pytest.approx(1.0)
    assert weights.freshness == pytest.approx(0.0, abs=1e-12)
    assert weights.vector == pytest.approx(0.0)
