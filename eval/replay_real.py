"""真实生成回放首轮：固定一周、分层抽样 24 条，只跑离线，不写库。

分层只看问句形态，不看是否答得出，避免挑答案：
  A 具体时点/日期   B 相对时间   C 地点   D 其他时间问法
每层取 6 条，共 24 条。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from eval.answer_policy import plan_answer

CST = timezone(timedelta(hours=8))
STRATA = {
    "A_时点日期": re.compile(r"几[点时]|\d{1,2}\s*月\s*\d{1,2}|\d{1,2}\s*[点时]"),
    "B_相对时间": re.compile(r"最近|最早|上一次|上次|之前"),
    "C_地点": re.compile(r"在哪|地点|哪栋|哪个教室|几号楼"),
    "D_其他": re.compile(r"几点|什么时候|哪天|周几|安排"),
}


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


def _text_of(payload: str) -> str:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return ""
    if data.get("type") != "user":
        return ""
    parts = []
    for comp in data.get("message", []):
        if comp.get("type") in {"text", "plain"}:
            parts.append(comp.get("text") or (comp.get("data") or {}).get("text", ""))
    return " ".join(parts).strip()


def pull_queries(db: Path, week_start: datetime, week_end: datetime) -> list[dict]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT created_at, content FROM platform_message_history "
            "WHERE created_at >= ? AND created_at < ? ORDER BY created_at",
            (week_start.strftime("%Y-%m-%d %H:%M:%S"), week_end.strftime("%Y-%m-%d %H:%M:%S")),
        ).fetchall()
    finally:
        conn.close()
    seen, out = set(), []
    for created_at, content in rows:
        text = _text_of(content or "")
        if len(text) < 4 or len(text) > 60 or text in seen:
            continue
        if "system_reminder" in text or "CRON" in text or "```" in text or text.startswith("/"):
            continue
        seen.add(text)
        out.append({"asked_at": created_at, "query": text})
    return out


def stratify(queries: list[dict], per_stratum: int) -> list[dict]:
    picked: list[dict] = []
    used: set[str] = set()
    for name, pattern in STRATA.items():
        taken = 0
        for item in queries:
            if item["query"] in used or not pattern.search(item["query"]):
                continue
            picked.append({**item, "stratum": name})
            used.add(item["query"])
            taken += 1
            if taken == per_stratum:
                break
    return picked


def replay(db: Path, items: list[dict], reference: datetime) -> list[dict]:
    service = MemoryApplicationService(SQLiteStore(db), _NoEvents(), config=PipelineConfig())
    results = []
    for item in items:
        hits = list(service.recall(RecallQuery(subject_id="100000000", query=item["query"], limit=12)))
        plan = plan_answer(item["query"], hits, reference)
        results.append({
            **item,
            "plan": plan.kind,
            "evidence_ids": list(plan.evidence_ids),
            "option_ids": [o.evidence_id for o in plan.options],
            "must_state": list(plan.must_state),
            "ask": plan.ask,
            "hit_count": len(hits),
        })
    return results


def summarise(results: list[dict]) -> dict:
    by_stratum: dict[str, dict[str, int]] = {}
    total: dict[str, int] = {}
    for row in results:
        by_stratum.setdefault(row["stratum"], {})
        by_stratum[row["stratum"]][row["plan"]] = by_stratum[row["stratum"]].get(row["plan"], 0) + 1
        total[row["plan"]] = total.get(row["plan"], 0) + 1
    return {"total": total, "by_stratum": by_stratum, "n": len(results)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="/root/astrbot-data/data/cyrene_mind/core.db")
    parser.add_argument("--msg-db", default="/root/astrbot-data/data/data_v4.db")
    parser.add_argument("--week-start", default="2026-11-30T00:00:00+08:00")
    parser.add_argument("--week-end", default="2026-12-07T00:00:00+08:00")
    parser.add_argument("--per-stratum", type=int, default=6)
    parser.add_argument("--reference", default="2026-12-07T19:30:00+08:00")
    parser.add_argument("--out", default="eval/results/replay24.json")
    args = parser.parse_args()

    copy = Path("/tmp/replay_copy.db")
    shutil.copyfile(args.db, copy)
    week_start = datetime.fromisoformat(args.week_start).astimezone(timezone.utc)
    week_end = datetime.fromisoformat(args.week_end).astimezone(timezone.utc)
    reference = datetime.fromisoformat(args.reference)

    queries = pull_queries(Path(args.msg_db), week_start, week_end)
    items = stratify(queries, args.per_stratum)
    results = replay(copy, items, reference)
    report = {"week": [args.week_start, args.week_end], "reference": args.reference,
              "pool": len(queries), "summary": summarise(results), "cases": results}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
