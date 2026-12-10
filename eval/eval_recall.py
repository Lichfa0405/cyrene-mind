#!/usr/bin/env python3
"""S3-27 召回黄金集评分器（派发单 v3，只读输入文件）。

用法::

    python eval/eval_recall.py --memories uploads/memories.jsonl \
        --cases eval/golden_set.json --k 10 --out /tmp/report.json

引擎选择（按顺序）：
1. ``core_sqlite``：仓库里可导入 ``cyrene_mind.adapters.sqlite_store`` 时，
   用临时 SQLite 库灌入 ``memories.jsonl``，走真实 ``MemoryApplicationService.recall``；
2. ``baseline_bigram``：否则退回中文二元组 + 关键词覆盖打分的基线实现，
   并在 stdout / 报告 meta 里明确打印 ``engine=baseline_bigram``。

报告含 ``meta`` 与 ``overall`` 两个顶层键；``overall`` 给出 recall@k / MRR /
负例错误召回率 / 零结果率，逐条命中在 ``cases`` 里。输入文件一律只读。

负例判据默认是**严格口径**：只要返回非空就算错误召回，零结果率即负例中
「返回空」的比例。可用 ``--negative-score-threshold 0.05`` 放宽为
「top1 分数低于阈值视同空返回」；口径会记录进 ``meta.negative_scoring``。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cyrene_mind.domain.models import EventEnvelope

CATEGORIES: tuple[str, ...] = ("proper_noun", "profile", "event", "negative")
SCORABLE_STATUSES: frozenset[str] = frozenset({"ready", "demo"})
_STOP_SHINGLES: frozenset[str] = frozenset(
    {"我", "的", "在", "是", "了", "和", "有", "也", "都", "就"}
)


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    category: str
    query: str
    expected_memory_ids: tuple[str, ...]
    expected_keywords: tuple[str, ...]
    forbidden_keywords: tuple[str, ...]
    why: str
    source_ref: str
    status: str

    @property
    def scorable(self) -> bool:
        return self.status in SCORABLE_STATUSES and bool(self.query.strip())


@dataclass(frozen=True, slots=True)
class Retrieval:
    ids: tuple[str, ...]
    contents: tuple[str, ...]
    scores: tuple[float, ...] = ()


@dataclass(frozen=True, slots=True)
class Score:
    recall_at_k: float
    mrr: float
    false_recall: bool | None
    returned_ids: tuple[str, ...]
    hit: bool
    top1_score: float | None = None
    empty: bool | None = None


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _string_list(value: dict[str, Any], key: str, case_id: str) -> tuple[str, ...]:
    raw = value.get(key, [])
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError(f"case {case_id}: {key} must be a list of strings")
    return tuple(item.strip() for item in raw if item.strip())


def load_cases(path: Path) -> list[Case]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read cases {path}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        raise ValueError("cases file must be an object with a 'cases' list")

    cases: list[Case] = []
    seen: set[str] = set()
    for index, raw in enumerate(payload["cases"]):
        if not isinstance(raw, dict):
            raise ValueError(f"case #{index + 1} must be an object")
        case_id = str(raw.get("id", "")).strip()
        if not case_id or case_id in seen:
            raise ValueError(f"case #{index + 1}: missing or duplicate id {case_id!r}")
        seen.add(case_id)
        category = str(raw.get("category", "")).strip()
        if category not in CATEGORIES:
            raise ValueError(f"case {case_id}: unknown category {category!r}")
        cases.append(
            Case(
                id=case_id,
                category=category,
                query=str(raw.get("query", "")).strip(),
                expected_memory_ids=_string_list(raw, "expected_memory_ids", case_id),
                expected_keywords=_string_list(raw, "expected_keywords", case_id),
                forbidden_keywords=_string_list(raw, "forbidden_keywords", case_id),
                why=str(raw.get("why", "")).strip(),
                source_ref=str(raw.get("source_ref", "")).strip(),
                status=str(raw.get("status", "ready")).strip(),
            )
        )
    return cases


def load_memories(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"cannot read memories {path}: {exc}") from exc
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{number} is not valid JSON: {exc}") from exc
        if not isinstance(raw, dict) or not str(raw.get("id", "")).strip():
            raise ValueError(f"{path}:{number} needs a non-blank id")
        rows.append(
            {
                "id": str(raw["id"]).strip(),
                "kind": str(raw.get("kind", "semantic")).strip(),
                "content": str(raw.get("content", "")).strip(),
                "importance": raw.get("importance"),
                "created_at": str(raw.get("created_at", "2026-01-01T00:00:00Z")),
            }
        )
    return rows


def _normalise_utc(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        parsed = datetime(2026, 1, 1, tzinfo=UTC)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def core_available() -> bool:
    try:
        return importlib.util.find_spec("cyrene_mind.adapters.sqlite_store") is not None
    except (ImportError, ValueError):
        # find_spec raises when a parent package is not importable at all.
        return False


def default_configs() -> dict[str, Any]:
    """The two configs S3-27 scored: legacy baseline and current ``core``."""
    from cyrene_mind.application.pipeline import PipelineConfig

    return {
        "legacy": PipelineConfig(),
        "core": PipelineConfig(
            enable_ranking=True,
            enable_gate=True,
            enable_budget=True,
            max_chars=3500,
        ),
    }


def matrix_configs() -> dict[str, Any]:
    """The A0–A4 ablation matrix from the S3-28 dispatch."""
    from cyrene_mind.application.pipeline import PipelineConfig

    return {
        "A0": PipelineConfig(),
        "A1": PipelineConfig(enable_ranking=True),
        "A2": PipelineConfig(enable_ranking=True, enable_gate=True),
        "A3": PipelineConfig(
            enable_ranking=True,
            enable_gate=True,
            enable_budget=True,
            max_chars=3500,
        ),
        "A4": PipelineConfig(
            enable_ranking=True,
            enable_gate=True,
            enable_budget=True,
            max_chars=8000,
        ),
    }


def parse_configs(payload: object) -> dict[str, Any]:
    """Build ``PipelineConfig`` objects from ``{name: fields}`` JSON.

    ``recall_weights`` may be a nested object; it is expanded into
    :class:`RecallWeights` so callers can sweep fusion weights without touching
    Python. Unknown fields fail loudly instead of being silently dropped.
    """
    import dataclasses

    from cyrene_mind.application.pipeline import PipelineConfig
    from cyrene_mind.application.recall import RecallWeights

    if not isinstance(payload, Mapping):
        raise ValueError("config JSON must be an object of {name: config}")
    allowed = {field.name for field in dataclasses.fields(PipelineConfig)}
    configs: dict[str, Any] = {}
    for name, raw in payload.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("every config name must be a non-blank string")
        if not isinstance(raw, Mapping):
            raise ValueError(f"config {name!r} must be a JSON object")
        fields = dict(raw)
        weights = fields.pop("recall_weights", None)
        if weights is not None:
            if not isinstance(weights, Mapping):
                raise ValueError(f"config {name!r}.recall_weights must be an object")
            fields["recall_weights"] = RecallWeights(**dict(weights))
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"config {name!r} has unknown fields {sorted(unknown)}")
        configs[name] = PipelineConfig(**fields)
    if not configs:
        raise ValueError("config JSON selected no configs")
    return configs


def load_configs(spec: str) -> dict[str, Any]:
    """Load a config map from an inline JSON string or a file path."""
    text = spec.strip()
    if not text:
        raise ValueError("--config-json must not be empty")
    if text.startswith("{"):
        payload = json.loads(text)
    else:
        try:
            payload = json.loads(Path(text).read_text(encoding="utf-8"))
        except OSError as exc:
            raise ValueError(f"cannot read config file {text}: {exc}") from exc
    return parse_configs(payload)


def _materialize_store(
    rows: Sequence[dict[str, Any]], subject_id: str, tmpdir: str
) -> Any:
    """Load memories.jsonl into a temporary SQLite store and return it."""
    from cyrene_mind.adapters.sqlite_schema import create_schema_v1
    from cyrene_mind.adapters.sqlite_store import SQLiteStore

    db_path = Path(tmpdir) / "memories.sqlite"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        create_schema_v1(conn)
        for row in rows:
            content = row["content"]
            conn.execute(
                "INSERT INTO memories (id, subject_id, kind, content, importance, "
                "created_at, superseded_by, idempotency_key, content_sha256, "
                "confidence, valid_from, valid_to, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    subject_id,
                    row["kind"],
                    content,
                    row["importance"],
                    _normalise_utc(row["created_at"]),
                    None,
                    f"import::{row['id']}",
                    hashlib.sha256(content.encode()).hexdigest(),
                    0.9,
                    None,
                    None,
                    "{}",
                ),
            )
            # memories.jsonl carries no source_refs; synthesise one per record
            # so the Core's provenance gate can be exercised instead of
            # silently discarding every candidate.
            conn.execute(
                "INSERT INTO source_refs (memory_id, source_system, source_id, "
                "content_hash, session_id, message_id) VALUES (?, ?, ?, ?, ?, ?)",
                (row["id"], "memories_jsonl", row["id"], None, None, None),
            )
        conn.commit()
    finally:
        conn.close()
    return SQLiteStore(db_path)


def build_core_engines(
    rows: Sequence[dict[str, Any]],
    subject_id: str,
    tmpdir: str,
    configs: Mapping[str, Any] | None = None,
) -> dict[str, Callable[[str, int], Retrieval]]:
    """Load memories.jsonl into a SQLite store and run the real Core recall."""
    from cyrene_mind.application.service import MemoryApplicationService
    from cyrene_mind.domain.models import RecallQuery

    selected = dict(configs) if configs is not None else default_configs()
    store = _materialize_store(rows, subject_id, tmpdir)
    services = {
        name: MemoryApplicationService(store, _NoEvents(), config=config)
        for name, config in selected.items()
    }

    def make_retrieval(service: Any) -> Callable[[str, int], Retrieval]:
        def retrieve(query: str, k: int) -> Retrieval:
            result = service.recall(
                RecallQuery(subject_id=subject_id, query=query, limit=k)
            )
            hits = tuple(result)[:k]
            return Retrieval(
                tuple(hit.memory.record_id for hit in hits),
                tuple(hit.memory.content for hit in hits),
                tuple(float(hit.score) for hit in hits),
            )

        return retrieve

    return {name: make_retrieval(service) for name, service in services.items()}



def _bigrams(text: str) -> frozenset[str]:
    folded = text.casefold()
    tokens: set[str] = set()
    for match in re.finditer(r"[a-z0-9]{2,}|[\u4e00-\u9fff]", folded):
        token = match.group(0)
        if token not in _STOP_SHINGLES:
            tokens.add(token)
    for run in re.findall(r"[\u4e00-\u9fff]+", folded):
        for index in range(len(run) - 1):
            tokens.add(run[index : index + 2])
    return frozenset(tokens)


def build_bigram_engine(
    rows: Sequence[dict[str, Any]],
) -> dict[str, Callable[[str, int], Retrieval]]:
    """Explicitly labelled fallback: CJK bigram + keyword coverage."""

    def retrieve(query: str, k: int) -> Retrieval:
        wanted = _bigrams(query)
        scored: list[tuple[float, str, str]] = []
        for row in rows:
            content = row["content"]
            found = _bigrams(content)
            score = len(wanted & found) / len(wanted) if wanted else 0.0
            scored.append((score, row["id"], content))
        scored.sort(key=lambda item: (-item[0], item[1]))
        top = scored[:k]
        return Retrieval(
            tuple(item[1] for item in top),
            tuple(item[2] for item in top),
            tuple(max(0.0, item[0]) for item in top),
        )

    return {"baseline_bigram": retrieve}


def score_case(
    case: Case, retrieval: Retrieval, negative_score_threshold: float = 0.0
) -> Score:
    """Score one case.

    Negative cases use the strict rule by default: any non-empty return is an
    error.  With a positive ``negative_score_threshold``, a top1 score below
    the threshold is treated as an empty return instead.
    """
    top1_score: float | None = retrieval.scores[0] if retrieval.scores else None
    empty = not retrieval.ids
    if case.category == "negative":
        if not empty and negative_score_threshold > 0.0:
            empty = (top1_score or 0.0) < negative_score_threshold
        false_recall = not empty
        return Score(
            0.0, 0.0, false_recall, retrieval.ids, not false_recall, top1_score, empty
        )

    if case.expected_memory_ids:
        expected = set(case.expected_memory_ids)
        found = [
            position
            for position, rid in enumerate(retrieval.ids, start=1)
            if rid in expected
        ]
        recall = len(found) / len(expected)
        mrr = 1.0 / found[0] if found else 0.0
        hit = bool(found)
    elif case.expected_keywords:
        found = [
            position
            for position, content in enumerate(retrieval.contents, start=1)
            if all(word.casefold() in content for word in case.expected_keywords)
        ]
        recall = 1.0 if found else 0.0
        mrr = 1.0 / found[0] if found else 0.0
        hit = bool(found)
    else:
        return Score(0.0, 0.0, None, retrieval.ids, False, top1_score, empty)

    return Score(recall, mrr, None, retrieval.ids, hit, top1_score, empty)


def aggregate(scores: Sequence[Score], k: int) -> dict[str, Any]:
    answerable = [item for item in scores if item.false_recall is None]
    negatives = [item for item in scores if item.false_recall is not None]
    recall = _mean([item.recall_at_k for item in answerable])
    return {
        "case_count": len(scores),
        "answerable_count": len(answerable),
        "negative_count": len(negatives),
        f"recall@{k}": recall,
        "recall_at_k": recall,
        "mrr": _mean([item.mrr for item in answerable]),
        "negative_false_recall_rate": _mean(
            [1.0 if item.false_recall else 0.0 for item in negatives]
        ),
        "zero_result_rate": _mean(
            [1.0 if item.empty else 0.0 for item in negatives]
        ),
        "zero_result_rate_all": _mean([1.0 if item.empty else 0.0 for item in scores]),
        "positive_zero_result_rate": _mean(
            [1.0 if item.empty else 0.0 for item in answerable]
        ),
        "mean_top1_score": _mean(
            [
                item.top1_score
                for item in answerable
                if item.top1_score is not None
            ]
        ),
    }


def _config_to_dict(config: Any) -> dict[str, Any]:
    import dataclasses

    payload: dict[str, Any] = {}
    for field in dataclasses.fields(config):
        value = getattr(config, field.name)
        if field.name == "recall_weights" and value is not None:
            payload[field.name] = {
                "keyword": value.keyword,
                "freshness": value.freshness,
                "vector": value.vector,
                "char_weight": value.char_weight,
            }
        else:
            payload[field.name] = value
    return payload


def _decompose_cases(
    rows: Sequence[dict[str, Any]],
    subject_id: str,
    tmpdir: str,
    cases: Sequence[Case],
    config: Any,
    config_name: str,
    ids: Sequence[str],
    k: int,
) -> list[dict[str, Any]]:
    """Return per-candidate score decomposition for the requested cases."""
    from cyrene_mind.application.service import MemoryApplicationService
    from cyrene_mind.domain.models import RecallQuery

    wanted = set(ids)
    decomp_dir = Path(tmpdir) / "decompose"
    decomp_dir.mkdir(parents=True, exist_ok=True)
    store = _materialize_store(rows, subject_id, str(decomp_dir))
    service = MemoryApplicationService(store, _NoEvents(), config=config)
    importance_by_id = {row["id"]: row.get("importance") for row in rows}

    blocks: list[dict[str, Any]] = []
    for case in cases:
        if case.id not in wanted or not case.scorable:
            continue
        result = service.recall(RecallQuery(subject_id=subject_id, query=case.query, limit=k))
        ranked = result.ranked
        weights = ranked.stats.effective_weights
        all_items = ranked.items
        all_ids = [item.record.record_id for item in all_items]
        expected = set(case.expected_memory_ids)
        expected_rank = next(
            (index for index, rid in enumerate(all_ids, start=1) if rid in expected),
            None,
        )
        top: list[dict[str, Any]] = []
        for index, item in enumerate(all_items[:k], start=1):
            is_expected = item.record.record_id in expected or (
                bool(case.expected_keywords)
                and all(
                    word.casefold() in item.record.content.casefold()
                    for word in case.expected_keywords
                )
            )
            top.append(
                {
                    "rank": index,
                    "id": item.record.record_id,
                    "keyword_score": item.keyword_score,
                    "freshness_score": item.freshness_score,
                    "vector_score": item.vector_score,
                    "importance": importance_by_id.get(item.record.record_id),
                    "keyword_contribution": item.keyword_score * weights.keyword,
                    "freshness_contribution": item.freshness_score * weights.freshness,
                    "vector_contribution": item.vector_score * weights.vector,
                    "final_score": item.score,
                    "matched_terms": list(item.matched_terms),
                    "is_expected": is_expected,
                    "content": item.record.content,
                }
            )
        expected_items = [
            item for item in all_items if item.record.record_id in expected
        ]
        blocks.append(
            {
                "id": case.id,
                "category": case.category,
                "query": case.query,
                "config": config_name,
                "expected_memory_ids": list(case.expected_memory_ids),
                "expected_keywords": list(case.expected_keywords),
                "expected_rank": expected_rank,
                "ranked_count": len(all_items),
                "effective_weights": {
                    "keyword": weights.keyword,
                    "freshness": weights.freshness,
                    "vector": weights.vector,
                },
                "note": "importance 不参与打分；字段仅作记录",
                "expected_scores": [
                    {
                        "id": item.record.record_id,
                        "keyword_score": item.keyword_score,
                        "freshness_score": item.freshness_score,
                        "keyword_contribution": item.keyword_score * weights.keyword,
                        "freshness_contribution": item.freshness_score * weights.freshness,
                        "final_score": item.score,
                        "matched_terms": list(item.matched_terms),
                    }
                    for item in expected_items
                ],
                "top": top,
            }
        )
    return blocks


def run(
    memories_path: Path,
    cases_path: Path,
    subject_id: str,
    k: int,
    negative_score_threshold: float = 0.0,
    configs: Mapping[str, Any] | None = None,
    decompose: Sequence[str] = (),
    decompose_k: int = 10,
    decompose_config: str | None = None,
) -> dict[str, Any]:
    cases = load_cases(cases_path)
    rows = load_memories(memories_path)
    scorable = [case for case in cases if case.scorable]
    pending = [case.id for case in cases if not case.scorable]

    use_core = core_available()
    if not use_core and configs:
        raise ValueError("--config-json/--matrix requires the cyrene_mind Core, "
                         "but it is not importable here")
    selected = dict(configs) if configs is not None else default_configs()
    with tempfile.TemporaryDirectory(prefix="s3-27-") as tmpdir:
        engines = (
            build_core_engines(rows, subject_id, tmpdir, selected)
            if use_core
            else build_bigram_engine(rows)
        )
        engine = "core_sqlite" if use_core else "baseline_bigram"
        scores: dict[str, dict[str, Score]] = {}
        for name, retrieve in engines.items():
            scores[name] = {
                case.id: score_case(case, retrieve(case.query, k), negative_score_threshold)
                for case in scorable
            }

        primary = "core" if "core" in scores else next(iter(scores))
        decompositions: list[dict[str, Any]] = []
        if decompose:
            target = decompose_config or primary
            if target not in selected:
                raise ValueError(
                    f"--decompose-config {target!r} not in {sorted(selected)}"
                )
            decompositions = _decompose_cases(
                rows,
                subject_id,
                tmpdir,
                scorable,
                selected[target],
                target,
                decompose,
                decompose_k,
            )

    case_rows: list[dict[str, Any]] = []
    for case in cases:
        row: dict[str, Any] = {
            "id": case.id,
            "category": case.category,
            "status": case.status,
            "query": case.query,
            "expected_memory_ids": list(case.expected_memory_ids),
            "expected_keywords": list(case.expected_keywords),
            "why": case.why,
            "source_ref": case.source_ref,
            "scored": case.scorable,
        }
        for name in engines:
            if case.scorable:
                score = scores[name][case.id]
                row[name] = {
                    "returned_ids": list(score.returned_ids),
                    "returned_count": len(score.returned_ids),
                    "top1_score": score.top1_score,
                    "empty": score.empty,
                    "hit": score.hit,
                    "recall_at_k": score.recall_at_k,
                    "mrr": score.mrr,
                    "false_recall": score.false_recall,
                }
            else:
                row[name] = {
                    "returned_ids": [],
                    "returned_count": 0,
                    "top1_score": None,
                    "empty": None,
                    "hit": False,
                    "recall_at_k": 0.0,
                    "mrr": 0.0,
                    "false_recall": None,
                }
        case_rows.append(row)

    overall = aggregate(list(scores[primary].values()), k)
    overall["baseline"] = primary
    by_category: dict[str, Any] = {}
    by_category_by_baseline: dict[str, dict[str, Any]] = {}
    for name, per_case in scores.items():
        by_category_by_baseline[name] = {}
        for category in CATEGORIES:
            subset = [
                per_case[case.id]
                for case in scorable
                if case.category == category
            ]
            if subset:
                by_category_by_baseline[name][category] = aggregate(subset, k)
    for category in CATEGORIES:
        subset = [
            scores[primary][case.id]
            for case in scorable
            if case.category == category
        ]
        if subset:
            by_category[category] = aggregate(subset, k)

    return {
        "meta": {
            "engine": engine,
            "engine_detail": (
                "cyrene_mind.adapters.sqlite_store + MemoryApplicationService.recall"
                if use_core
                else "CJK bigram + keyword coverage (explicit fallback)"
            ),
            "primary_baseline": primary,
            "k": k,
            "memories_file": str(memories_path),
            "cases_file": str(cases_path),
            "memory_count": len(rows),
            "scorable_count": len(scorable),
            "pending_count": len(pending),
            "pending_ids": pending,
            "baselines": list(engines),
            "configs": {
                name: _config_to_dict(config) for name, config in selected.items()
            },
            "negative_scoring": {
                "rule": (
                    "nonempty_is_error"
                    if negative_score_threshold <= 0.0
                    else "top1_below_threshold_is_empty"
                ),
                "score_threshold": negative_score_threshold,
                "description": (
                    "负例只要返回非空即算错误召回；零结果率=负例返回空的比例"
                    if negative_score_threshold <= 0.0
                    else f"负例 top1 分数低于 {negative_score_threshold} 视同空返回"
                ),
            },
        },
        "overall": overall,
        "by_baseline": {
            name: aggregate(list(per_case.values()), k)
            for name, per_case in scores.items()
        },
        "by_category": by_category,
        "by_category_by_baseline": by_category_by_baseline,
        "decompositions": decompositions,
        "cases": case_rows,

    }


class _NoEvents:
    """EventRepository stub: recall() never touches the event log."""

    def append_event(self, event: object, *, idempotency_key: str) -> None:
        raise NotImplementedError

    def get_event(self, event_id: str) -> EventEnvelope | None:
        return None


def _fmt_score(value: float | None) -> str:
    return "—" if value is None else f"{value:.3f}"


def render_table(report: dict[str, Any]) -> str:
    meta = report["meta"]
    k = meta["k"]
    lines = [
        f"# S3-27/28 召回黄金集基线（k={k}）",
        "",
        f"engine={meta['engine']}（{meta['engine_detail']}）",
        f"记忆 {meta['memory_count']} 条，可评分 {meta['scorable_count']} 条，"
        f"待数据 {meta['pending_count']} 条。",
        "",
        f"| config | recall@{k} | MRR | 负例错误率 | 负例零结果率 | 正例零结果率 "
        "| 全体零结果率 | 正例平均 top1 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, summary in report["by_baseline"].items():
        lines.append(
            f"| {name} | {summary[f'recall@{k}']:.3f} | {summary['mrr']:.3f} "
            f"| {summary['negative_false_recall_rate'] * 100:.1f}% "
            f"| {summary['zero_result_rate'] * 100:.1f}% "
            f"| {summary['positive_zero_result_rate'] * 100:.1f}% "
            f"| {summary['zero_result_rate_all'] * 100:.1f}% "
            f"| {_fmt_score(summary['mean_top1_score'])} |"
        )
    lines.extend(
        [
            "",
            f"负例口径：{meta['negative_scoring']['description']}",
            "",
            "## 分类别（每组配置分项）",
            "",
            f"| config | 类别 | 题数 | recall@{k} | MRR | 负例错误率 | 零结果率 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    by_category_by_baseline = report.get("by_category_by_baseline", {})
    for name, categories in by_category_by_baseline.items():
        for category, summary in categories.items():
            lines.append(
                f"| {name} | {category} | {summary['case_count']} "
                f"| {summary[f'recall@{k}']:.3f} | {summary['mrr']:.3f} "
                f"| {summary['negative_false_recall_rate'] * 100:.1f}% "
                f"| {summary['zero_result_rate'] * 100:.1f}% |"
            )

    decompositions = report.get("decompositions") or []
    if decompositions:
        lines.extend(
            [
                "",
                "## 候选池分数分解",
                "",
                "| 配置 | case | 正解名次 | 候选数 | 有效权重(kw/fresh/vec) |",
                "|---|---|---|---|---|",
            ]
        )
        for block in decompositions:
            w = block["effective_weights"]
            rank = block["expected_rank"]
            lines.append(
                f"| {block['config']} | {block['id']} | "
                f"{'未进池' if rank is None else rank} | {block['ranked_count']} "
                f"| {w['keyword']:.3f}/{w['freshness']:.3f}/{w['vector']:.3f} |"
            )
        for block in decompositions:
            lines.extend(
                [
                    "",
                    f"### {block['id']} · {block['query']}",
                    "",
                    f"- 正解：{', '.join(block['expected_memory_ids']) or '（关键词判定）'}",
                    f"- 正解名次：{'未进候选池' if block['expected_rank'] is None else block['expected_rank']}"
                    f" / {block['ranked_count']}",
                    f"- 有效权重：keyword={block['effective_weights']['keyword']:.4f}，"
                    f"freshness={block['effective_weights']['freshness']:.4f}，"
                    f"vector={block['effective_weights']['vector']:.4f}",
                    "",
                    "| rank | id | keyword | freshness | vector | kw 贡献 | fresh 贡献 "
                    "| final | 正解? | 内容 |",
                    "|---|---|---|---|---|---|---|---|---|---|",
                ]
            )
            for item in block["top"]:
                content = item["content"].replace("|", "\\|")[:48]
                lines.append(
                    f"| {item['rank']} | {item['id']} | {item['keyword_score']:.4f} "
                    f"| {item['freshness_score']:.4f} | {item['vector_score']:.4f} "
                    f"| {item['keyword_contribution']:.4f} "
                    f"| {item['freshness_contribution']:.4f} "
                    f"| {item['final_score']:.4f} "
                    f"| {'是' if item['is_expected'] else ''} | {content} |"
                )
            if block["expected_scores"]:
                for expected in block["expected_scores"]:
                    lines.append(
                        f"| 正解 | {expected['id']} | {expected['keyword_score']:.4f} "
                        f"| {expected['freshness_score']:.4f} | 0.0000 "
                        f"| {expected['keyword_contribution']:.4f} "
                        f"| {expected['freshness_contribution']:.4f} "
                        f"| {expected['final_score']:.4f} | 是 | "
                        f"匹配词 {', '.join(expected['matched_terms'])} |"
                    )

    primary = meta["primary_baseline"]
    lines.extend(
        [
            "",
            f"## 逐条命中（{primary}）",
            "",
            f"| id | 类别 | 命中 | 空结果 | top1 分数 | 返回前 {k} |",
            "|---|---|---|---|---|---|",
        ]
    )
    for row in report["cases"]:
        if not row["scored"]:
            lines.append(f"| {row['id']} | {row['category']} | 待数据 | — | — | — |")
            continue
        returned = ", ".join(row[primary]["returned_ids"][:3]) or "—"
        top1 = row[primary]["top1_score"]
        top1_text = "—" if top1 is None else f"{top1:.3f}"
        empty = row[primary]["empty"]
        empty_text = "—" if empty is None else ("是" if empty else "否")
        lines.append(
            f"| {row['id']} | {row['category']} | "
            f"{'是' if row[primary]['hit'] else '否'} | {empty_text} | {top1_text} "
            f"| {returned} |"
        )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python eval/eval_recall.py")
    parser.add_argument("--memories", type=Path, required=True, help="memories.jsonl 路径")
    parser.add_argument(
        "--cases",
        type=Path,
        default=Path(__file__).resolve().parent / "golden_set.json",
        help="黄金集路径（默认 eval/golden_set.json）",
    )
    parser.add_argument("--k", type=int, default=10, help="召回截断位置（默认 10）")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("/tmp/report.json"),
        help="JSON 报告输出路径",
    )
    parser.add_argument("--subject", default="100000000", help="subject_id")
    parser.add_argument(
        "--negative-score-threshold",
        type=float,
        default=0.0,
        help=(
            "负例 top1 分数低于该值视同空返回；默认 0 表示返回非空即错误召回"
        ),
    )
    parser.add_argument(
        "--config-json",
        default=None,
        help=(
            "配置组：内联 JSON 或文件路径，形如 "
            '{"A0": {"enable_ranking": false}, "A3": {"enable_ranking": true, '
            '"enable_gate": true, "enable_budget": true, "max_chars": 3500}}'
        ),
    )
    parser.add_argument(
        "--matrix",
        action="store_true",
        help="使用内置 A0–A4 消融矩阵（与 --config-json 互斥）",
    )
    parser.add_argument(
        "--decompose",
        default="",
        help="逗号分隔的 case id，打印候选池前 N 的分数分解",
    )
    parser.add_argument("--decompose-k", type=int, default=10)
    parser.add_argument(
        "--decompose-config",
        default=None,
        help="分解使用的配置名（默认主配置）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.k < 1:
        raise SystemExit("--k must be >= 1")
    if args.negative_score_threshold < 0.0:
        raise SystemExit("--negative-score-threshold must be >= 0")
    if args.config_json and args.matrix:
        raise SystemExit("--config-json and --matrix are mutually exclusive")
    try:
        if args.config_json:
            configs = load_configs(args.config_json)
        elif args.matrix:
            configs = matrix_configs()
        else:
            configs = None
        report = run(
            args.memories,
            args.cases,
            args.subject,
            args.k,
            args.negative_score_threshold,
            configs=configs,
            decompose=tuple(
                part.strip() for part in args.decompose.split(",") if part.strip()
            ),
            decompose_k=args.decompose_k,
            decompose_config=args.decompose_config,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    table = render_table(report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    sys.stdout.write(f"engine={report['meta']['engine']}\n")
    sys.stdout.write(table + "\n")
    sys.stderr.write(f"wrote {args.out}\n")
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
