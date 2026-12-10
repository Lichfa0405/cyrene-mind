"""留出集评估：只跑不改。用例来自 eval/fixtures/holdout_memory_cases.json（与调阈值的 18 条不重叠）。"""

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

DB = Path("/root/astrbot-data/data/cyrene_mind/core.db")
REF = datetime.fromisoformat("2026-12-07T19:30:00+08:00")


class _NoEvents:
    def append(self, *args, **kwargs):
        return None


def main() -> None:
    cases = json.loads(Path("eval/fixtures/holdout_memory_cases.json").read_text(encoding="utf-8"))["cases"]
    copy = Path("/tmp/holdout_copy.db")
    shutil.copyfile(DB, copy)
    service = MemoryApplicationService(SQLiteStore(copy), _NoEvents(), config=PipelineConfig())
    rows = []
    for case in cases:
        hits = list(service.recall(RecallQuery(subject_id="100000000", query=case["query"], limit=12)))
        plan = plan_answer(case["query"], hits, REF)
        ids = [h.memory.record_id for h in hits]
        rows.append({
            **case,
            "plan": plan.kind,
            "evidence_ids": list(plan.evidence_ids),
            "cited_expected": case["memory_id"] in plan.evidence_ids,
            "hit_rank": ids.index(case["memory_id"]) + 1 if case["memory_id"] in ids else None,
        })
    summary = {
        "n": len(rows),
        "plans": {k: sum(1 for r in rows if r["plan"] == k) for k in ("answer", "clarify", "blank")},
        "cited_expected": sum(1 for r in rows if r["cited_expected"]),
        "hit_at_1": sum(1 for r in rows if r["hit_rank"] == 1),
        "miss": sum(1 for r in rows if r["hit_rank"] is None),
    }
    Path("eval/results/holdout_eval.json").write_text(
        json.dumps({"summary": summary, "cases": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    for r in rows:
        print(r["stratum"], r["plan"], "rank", r["hit_rank"], "|", r["query"][:22])


if __name__ == "__main__":
    main()
