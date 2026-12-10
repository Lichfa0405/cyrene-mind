"""脱敏生成回放：用本机一致性副本跑一轮，只输出汇总。

数据源：cyrene_mind/core.db 经 ``VACUUM INTO`` 生成的一致性副本（避免 WAL 撕裂），
副本跑到 /tmp，跑完即弃。本脚本**不写任何题面、正文、记录 ID** 到结果里，
只输出按问法分类的计数与比率，方便进仓库。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from eval.answer_policy import plan_answer

SOURCE = Path("/root/astrbot-data/data/cyrene_mind/core.db")
COPY = Path("/tmp/redacted_replay_copy.db")
REF = datetime.fromisoformat("2026-12-07T19:30:00+08:00")
PER_STRATUM = 6
CATEGORIES = ("时点", "日期", "地点", "其他时间")


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


def consistent_copy() -> Path:
    """VACUUM INTO 生成一致性快照；不需要停写，也不会读到半页。"""
    if COPY.exists():
        COPY.unlink()
    conn = sqlite3.connect(f"file:{SOURCE}?mode=ro", uri=True)
    try:
        conn.execute("VACUUM INTO ?", (str(COPY),))
    finally:
        conn.close()
    return COPY


def _category(content: str) -> str:
    import re

    if re.search(r"\d{1,2}[:：]\d{2}", content):
        return "时点"
    if re.search(r"\d{1,2}\s*月\s*\d{1,2}", content):
        return "日期"
    if re.search(r"地点|教[东南西北]|号楼|室", content):
        return "地点"
    return "其他时间"


def _ask(content: str, category: str) -> str:
    import re

    topic = re.split(r"[，,。；;]", re.sub(r"\d{1,2}[:：]\d{2}|（[^）]{1,3}）|\d{1,2}\s*月\s*\d{1,2}\s*[日号]", " ", content))[0]
    topic = " ".join(topic.split())[:14]
    return f"{topic}地点在哪" if category == "地点" else f"{topic}是什么时候"


def sample(db: Path) -> list[dict]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT id, content, metadata_json FROM memories "
            "WHERE metadata_json LIKE '%event_time%' AND superseded_by IS NULL "
            "ORDER BY created_at DESC"
        ).fetchall()
    finally:
        conn.close()
    buckets: dict[str, list[tuple]] = {name: [] for name in CATEGORIES}
    for memory_id, content, meta in rows:
        if not content:
            continue
        buckets[_category(content)].append((memory_id, content, meta))
    picked = []
    for name, items in buckets.items():
        for memory_id, content, _meta in items[:PER_STRATUM]:
            picked.append({"id": memory_id, "question": _ask(content, name), "category": name})
    return picked


def main() -> None:
    db = consistent_copy()
    service = MemoryApplicationService(SQLiteStore(db), _NoEvents(), config=PipelineConfig())
    rows = []
    for case in sample(db):
        hits = list(service.recall(RecallQuery(subject_id="100000000", query=case["question"], limit=12)))
        plan = plan_answer(case["question"], hits, REF)
        ids = [h.memory.record_id for h in hits]
        rows.append({
            "category": case["category"],
            "plan": plan.kind,
            "cited": case["id"] in plan.evidence_ids,
            "rank": ids.index(case["id"]) + 1 if case["id"] in ids else None,
        })

    def rate(part: int, whole: int) -> str:
        return f"{part / whole:.3f}" if whole else "—"

    by_cat = {}
    for name in CATEGORIES:
        bucket = [r for r in rows if r["category"] == name]
        if not bucket:
            continue
        by_cat[name] = {
            "n": len(bucket),
            "answer": sum(1 for r in bucket if r["plan"] == "answer"),
            "clarify": sum(1 for r in bucket if r["plan"] == "clarify"),
            "blank": sum(1 for r in bucket if r["plan"] == "blank"),
            "cited_rate": rate(sum(1 for r in bucket if r["cited"]), len(bucket)),
            "hit_at_1_rate": rate(sum(1 for r in bucket if r["rank"] == 1), len(bucket)),
        }
    summary = {
        "n": len(rows),
        "source": "本机一致性副本（VACUUM INTO），脱敏汇总",
        "reference_time": REF.isoformat(),
        "overall": {
            "answer": sum(1 for r in rows if r["plan"] == "answer"),
            "clarify": sum(1 for r in rows if r["plan"] == "clarify"),
            "blank": sum(1 for r in rows if r["plan"] == "blank"),
            "cited_rate": rate(sum(1 for r in rows if r["cited"]), len(rows)),
            "hit_at_1_rate": rate(sum(1 for r in rows if r["rank"] == 1), len(rows)),
        },
        "by_category": by_cat,
    }
    Path("eval/results/replay_redacted.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    COPY.unlink(missing_ok=True)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
