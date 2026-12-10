"""Slot 支持原型的开发回归（12 题里的时间 / 地点编号部分）。

覆盖四类情形：
* 正例：证据在任何位次给出字段值（含正确证据排第 2 的情形）
* 证据不足：同一事件只有地点名没有楼号
* 跨事件干扰：另一事件的记录恰好有楼号，不得算作支持
* 问法未识别：字段不在原型覆盖范围（CPU 占用、老师姓名等）
"""

from __future__ import annotations

import hashlib
import itertools
import sqlite3
from pathlib import Path

import pytest

from cyrene_mind.adapters.sqlite_schema import create_schema_v1
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from eval.slot_support import SlotKind, SlotVerdict, decide
from eval.stage3_profile import stage3_pipeline_config


_DB_SEQ = itertools.count()


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


_MEMORIES = (
    ("m-banhui", "10月29日（周四）16:00 开班会，17:30 结束，地点在教西，微积分辅导在班会结束后"),
    ("m-zhiyuan", "10月31日志愿服务上午 8:30 集合，地点动能学院 301 教室"),
    ("m-lab", "11月2日实验室值班，地点 5 号楼 208，负责设备巡检"),
    ("m-boot", "dsh 冷启动实测 8 秒，75 秒内零重启"),
    ("m-wash", "22:30 左右提醒他去洗漱，早上七点前会自然醒"),
    ("m-class", "行政班是 DL000000，每门课另有独立的教学班"),
    ("m-date", "11月12日交实验报告，要求在上午交给助教"),
    ("m-pending", "筹备会 18:00 开始，结束时间待定"),
)


def _service(tmp_path: Path) -> MemoryApplicationService:
    db_path = tmp_path / f"slot_{next(_DB_SEQ)}.sqlite"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        create_schema_v1(conn)
        for memory_id, content in _MEMORIES:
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
                    "2026-11-03T00:00:00Z",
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


def _decide(tmp_path: Path, question: str):
    service = _service(tmp_path)
    result = service.recall(RecallQuery(subject_id="tester", query=question, limit=5))
    return decide(question, list(result) if result else [])


@pytest.mark.parametrize(
    ("question", "kind", "evidence_id"),
    [
        ("班会下午几点开始", SlotKind.TIME, "m-banhui"),
        ("志愿活动几点、在哪集合", SlotKind.TIME, "m-zhiyuan"),
        ("dsh 冷启动多久", SlotKind.DURATION, "m-boot"),
        ("平时几点提醒我洗漱", SlotKind.TIME, "m-wash"),
    ],
)
def test_positive_supported(
    tmp_path: Path, question: str, kind: SlotKind, evidence_id: str
) -> None:
    decision = _decide(tmp_path, question)
    assert decision.verdict is SlotVerdict.SUPPORTED
    assert any(item.evidence_id == evidence_id for item in decision.supported)
    if len(decision.queries) == 1:
        assert decision.query.kind is kind


@pytest.mark.parametrize(
    "question",
    ["班会下午在教西几号楼", "班会地点在几号楼"],
)
def test_location_number_missing_is_insufficient(tmp_path: Path, question: str) -> None:
    """同一事件只有地点名、或他事件恰有楼号，都不能算支持。"""
    decision = _decide(tmp_path, question)
    assert decision.verdict is SlotVerdict.INSUFFICIENT
    assert decision.query.kind is SlotKind.LOCATION_NUMBER


@pytest.mark.parametrize(
    "question",
    ["dsh 冷启动时 CPU 占用多少", "志愿活动带队老师叫什么", "提醒洗漱用哪个语音包"],
)
def test_unsupported_field_is_unrecognized(tmp_path: Path, question: str) -> None:
    decision = _decide(tmp_path, question)
    assert decision.verdict is SlotVerdict.UNRECOGNIZED


def test_cross_event_interference_rejected(tmp_path: Path) -> None:
    """m-lab 里有 5 号楼 208，但问的是班会——对象不符，必须判证据不足。"""
    decision = _decide(tmp_path, "班会下午在教西几号楼")
    assert decision.verdict is SlotVerdict.INSUFFICIENT
    assert "班会" in decision.query.entities


@pytest.mark.parametrize(
    ("question", "limit"),
    [("最早一次班会在几点", "earliest"), ("最近一次班会在几点", "latest"), ("班会几点开始", None)],
)
def test_temporal_limit_parsed_but_not_applied(
    tmp_path: Path, question: str, limit: str | None
) -> None:
    """时间限定只解析、不参与判定；判定只看对象与字段是否同时支持。"""
    decision = _decide(tmp_path, question)
    assert decision.query.temporal_limit == limit
    assert decision.verdict is SlotVerdict.SUPPORTED


def test_multi_field_partial_because_field_unsupported(tmp_path: Path) -> None:
    """第二问是人不判的类型：记进 unsupported，不能混进「证据缺失」。"""
    decision = _decide(tmp_path, "志愿活动几点开始、带队老师是谁")
    assert decision.verdict is SlotVerdict.PARTIAL
    assert decision.unsupported == ("person",)
    assert decision.missing == ()
    assert decision.supported


def test_multi_field_partial_because_evidence_missing(tmp_path: Path) -> None:
    """第二问是支持的类型但没证据：记进 missing。"""
    decision = _decide(tmp_path, "班会几点开始、在几号楼")
    assert decision.verdict is SlotVerdict.PARTIAL
    assert decision.missing == ("location_number",)
    assert decision.unsupported == ()


def test_multi_field_without_entity_is_insufficient(tmp_path: Path) -> None:
    """多字段问句里定位不到对象时，不许拿任意记录的字段值充数。"""
    decision = _decide(tmp_path, "几点开始、在几号楼")
    assert decision.verdict is SlotVerdict.INSUFFICIENT
    assert "location_number" in decision.missing


def test_multi_field_all_supported(tmp_path: Path) -> None:
    """同一句问同类型两件事，两条都能被同一条证据满足时仍算全支持。"""
    decision = _decide(tmp_path, "班会几点开始、几点结束")
    assert decision.verdict is SlotVerdict.SUPPORTED
    assert not decision.missing
    assert all(item.evidence_id == "m-banhui" for item in decision.supported)


def test_reason_only_stays_unrecognized(tmp_path: Path) -> None:
    decision = _decide(tmp_path, "班会为什么改时间")
    assert decision.verdict is SlotVerdict.UNRECOGNIZED


def test_end_role_needs_end_marker_or_range(tmp_path: Path) -> None:
    """只有开始时间、没有结束标记或区间时，「几点结束」必须判缺失。"""
    decision = _decide(tmp_path, "志愿活动几点结束")
    assert decision.verdict is SlotVerdict.INSUFFICIENT
    assert "time_end" in decision.missing


def test_start_role_accepts_single_time(tmp_path: Path) -> None:
    decision = _decide(tmp_path, "志愿活动几点开始")
    assert decision.verdict is SlotVerdict.SUPPORTED
    assert decision.query.label == "time_start"


def test_date_value_does_not_answer_clock_question(tmp_path: Path) -> None:
    """只有日期（11月12日）不能回答「几点交」。"""
    clock = _decide(tmp_path, "实验报告几点交")
    assert clock.verdict is SlotVerdict.INSUFFICIENT
    assert "time_clock" in clock.missing

    date = _decide(tmp_path, "实验报告哪天交")
    assert date.verdict is SlotVerdict.SUPPORTED
    assert date.query.label == "time_date"


def test_record_with_date_answers_date_question(tmp_path: Path) -> None:
    """记录里写明日期（10月29日）时，「哪天」可答。"""
    decision = _decide(tmp_path, "班会哪天开")
    assert decision.verdict is SlotVerdict.SUPPORTED
    assert decision.query.label == "time_date"


def test_record_without_date_cannot_answer_date_question(tmp_path: Path) -> None:
    """只有时长、没有日期时，「哪天」必须判缺失。"""
    decision = _decide(tmp_path, "dsh 冷启动哪天测的")
    assert decision.verdict is SlotVerdict.INSUFFICIENT
    assert "time_date" in decision.missing


def test_start_role_rejects_date_only_record(tmp_path: Path) -> None:
    """记录里只有日期、没有钟点时，不能拿来回答「几点开始」。"""
    decision = _decide(tmp_path, "实验报告几点开始")
    assert decision.verdict is SlotVerdict.INSUFFICIENT
    assert "time_start" in decision.missing


def test_end_role_rejects_pending_end(tmp_path: Path) -> None:
    """「18:00 开始，结束时间待定」——不能把 18:00 当成结束时间。"""
    decision = _decide(tmp_path, "筹备会几点结束")
    assert decision.verdict is SlotVerdict.INSUFFICIENT
    assert "time_end" in decision.missing


def test_end_role_accepts_explicit_end(tmp_path: Path) -> None:
    """明确写出开始与结束钟点时，正例必须过。"""
    decision = _decide(tmp_path, "班会几点结束")
    assert decision.verdict is SlotVerdict.SUPPORTED
    assert decision.query.label == "time_end"
    assert decision.evidence_id == "m-banhui"
