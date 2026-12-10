"""时序验收用例：结构校验 + 逐题断言 + 旧实现基线。

题集是"目标行为"的定义：`expected_evidence_ids` 是应给出的完整证据 ID 列表，
`clarify_candidates` 是澄清时必须列出的候选。旧实现没有时间比较，逐题断言跑不通，
所以基线单独立一条测试钉住当前数字，避免把"碰巧对上"当成能力。

接入选择逻辑后：
* `test_case_matches_expectation` 应逐题转绿
* `test_all_cases_pass` 会失败——那时把它删掉，而不是改题集
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from cyrene_mind.adapters.sqlite_schema import create_schema_v1
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from datetime import datetime

from eval.slot_support import find_candidates
from eval.temporal_select import select
from eval.stage3_profile import stage3_pipeline_config

_CASES_PATH = Path(__file__).resolve().parents[1] / "eval" / "fixtures" / "temporal_clarify_cases.json"
_CASES = json.loads(_CASES_PATH.read_text(encoding="utf-8"))


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


def test_case_set_shape() -> None:
    assert len(_CASES["cases"]) == 13
    ids = [case["id"] for case in _CASES["cases"]]
    assert len(ids) == len(set(ids))
    assert "reference_time" in _CASES


def test_every_expectation_is_allowed() -> None:
    allowed = set(_CASES["allowed_verdicts"])
    for case in _CASES["cases"]:
        assert case["expected_verdict"] in allowed, case["id"]


def test_expected_evidence_exists_in_fixture() -> None:
    fixture_ids = set(_CASES["fixture"])
    for case in _CASES["cases"]:
        for expected in case["expected_evidence_ids"]:
            assert expected in fixture_ids, case["id"]
        for candidate in case.get("clarify_candidates", []):
            assert candidate in fixture_ids, case["id"]


def test_clarify_cases_list_candidates_instead_of_answer() -> None:
    """澄清题不给单一答案，但必须锁定候选，否则无法验收。"""
    for case in _CASES["cases"]:
        if case["expected_verdict"] != "clarify":
            continue
        assert case["expected_evidence_ids"] == [], case["id"]
        assert len(case.get("clarify_candidates", [])) >= 2, case["id"]


def test_event_order_opposes_write_order() -> None:
    """至少一对记录：发生更早的那条写入更晚，防止按写入时间排序也能蒙对。"""
    fixture = _CASES["fixture"]
    timed = {k: v for k, v in fixture.items() if v.get("event_time")}
    opposed = [
        (a, b)
        for a in timed
        for b in timed
        if timed[a]["event_time"] < timed[b]["event_time"]
        and timed[a]["created_at"] > timed[b]["created_at"]
    ]
    assert opposed, "缺少发生顺序与写入顺序相反的记录对"


def test_future_event_present() -> None:
    """必须有一条晚于参照时间的事件，用来验证「上一次」会排除它。"""
    reference = _CASES["reference_time"]
    assert any(
        row.get("event_time") and row["event_time"] > reference
        for row in _CASES["fixture"].values()
    )


@pytest.fixture()
def service(tmp_path: Path) -> MemoryApplicationService:
    db_path = tmp_path / "temporal_cases.sqlite"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        create_schema_v1(conn)
        for memory_id, row in _CASES["fixture"].items():
            content = row["content"]
            conn.execute(
                "INSERT INTO memories (id, subject_id, kind, content, importance, "
                "created_at, superseded_by, idempotency_key, content_sha256, "
                "confidence, valid_from, valid_to, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    memory_id,
                    "stage3_temporal",
                    "semantic",
                    content,
                    0.8,
                    row.get("created_at", "2026-11-01T00:00:00Z"),
                    row.get("superseded_by"),
                    f"fixture::{memory_id}",
                    hashlib.sha256(content.encode()).hexdigest(),
                    0.9,
                    None,
                    None,
                    json.dumps({"event_time": row.get("event_time")}),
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


_REFERENCE = datetime.fromisoformat(_CASES["reference_time"])


def _run(service: MemoryApplicationService, query: str):
    """召回全部 fixture 记录（5 条），返回 (时序判定, 命中)。"""
    result = service.recall(
        RecallQuery(subject_id="stage3_temporal", query=query, limit=len(_CASES["fixture"]))
    )
    hits = list(result) if result else []
    return select(query, hits, _REFERENCE), hits


@pytest.mark.parametrize("case", _CASES["cases"], ids=[c["id"] for c in _CASES["cases"]])
def test_case_matches_expectation(service: MemoryApplicationService, case: dict) -> None:
    """逐题比对判定与完整证据 ID；澄清题比对候选列表。"""
    decision, hits = _run(service, case["query"])
    assert decision.verdict == case["expected_verdict"], (
        f"{case['id']} 判定不符：{decision.verdict} != {case['expected_verdict']}"
    )
    assert list(decision.evidence_ids) == case["expected_evidence_ids"], (
        f"{case['id']} 证据列表不符：{list(decision.evidence_ids)}"
    )
    assert len(decision.options) <= 3, f"{case['id']} 澄清候选超过三条"
    if case["expected_verdict"] == "clarify":
        assert [option.evidence_id for option in decision.options] == case["clarify_candidates"], (
            f"{case['id']} 澄清候选不符"
        )
        assert all(option.summary for option in decision.options), f"{case['id']} 候选缺摘要"


def test_all_cases_pass(service: MemoryApplicationService) -> None:
    """整体口径：8 题全对（逐题断言见 `test_case_matches_expectation`）。"""
    hits = 0
    for case in _CASES["cases"]:
        decision, _ = _run(service, case["query"])
        if decision.verdict == case["expected_verdict"] and list(
            decision.evidence_ids
        ) == case["expected_evidence_ids"]:
            hits += 1
    assert hits == 13, f"接入选择逻辑后应为 13/13，实际 {hits}/13"


def test_future_event_reaches_selection_layer(service: MemoryApplicationService) -> None:
    """验证「排除未来事件」之前，先确认 t-c 真的进了召回，而不是被截断。"""
    _, hits = _run(service, "最近一次班会在几点")
    ids = [hit.memory.record_id for hit in hits]
    assert "t-c" in ids, f"t-c 未进入选择层，命中只有 {ids}"


def test_candidates_ignore_unrelated_records(service: MemoryApplicationService) -> None:
    """地点类记录（t-old 只有地名、无钟点）不得混进时间问法的候选。"""
    _, hits = _run(service, "班会几点开")
    assert "t-old" not in find_candidates("班会几点开", hits)
