"""独立验收（issue #38）：Core 策略的多字段缺项、三段纠正链与相似场次澄清。

只经公开入口 ``cyrene_mind.policy.decide_answer`` 断言；合成夹具写入 pytest 的
临时 SQLite 库，不触碰生产库。多字段缺项与三段链的已修复行为用精确断言锁定；
相似场次澄清逐项回查来源，另以回归守住修复引入的边界（教室号不顶楼号、
链尾缺失不回退旧值、旧楼号已取消不顶当前值、有效楼号仍可作答）。

基准：PR #37 head ``2d34f69``；固定 wheel
``docs/deliveries/S3-37-data/wheels/cyrene_mind-0.1.0-py3-none-any.whl``
SHA-256 ``7c6775b5e80c2dd763498ad3fbccd09536e7cdc5071866e02d1223342f8be704``。
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from cyrene_mind.domain.models import MemoryKind, MemoryRecord, RecallHit, SourceRef
from cyrene_mind.policy import AnswerKind, decide_answer

_REFERENCE = datetime(2026, 12, 7, 19, 30, tzinfo=UTC)
_WHEEL_RELATIVE = "docs/deliveries/S3-37-data/wheels/cyrene_mind-0.1.0-py3-none-any.whl"
_WHEEL_SHA256 = "7c6775b5e80c2dd763498ad3fbccd09536e7cdc5071866e02d1223342f8be704"
_WHEEL_SIZE = 96_812

_Row = dict[str, str | None]


def _seed(tmp_path: Path, rows: Sequence[_Row]) -> tuple[list[RecallHit], Path]:
    """把合成夹具写进临时 SQLite，再按写入顺序还原为 RecallHit。"""
    db_path = tmp_path / "policy_independence.sqlite3"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE fixture ("
            "seq INTEGER PRIMARY KEY, record_id TEXT UNIQUE NOT NULL, content TEXT NOT NULL, "
            "created_at TEXT NOT NULL, superseded_by TEXT, event_time TEXT)"
        )
        for seq, row in enumerate(rows):
            conn.execute(
                "INSERT INTO fixture "
                "(seq, record_id, content, created_at, superseded_by, event_time) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    seq,
                    row["record_id"],
                    row["content"],
                    row["created_at"],
                    row.get("superseded_by"),
                    row.get("event_time"),
                ),
            )
        conn.commit()
        stored = conn.execute(
            "SELECT record_id, content, created_at, superseded_by, event_time "
            "FROM fixture ORDER BY seq"
        ).fetchall()
    finally:
        conn.close()

    hits: list[RecallHit] = []
    for record_id, content, created_at, superseded_by, event_time in stored:
        record = MemoryRecord(
            record_id=record_id,
            subject_id="issue-38",
            kind=MemoryKind.SEMANTIC,
            content=content,
            created_at=datetime.fromisoformat(created_at).astimezone(UTC),
            source_refs=(SourceRef(source_system="synthetic", source_id=record_id),),
            superseded_by=superseded_by,
            metadata={"event_time": event_time} if event_time else {},
        )
        hits.append(RecallHit(memory=record, score=1.0, explanation="synthetic fixture"))
    return hits, db_path


# ---------------------------------------------------------------------------
# 1. 多字段缺项：问开始时间与楼号，时间有证据、楼号无证据
# ---------------------------------------------------------------------------

_S1_QUESTION = "班会几点开始、在几号楼"
_S1_ROWS: tuple[_Row, ...] = (
    {
        "record_id": "s1-time",
        "content": "10月29日（周四）16:00 开班会，地点在教西二楼",
        "created_at": "2026-10-20T09:00:00+00:00",
        "event_time": "2026-10-29T16:00:00+08:00",
    },
)

_S1_NO_PLACE_QUESTION = "班会几点开始、在哪"
_S1_NO_PLACE_ROWS: tuple[_Row, ...] = (
    {
        "record_id": "s1-time",
        "content": "10月29日（周四）16:00 开班会",
        "created_at": "2026-10-20T09:00:00+00:00",
        "event_time": "2026-10-29T16:00:00+08:00",
    },
)


def test_multi_field_keeps_time_and_flags_missing_building_number(tmp_path: Path) -> None:
    """保留时间引用（s1-time），并在 must_state 标出缺少楼号。"""
    hits, _ = _seed(tmp_path, _S1_ROWS)

    decision = decide_answer(_S1_QUESTION, hits, _REFERENCE)

    assert decision.kind is AnswerKind.PARTIAL
    assert decision.evidence_ids == ("s1-time",)
    assert any(("楼号" in item) or ("地点" in item) for item in decision.must_state)


def test_fixed_multi_field_exact_missing_state(tmp_path: Path) -> None:
    """修复后精确值：partial + s1-time + 只点名楼号。"""
    hits, _ = _seed(tmp_path, _S1_ROWS)

    decision = decide_answer(_S1_QUESTION, hits, _REFERENCE)

    assert decision.kind is AnswerKind.PARTIAL
    assert decision.evidence_ids == ("s1-time",)
    assert decision.must_state == ("必须说明缺少：楼号",)


def test_multi_field_generic_location_keeps_time_and_flags_missing(tmp_path: Path) -> None:
    """地点无证据时仍是 partial，保留时间引用并标出缺少地点。"""
    hits, _ = _seed(tmp_path, _S1_NO_PLACE_ROWS)

    decision = decide_answer(_S1_NO_PLACE_QUESTION, hits, _REFERENCE)

    assert decision.kind is AnswerKind.PARTIAL
    assert decision.evidence_ids == ("s1-time",)
    assert any("地点" in item for item in decision.must_state)


def test_fixed_generic_location_exact_missing_state(tmp_path: Path) -> None:
    """修复后精确值：partial + s1-time + 只点名地点。"""
    hits, _ = _seed(tmp_path, _S1_NO_PLACE_ROWS)

    decision = decide_answer(_S1_NO_PLACE_QUESTION, hits, _REFERENCE)

    assert decision.kind is AnswerKind.PARTIAL
    assert decision.evidence_ids == ("s1-time",)
    assert decision.must_state == ("必须说明缺少：地点",)


# ---------------------------------------------------------------------------
# 2. 三段纠正链：A -> B -> C，当前值应是 C，最早值应是 A
# ---------------------------------------------------------------------------

_CHAIN_ROWS: tuple[_Row, ...] = (
    {
        "record_id": "chain-c",
        "content": "班会地点改到图书馆报告厅",
        "created_at": "2026-11-02T09:00:00+00:00",
    },
    {
        "record_id": "chain-a",
        "content": "班会地点在教西 201 教室",
        "created_at": "2026-10-20T09:00:00+00:00",
        "superseded_by": "chain-b",
    },
    {
        "record_id": "chain-b",
        "content": "班会地点改到教东 301 教室",
        "created_at": "2026-10-25T09:00:00+00:00",
        "superseded_by": "chain-c",
    },
)


def test_three_stage_chain_current_value_is_tip(tmp_path: Path) -> None:
    """问「现在」返回链尾 C 的完整证据 ID。"""
    hits, _ = _seed(tmp_path, _CHAIN_ROWS)

    decision = decide_answer("现在班会地点在哪", hits, _REFERENCE)

    assert decision.kind is AnswerKind.ANSWER
    assert decision.evidence_ids == ("chain-c",)
    assert decision.options == ()


def test_fixed_three_stage_chain_current_only_tip(tmp_path: Path) -> None:
    """修复后精确值：当前值只给 C，中间值 B 不得进入候选项。"""
    hits, _ = _seed(tmp_path, _CHAIN_ROWS)

    decision = decide_answer("现在班会地点在哪", hits, _REFERENCE)

    assert decision.kind is AnswerKind.ANSWER
    assert decision.evidence_ids == ("chain-c",)
    assert decision.options == ()
    assert "chain-b" not in decision.evidence_ids


def test_three_stage_chain_earliest_value_is_head(tmp_path: Path) -> None:
    """问「最早」时必须给出链头 A 的完整证据 ID。"""
    hits, _ = _seed(tmp_path, _CHAIN_ROWS)

    decision = decide_answer("最早一次班会地点在哪", hits, _REFERENCE)

    assert decision.kind is AnswerKind.ANSWER
    assert decision.evidence_ids == ("chain-a",)
    assert decision.options == ()


def test_two_stage_chain_current_value_is_tip(tmp_path: Path) -> None:
    """对照分支：两段链（A -> B）问「现在」当前实现能返回 B。"""
    hits, _ = _seed(
        tmp_path,
        (
            {
                "record_id": "pair-a",
                "content": "班会地点在教西 201 教室",
                "created_at": "2026-10-20T09:00:00+00:00",
                "superseded_by": "pair-b",
            },
            {
                "record_id": "pair-b",
                "content": "班会地点改到教东 301 教室",
                "created_at": "2026-10-25T09:00:00+00:00",
            },
        ),
    )

    decision = decide_answer("现在班会地点在哪", hits, _REFERENCE)

    assert decision.kind is AnswerKind.ANSWER
    assert decision.evidence_ids == ("pair-b",)


# ---------------------------------------------------------------------------
# 3. 相似场次澄清：同一模板、两场日期不同、问法无日期限定
# ---------------------------------------------------------------------------

_EVENT_ROWS: tuple[_Row, ...] = (
    {
        "record_id": "ev-a",
        "content": "10月29日（周四）16:00 开班会，地点教西二楼",
        "created_at": "2026-10-20T09:00:00+00:00",
        "event_time": "2026-10-29T16:00:00+08:00",
    },
    {
        "record_id": "ev-b",
        "content": "11月5日（周四）16:00 开班会，地点教西二楼",
        "created_at": "2026-11-01T09:00:00+00:00",
        "event_time": "2026-11-05T16:00:00+08:00",
    },
)


def test_similar_sessions_clarify_options_are_traceable(tmp_path: Path) -> None:
    """澄清必须带两个候选日期，且每个选项都能回查到临时库里的来源记录。"""
    hits, db_path = _seed(tmp_path, _EVENT_ROWS)

    decision = decide_answer("班会几点开", hits, _REFERENCE)

    assert decision.kind is AnswerKind.CLARIFY
    assert decision.evidence_ids == ()
    assert decision.ask is not None
    assert "哪一场" in decision.ask
    assert "2026-10-29" in decision.ask and "2026-11-05" in decision.ask
    assert len(decision.options) == 2
    assert {option.evidence_id for option in decision.options} == {"ev-a", "ev-b"}
    assert "不得自行选一场作答" in decision.must_state

    conn = sqlite3.connect(db_path)
    try:
        for option in decision.options:
            row = conn.execute(
                "SELECT content, event_time FROM fixture WHERE record_id = ?",
                (option.evidence_id,),
            ).fetchone()
            assert row is not None, f"选项 {option.evidence_id} 在夹具中找不到来源"
            content, event_time = row
            assert option.summary
            summary_core = option.summary.removesuffix("…")
            assert summary_core and content.startswith(summary_core)
            assert option.event_time is not None and event_time is not None
            assert datetime.fromisoformat(option.event_time) == datetime.fromisoformat(
                event_time
            )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 4. 修复守卫回归：教室号不能顶楼号；链尾缺失不得回退旧值
# ---------------------------------------------------------------------------

_G04_ROWS: tuple[_Row, ...] = (
    {
        "record_id": "g04-place",
        "content": "班会地点在教东 301 教室",
        "created_at": "2026-10-20T09:00:00+00:00",
    },
)


def test_building_question_rejects_classroom_number(tmp_path: Path) -> None:
    """问「几号楼」时 301 教室不是楼号：没有楼号证据就留白。"""
    hits, _ = _seed(tmp_path, _G04_ROWS)

    decision = decide_answer("班会地点在几号楼", hits, _REFERENCE)

    assert decision.kind is AnswerKind.BLANK
    assert decision.evidence_ids == ()
    assert decision.must_state == ("不得推测任何未给出的值",)


def test_current_question_without_chain_tip_stays_blank(tmp_path: Path) -> None:
    """链尾未召回时问「现在」不得拿被覆盖的旧值兜底。"""
    hits, _ = _seed(
        tmp_path,
        (
            {
                "record_id": "gap-a",
                "content": "班会地点在教西 201 教室",
                "created_at": "2026-10-20T09:00:00+00:00",
                "superseded_by": "gap-b",
            },
            {
                "record_id": "gap-b",
                "content": "班会地点改到教东 301 教室",
                "created_at": "2026-10-25T09:00:00+00:00",
                "superseded_by": "gap-c",
            },
        ),
    )

    decision = decide_answer("现在班会地点在哪", hits, _REFERENCE)

    assert decision.kind is AnswerKind.BLANK
    assert decision.evidence_ids == ()
    assert decision.options == ()
    assert decision.must_state == ("不得推测任何未给出的值",)


# ---------------------------------------------------------------------------
# 5. 旧楼号已取消：保留时间证据并标缺楼号；有效楼号仍可作答
# ---------------------------------------------------------------------------

_BUILDING_QUESTION = "班会几点开始、在几号楼"
_CANCELLED_BUILDING_ROWS: tuple[_Row, ...] = (
    {
        "record_id": "cancel-time",
        "content": "班会 16:00 开始，原定 5 号楼已取消，新地点另行通知",
        "created_at": "2026-10-20T09:00:00+00:00",
    },
)
_VALID_BUILDING_ROWS: tuple[_Row, ...] = (
    {
        "record_id": "valid-building",
        "content": "班会 16:00 开始，地点在 5 号楼",
        "created_at": "2026-10-20T09:00:00+00:00",
    },
)


def test_cancelled_building_number_keeps_time_and_flags_missing(tmp_path: Path) -> None:
    """旧楼号已取消：仍是 partial，保留时间引用并只点名缺楼号。"""
    hits, _ = _seed(tmp_path, _CANCELLED_BUILDING_ROWS)

    decision = decide_answer(_BUILDING_QUESTION, hits, _REFERENCE)

    assert decision.kind is AnswerKind.PARTIAL
    assert decision.evidence_ids == ("cancel-time",)
    assert decision.must_state == ("必须说明缺少：楼号",)


def test_valid_building_number_still_answers(tmp_path: Path) -> None:
    """正例：没被取消的楼号照常作答，不标缺项。"""
    hits, _ = _seed(tmp_path, _VALID_BUILDING_ROWS)

    decision = decide_answer(_BUILDING_QUESTION, hits, _REFERENCE)

    assert decision.kind is AnswerKind.ANSWER
    assert set(decision.evidence_ids) == {"valid-building"}
    assert decision.must_state == ()


# ---------------------------------------------------------------------------
# 6. 固定 wheel 未动
# ---------------------------------------------------------------------------


def test_pinned_wheel_bytes_unchanged() -> None:
    wheel = Path(__file__).resolve().parents[1] / _WHEEL_RELATIVE

    payload = wheel.read_bytes()

    assert len(payload) == _WHEEL_SIZE
    assert hashlib.sha256(payload).hexdigest() == _WHEEL_SHA256
