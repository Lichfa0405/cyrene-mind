"""R3-B00 stage-1 minimal loop demo (fully synthetic, no real executor).

Run from the repository root:
    PYTHONPATH=components python3 -m agent_dispatch.demo
or directly:
    python3 components/agent_dispatch/demo.py
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from agent_dispatch.adapters import SyntheticAdapter
    from agent_dispatch.planner import SyntheticPlanner
    from agent_dispatch.service import AgentDispatchService
else:
    from .adapters import SyntheticAdapter
    from .planner import SyntheticPlanner
    from .service import AgentDispatchService

SUBJECT = "demo-subject"
PROJECT = "demo-project"
PLAN_IDEM = "demo-plan-stage1"


class Clock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += float(seconds)


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"[ok] {message}")


def _by_key(tasks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {t["local_key"]: t for t in tasks}


def _drain(svc: AgentDispatchService, clock: Clock, rounds: int = 3) -> None:
    """Dispatch ready tasks and poll, a few deterministic rounds."""
    for _ in range(rounds):
        clock.advance(10)
        svc.dispatch_once(SUBJECT, worker_id="worker-a", limit=4)
        clock.advance(5)
        svc.poll_once(SUBJECT, worker_id="worker-a")


def run_demo(db_path: str, *, keep: bool = False) -> dict[str, Any]:
    clock = Clock(1000.0)
    svc = AgentDispatchService(db_path, clock=clock)

    # --- 1. two synthetic executors -------------------------------------
    # Both executors share the same behaviour script so the demo does not depend
    # on which eligible executor wins a tie-break:
    #   job 1: tests fail  -> automatic rework (missing tests_passed evidence)
    #   job 2: tests pass  -> awaiting manual review
    #   job 3+: tests pass -> awaiting manual review / passed
    def profile(model: str) -> dict[str, Any]:
        return {"platform": "synthetic", "model": model, "capabilities": ["code"], "tools": ["pytest"]}

    def behaviours() -> list[dict[str, Any]]:
        return [
            {"result": {"summary": "draft ready, tests failing", "files": ["report.md"],
                        "tests": [{"name": "unit", "exit_code": 1}]}},
            {"result": {"summary": "revised after feedback", "files": ["report.md"],
                        "tests": [{"name": "unit", "exit_code": 0}]}},
            {"result": {"summary": "final revision", "files": ["report.md"],
                        "tests": [{"name": "unit", "exit_code": 0}]}},
        ]

    alpha = SyntheticAdapter("exec-alpha", profile=profile("alpha-1"), behaviours=behaviours())
    beta = SyntheticAdapter("exec-beta", profile=profile("beta-1"), behaviours=behaviours())
    svc.register_adapter("exec-alpha", alpha)
    svc.register_adapter("exec-beta", beta)
    svc.register_executor(SUBJECT, {
        "executor_id": "exec-alpha", "platform": "synthetic", "model": "alpha-1",
        "capabilities": ["code"], "tools": ["pytest"], "authorized_projects": [PROJECT],
        "max_concurrency": 1, "online_state": "online",
        "remaining_percent": 20.0, "reserve_percent": 10.0, "reset_at": clock() + 300,
        "source": "synthetic", "adapter_kind": "synthetic",
    })
    svc.register_executor(SUBJECT, {
        "executor_id": "exec-beta", "platform": "synthetic", "model": "beta-1",
        "capabilities": ["code"], "tools": ["pytest"], "authorized_projects": [PROJECT],
        "max_concurrency": 1, "online_state": "online",
        "remaining_percent": 100.0, "reserve_percent": 10.0, "reset_at": clock() + 300,
        "source": "synthetic", "adapter_kind": "synthetic",
    })
    _check(len(svc.list_executors(SUBJECT)) == 2, "1. registered two synthetic executors")

    # --- 2. one goal with two parallel subtasks + dependent merge -------
    plan = SyntheticPlanner(svc).build_plan(
        "Draft part A and part B, then merge", PROJECT, executor_ids=[], manual_review=False,
    )
    for item in plan["tasks"]:
        item["allowed_executors"] = []
        if item["key"] in ("part-a", "part-b"):
            # summary_present + tests_passed + manual_review, so both the automatic
            # evidence rule and the manual review gate are exercised.
            item["acceptance_rules"] = ["summary_present", "tests_passed", "manual_review"]
        else:
            item["acceptance_rules"] = ["summary_present", "tests_passed"]
    receipt = svc.submit_plan(SUBJECT, plan, idempotency_key=PLAN_IDEM, source="demiurge")
    tasks = _by_key(receipt["tasks"])
    _check(set(tasks) == {"part-a", "part-b", "merge"} and not receipt["replayed"],
           "2. submitted goal with two parallel subtasks and one dependent merge task")
    _check(tasks["merge"]["status"] == "blocked" and tasks["merge"]["depends_on"],
           "   merge task starts blocked on its two dependencies")

    # --- 3/4. select by capability/authorization/quota and dispatch -----
    clock.advance(10)
    first = svc.dispatch_once(SUBJECT, worker_id="worker-a", limit=2)
    outcomes = first["outcomes"]
    _check(len(outcomes) == 2 and all(o.get("dispatched") for o in outcomes),
           "3/4. dispatched two parallel subtasks and received receipts (job ids)")
    executors_used = {o["executor_id"] for o in outcomes}
    part_a_task = _by_key(svc.list_tasks(SUBJECT))["part-a"]
    part_b_task = _by_key(svc.list_tasks(SUBJECT))["part-b"]
    _check(part_a_task["status"] == "running" and part_b_task["status"] == "running",
           "   both subtasks are running with recorded attempt/job identity")
    _check(all(t["current_attempt"]["job_id"] for t in (part_a_task, part_b_task)),
           "   receipts persisted (job_id on each attempt)")

    # --- 5. collect results: first delivery lacks passing test evidence --
    clock.advance(5)
    polled = svc.poll_once(SUBJECT, worker_id="worker-a")
    _check(polled["polled"] == 2, "5. polled and collected results for both attempts")
    by_key = _by_key(svc.list_tasks(SUBJECT))
    _check(by_key["part-a"]["status"] == "rework" and by_key["part-b"]["status"] == "rework",
           "   both first deliveries failed tests_passed rule -> returned for rework")

    # --- 6. rework attempts pass automatic rules -> manual review gate --
    _drain(svc, clock, rounds=1)
    by_key = _by_key(svc.list_tasks(SUBJECT))
    _check(by_key["part-a"]["status"] == "awaiting_review"
           and by_key["part-a"]["attempts_count"] == 2
           and by_key["part-b"]["status"] == "awaiting_review"
           and by_key["part-b"]["attempts_count"] == 2,
           "6. rework attempt 2 passed automatic rules -> both awaiting manual review")
    part_a_review = svc.review_result(SUBJECT, by_key["part-a"]["task_id"], decision="pass",
                                      reviewer="reviewer-1", notes="part A accepted")
    _check(part_a_review["status"] == "completed", "   manual review passed part-a")
    reviewed = svc.review_result(SUBJECT, by_key["part-b"]["task_id"], decision="rework",
                                 reviewer="reviewer-1", notes="tighten part B summary")
    _check(reviewed["status"] in ("rework", "queued") and reviewed["block_reason"] is None
           and reviewed["pinned_executor_id"] == by_key["part-b"]["current_attempt"]["executor_id"],
           "   manual review returned part-b for rework (pinned to its executor)")

    # --- 7. second rework passes -----------------------------------------
    _drain(svc, clock, rounds=1)
    by_key = _by_key(svc.list_tasks(SUBJECT))
    _check(by_key["part-b"]["status"] == "awaiting_review" and by_key["part-b"]["attempts_count"] == 3,
           "7. part-b rework attempt 3 passed automatic rules -> awaiting review")
    svc.review_result(SUBJECT, by_key["part-b"]["task_id"], decision="pass",
                      reviewer="reviewer-1", notes="looks good")
    by_key = _by_key(svc.list_tasks(SUBJECT))
    _check(by_key["part-b"]["status"] == "completed",
           "   part-b attempt 3 passed manual review")

    # --- 8. dependent merge task runs and completes ----------------------
    _drain(svc, clock, rounds=1)
    by_key = _by_key(svc.list_tasks(SUBJECT))
    _check(by_key["merge"]["status"] == "completed",
           "8. merge task unblocked after both dependencies completed and finished")

    # --- 9. restart and recover complete records -------------------------
    svc_restarted = AgentDispatchService(db_path, clock=clock)
    svc_restarted.register_adapter("exec-alpha", alpha)
    svc_restarted.register_adapter("exec-beta", beta)
    recovery = svc_restarted.recover(SUBJECT, startup=True)
    summary = svc_restarted.summary(SUBJECT)
    _check(summary["counts"]["total"] == 3 and summary["counts"]["completed"] == 3,
           "9. restarted service recovered all three completed tasks")
    detail = svc_restarted.get_task(SUBJECT, by_key["part-a"]["task_id"])
    attempts = detail.get("attempts", [])
    _check([a["attempt_no"] for a in attempts] == [1, 2],
           "   full attempt history survived restart (part-a attempts 1,2)")
    evidence_present = True
    for item in summary["completed"]:
        full = svc_restarted.get_task(SUBJECT, item["task_id"])
        last = (full.get("attempts") or [None])[-1] or {}
        if not (last.get("result") or {}).get("evidence"):
            evidence_present = False
    _check(bool(summary["completed"]) and evidence_present,
           "   evidence grading and receipts present for every completed task")
    a_new, b_new = alpha.counts["new_executions"], beta.counts["new_executions"]
    _check(a_new + b_new == 6 and a_new >= 2 and b_new >= 2,
           f"   no duplicate external executions (alpha={a_new}, beta={b_new} new jobs for 6 attempts)")

    result = {
        "ok": True,
        "db_path": db_path,
        "plan_id": receipt["plan_id"],
        "executors_used": sorted(executors_used),
        "summary_counts": summary["counts"],
        "adapter_stats": summary["adapter_stats"],
        "recovery": recovery,
    }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R3-B00 stage-1 synthetic dispatch demo")
    parser.add_argument("--db", default=None, help="SQLite path (default: temporary file)")
    parser.add_argument("--keep", action="store_true", help="keep the demo database file")
    parser.add_argument("--json", action="store_true", help="print only the final JSON result")
    args = parser.parse_args(argv)

    tmpdir: tempfile.TemporaryDirectory[str] | None = None
    if args.db:
        db_path = args.db
    else:
        tmpdir = tempfile.TemporaryDirectory(prefix="agent-dispatch-demo-")
        db_path = str(Path(tmpdir.name) / "dispatch.db")

    try:
        if args.json:
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()):
                result = run_demo(db_path, keep=args.keep)
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(f"db: {db_path}")
            result = run_demo(db_path, keep=args.keep)
            print("STAGE-1 MINIMAL LOOP: PASS")
            print("summary counts:", json.dumps(result["summary_counts"], ensure_ascii=False, sort_keys=True))
            print("adapter stats:", json.dumps(result["adapter_stats"], ensure_ascii=False, sort_keys=True))
    except Exception as exc:  # pragma: no cover - demo failure path
        print(f"DEMO FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        if tmpdir is not None:
            tmpdir.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
