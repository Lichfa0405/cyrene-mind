"""生成侧留白口径：以锁定用例 g01–g05 驱动，逐题比对策略本身。

断言口径（严）：
* answer 必须给定证据，且不得引用用例之外的证据
* blank / clarify 不得携带 evidence_ids —— 没定下来就不许先引
* clarify 的 ask 必须点出候选日期，无日期时不得编造
* partial 必须在 must_state 里出现缺失字段名
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from cyrene_mind.adapters.sqlite_schema import create_schema_v1
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from eval.answer_policy import plan_answer
from eval.stage3_profile import stage3_pipeline_config

_ROOT = Path(__file__).resolve().parents[1]
_CASES = json.loads((_ROOT / "eval" / "fixtures" / "temporal_clarify_cases.json").read_text(encoding="utf-8"))
_GEN = json.loads((_ROOT / "eval" / "fixtures" / "generation_blank_cases.json").read_text(encoding="utf-8"))
_REF = datetime.fromisoformat(_CASES["reference_time"])
_FIXTURE_IDS = set(_CASES["fixture"])


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


@pytest.fixture()
def service(tmp_path: Path) -> MemoryApplicationService:
    db_path = tmp_path / "gen.sqlite"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        create_schema_v1(conn)
        for memory_id, row in _CASES["fixture"].items():
            content = row["content"]
            conn.execute(
                "INSERT INTO memories (id, subject_id, kind, content, importance, created_at, "
                "superseded_by, idempotency_key, content_sha256, confidence, valid_from, valid_to, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (memory_id, "stage3_temporal", "semantic", content, 0.8,
                 row.get("created_at"), row.get("superseded_by"), f"gen::{memory_id}",
                 hashlib.sha256(content.encode()).hexdigest(), 0.9, None, None,
                 json.dumps({"event_time": row.get("event_time")})),
            )
            conn.execute(
                "INSERT INTO source_refs (memory_id, source_system, source_id, content_hash, session_id, message_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (memory_id, "fixture", memory_id, None, None, None),
            )
        conn.commit()
    finally:
        conn.close()
    base = PipelineConfig(enable_ranking=True, enable_gate=True, enable_budget=True,
                          max_chars=3500, candidate_pool=128)
    return MemoryApplicationService(SQLiteStore(db_path), _NoEvents(), config=stage3_pipeline_config(base))


def _plan(service, case_id: str):
    case = next(c for c in _GEN["cases"] if c["id"] == case_id)
    hits = list(service.recall(RecallQuery(subject_id="stage3_temporal", query=case["query"], limit=len(_CASES["fixture"]))))
    return case, plan_answer(case["query"], hits, _REF)


@pytest.mark.parametrize("case_id", [c["id"] for c in _GEN["cases"]])
def test_generation_cases_are_complete(case_id: str) -> None:
    case = next(c for c in _GEN["cases"] if c["id"] == case_id)
    assert case["kind"] in {"full_support", "partial_support", "clarify", "insufficient"}
    assert case["allowed_facts"] or case["kind"] == "insufficient"
    assert case["blank_when"], f"{case_id} 未写留白条件"
    assert set(case["cite"]) <= _FIXTURE_IDS, f"{case_id} 引用了夹具外的证据"


@pytest.mark.parametrize("case_id", [c["id"] for c in _GEN["cases"]])
def test_plan_respects_case_contract(service, case_id: str) -> None:
    case, plan = _plan(service, case_id)
    if plan.kind == "answer":
        assert plan.evidence_ids, f"{case_id} 作答却无证据"
        assert set(plan.evidence_ids) <= set(case["cite"]), f"{case_id} 引用了用例外的证据"
    else:
        assert not plan.evidence_ids, f"{case_id} 未定案却先引证据"


def test_g01_full_support_is_single_citation(service) -> None:
    _, plan = _plan(service, "g01")
    assert plan.kind == "answer"
    assert plan.evidence_ids == ("t-a",)
    assert "16:00" not in " ".join(plan.must_state)  # 事实由生成写，不由策略塞


def test_g02a_dated_partial_answers_with_fixed_citation(service) -> None:
    _, plan = _plan(service, "g02a")
    assert plan.kind == "answer"
    assert plan.evidence_ids == ("t-a",)
    assert any("缺少" in item and "老师" in item for item in plan.must_state)
    assert plan.options == ()


def test_g02b_undated_clarify_keeps_option_provenance(service) -> None:
    _, plan = _plan(service, "g02b")
    assert plan.kind == "clarify"
    assert plan.evidence_ids == ()
    assert plan.ask and "2026-10-29" in plan.ask and "2026-11-05" in plan.ask
    assert [o.evidence_id for o in plan.options] == ["t-a", "t-b"]
    assert all(o.event_time for o in plan.options)
    assert any("缺少" in item and "老师" in item for item in plan.must_state)


def test_g03_clarify_asks_and_lists_dates(service) -> None:
    _, plan = _plan(service, "g03")
    assert plan.kind == "clarify"
    assert plan.ask and "哪一场" in plan.ask
    assert "2026-10-29" in plan.ask and "2026-11-05" in plan.ask
    assert any("不得自行选一场" in item for item in plan.must_state)


def test_g04_and_g05_blank_hard(service) -> None:
    for case_id in ("g04", "g05"):
        case, plan = _plan(service, case_id)
        assert plan.kind == "blank", case_id
        assert plan.ask is None
        assert plan.evidence_ids == ()
        assert any("不得推测" in item for item in plan.must_state)


def test_clarify_options_never_exceed_three() -> None:
    from eval.temporal_select import MAX_OPTIONS

    assert MAX_OPTIONS == 3
