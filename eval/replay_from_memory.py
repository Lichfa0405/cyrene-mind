"""窗口前调不可行后的替代回放：从真实记忆反推 24 条问句。

消息历史只有 13 天（2026-09-13/10-05/10-26 三条，11-28 起才连续），
往前调没有可用问句。改为从 268 条真实记忆里取带 event_time 的样本，
按记录本身造问法，检验「该答时是否答得出、引对证据」。

分层：A 具体时点（内容含 HH:MM） / B 具体日期（含 X月X日） / C 地点（含"地点"） / D 其余带时间记录
每层 6 条，共 24 条。
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from eval.answer_policy import plan_answer

_DIGITS = re.compile(r"\d{1,2}[:：]\d{2}|（[^）]{1,3}）|\d{1,2}\s*月\s*\d{1,2}\s*[日号]|\d{4}-\d{2}-\d{2}")
STRATA = {
    "A_具体时点": re.compile(r"\d{1,2}[:：]\d{2}"),
    "B_具体日期": re.compile(r"\d{1,2}\s*月\s*\d{1,2}"),
    "C_地点": re.compile(r"地点|在教[东南西北]|教室|楼"),
    "D_其他时间": re.compile(r"."),
}


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


def topic_of(content: str) -> str:
    text = _DIGITS.sub(" ", content)
    text = re.split(r"[，,。；;]", text)[0]
    text = " ".join(text.split())
    return text[:14] or content[:14]


def ask_for(content: str) -> str:
    topic = topic_of(content)
    if STRATA["C_地点"].search(content):
        return f"{topic}地点在哪"
    if STRATA["A_具体时点"].search(content):
        return f"{topic}几点"
    return f"{topic}是什么时候"


def sample(db: Path, per_stratum: int) -> list[dict]:
    import sqlite3

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT id, content, metadata_json FROM memories WHERE metadata_json LIKE '%event_time%' "
            "AND superseded_by IS NULL ORDER BY created_at DESC"
        ).fetchall()
    finally:
        conn.close()
    used, picked = set(), []
    for name, pattern in STRATA.items():
        taken = 0
        for memory_id, content, meta in rows:
            if memory_id in used or not pattern.search(content or ""):
                continue
            used.add(memory_id)
            picked.append({"memory_id": memory_id, "content": content,
                           "event_time": json.loads(meta or "{}").get("event_time"),
                           "stratum": name, "query": ask_for(content)})
            taken += 1
            if taken == per_stratum:
                break
    return picked


def run(db: Path, items: list[dict], reference: datetime) -> list[dict]:
    service = MemoryApplicationService(SQLiteStore(db), _NoEvents(), config=PipelineConfig())
    out = []
    for item in items:
        hits = list(service.recall(RecallQuery(subject_id="100000000", query=item["query"], limit=12)))
        plan = plan_answer(item["query"], hits, reference)
        ids = [h.memory.record_id for h in hits]
        out.append({
            **item,
            "plan": plan.kind,
            "evidence_ids": list(plan.evidence_ids),
            "cited_expected": item["memory_id"] in plan.evidence_ids,
            "hit_rank": ids.index(item["memory_id"]) + 1 if item["memory_id"] in ids else None,
            "must_state": list(plan.must_state),
            "ask": plan.ask,
        })
    return out


def main() -> None:
    db = Path("/root/astrbot-data/data/cyrene_mind/core.db")
    copy = Path("/tmp/replay_mem_copy.db")
    shutil.copyfile(db, copy)
    reference = datetime.fromisoformat("2026-12-07T19:30:00+08:00")
    items = sample(db, 6)
    rows = run(copy, items, reference)
    summary = {
        "n": len(rows),
        "plans": {k: sum(1 for r in rows if r["plan"] == k) for k in ("answer", "clarify", "blank")},
        "cited_expected": sum(1 for r in rows if r["cited_expected"]),
        "hit_at_1": sum(1 for r in rows if r["hit_rank"] == 1),
        "hit_at_12": sum(1 for r in rows if r["hit_rank"]),
        "miss": sum(1 for r in rows if r["hit_rank"] is None),
    }
    out = Path("eval/results/replay_from_memory.json")
    out.write_text(json.dumps({"summary": summary, "cases": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    for r in rows:
        print(r["stratum"], r["plan"], "rank", r["hit_rank"], "|", r["query"][:22])


if __name__ == "__main__":
    main()
