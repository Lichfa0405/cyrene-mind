"""逐题归因：blank 卡在哪一层，clarify 是否真需要澄清。

对每条回放用例，重放召回后沿时序层的判定链逐级统计：
  parse → 时间/地点字段 → 候选（值匹配、实体匹配、日期/时段过滤） → 选题 / 澄清 / 留白
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from cyrene_mind.adapters.sqlite_store import SQLiteStore
from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.service import MemoryApplicationService
from cyrene_mind.domain.models import RecallQuery

from eval.answer_policy import plan_answer
from eval.temporal_select import (
    _TIME_KINDS,
    _entity_present,
    _event_time,
    _explicit_date,
    _qualifier_hours,
    _value_present,
    select,
)
from eval.slot_support import parse_question

DB = Path("/root/astrbot-data/data/cyrene_mind/core.db")
REF = datetime.fromisoformat("2026-12-07T19:30:00+08:00")


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


def diagnose(query: str, hits) -> dict:
    parsed = parse_question(query)
    temporal = [q for q in parsed if q.kind in _TIME_KINDS]
    date = _explicit_date(query)
    stages = []
    for q in temporal:
        hours = _qualifier_hours(q.raw)
        total = len(hits)
        by_value = [h for h in hits if _value_present(q.kind, h.memory.content, q.role)]
        by_entity = [h for h in by_value if _entity_present(q.entities, h.memory.content)]
        by_date = by_entity
        if date:
            token = f"{date[0]}月{date[1]}日"
            by_date = [h for h in by_entity
                       if (_event_time(h.memory) and (_event_time(h.memory).month, _event_time(h.memory).day) == date)
                       or token in h.memory.content]
        by_hours = by_date
        if hours:
            by_hours = [h for h in by_date if _event_time(h.memory) and hours[0] <= _event_time(h.memory).hour < hours[1]]
        stages.append({
            "label": q.label, "kind": str(q.kind), "entities": list(q.entities),
            "total": total, "value": len(by_value), "entity": len(by_entity),
            "date": len(by_date), "hours": len(by_hours),
            "blocked_at": "value" if not by_value else "entity" if not by_entity
                          else "date" if not by_date else "hours" if not by_hours else None,
        })
    return {"parsed": [(q.label, str(q.kind)) for q in parsed],
            "no_temporal_field": not temporal, "stages": stages}


def main() -> None:
    report = json.loads(Path("eval/results/replay_from_memory.json").read_text(encoding="utf-8"))
    copy = Path("/tmp/diag_copy.db")
    shutil.copyfile(DB, copy)
    service = MemoryApplicationService(SQLiteStore(copy), _NoEvents(), config=PipelineConfig())
    out = []
    for case in report["cases"]:
        hits = list(service.recall(RecallQuery(subject_id="100000000", query=case["query"], limit=12)))
        plan = plan_answer(case["query"], hits, REF)
        decision = select(case["query"], hits, REF)
        diag = diagnose(case["query"], hits)
        options = []
        for opt in decision.options:
            record = next((h.memory for h in hits if h.memory.record_id == opt.evidence_id), None)
            options.append({"id": opt.evidence_id, "event_time": opt.event_time,
                            "summary": record.content[:40] if record else None})
        out.append({"query": case["query"], "plan": plan.kind, "verdict": decision.verdict,
                    "reason": decision.reason, "options": options, **diag})
    Path("eval/results/diagnose_plans.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in out:
        if row["plan"] in {"blank", "clarify"}:
            blocked = [s["blocked_at"] for s in row["stages"] if s["blocked_at"]]
            print(f'{row["plan"]:7} | {row["query"][:20]:22} | fields={[p[0] for p in row["parsed"]]} '
                  f'| blocked={blocked or "-"} | opts={len(row["options"])}')


if __name__ == "__main__":
    main()
