"""Integration and edge-case tests for the evaluation harness.

The dataset tests pin the dispatch's acceptance criteria (100 questions, 20 per
slice, complete fields). The runner tests cover determinism, empty / single /
refusal-only datasets, and the requirement that the legacy and pipeline
baselines actually differ. The generator test builds a throwaway SQLite store
with fake personal data and asserts the output passes the sensitive self-check.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval.baselines import select_baselines  # noqa: E402
from eval.generate_from_db import (  # noqa: E402
    SensitiveMasker,
    find_sensitive,
    generate_from_db,
)
from eval.runner import render_markdown, run  # noqa: E402
from eval.schema import (  # noqa: E402
    Slice,
    load_evidence,
    load_queries,
    validate_dataset,
)

_DATA = _ROOT / "eval" / "data"
_QUERIES = _DATA / "queries.jsonl"
_EVIDENCE = _DATA / "evidence.jsonl"
_LATENCY_KEYS = {"latency_ms", "latency_p50_ms", "latency_p95_ms"}


def _strip_latency(value: object) -> object:
    if isinstance(value, dict):
        return {
            key: _strip_latency(item)
            for key, item in value.items()
            if key not in _LATENCY_KEYS
        }
    if isinstance(value, list):
        return [_strip_latency(item) for item in value]
    return value


def _load() -> tuple[tuple[object, ...], tuple[object, ...]]:
    queries = load_queries(_QUERIES)
    evidence = load_evidence(_EVIDENCE)
    return queries, evidence


def test_frozen_dataset_has_100_questions_and_20_per_slice() -> None:
    queries, evidence = _load()
    validate_dataset(queries, evidence)
    assert len(queries) == 100
    assert len(evidence) == 100
    counts = Counter(query.slice.value for query in queries)
    assert counts == {slice_value.value: 20 for slice_value in Slice}


def test_every_jsonl_line_has_the_frozen_fields() -> None:
    query_keys = {
        "qid",
        "slice",
        "subject_id",
        "query",
        "as_of",
        "expected_ids",
        "expected_refs",
        "notes",
    }
    evidence_keys = {"qid", "memories", "expected_ids", "expected_refs", "notes"}
    for path, expected_keys in ((_QUERIES, query_keys), (_EVIDENCE, evidence_keys)):
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            assert set(row) == expected_keys
            assert isinstance(row["qid"], str) and row["qid"]


def test_run_is_deterministic_except_latency() -> None:
    queries, evidence = _load()
    baselines = select_baselines(("legacy", "pipeline", "no_gate", "no_rank"))
    first = run(queries, evidence, baselines, k=5, limit=20).to_dict()
    second = run(queries, evidence, baselines, k=5, limit=20).to_dict()
    assert _strip_latency(first) == _strip_latency(second)


def test_legacy_and_pipeline_differ_on_at_least_two_metrics() -> None:
    queries, evidence = _load()
    result = run(queries, evidence, select_baselines(("legacy", "pipeline")))
    legacy, pipeline = result.baselines
    keys = (
        "recall_at_k",
        "mrr",
        "evidence_coverage",
        "false_memory_rate",
        "mean_injected_chars",
        "budget_hit_rate",
    )
    legacy_summary = legacy.summary.to_dict()
    pipeline_summary = pipeline.summary.to_dict()
    differences = sum(
        1 for key in keys if legacy_summary[key] != pipeline_summary[key]
    )
    assert differences >= 2
    # The gate removes unsourced records, and the budget caps the injection.
    assert legacy.summary.false_memory_rate > pipeline.summary.false_memory_rate
    assert legacy.summary.mean_injected_chars > pipeline.summary.mean_injected_chars


def test_empty_dataset_runs() -> None:
    result = run((), (), select_baselines(("pipeline",)))
    assert result.question_count == 0
    summary = result.baselines[0].summary
    assert summary.question_count == 0
    assert summary.recall_at_k is None
    assert summary.abstain_rate is None
    assert "S3-21" in render_markdown(result)


def test_single_question_runs() -> None:
    queries, evidence = _load()
    result = run(queries[:1], evidence[:1], select_baselines(("pipeline",)), k=1, limit=5)
    assert result.question_count == 1
    assert result.baselines[0].questions[0].qid == queries[0].qid


def test_refusal_only_dataset_runs() -> None:
    queries, evidence = _load()
    refusal_queries = tuple(query for query in queries if query.slice is Slice.REFUSAL)
    evidence_by_qid = {item.qid: item for item in evidence}
    refusal_evidence = tuple(evidence_by_qid[query.qid] for query in refusal_queries)
    result = run(
        refusal_queries,
        refusal_evidence,
        select_baselines(("legacy", "pipeline")),
        k=5,
        limit=20,
    )
    for baseline in result.baselines:
        summary = baseline.summary
        assert summary.question_count == 20
        assert summary.answerable_count == 0
        assert summary.recall_at_k is None
        assert summary.abstain_rate == 0.0
        assert all(question.returned_ids for question in baseline.questions)


def test_unknown_baseline_is_rejected() -> None:
    try:
        select_baselines(("nope",))
    except ValueError as exc:
        assert "unknown baseline" in str(exc)
    else:  # pragma: no cover - the assertion below is the real check
        raise AssertionError("unknown baseline was accepted")


def _build_sample_db(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.execute(
        """
        CREATE TABLE memories (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            kind TEXT,
            content TEXT,
            created_at TEXT,
            source TEXT,
            msg_id TEXT,
            superseded_by TEXT
        )
        """
    )
    rows = [
        (
            "m1",
            "u-1001",
            "semantic",
            "我叫王小明，手机号13812345678，学号20231234，"
            "邮箱lcf@example.com，住在杭州市西湖区文三路100号",
            "2025-01-01T00:00:00Z",
            "chat",
            "msg-1",
            None,
        ),
        ("m2", "u-1001", "semantic", "我在杭州做产品经理", "2025-02-01T00:00:00Z", "chat", "msg-2", None),
        (
            "m3",
            "u-1001",
            "semantic",
            "我在杭州做产品经理，负责记忆系统",
            "2025-06-01T00:00:00Z",
            "chat",
            "msg-3",
            None,
        ),
        ("m4", "u-1001", "affective", "我喜欢喝美式咖啡", "2025-03-01T00:00:00Z", "chat", "msg-4", None),
        (
            "m5",
            "u-1001",
            "affective",
            "我现在喜欢喝手冲咖啡",
            "2025-09-01T00:00:00Z",
            "chat",
            "msg-5",
            None,
        ),
        ("m6", "u-1002", "semantic", "我叫王小明，学号20240001", "2025-01-05T00:00:00Z", "chat", "msg-6", None),
        (
            "m7",
            "u-1002",
            "relational",
            "我和张三一起做星河项目",
            "2025-02-05T00:00:00Z",
            "chat",
            "msg-7",
            None,
        ),
        (
            "m8",
            "u-1002",
            "procedural",
            "张三负责星河项目的后端接口",
            "2025-02-06T00:00:00Z",
            "chat",
            "msg-8",
            None,
        ),
    ]
    connection.executemany(
        "INSERT INTO memories VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows
    )
    connection.commit()
    connection.close()


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_generate_from_db_masks_sensitive_data_and_passes_self_check(
    tmp_path: Path,
) -> None:
    database = tmp_path / "sample.db"
    _build_sample_db(database)
    before = _digest(database)
    out_dir = tmp_path / "out"

    report = generate_from_db(database, out_dir, sample=10)

    assert _digest(database) == before, "read-only database was modified"
    assert report.table == "memories"
    assert report.generated == sum(report.per_slice.values())
    assert sum(report.gaps.values()) == report.requested - report.generated

    queries = load_queries(out_dir / "queries.jsonl")
    evidence = load_evidence(out_dir / "evidence.jsonl")
    validate_dataset(queries, evidence)

    text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (out_dir / "queries.jsonl", out_dir / "evidence.jsonl")
    )
    for secret in (
        "13812345678",
        "20231234",
        "lcf@example.com",
        "文三路",
        "王小明",
        "王小明",
        "张三",
    ):
        assert secret not in text
    for placeholder in ("<PHONE>", "<STUDENT_ID>", "<EMAIL>", "<ADDRESS>", "person-"):
        assert placeholder in text
    for line in text.splitlines():
        assert find_sensitive(line) == ()


def test_generate_from_db_reports_gaps_instead_of_padding(tmp_path: Path) -> None:
    database = tmp_path / "small.db"
    _build_sample_db(database)
    report = generate_from_db(database, tmp_path / "out", sample=100)
    assert report.generated < report.requested
    assert sum(report.per_slice.values()) == report.generated
    assert sum(report.gaps.values()) == report.requested - report.generated
    assert all(value >= 0 for value in report.gaps.values())


def test_find_sensitive_detects_each_family() -> None:
    assert "phone" in find_sensitive("联系我 13812345678")
    assert "email" in find_sensitive("mail: a.b@example.com")
    assert "url" in find_sensitive("see https://example.com/x")
    assert "id_card" in find_sensitive("身份证 11010119900101123X")
    assert find_sensitive("普通的一句话") == ()


def test_generic_surname_strategy_masks_non_subject_names() -> None:
    # Neither name is a subject id, and neither comes from a name blacklist:
    # the compound surname 欧阳 and the single surname 李 are matched by the
    # surname table, then replaced through the in-memory person mapping.
    masker = SensitiveMasker.from_corpus(
        (
            "我和欧阳娜娜一起做星河项目",
            "李四负责交付接口",
            "我叫王小明",
        ),
        ("u-1001",),
    )
    masked = masker.mask("我和欧阳娜娜一起做星河项目，李四负责交付接口")
    assert "欧阳娜娜" not in masked
    assert "李四" not in masked
    assert "person-" in masked
    # The mapping is stable for the same value.
    assert masker.mask("欧阳娜娜") == masker.mask("欧阳娜娜")


def test_address_masking_swallows_house_number_segment() -> None:
    text = "我住在杭州市西湖区文三路100号3栋502室"
    masker = SensitiveMasker.from_corpus((text,), ("u-1",))
    masked = masker.mask(text)
    assert "<ADDRESS>" in masked
    for fragment in ("文三路", "100号", "3栋", "502室"):
        assert fragment not in masked
    assert find_sensitive(masked) == ()


def test_self_check_is_structural_for_names_and_house_numbers() -> None:
    name_findings = find_sensitive("张三负责交付")
    assert any(item.startswith("name:") for item in name_findings)
    assert "house_number" in find_sensitive("我住在3栋502室")
    assert "address" in find_sensitive("文三路100号")
    assert find_sensitive("普通的一句话") == ()


def test_second_round_slot_free_names_and_hyphen_house_numbers() -> None:
    """Regressions from the second review round.

    The first-round fix kept a slot-based scanner, so a name that did not sit in
    one of the six patterns survived — and the self-check shared those slots, so
    it reported a clean run. These four cases are exactly what slipped through.
    """
    from eval.generate_from_db import SensitiveMasker, find_sensitive

    text = (
        "我叫王小明，朋友王小明喜欢养猫，跟张三讨论过，老张和阿杰也会来，"
        "欧阳娜娜负责前端，褚润良负责排版，"
        "我住在示例小区0-0-000，2026-01-02 那天出发"
    )
    masker = SensitiveMasker.from_corpus([text], ["stu-1"])
    masked = masker.mask(text)

    for name in ("王小明", "王小明", "张三", "老张", "阿杰", "欧阳娜娜", "褚润良"):
        assert name not in masked, name
    assert "0-0-000" not in masked
    # 时间语义必须留下，否则时序切片就废了
    assert "2026-01-02" in masked
    assert find_sensitive(masked) == ()


def test_self_check_does_not_share_the_masker_slot_patterns() -> None:
    """The self-check must flag a name the masker failed to mask.

    Feeding the raw text straight into ``find_sensitive`` is the check that the
    two implementations are actually independent: a shared blind spot would make
    this return ``()``.
    """
    from eval.generate_from_db import find_sensitive

    findings = find_sensitive("朋友王小明喜欢养猫")
    assert any(finding.startswith("name:") for finding in findings), findings
