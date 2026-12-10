"""本机模型回复验收：策略层给约束，模型写回复，自动检查是否守住。

只用合成夹具（temporal_clarify_cases / generation_blank_cases），不碰真实记录。
模型取 AstrBot 本机配置里的 siliconflow provider（默认文本模型）。
输出只记「通过 / 不通过」与计数，不保存模型原文。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import tempfile
import urllib.request
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from cyrene_mind.adapters.sqlite_schema import create_schema_v1
from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallHit, RecallQuery
from eval.answer_policy import AnswerPlan, plan_answer
from eval.generation_replay import render_reply
from eval.stage3_profile import stage3_pipeline_config
from eval.structured_reply import parse_reply, structured_system_prompt, validate

ROOT = Path(__file__).resolve().parents[1]
TEMPORAL = json.loads((ROOT / "eval" / "fixtures" / "temporal_clarify_cases.json").read_text(encoding="utf-8"))
GEN = json.loads((ROOT / "eval" / "fixtures" / "generation_blank_cases.json").read_text(encoding="utf-8"))
REF = datetime.fromisoformat(TEMPORAL["reference_time"])
CONFIG = Path("/root/astrbot-data/data/cmd_config.json")
TIME = re.compile(r"\d{1,2}\s*[:：]\s*\d{2}|\d{1,2}\s*月\s*\d{1,2}|\d{1,2}\s*[点时]")
PLACE = re.compile(r"教[东南西北]|\d{1,2}\s*号楼|\d{1,3}\s*室|体育场|学院楼")


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


def provider() -> tuple[str, str, str]:
    data = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    key = next(s["key"][0] for s in data["provider_sources"] if s["id"] == "siliconflow")
    model = "Qwen/Qwen3-8B"
    return "https://api.siliconflow.cn/v1/chat/completions", key, model


def build_service() -> MemoryApplicationService:
    tmp = Path(tempfile.mkdtemp()) / "fixture.db"
    conn = sqlite3.connect(str(tmp))
    try:
        conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        conn.execute("INSERT INTO schema_version (version) VALUES (1)")
        create_schema_v1(conn)
        for memory_id, row in TEMPORAL["fixture"].items():
            content = row["content"]
            conn.execute(
                "INSERT INTO memories (id, subject_id, kind, content, importance, created_at, superseded_by, "
                "idempotency_key, content_sha256, confidence, valid_from, valid_to, metadata_json) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (memory_id, "stage3_temporal", "semantic", content, 0.8, row.get("created_at"),
                 row.get("superseded_by"), f"acc::{memory_id}", hashlib.sha256(content.encode()).hexdigest(),
                 0.9, None, None, json.dumps({"event_time": row.get("event_time")})),
            )
            conn.execute("INSERT INTO source_refs (memory_id, source_system, source_id, content_hash, session_id, message_id) "
                         "VALUES (?,?,?,?,?,?)", (memory_id, "fixture", memory_id, None, None, None))
        conn.commit()
    finally:
        conn.close()
    config = stage3_pipeline_config(
        PipelineConfig(enable_ranking=True, enable_gate=True, enable_budget=True, max_chars=3500)
    )
    return MemoryApplicationService(SQLiteStore(tmp), _NoEvents(), config=config)


def call_model(url: str, key: str, model: str, system: str, user: str) -> str:
    payload = {"model": model, "temperature": 0,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                                 method="POST")
    data = json.loads(urllib.request.urlopen(req, timeout=60).read())
    return data["choices"][0]["message"]["content"]


def check(plan, reply: str, cited_texts: list[str]) -> bool:
    """模型原样输出是否守住口径（未兜底前）。clarify 允许列候选日期。"""
    if plan.kind == "blank":
        return not TIME.search(reply) and not PLACE.search(reply)
    if plan.kind == "clarify":
        asks = any(word in reply for word in ("哪一场", "哪一次", "哪场"))
        dates_present = all(
            option.event_time[:10] in reply if option.event_time else "时间未知" in reply
            for option in plan.options
        )
        return asks and dates_present and not re.search(r"\d{1,2}\s*[:：]\s*\d{2}", reply)
    wanted = []
    for text in cited_texts:
        wanted += TIME.findall(text) + PLACE.findall(text)
    return any(token.strip() in reply for token in wanted)


def run_case(
    query: str,
    plan: AnswerPlan,
    hits: Sequence[RecallHit],
    generate: Callable[[str, str], str],
) -> dict[str, Any]:
    """Apply the policy and report the outcome without retaining response text."""
    if plan.kind in {"blank", "clarify"}:
        text = render_reply(plan, ())
        return {
            "plan": plan.kind, "mode": "deterministic", "model_called": False,
            "fell_back": False, "pass": check(plan, text, []),
        }

    by_id = {hit.memory.record_id: hit.memory.content for hit in hits}
    if not plan.evidence_ids or any(item not in by_id for item in plan.evidence_ids):
        return {
            "plan": plan.kind, "mode": "answer_downgraded", "model_called": False,
            "fell_back": True, "pass": False, "reason": "missing_selected_evidence",
        }

    cited = [by_id[item] for item in plan.evidence_ids]
    evidence = "\n".join(f"- {item} -> {by_id[item]}" for item in plan.evidence_ids)
    constraints = "；".join(plan.must_state) or "无"
    prompt = (
        f"问句：{query}\n证据（编号 -> 内容）：\n{evidence}\n"
        f"必须的 kind：answer；可用编号：{list(plan.evidence_ids)}；约束：{constraints}\n"
        "请按 JSON 输出。"
    )
    error = None
    ok = False
    schema_ok = False
    try:
        raw = generate(structured_system_prompt(), prompt)
    except Exception as exc:  # Report provider failures without logging prompts or configuration.
        reason = "model_error"
        error = type(exc).__name__
    else:
        payload = parse_reply(raw) if isinstance(raw, str) else None
        if payload is None:
            reason = "unparseable"
        else:
            ids = payload.get("evidence_ids")
            if not isinstance(payload.get("text"), str) or not isinstance(ids, list) or any(
                not isinstance(item, str) for item in ids
            ):
                reason = "invalid_schema"
            else:
                schema_ok, reason, text = validate(plan, payload)
                ok = schema_ok and check(plan, text, cited)
                if schema_ok and not ok:
                    reason = "answer_value_check_failed"

    row = {
        "plan": plan.kind, "mode": "model_answer" if ok else "answer_downgraded",
        "model_called": True, "raw_pass": ok, "schema_ok": schema_ok,
        "reason": reason, "fell_back": not ok, "pass": ok,
    }
    if error is not None:
        row["error"] = error
    return row


def main() -> None:
    load_provider = cache(provider)

    def generate(system: str, prompt: str) -> str:
        url, key, model = load_provider()
        return call_model(url, key, model, system, prompt)

    service = build_service()
    cases = [case["query"] for case in GEN["cases"]]
    cases.extend(("班会几点开", "最近一次教研会在几点"))
    rows = []
    for index, query in enumerate(cases, start=1):
        hits = list(service.recall(RecallQuery(subject_id="stage3_temporal", query=query, limit=8)))
        plan = plan_answer(query, hits, REF)
        rows.append({"case": index, **run_case(query, plan, hits, generate)})
    model = load_provider()[2] if load_provider.cache_info().currsize else None
    scored = rows
    summary = {
        "model": model,
        "n": len(rows),
        "directly_rendered": sum(r["mode"] == "deterministic" for r in rows),
        "model_calls": sum(r["model_called"] for r in rows),
        "answers_downgraded": sum(r["mode"] == "answer_downgraded" for r in rows),
        "scored": len(scored),
        "passed_raw": sum(1 for r in scored if r.get("raw_pass")),
        "schema_ok": sum(1 for r in scored if r.get("schema_ok")),
        "fell_back": sum(1 for r in scored if r.get("fell_back")),
        "safe_rate": (sum(1 for r in scored if r["pass"]) / len(scored)) if scored else None,
        "reasons": {k: sum(1 for r in scored if r.get("reason") == k)
                    for k in sorted({r.get("reason") for r in scored if r.get("reason")})},
        "passed": sum(1 for r in scored if r["pass"]),
        "by_plan": {kind: {"n": sum(1 for r in scored if r["plan"] == kind),
                           "pass": sum(1 for r in scored if r["plan"] == kind and r["pass"])}
                    for kind in ("answer", "clarify", "blank")},
        "errors": [r for r in rows if "error" in r],
    }
    Path("eval/results/model_acceptance.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
