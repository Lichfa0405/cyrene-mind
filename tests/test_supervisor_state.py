"""Run the real offline CLI in new processes as well as the small Python API."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from eval.supervisor_state import Blocked, SupervisorStore, digest

Record = dict[str, Any]
KEY = ("fixture-ledger", 1)
ID = {"task_id": KEY[0], "version": KEY[1]}
WORKER = "fixture-worker"


def _task() -> Record:
    return {
        **ID,
        "base_sha": "a" * 40,
        "allowed_files": ["fixture.txt"],
        "defect": "A wrong answer was counted as correct.",
        "limits": ["one worker", "public synthetic data only"],
        "stop_conditions": ["out of scope", "failed checks"],
    }


def _auth(task: Record) -> Record:
    return {
        **ID,
        "ticket_sha256": digest(task),
        "allow_dispatch": True,
        "actor": "fixture-dispatcher",
        "executor_id": WORKER,
    }


def _receipt(claim: Record) -> Record:
    return {
        **claim,
        "status": "succeeded",
        "base_sha": "a" * 40,
        "head_sha": "b" * 40,
        "changed_files": ["fixture.txt"],
        "patch_sha256": "c" * 64,
        "log_sha256": "d" * 64,
        "checks": [{"name": "unit", "exit_code": 0}],
        "limits": ["synthetic only"],
    }


def _review(receipt: Record, decision: str = "hold") -> Record:
    return {
        **ID,
        "reviewer_id": "fixture-independent",
        "receipt_sha256": digest(receipt),
        "decision": decision,
        "reasons": ["synthetic control"],
        "evidence_sha256": "e" * 64,
    }


def _claimed(path: Path) -> tuple[SupervisorStore, Record]:
    store = SupervisorStore(path)
    task = _task()
    store.register(task)
    store.authorize(*KEY, _auth(task))
    claim = store.claim(*KEY, WORKER)
    assert claim
    return store, _receipt(claim)


def _cli(path: Path, action: str, body: Record | str | None = None, *, fail: bool = False) -> Any:
    result = subprocess.run(
        [sys.executable, "-B", "-m", "eval.supervisor_state", "--db", str(path), action],
        input=body if isinstance(body, str) else json.dumps(body),
        text=True,
        capture_output=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=20,
        check=False,
    )
    if fail:
        assert result.returncode == 1 and not result.stdout and result.stderr
        assert "Traceback" not in result.stderr
        return None
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_fresh_process_competing_claims_and_recovery(tmp_path: Path) -> None:
    path = tmp_path / "scratch.db"
    task = _task()
    assert _cli(path, "register", task)["stage"] == "awaiting_authorization"
    _cli(path, "authorize", _auth(task))
    request = dict(ID, executor_id=WORKER)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: _cli(path, "claim", request), range(6)))
    assert results.count(None) == 5
    (claim,) = [result for result in results if result is not None]
    assert _cli(path, "reconcile")[0]["claim"] == claim
    assert _cli(path, "pending") == []
    assert _cli(path, "claim", request) is None  # unknown external outcome, never redispatch
    receipt = _receipt(claim)
    assert _cli(path, "receipt", receipt)["stage"] == "evaluation_pending"
    # The process that wrote the receipt has exited; a new one resumes at review.
    (pending,) = _cli(path, "pending")
    assert pending["receipt"] == receipt and pending["claim_success"] is True
    assert _cli(path, "reconcile") == []
    assert _cli(path, "claim", request) is None
    final = _cli(path, "review", _review(receipt))
    assert final["stage"] == "hold" and final["gate"] is None
    assert _cli(path, "pending") == []
    assert _cli(path, "show", ID) == final
    assert _cli(path, "receipt", receipt) == final
    assert _cli(path, "claim", request) is None
    _cli(path, "review", _review(receipt, "approval_pending"), fail=True)
    _cli(path, "gate", ID, fail=True)


def test_explicit_authorization_and_frozen_scope(tmp_path: Path) -> None:
    store = SupervisorStore(tmp_path / "state.db")
    task = _task()
    auth = _auth(task)
    with pytest.raises(Blocked):
        store.claim(*KEY, WORKER)
    before = store.register(task)
    task["allowed_files"].append("more.py")
    before["task"]["allowed_files"].clear()
    assert store.get(*KEY)["task"] == _task()
    with pytest.raises(Blocked):
        store.claim(*KEY, WORKER)
    with pytest.raises(Blocked):
        store.register(task)
    for invalid in (
        _auth(task),
        dict(auth, version=True),
        dict(auth, task_id="other"),
        dict(auth, allow_dispatch=1),
        dict(auth, actor=WORKER),
        dict(auth, allow_dispatch=False),
        dict(auth, allow_release=True),
    ):
        with pytest.raises(Blocked):
            store.authorize(*KEY, invalid)
    assert store.authorize(*KEY, auth)["stage"] == "authorized"
    with pytest.raises(Blocked):
        store.authorize(*KEY, dict(auth, executor_id="other"))
    with pytest.raises(Blocked):
        store.claim(*KEY, "other")
    assert store.claim(*KEY, WORKER)


@pytest.mark.parametrize(
    "change",
    [
        {"defect": "  "}, {"base_sha": "bad"}, {"limits": []}, {"stop_conditions": []},
        {"allowed_files": []}, {"allowed_files": ["../a"]}, {"allowed_files": ["/abs"]},
        {"allowed_files": ["a/*"]}, {"allowed_files": [".git/config"]},
        {"allowed_files": ["a", "a"]}, {"version": 0}, {"version": True},
    ],
)
def test_incomplete_or_unsafe_ticket(tmp_path: Path, change: Record) -> None:
    store = SupervisorStore(tmp_path / "state.db")
    with pytest.raises(Blocked):
        store.register({**_task(), **change})


def test_expired_and_version_mismatch(tmp_path: Path) -> None:
    store = SupervisorStore(tmp_path / "state.db")
    task = _task()
    store.register(task)
    store.authorize(*KEY, dict(_auth(task), expires_at=0))
    with pytest.raises(Blocked, match="expired"):
        store.claim(*KEY, WORKER)
    newer = dict(task, version=2, defect="new issue")
    store.register(newer)
    with pytest.raises(Blocked):
        store.authorize(KEY[0], 2, dict(_auth(task), version=2))
    assert store.get(KEY[0], 2)["stage"] == "awaiting_authorization"


def test_receipt_and_review_are_bound_and_immutable(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    store, receipt = _claimed(path)
    for change in (
        {"claim_id": "sqlite-other"}, {"executor_id": "other"}, {"base_sha": "f" * 40},
        {"ticket_sha256": "f" * 64}, {"version": 2}, {"status": "done"},
        {"checks": [{"name": "unit", "exit_code": False}]}, {"head_sha": None},
        {"patch_sha256": None}, {"log_sha256": None},
    ):
        with pytest.raises(Blocked):
            store.record_receipt(*KEY, {**receipt, **change})
    with pytest.raises(Blocked):
        store.record_review(*KEY, _review(receipt))
    snapshot = store.record_receipt(*KEY, receipt)
    snapshot["receipt"]["checks"].clear()
    assert SupervisorStore(path).get(*KEY)["receipt"] == receipt
    with pytest.raises(Blocked):
        store.record_receipt(*KEY, dict(receipt, log_sha256="9" * 64))
    review = _review(receipt)
    for change in (
        {"reviewer_id": WORKER.upper()}, {"receipt_sha256": digest({})},
        {"decision": "approved"}, {"reasons": []}, {"evidence_sha256": ""},
    ):
        with pytest.raises(Blocked):
            store.record_review(*KEY, {**review, **change})
    assert store.pending()[0]["receipt"] == receipt
    assert store.record_review(*KEY, review) == store.record_review(*KEY, review)
    assert store.claim(*KEY, WORKER) is None
    with pytest.raises(Blocked):
        store.record_gate(*KEY, dict(ID, decision="approved"))


@pytest.mark.parametrize("status", ["failed", "timeout", "cancelled"])
def test_negative_outcomes_are_evidence_not_retries(tmp_path: Path, status: str) -> None:
    path = tmp_path / "state.db"
    store, receipt = _claimed(path)
    receipt.update(status=status, head_sha=None, patch_sha256=None, log_sha256=None,
                   changed_files=[], checks=[])
    store.record_receipt(*KEY, receipt)
    store = SupervisorStore(path)
    assert store.pending()[0]["receipt"] == receipt
    with pytest.raises(Blocked):
        store.record_review(*KEY, _review(receipt, "approval_pending"))
    assert store.record_review(*KEY, _review(receipt, "no_go"))["stage"] == "no_go"
    assert store.claim(*KEY, WORKER) is None
    assert not store.pending() and not store.reconcile()


@pytest.mark.parametrize(
    "change",
    [
        {"checks": []}, {"checks": [{"name": "unit", "exit_code": 1}]},
        {"changed_files": ["other.py"]}, {"changed_files": []}, {"head_sha": "a" * 40},
    ],
)
def test_broken_or_out_of_scope_success_cannot_advance(tmp_path: Path, change: Record) -> None:
    store, receipt = _claimed(tmp_path / "state.db")
    receipt.update(change)
    store.record_receipt(*KEY, receipt)
    with pytest.raises(Blocked):
        store.record_review(*KEY, _review(receipt, "approval_pending"))
    assert store.record_review(*KEY, _review(receipt))["stage"] == "hold"


def test_manual_relay_has_no_claim_and_cannot_overwrite(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    task = _task()
    auth = _auth(task)
    binding = dict(ID, executor_id=WORKER, ticket_sha256=digest(task), claim_id="manual-one")
    receipt = _receipt(binding)
    receipt.update(status="failed", head_sha=None, checks=[], changed_files=[])
    bundle = dict(task=task, authorization=auth, receipt=receipt)
    snapshot = _cli(path, "import-manual", bundle)
    assert snapshot["origin"] == "manual" and snapshot["claim"] is None
    assert snapshot["claim_success"] is False and snapshot["stage"] == "evaluation_pending"
    assert _cli(path, "import-manual", bundle) == snapshot
    store = SupervisorStore(path)
    assert store.claim(*KEY, WORKER) is None and not store.reconcile()
    assert store.record_review(*KEY, _review(receipt))["stage"] == "hold"
    assert store.import_manual(**bundle)["stage"] == "hold"
    with pytest.raises(Blocked):
        store.import_manual(task, auth, dict(receipt, claim_id="sqlite-other"))
    with pytest.raises(Blocked):
        store.import_manual(task, auth, dict(receipt, status="timeout"))
    other, _ = _claimed(tmp_path / "other.db")
    with pytest.raises(Blocked):
        other.import_manual(**bundle)


def test_pending_review_never_approves_or_runs(tmp_path: Path) -> None:
    store, receipt = _claimed(tmp_path / "state.db")
    store.record_receipt(*KEY, receipt)
    snapshot = store.record_review(*KEY, _review(receipt, "approval_pending"))
    assert snapshot["stage"] == "approval_pending" and snapshot["gate"] is None
    assert not store.pending() and store.claim(*KEY, WORKER) is None


def test_db_is_dedicated_and_append_only(tmp_path: Path) -> None:
    path = tmp_path / "unrelated.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
    with pytest.raises(Blocked):
        SupervisorStore(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == [("unrelated",)]
    path = tmp_path / "scratch.db"
    store, _ = _claimed(path)
    with closing(sqlite3.connect(path)) as db:
        for sql in ("DELETE FROM supervisor_event", "UPDATE supervisor_event SET body='{}'"):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql)
        db.rollback()
        db.execute("DROP TRIGGER reject_UPDATE")
        db.execute("UPDATE supervisor_event SET body='{}' WHERE kind='authorization'")
        db.commit()
    with pytest.raises(Blocked, match="ledger_corrupt"):
        store.get(*KEY)


def test_cli_rejects_ambiguous_input(tmp_path: Path) -> None:
    path = tmp_path / "scratch.db"
    _cli(path, "pending", fail=True)
    assert not path.exists()
    _cli(path, "register", '{"version":1,"version":2}', fail=True)
    _cli(path, "register", "[]", fail=True)


@pytest.mark.parametrize("decision", ["approved", "refused"])
def test_fixture_gate_binds_review_and_no_future_actions(tmp_path: Path, decision: str) -> None:
    from eval.supervisor_gate import fixture_gate

    path = tmp_path / "fixture.db"
    store, receipt = _claimed(path)
    review = _review(receipt, "approval_pending")
    store.record_receipt(*KEY, receipt)
    store.record_review(*KEY, review)
    gate = fixture_gate(
        _task(), receipt, review, actor="fixture-owner", decision=decision,
        expires_at=int(time.time()) + 300,
    )
    for change in (
        {"target": "production"}, {"expires_at": 0}, {"fingerprint": "f" * 64},
        {"actor": WORKER.upper()}, {"fixture": False}, {"rollback_point": "2" * 40},
    ):
        with pytest.raises(Blocked):
            store.record_gate(*KEY, {**gate, **change})
    assert store.get(*KEY)["gate"] is None
    final = store.record_gate(*KEY, gate)
    assert final["stage"] == "fixture_" + decision
    assert SupervisorStore(path).get(*KEY)["gate"] == gate
    assert store.record_gate(*KEY, gate) == final
    assert store.claim(*KEY, WORKER) is None
    with pytest.raises(Blocked):
        store.record_gate(*KEY, dict(gate, fingerprint="a" * 64))


def test_even_successful_manual_import_cannot_become_fixture_approval(tmp_path: Path) -> None:
    task = _task()
    auth = _auth(task)
    binding = dict(ID, executor_id=WORKER, ticket_sha256=digest(task), claim_id="manual-done")
    receipt = _receipt(binding)
    store = SupervisorStore(tmp_path / "manual.db")
    store.import_manual(task, auth, receipt)
    store.record_review(*KEY, _review(receipt, "approval_pending"))
    gate = dict(ID, actor="fixture-owner", decision="approved", fixture=True)
    with pytest.raises(Blocked, match="invalid_fixture_gate"):
        store.record_gate(*KEY, gate)
    assert store.get(*KEY)["gate"] is None
