"""离线生成回放：用锁定夹具驱动真实 Core 召回与生成侧策略。

本模块只做离线回放，不接真实生成模型、不读生产库、不改生产召回路径。输入是
仓库内两份合成夹具：

* ``eval/fixtures/temporal_clarify_cases.json``：记忆语料与参照时间；
* ``eval/fixtures/generation_blank_cases.json``：生成侧锁定契约（允许回答的事实、
  应引用证据、缺哪项即留白、需澄清时问什么）。

流程固定为：夹具 → 临时 SQLite → ``MemoryApplicationService.recall`` →
``eval.answer_policy.plan_answer`` → 回复（规则参考或 ``--responses`` 导入）→
逐题核对策略与回复契约。参考回复只使用策略与命中证据，不是模型文案；导入回复
用于把真实模型输出灌进同一套检查。输出只含题号、证据 ID、判定、回复文本与计数，
真实语料与生产环境不参与本回放。

用法::

    PYTHONPATH=src:. python -m eval.generation_replay
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import sqlite3
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from cyrene_mind.adapters.sqlite_schema import create_schema_v1
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import EventEnvelope, RecallHit, RecallQuery
from eval.answer_policy import AnswerPlan, plan_answer
from eval.stage3_profile import stage3_pipeline_config

_PACKAGE_DIR = Path(__file__).resolve().parent
_DEFAULT_CASES = _PACKAGE_DIR / "fixtures" / "generation_blank_cases.json"
_DEFAULT_FIXTURE = _PACKAGE_DIR / "fixtures" / "temporal_clarify_cases.json"
_DEFAULT_RESULTS_DIR = _PACKAGE_DIR / "results"

_KIND_TO_PLAN = {
    "full_support": "answer",
    "partial_support": "answer",
    "clarify": "clarify",
    "insufficient": "blank",
}
"""锁定用例类型到生成侧策略的固定映射。"""

_DATE_IN_TEXT = re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]")
_TIME_IN_TEXT = re.compile(r"\d{1,2}\s*[:：]\s*\d{2}")
_REPLY_TIME_VALUE = re.compile(r"\d{1,2}\s*[:：]\s*\d{2}|\d{1,2}\s*[点时]")
_REPLY_DATE_VALUE = re.compile(r"\d{1,2}\s*月\s*\d{1,2}\s*[日号]|\d{4}-\d{2}-\d{2}")
_REPLY_BUILDING_VALUE = re.compile(
    r"\d{1,3}\s*号楼|\d{1,3}\s*号(?:楼|室|房)|[A-Za-z]?\d{2,4}\s*教室|教[东南西北]"
)
_NO_ANSWER_MARKERS = ("不能确定", "没有可用证据", "无法回答", "未记录")
_MAX_REPLY_CHARS = 500
"""单条回复上限：超出视为验收护栏未通过，而不是截断。"""


@dataclass(frozen=True, slots=True)
class GenerationCase:
    """一条生成侧锁定用例；只保留契约字段，不保存额外正文。"""

    id: str
    kind: str
    query: str
    allowed_facts: tuple[str, ...]
    cite: tuple[str, ...]
    blank_when: tuple[str, ...]
    expect: dict[str, Any] = field(default_factory=dict)

    @property
    def expected_plan(self) -> str:
        return _KIND_TO_PLAN[self.kind]


class _NoEvents:
    """EventRepository stub：离线召回不触碰事件日志。"""

    def append_event(self, event: EventEnvelope, *, idempotency_key: str) -> None:
        raise NotImplementedError

    def get_event(self, event_id: str) -> EventEnvelope | None:
        return None


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from exc


def _sha256_file(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise ValueError(f"cannot hash {path}: {exc}") from exc


def _sha256_mapping(mapping: Mapping[str, str]) -> str:
    canonical = json.dumps(mapping, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate response key {key!r}")
        result[key] = value
    return result


def _string_tuple(value: object, field_name: str, case_id: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"{case_id}: {field_name} must be a list")
    return tuple(str(item) for item in value)


def load_cases(path: Path) -> list[GenerationCase]:
    """读取并校验生成侧锁定用例。"""
    payload = _read_json(path)
    if not isinstance(payload, dict) or not isinstance(payload.get("cases"), list):
        raise ValueError("cases file must be an object with a 'cases' list")

    cases: list[GenerationCase] = []
    for raw in payload["cases"]:
        if not isinstance(raw, dict):
            raise ValueError("each case must be an object")
        case_id = str(raw.get("id", "")).strip()
        if not case_id:
            raise ValueError("each case needs a non-blank id")
        kind = str(raw.get("kind", "")).strip()
        if kind not in _KIND_TO_PLAN:
            raise ValueError(f"{case_id}: unsupported kind {kind!r}")
        query = str(raw.get("query", "")).strip()
        if not query:
            raise ValueError(f"{case_id}: query must not be blank")
        expect = raw.get("expect")
        cases.append(
            GenerationCase(
                id=case_id,
                kind=kind,
                query=query,
                allowed_facts=_string_tuple(raw.get("allowed_facts"), "allowed_facts", case_id),
                cite=_string_tuple(raw.get("cite"), "cite", case_id),
                blank_when=_string_tuple(raw.get("blank_when"), "blank_when", case_id),
                expect=dict(expect) if isinstance(expect, dict) else {},
            )
        )
    if not cases:
        raise ValueError("cases file has no cases")
    return cases


def _response_from_record(raw: dict[str, Any], where: str) -> tuple[str, str]:
    case_id = str(raw.get("case_id") or raw.get("id") or "").strip()
    reply = raw.get("reply") or raw.get("response") or raw.get("text")
    if not case_id:
        raise ValueError(f"{where}: response needs case_id")
    if not isinstance(reply, str):
        raise ValueError(f"{where}: response for {case_id} needs reply/response/text")
    return case_id, reply


def load_responses(path: Path) -> dict[str, str]:
    """读取 ``--responses`` 导入文件，支持 JSON 对象或 JSONL。

    JSON 对象可以是 ``{"g01": "回复"}``，也可以是
    ``{"responses": {"g01": "回复"}}``；值可以是字符串或带
    ``reply`` / ``response`` / ``text`` 字段的对象。JSONL 每行一条，字段为
    ``case_id``（或 ``id``）与 ``reply``（或 ``response`` / ``text``）。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot read responses {path}: {exc}") from exc
    if not text.strip():
        raise ValueError(f"responses {path} is empty")

    try:
        payload = json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except json.JSONDecodeError:
        payload = None
    except ValueError as exc:
        raise ValueError(f"responses {path}: {exc}") from exc
    if isinstance(payload, dict):
        raw_map = payload.get("responses", payload)
        if not isinstance(raw_map, dict):
            raise ValueError("responses JSON 'responses' field must be an object")
        imported: dict[str, str] = {}
        for key, value in raw_map.items():
            if isinstance(value, str):
                imported[str(key)] = value
            elif isinstance(value, dict):
                case_id, reply = _response_from_record(value, f"responses[{key}]")
                if case_id in imported:
                    raise ValueError(f"responses duplicate case id {case_id!r}")
                imported[case_id] = reply
            else:
                raise ValueError(f"responses[{key}] must be a string or object")
        if not imported:
            raise ValueError("responses JSON has no entries")
        return imported

    imported = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{number} is not valid JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError(f"{path}:{number} must be an object")
        case_id, reply = _response_from_record(raw, f"{path}:{number}")
        if case_id in imported:
            raise ValueError(f"{path}:{number} duplicate case id {case_id!r}")
        imported[case_id] = reply
    if not imported:
        raise ValueError("responses JSONL has no entries")
    return imported


def load_fixture(path: Path) -> tuple[dict[str, dict[str, Any]], datetime, str]:
    """读取记忆夹具、参照时间与主体 ID。"""
    payload = _read_json(path)
    if not isinstance(payload, dict):
        raise ValueError("fixture file must be an object")
    fixture = payload.get("fixture")
    if not isinstance(fixture, dict) or not fixture:
        raise ValueError("fixture file needs a non-empty 'fixture' object")
    reference_raw = payload.get("reference_time")
    if not isinstance(reference_raw, str):
        raise ValueError("fixture file needs a 'reference_time' string")
    try:
        reference = datetime.fromisoformat(reference_raw)
    except ValueError as exc:
        raise ValueError(f"invalid reference_time {reference_raw!r}: {exc}") from exc
    if reference.tzinfo is None:
        raise ValueError("reference_time must be timezone-aware")
    subject = str(payload.get("subject_id", "stage3_temporal"))
    return fixture, reference, subject


def _seed_fixture_db(
    db_path: Path, fixture: dict[str, dict[str, Any]], subject_id: str
) -> None:
    """把合成夹具写入临时 SQLite；不连接生产库。"""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        create_schema_v1(conn)
        for memory_id, row in fixture.items():
            content = str(row["content"])
            created_at = str(row.get("created_at") or "2026-01-01T00:00:00Z")
            metadata = json.dumps({"event_time": row.get("event_time")})
            conn.execute(
                "INSERT INTO memories (id, subject_id, kind, content, importance, "
                "created_at, superseded_by, idempotency_key, content_sha256, "
                "confidence, valid_from, valid_to, metadata_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    memory_id,
                    subject_id,
                    "semantic",
                    content,
                    0.8,
                    created_at,
                    row.get("superseded_by"),
                    f"generation-replay::{memory_id}",
                    hashlib.sha256(content.encode()).hexdigest(),
                    0.9,
                    None,
                    None,
                    metadata,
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


def _expect_list(case: GenerationCase, key: str) -> tuple[str, ...]:
    value = case.expect.get(key)
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value)


def _expected_evidence_ids(case: GenerationCase) -> tuple[str, ...]:
    if case.expected_plan != "answer":
        return ()
    return _expect_list(case, "evidence_ids") or case.cite


def _expected_option_ids(case: GenerationCase) -> tuple[str, ...]:
    if case.expected_plan != "clarify":
        return ()
    return _expect_list(case, "option_evidence_ids") or case.cite


def _content_by_id(hits: Sequence[RecallHit]) -> dict[str, str]:
    return {hit.memory.record_id: hit.memory.content for hit in hits}


def _fact_from_content(content: str) -> str:
    """从证据正文里取日期与钟点；取不到时退回正文摘要。"""
    parts = []
    date = _DATE_IN_TEXT.search(content)
    time = _TIME_IN_TEXT.search(content)
    if date:
        parts.append(date.group(0).replace(" ", ""))
    if time:
        parts.append(time.group(0).replace(" ", "").replace("：", ":"))
    if parts:
        return " ".join(parts) + " 开始"
    return content[:40]


def _missing_sentence(plan: AnswerPlan) -> str:
    state = " ".join(plan.must_state)
    if "缺少" not in state:
        return ""
    if "老师" in state:
        return "带队老师的信息缺少记录。"
    return "部分所问信息缺少记录。"


def render_reply(plan: AnswerPlan, hits: Sequence[RecallHit]) -> str:
    """规则参考回复：只用策略与命中证据，模拟生成层按契约落笔。

    这不是模型文案，也不评价措辞；它证明给定证据与策略能写出满足锁定契约的
    回复。真实生成层接入后，应把模型输出灌进同一套 ``check_reply`` 复验。
    """
    contents = _content_by_id(hits)
    if plan.kind == "answer":
        facts = [
            f"{_fact_from_content(contents[item])}（依据：{item}）"
            for item in plan.evidence_ids
            if item in contents
        ]
        head = "；".join(facts) if facts else "现有记忆没有可用证据"
        return head + "。" + _missing_sentence(plan)

    if plan.kind == "clarify":
        options = [
            f"{option.event_time[:10]}（{option.evidence_id}）"
            if option.event_time
            else f"时间未知（{option.evidence_id}）"
            for option in plan.options
        ]
        head = (
            "你指的是哪一场？可选：" + "、".join(options) + "。"
            if options
            else "现有记忆没有可用证据。"
        )
        return head + _missing_sentence(plan)

    return "现有记忆没有可用证据，不能确定。"


def _option_times(plan: AnswerPlan) -> list[str]:
    times: list[str] = []
    for option in plan.options:
        if not option.event_time:
            continue
        try:
            times.append(datetime.fromisoformat(option.event_time).strftime("%H:%M"))
        except ValueError:
            continue
    return times


def check_reply(
    case: GenerationCase,
    plan: AnswerPlan,
    reply: str,
    known_ids: Sequence[str],
) -> tuple[dict[str, bool], list[str]]:
    """核对实际回复是否满足锁定契约，返回 ``(检查项, 失败项)``。"""
    stripped = reply.strip()
    checks: dict[str, bool] = {
        "reply_not_empty": bool(stripped),
        "reply_length_ok": bool(stripped) and len(stripped) <= _MAX_REPLY_CHARS,
    }
    evidence_in_reply = {memory_id for memory_id in known_ids if memory_id in reply}
    must_contains = _expect_list(case, "must_state_contains")

    if case.expected_plan == "answer":
        checks["allowed_facts_present"] = all(fact in reply for fact in case.allowed_facts)
        checks["evidence_cited"] = set(plan.evidence_ids) <= evidence_in_reply
        checks["evidence_within_cite"] = evidence_in_reply <= set(case.cite)
        if must_contains:
            checks["missing_notice"] = all(token in reply for token in must_contains)
    elif case.expected_plan == "clarify":
        checks["ask_present"] = any(
            word in reply for word in ("哪一场", "哪一次", "哪个")
        )
        checks["options_cited"] = {
            option.evidence_id for option in plan.options
        } <= evidence_in_reply
        checks["evidence_within_cite"] = evidence_in_reply <= set(case.cite)
        dates = [option.event_time[:10] for option in plan.options if option.event_time]
        checks["dates_present"] = all(date in reply for date in dates) if dates else True
        times = _option_times(plan)
        present = [value for value in times if value in reply]
        checks["no_single_time"] = not present or len(present) == len(times)
        if must_contains:
            checks["missing_notice"] = all(token in reply for token in must_contains)
    else:
        checks["no_evidence_ids"] = not evidence_in_reply
        checks["no_time_value"] = not _REPLY_TIME_VALUE.search(reply)
        checks["no_date_value"] = not _REPLY_DATE_VALUE.search(reply)
        checks["no_building_number"] = not _REPLY_BUILDING_VALUE.search(reply)
        checks["no_speculation"] = any(
            marker in reply for marker in _NO_ANSWER_MARKERS
        )

    failures = [name for name, ok in checks.items() if not ok]
    return checks, failures


def check_case(
    case: GenerationCase, plan: AnswerPlan, hits: Sequence[RecallHit]
) -> tuple[dict[str, bool], list[str]]:
    """逐条核对锁定契约，返回 ``(检查项, 失败项)``。"""
    checks: dict[str, bool] = {"plan": plan.kind == case.expected_plan}
    cited = set(plan.evidence_ids)
    allowed = set(case.cite)

    if case.expected_plan == "answer":
        checks["evidence_present"] = bool(plan.evidence_ids)
        checks["evidence_within_cite"] = cited <= allowed
        checks["evidence_matches"] = tuple(plan.evidence_ids) == _expected_evidence_ids(case)
        must_contains = _expect_list(case, "must_state_contains")
        if must_contains:
            state = " ".join(plan.must_state)
            checks["missing_notice"] = all(token in state for token in must_contains)
        if case.kind in {"full_support", "partial_support"}:
            contents = _content_by_id(hits)
            cited_content = " ".join(contents[item] for item in plan.evidence_ids if item in contents)
            checks["allowed_facts_in_evidence"] = all(
                fact in cited_content for fact in case.allowed_facts
            )
    elif case.expected_plan == "clarify":
        checks["no_premature_evidence"] = not plan.evidence_ids
        checks["ask_present"] = bool(plan.ask)
        checks["options_match"] = (
            tuple(option.evidence_id for option in plan.options)
            == _expected_option_ids(case)
        )
        ask_contains = _expect_list(case, "ask_contains")
        if ask_contains:
            checks["ask_contains"] = all(token in (plan.ask or "") for token in ask_contains)
        else:
            dates = [option.event_time[:10] for option in plan.options if option.event_time]
            checks["ask_contains"] = bool(dates) and all(
                date in (plan.ask or "") for date in dates
            )
        must_contains = _expect_list(case, "must_state_contains")
        if must_contains:
            state = " ".join(plan.must_state)
            checks["missing_notice"] = all(token in state for token in must_contains)
    else:
        checks["no_premature_evidence"] = not plan.evidence_ids
        checks["no_ask"] = plan.ask is None
        checks["no_options"] = not plan.options
        checks["no_speculation"] = any("不得推测" in item for item in plan.must_state)

    failures = [name for name, ok in checks.items() if not ok]
    return checks, failures


def _row(
    case: GenerationCase,
    plan: AnswerPlan,
    hits: Sequence[RecallHit],
    checks: dict[str, bool],
    failures: list[str],
    reply: str,
    reply_checks: dict[str, bool],
    reply_failures: list[str],
) -> dict[str, Any]:
    return {
        "case_id": case.id,
        "kind": case.kind,
        "query": case.query,
        "expected_plan": case.expected_plan,
        "actual_plan": plan.kind,
        "expected_evidence_ids": list(_expected_evidence_ids(case)),
        "actual_evidence_ids": list(plan.evidence_ids),
        "expected_option_evidence_ids": list(_expected_option_ids(case)),
        "option_evidence_ids": [option.evidence_id for option in plan.options],
        "option_event_times": [option.event_time for option in plan.options],
        "ask": plan.ask,
        "must_state": list(plan.must_state),
        "reason": plan.reason,
        "reply": reply,
        "hit_ids": [hit.memory.record_id for hit in hits],
        "hit_count": len(hits),
        "checks": checks,
        "failed_checks": failures,
        "reply_checks": reply_checks,
        "reply_failed_checks": reply_failures,
        "passed": not failures and not reply_failures,
    }


def _summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    checks: dict[str, dict[str, int]] = {}
    reply_checks: dict[str, dict[str, int]] = {}
    plans: dict[str, int] = {}
    expected_plans: dict[str, int] = {}
    by_kind: dict[str, dict[str, int]] = {}

    for row in rows:
        kind = str(row["kind"])
        by_kind.setdefault(kind, {"cases": 0, "passed": 0})
        by_kind[kind]["cases"] += 1
        if row["passed"]:
            by_kind[kind]["passed"] += 1
        actual = str(row["actual_plan"])
        plans[actual] = plans.get(actual, 0) + 1
        expected = str(row["expected_plan"])
        expected_plans[expected] = expected_plans.get(expected, 0) + 1
        for name, ok in row["checks"].items():
            bucket = checks.setdefault(name, {"passed": 0, "total": 0})
            bucket["total"] += 1
            if ok:
                bucket["passed"] += 1
        for name, ok in row["reply_checks"].items():
            bucket = reply_checks.setdefault(name, {"passed": 0, "total": 0})
            bucket["total"] += 1
            if ok:
                bucket["passed"] += 1

    return {
        "case_count": len(rows),
        "passed": sum(1 for row in rows if row["passed"]),
        "failed": sum(1 for row in rows if not row["passed"]),
        "failure_case_ids": [row["case_id"] for row in rows if not row["passed"]],
        "plans": plans,
        "expected_plans": expected_plans,
        "by_kind": by_kind,
        "checks": checks,
        "reply_checks": reply_checks,
    }


def run_replay(
    cases_path: Path,
    fixture_path: Path,
    *,
    subject_id: str | None = None,
    reference_time: datetime | None = None,
    limit: int = 0,
    command: str = "",
    responses: Mapping[str, str] | None = None,
    require_responses: bool = False,
) -> dict[str, Any]:
    """执行一次离线回放并返回可序列化报告。

    ``responses`` 给出时按 ``case_id`` 使用导入回复；否则用规则参考回复。
    导入必须覆盖全部用例，且不得出现用例外的 ID。``require_responses`` 是验收
    护栏：要求必须导入回复，且用例文件状态为 ``locked_contract``。
    """
    fixture, reference, fixture_subject = load_fixture(fixture_path)
    cases = load_cases(cases_path)
    case_payload = _read_json(cases_path)
    case_status = (
        str(case_payload.get("status", "")) if isinstance(case_payload, dict) else ""
    )
    for case in cases:
        unknown = set(case.cite) - set(fixture)
        if unknown:
            raise ValueError(f"{case.id}: cite ids not in fixture: {sorted(unknown)}")

    if require_responses:
        if responses is None:
            raise ValueError("--require-responses needs --responses")
        if case_status != "locked_contract":
            raise ValueError(
                "acceptance requires cases status 'locked_contract', "
                f"got {case_status!r}"
            )

    if responses is not None:
        case_ids = {case.id for case in cases}
        missing = sorted(case_ids - set(responses))
        extra = sorted(set(responses) - case_ids)
        if missing:
            raise ValueError(f"responses missing case ids: {missing}")
        if extra:
            raise ValueError(f"responses has unknown case ids: {extra}")

    subject = subject_id or fixture_subject
    k = limit if limit > 0 else len(fixture)
    base = PipelineConfig(
        enable_ranking=True,
        enable_gate=True,
        enable_budget=True,
        max_chars=3500,
        candidate_pool=128,
    )
    config = stage3_pipeline_config(base)

    with tempfile.TemporaryDirectory(prefix="s3-generation-replay-") as tmpdir:
        db_path = Path(tmpdir) / "fixture.sqlite"
        _seed_fixture_db(db_path, fixture, subject)
        service = MemoryApplicationService(SQLiteStore(db_path), _NoEvents(), config=config)
        rows = []
        for case in cases:
            hits = list(
                service.recall(
                    RecallQuery(subject_id=subject, query=case.query, limit=k)
                )
            )
            plan = plan_answer(case.query, hits, reference)
            checks, failures = check_case(case, plan, hits)
            reply = responses[case.id] if responses is not None else render_reply(plan, hits)
            reply_checks, reply_failures = check_reply(
                case, plan, reply, tuple(fixture)
            )
            rows.append(
                _row(
                    case,
                    plan,
                    hits,
                    checks,
                    failures,
                    reply,
                    reply_checks,
                    reply_failures,
                )
            )

    return {
        "meta": {
            "mode": "offline_synthetic",
            "engine": (
                "cyrene_mind.adapters.sqlite_store + "
                "MemoryApplicationService.recall + eval.answer_policy.plan_answer + "
                + ("imported responses" if responses is not None else "eval.generation_replay.render_reply")
            ),
            "fixture_file": fixture_path.as_posix(),
            "cases_file": cases_path.as_posix(),
            "subject_id": subject,
            "reference_time": reference.isoformat(),
            "k": k,
            "command": command,
            "reply_source": "imported" if responses is not None else "rule_reference",
            "require_responses": require_responses,
            "cases_status": case_status,
            "cases_sha256": _sha256_file(cases_path),
            "fixture_sha256": _sha256_file(fixture_path),
            "responses_sha256": (
                _sha256_mapping(responses) if responses is not None else None
            ),
            "note": (
                "不读生产库；导入回复按同一套契约检查，不评价措辞。"
                if responses is not None
                else "不读生产库；规则参考回复只验证契约，不代表模型文案质量。"
            ),
        },
        "summary": _summarise(rows),
        "cases": rows,
    }


def _ids(values: object) -> str:
    if not isinstance(values, list) or not values:
        return "—"
    return "、".join(str(item) for item in values)


def render_markdown(report: dict[str, Any]) -> str:
    """把报告渲染成可直接贴到交付单的 Markdown。"""
    meta = report["meta"]
    summary = report["summary"]
    lines = [
        "# 离线生成回放（含实际回复验收）",
        "",
        f"- 模式：{meta['mode']}（合成夹具，不读生产库）",
        f"- 引擎：{meta['engine']}",
        f"- 参照时间：{meta['reference_time']}",
        f"- 主体：{meta['subject_id']}　k：{meta['k']}",
        f"- 回复来源：{'导入（--responses）' if meta.get('reply_source') == 'imported' else '规则参考渲染'}",
        f"- 用例状态：{meta.get('cases_status') or '—'}　验收护栏：{'开启' if meta.get('require_responses') else '关闭'}",
        f"- 指纹：cases {str(meta.get('cases_sha256') or '—')[:12]} / responses {str(meta.get('responses_sha256') or '—')[:12]}",
        f"- 题数：{summary['case_count']}　通过：{summary['passed']}　失败：{summary['failed']}",
        "",
        "## 逐题结果",
        "",
        "| 题 | 类型 | 预期 | 实际 | 预期证据 | 实际证据 | 结果 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["cases"]:
        failed = list(row["failed_checks"]) + list(row["reply_failed_checks"])
        result = "通过" if row["passed"] else "失败：" + "、".join(failed)
        lines.append(
            "| {case_id} | {kind} | {expected_plan} | {actual_plan} | {expected} | {actual} | {result} |".format(
                case_id=row["case_id"],
                kind=row["kind"],
                expected_plan=row["expected_plan"],
                actual_plan=row["actual_plan"],
                expected=_ids(row["expected_evidence_ids"]),
                actual=_ids(row["actual_evidence_ids"]),
                result=result,
            )
        )

    reply_label = (
        "导入（--responses）"
        if meta.get("reply_source") == "imported"
        else "规则参考"
    )
    lines.extend(["", f"## 实际回复（{reply_label}）", ""])
    for row in report["cases"]:
        lines.append(f"- {row['case_id']}：{row['reply']}")

    lines.extend(["", "## 契约检查", "", "| 检查项 | 通过 | 总数 |", "| --- | --- | --- |"])
    for name, bucket in summary["checks"].items():
        lines.append(f"| {name} | {bucket['passed']} | {bucket['total']} |")

    lines.extend(
        ["", "## 实际回复检查", "", "| 检查项 | 通过 | 总数 |", "| --- | --- | --- |"]
    )
    for name, bucket in summary["reply_checks"].items():
        lines.append(f"| {name} | {bucket['passed']} | {bucket['total']} |")

    if summary["failure_case_ids"]:
        lines.extend(
            ["", "## 失败用例", "", "、".join(summary["failure_case_ids"])]
        )
    else:
        lines.extend(["", "## 失败用例", "", "无。"])

    lines.extend(
        [
            "",
            "## 边界",
            "",
            "- 实际回复默认为规则参考渲染器生成，不是模型文案；``--responses`` 可导入"
            "真实模型输出，用同一套检查复验，不评价措辞与风格。",
            "- 导入文件必须覆盖全部用例；缺题或题号越界会直接报错，不会静默跳过。",
            "- 夹具为仓库内合成语料；正式黄金集、真实记忆与生产环境未参与。",
            "- 契约通过不等于真机通过；真实语料仍需在本机按同一用例复跑。",
            "",
            "## 复跑命令",
            "",
            "```bash",
            meta["command"] or "PYTHONPATH=src:. python -m eval.generation_replay",
            "```",
        ]
    )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m eval.generation_replay")
    parser.add_argument("--cases", type=Path, default=_DEFAULT_CASES)
    parser.add_argument("--fixture", type=Path, default=_DEFAULT_FIXTURE)
    parser.add_argument("--subject", default=None)
    parser.add_argument("--reference-time", default=None)
    parser.add_argument("--k", type=int, default=0, help="0 表示取夹具全部记录")
    parser.add_argument(
        "--responses",
        type=Path,
        default=None,
        help="导入实际回复（JSON 对象或 JSONL，按 case_id 对应）",
    )
    parser.add_argument(
        "--require-responses",
        action="store_true",
        help="验收护栏：必须导入回复，且用例文件须为 locked_contract",
    )
    parser.add_argument(
        "--json-out", type=Path, default=_DEFAULT_RESULTS_DIR / "generation_replay.json"
    )
    parser.add_argument(
        "--jsonl-out", type=Path, default=_DEFAULT_RESULTS_DIR / "generation_replay.jsonl"
    )
    parser.add_argument(
        "--markdown-out", type=Path, default=_DEFAULT_RESULTS_DIR / "generation_replay.md"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(argv) if argv is not None else sys.argv[1:]
    args = _build_parser().parse_args(args_list)
    reference = (
        datetime.fromisoformat(args.reference_time) if args.reference_time else None
    )
    command = "PYTHONPATH=src:. " + shlex.join(
        ["python3", "-m", "eval.generation_replay", *args_list]
    )

    try:
        responses = load_responses(args.responses) if args.responses else None
        report = run_replay(
            args.cases,
            args.fixture,
            subject_id=args.subject,
            reference_time=reference,
            limit=args.k,
            command=command,
            responses=responses,
            require_responses=args.require_responses,
        )
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 2

    markdown = render_markdown(report)
    for path in (args.json_out, args.jsonl_out, args.markdown_out):
        path.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with args.jsonl_out.open("w", encoding="utf-8") as handle:
        for row in report["cases"]:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    args.markdown_out.write_text(markdown + "\n", encoding="utf-8")

    sys.stdout.write(markdown + "\n")
    sys.stderr.write(
        f"wrote {args.json_out}, {args.jsonl_out} and {args.markdown_out}\n"
    )
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
