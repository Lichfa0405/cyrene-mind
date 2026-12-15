"""Offline chain rehearsal. No external dispatch, user approval or AstrBot entry point."""

from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing as mp
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

Record = dict[str, Any]
ROOT = Path(__file__).resolve().parents[2]
LOCK = Path(__file__).with_name("dependencies.json")
LOCK_SHA256 = "ecc715b1640e1e3aa4ecf8b3f52b96ad52294dfb607dade8266361bd5ab6158e"
FIXTURE = ("fixture-score-floor", 1)
WORKER = "fixture-selector"
BASE = "b177df7abce843211305a4182727f3f5c5f6e735"
TICKET = "034cf262b073c7d21052ec07fb7921a12d04a1659a7a2a35fc1e0937e87014eb"


def require(condition: bool, reason: str) -> None:
    """Unlike assert, these checks cannot be disabled by Python's -O switch."""
    if not condition:
        raise ValueError(reason)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stage_files(source: Path, target: Path, pins: dict[str, str]) -> None:
    """Copy verified bytes, not an arbitrary checkout or its .pyc, config or DB."""
    require(bool(pins), "empty_lock")
    for relative, expected in pins.items():
        parts = relative.split("/")
        require(
            not Path(relative).is_absolute()
            and "\\" not in relative
            and ":" not in relative
            and not {"", ".", ".."}.intersection(parts),
            "bad_lock_path",
        )
        path = source
        for part in parts:
            path = path / part
            require(not path.is_symlink(), f"symlink:{relative}")
        require(path.is_file(), f"missing:{relative}")
        data = path.read_bytes()
        require(sha(data) == expected, f"digest_mismatch:{relative}")
        out = target / relative
        out.parent.mkdir(exist_ok=True, parents=True)
        with out.open("xb") as stream:
            stream.write(data)


def stage_sources(memory: Path, scratch: Path) -> Record:
    lock_bytes = LOCK.read_bytes()
    require(sha(lock_bytes) == LOCK_SHA256, "lock_drift")
    lock = json.loads(lock_bytes)
    require(lock["mind"]["base_commit"] == BASE, "wrong_baseline")
    for name, source in (("mind", ROOT), ("memory", memory)):
        stage_files(source, scratch / name, lock[name]["files"])
    # Import *only* the staged modules. Run with -ISB, including in the child.
    sys.path[:0] = [str(scratch / sub) for sub in ("mind", "mind/src", "memory")]
    return lock


def persist_fixture(scratch: Path) -> None:
    """Simulate one selection of an existing control. Exit BEFORE evaluation."""
    from experiments.handoff_segments import merge_handoff_sections
    from experiments.task_state_bridge import TrustedActor
    from storage import CyreneStorage

    from eval.supervisor_state import SupervisorStore, digest

    store = SupervisorStore(scratch / "state.db")
    key = {"task_id": FIXTURE[0], "version": FIXTURE[1]}
    task = {
        **key,
        "defect": "Public score-floor control loses previously correct temporal answers.",
        "base_sha": BASE,
        "allowed_files": ["eval/proposal_replay.py"],
        "limits": ["select existing synthetic control only", "no file edits or external calls"],
        "stop_conditions": ["any regression", "privacy or provenance violation"],
    }
    require(store.register(task)["stage"] == "awaiting_authorization", "unexpected_dispatch")
    auth = {
        **key,
        "ticket_sha256": digest(task),
        "actor": "fixture-coordinator",
        "executor_id": WORKER,
        "allow_dispatch": True,
    }
    require(store.authorize(*FIXTURE, auth)["stage"] == "authorized", "authorization_failed")
    claim = store.claim(*FIXTURE, WORKER)
    require(claim is not None and store.claim(*FIXTURE, WORKER) is None, "claim_not_unique")
    # No commit was made: selecting a bundled argument is not a patch.
    receipt = {
        **claim,
        "status": "succeeded",
        "base_sha": BASE,
        "head_sha": BASE,
        "changed_files": [],
        "patch_sha256": sha(b""),
        "log_sha256": digest({"selected": "score-floor"}),
        "checks": [{"name": "synthetic selection only", "exit_code": 0}],
        "limits": task["limits"],
    }
    pending = store.record_receipt(*FIXTURE, receipt)
    require(pending["stage"] == "evaluation_pending", "missing_pending_receipt")
    path = str(scratch / "board.db")
    CyreneStorage(path)
    owner = TrustedActor(namespace="fixture-a", account="7")
    initial = merge_handoff_sections(
        "合成反例", {"进展": "已收回执", "阻塞": "待评估", "下一步": "人工复核"}
    )
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "INSERT INTO tasks(id, user_id, title, status, summary) VALUES (?, ?, ?, ?, ?)",
            (1, owner.owner_id, FIXTURE[0], "active", initial),
        )


def pause_board(scratch: Path, review: Record) -> Record:
    from experiments.task_state_bridge import (
        TrustedActor,
        patch_task_state,
        review_task_state,
        reviewed_sections,
    )
    from storage import CyreneStorage

    path = str(scratch / "board.db")
    owner = TrustedActor(namespace="fixture-a", account="7")
    board = CyreneStorage(path)
    reviewed = review_task_state(board, actor=owner, task_id=1)
    require(
        reviewed is not None
        and reviewed.title == review["task_id"]
        and reviewed_sections(reviewed)["阻塞"] == "待评估",
        "wrong_board_snapshot",
    )
    changes = {"进展": "评估完成：" + review["decision"], "阻塞": review["reasons"][0]}
    first = patch_task_state(board, reviewed, actor=owner, changes=changes, status="paused")
    late = patch_task_state(CyreneStorage(path), reviewed, actor=owner, changes={"阻塞": None})
    after = review_task_state(CyreneStorage(path), actor=owner, task_id=1)
    require(
        first == {"status": "updated"}
        and late == {"status": "conflict"}
        and after is not None
        and after.status == "paused"
        and reviewed_sections(after) == {**changes, "下一步": "人工复核"},
        "board_not_paused_or_stale_write_accepted",
    )
    return {"status": after.status, "sections": reviewed_sections(after), "late": late["status"]}


def blocked_card(snapshot: Record) -> Record:
    from eval.supervisor_gate import pending_gate

    card = pending_gate(snapshot["task"], snapshot["receipt"], snapshot["review"])
    require(
        card["ok"] is True
        and card["authorized"] is card["applied"] is card["release_ready"] is False
        and card["decision"] == snapshot["stage"]
        and snapshot["stage"] in {"no_go", "hold"}
        and snapshot["gate"] is None,
        "unexpected_approval",
    )
    return card


def regression(scratch: Path) -> Record:
    from eval.proposal_replay import Candidate, run_replay
    from eval.supervisor_state import SupervisorStore, digest

    child = mp.get_context("spawn").Process(target=persist_fixture, args=(scratch,))
    child.start()
    child.join(30)
    if child.is_alive():
        child.terminate()
        child.join()
        raise ValueError("fixture_timeout")
    require(child.exitcode == 0, "fixture_not_persisted")

    store = SupervisorStore(scratch / "state.db")
    saved = store.get(*FIXTURE)
    require(
        saved["origin"] == "sqlite"
        and saved["claim_success"] is True
        and saved["stage"] == "evaluation_pending"
        and store.pending() == [saved]
        and store.claim(*FIXTURE, WORKER) is None
        and saved["receipt"]["log_sha256"] == digest({"selected": "score-floor"}),
        "did_not_resume_exactly_once",
    )
    # This is a regression control, NOT the new scorer's independent test suite.
    report = run_replay(Candidate.SCORE_FLOOR)
    result = report["evaluation"]
    require(
        result["decision"] == "reject"
        and result["regressed"] > 0
        and report["applied"] is report["release_ready"] is False
        and report["proposal"] is None,
        "expected_public_regression_not_reproduced",
    )
    review = {
        "task_id": FIXTURE[0],
        "version": FIXTURE[1],
        "reviewer_id": "fixture-regression-control",
        "receipt_sha256": digest(saved["receipt"]),
        "evidence_sha256": digest(report),
        "decision": "no_go",
        "reasons": [f"公开合成集：{result['regressed']} 题退步"],
    }
    final = store.record_review(*FIXTURE, review)
    require(
        final["stage"] == "no_go"
        and not store.pending()
        and store.claim(*FIXTURE, WORKER) is None
        and SupervisorStore(scratch / "state.db").get(*FIXTURE) == final,
        "regression_not_stopped",
    )
    return {
        "entry": "SYNTHETIC",
        "resumed_after_process_exit": True,
        "redispatched": False,
        "replay": report,
        "task": final["task"],
        "receipt": final["receipt"],
        "review": review,
        "card": blocked_card(final),
        "memory": pause_board(scratch, review),
    }


def manual_archive(scratch: Path) -> Record:
    """Verify one failed external delivery. Never recreate a claim or run its diff."""
    from eval.supervisor_reviewer import make_review
    from eval.supervisor_state import SupervisorStore, digest

    folder = scratch / "mind/eval/supervised_execution"

    def read(name: str) -> Record:
        return json.loads((folder / name).read_bytes())

    task, auth = read("ticket.json"), read("authorization.json")
    receipt, evidence = read("receipt.json"), read("evidence.json")
    key = (task["task_id"], task["version"])
    require(
        digest(task) == TICKET
        and task["base_sha"] == BASE
        and receipt["claim_id"] == "manual-cyrene-supervised-scorer-01-v1"
        and receipt["patch_sha256"] == sha("\n".join(read("patch.json")["lf_lines"]).encode())
        and receipt["log_sha256"] == sha((folder / "checks.log").read_bytes())
        and receipt["status"] == "failed"
        and receipt["head_sha"] is None
        and receipt["checks"] == []
        and evidence["patch_sha256"] == receipt["patch_sha256"]
        and evidence["base_sha"] == BASE
        and evidence["head_sha"] is None
        and evidence["executed"] is False
        and evidence["old_gate"] is evidence["new_gate"] is None,
        "manual_archive_drift",
    )
    store = SupervisorStore(scratch / "archive.db")
    before = store.import_manual(task, auth, receipt)
    require(
        before["origin"] == "manual"
        and before["claim"] is None
        and before["claim_success"] is False
        and store.pending() == [before],
        "manual_claim_was_backfilled",
    )
    review = make_review(receipt, evidence)
    require(review["decision"] == "hold", "failed_candidate_not_held")
    final = store.record_review(*key, review)
    again = SupervisorStore(scratch / "archive.db")
    require(
        again.import_manual(task, auth, receipt) == again.get(*key) == final
        and again.claim(*key, receipt["executor_id"]) is None
        and not again.pending(),
        "manual_replay_not_idempotent",
    )
    card = blocked_card(final)
    require(
        card["fingerprint"] == "8cbab37e00239fe8b71a578daf232447c95e45eaf90fdb7a6a199bd419930be6",
        "archived_hold_card_drift",
    )
    return {
        "entry": "NATIVE_AGENT_MANUAL_RELAY",
        "this_run": "ARCHIVE_REPLAY_ONLY",
        "sqlite_claim": False,
        "worker_status": receipt["status"],
        "worker_checks": "NOT_RUN",
        "independent_candidate_tests": "NOT_RUN",
        "review": review,
        "card": card,
    }


def checked_demo(report: Record, required: set[str]) -> Record:
    checks = report.get("checks")
    require(
        report.get("ok") is True
        and isinstance(checks, dict)
        and required <= checks.keys()
        and all(value is True for value in checks.values()),
        "missing_or_failed_demo_check",
    )
    return report


def rehearse(memory: Path) -> Record:
    with TemporaryDirectory(prefix="cyrene-chain-") as directory:
        scratch = Path(directory)
        lock = stage_sources(memory, scratch)
        from experiments.task_state_bridge import run_demo

        from eval.supervisor_gate import run_fixture_demo

        control = regression(scratch)
        manual = manual_archive(scratch)
        board = checked_demo(
            run_demo(),
            {"a_conflict_after_reopen", "foreign_rejected", "ambiguous_rejected", "b_retained"},
        )
        trial = checked_demo(
            run_fixture_demo(),
            {
                "refusal_stops", "missing_stops", "expired_stops", "candidate_drift",
                "scope_drift", "target_drift", "evidence_drift", "immutable_trial",
                "paused", "rolled_back", "audit_reopened",
            },
        )
        require(
            trial["fixture"] is True
            and trial["authorized"] is trial["active_trial"] is trial["release_ready"] is False,
            "trial_escaped_fixture",
        )
        return {
            "schema": "cyrene.supervised-offline.v1",
            "rehearsal": "EXPECTED_STOPS_REPRODUCED",
            "candidate_decision": "hold",
            "authorized": False,
            "applied": False,
            "release_ready": False,
            "dependencies": {
                "sha256": LOCK_SHA256,
                "manifest": "eval/supervision_integration/dependencies.json",
                "mind_base": lock["mind"]["base_commit"],
                "memory_base": lock["memory"]["base_commit"],
            },
            "evidence": {
                "regression_and_restart": control,
                "task_board": {"entry": "SYNTHETIC", **board},
                "manual_relay": manual,
                "scratch_trial_rollback": {"entry": "SYNTHETIC", **trial},
                "cyrene_direct_dispatch": "NOT_RUN",
                "isolated_astrbot": "NOT_RUN",
                "production": "NOT_RUN",
            },
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--memory", type=Path, required=True, help="Cyrene Memory source checkout")
    args = parser.parse_args()
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        parser.error("Use python -ISB eval/supervision_integration/run.py --memory PATH")
    try:
        report = rehearse(args.memory)
    except (
        ValueError, OSError, RuntimeError, ImportError, KeyError, TypeError,
        sqlite3.Error, subprocess.SubprocessError,
    ) as exc:
        code = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        print(json.dumps({"rehearsal": "BLOCKED", "reason": code, "authorized": False}))
        return 1
    print(json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
