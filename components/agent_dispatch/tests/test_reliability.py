"""Reliability: concurrency, identity binding, UNKNOWN, timeouts, cancel races."""
from __future__ import annotations

import sqlite3
import threading

import pytest
from agent_dispatch.adapters import SyntheticAdapter
from agent_dispatch.errors import (
    AdapterError,
    ConflictError,
    NotFoundError,
    ResultRejected,
)
from support import (
    OTHER_SUBJECT,
    PROJECT,
    SUBJECT,
    World,
    attempts,
    drain,
    ok_behaviour,
    report,
    task,
    task_by_key,
)


def _payload(attempt, task_row, **overrides):
    data = {
        "status": "succeeded",
        "summary": "late manual report",
        "tests": [{"name": "unit", "exit_code": 0}],
        "files": ["late.md"],
        "attempt_id": attempt["attempt_id"],
        "attempt_no": attempt["attempt_no"],
        "executor_id": attempt["executor_id"],
        "job_id": attempt["job_id"],
        "task_id": attempt["task_id"],
        "project_id": task_row["project_id"],
        "requirement_version": attempt["requirement_version"],
        "idempotency_key": attempt["idempotency_key"],
        "payload_digest": attempt["payload_digest"],
    }
    data.update(overrides)
    return data


class LockedAdapter:
    """Thread-safe wrapper around SyntheticAdapter for concurrent worker tests."""

    adapter_kind = "synthetic"

    def __init__(self, inner):
        self.inner = inner
        self._lock = threading.Lock()

    def capabilities(self, executor_id):
        return self.inner.capabilities(executor_id)

    def health(self, executor_id):
        return self.inner.health(executor_id)

    def submit(self, request):
        with self._lock:
            return self.inner.submit(request)

    def status(self, executor_id, job_id):
        with self._lock:
            return self.inner.status(executor_id, job_id)

    def cancel(self, executor_id, job_id):
        with self._lock:
            return self.inner.cancel(executor_id, job_id)

    def result(self, executor_id, job_id):
        with self._lock:
            return self.inner.result(executor_id, job_id)

    def stats(self):
        with self._lock:
            return self.inner.stats()


# --------------------------------------------------------------- concurrency
def test_concurrent_workers_claim_each_task_once(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    inner = SyntheticAdapter("exec-a", profile={"capabilities": ["code"], "tools": ["pytest"]},
                             behaviours=[ok_behaviour("concurrent")])
    w.add_executor("exec-a", adapter=LockedAdapter(inner), register_adapter=False, max_conc=8)
    w.submit([task(f"t{i}") for i in range(6)], key="concurrent-plan")
    w.clock.advance(1)

    services = []
    for _ in range(4):
        svc = w.new_service()
        svc.register_adapter("exec-a", w.adapters["exec-a"])
        services.append(svc)
    barrier = threading.Barrier(len(services))
    errors: list[BaseException] = []

    def worker(svc, name):
        try:
            barrier.wait(timeout=5)
            for _ in range(4):
                svc.dispatch_once(SUBJECT, worker_id=name, limit=1)
        except BaseException as exc:  # pragma: no cover - diagnostics
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(svc, f"w{i}")) for i, svc in enumerate(services)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not errors
    tasks_after = w.svc.list_tasks(SUBJECT)
    assert [t["status"] for t in tasks_after] == ["running"] * 6
    assert sorted(t["attempts_count"] for t in tasks_after) == [1] * 6
    job_ids = [t["current_attempt"]["job_id"] for t in tasks_after]
    assert len(set(job_ids)) == 6 and all(job_ids)
    assert inner.stats()["new_executions"] == 6
    assert inner.stats()["submit_calls"] == 6


def test_concurrent_pollers_record_each_result_once(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    inner = SyntheticAdapter("exec-a", profile={"capabilities": ["code"], "tools": ["pytest"]},
                             behaviours=[ok_behaviour("concurrent")])
    w.add_executor("exec-a", adapter=LockedAdapter(inner), register_adapter=False, max_conc=8)
    w.svc.register_adapter("exec-a", w.adapters["exec-a"])
    w.submit([task(f"t{i}") for i in range(6)], key="poll-plan")
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="seed", limit=6)
    assert inner.stats()["new_executions"] == 6
    w.clock.advance(1)

    services = []
    for _ in range(4):
        svc = w.new_service()
        svc.register_adapter("exec-a", w.adapters["exec-a"])
        services.append(svc)
    barrier = threading.Barrier(len(services))
    errors: list[BaseException] = []

    def worker(svc, name):
        try:
            barrier.wait(timeout=5)
            for _ in range(3):
                svc.poll_once(SUBJECT, worker_id=name)
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(svc, f"p{i}")) for i, svc in enumerate(services)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    assert not errors
    tasks_after = w.svc.list_tasks(SUBJECT)
    assert [t["status"] for t in tasks_after] == ["completed"] * 6
    assert [t["attempts_count"] for t in tasks_after] == [1] * 6
    assert inner.stats()["new_executions"] == 6
    db = sqlite3.connect(w.db_path)
    accepted = db.execute(
        "SELECT count(*) FROM result_receipts WHERE accepted=1 AND task_id IN (?,?,?,?,?,?)",
        tuple(t["task_id"] for t in tasks_after),
    ).fetchone()[0]
    db.close()
    assert accepted == 6


# ---------------------------------------------------------- identity binding
@pytest.mark.parametrize("field,value,reason", [
    ("executor_id", "exec-b", "executor_mismatch"),
    ("job_id", "another-job", "job_id_mismatch"),
    ("task_id", "another-task", "task_id_mismatch"),
    ("project_id", "proj-other", "project_id_mismatch"),
    ("attempt_no", 2, "attempt_no_mismatch"),
    ("idempotency_key", "another-key", "idempotency_key_mismatch"),
    ("payload_digest", "0" * 64, "payload_digest_mismatch"),
    ("requirement_version", 2, "requirement_version_mismatch"),
])
def test_result_identity_mismatch_is_rejected(tmp_path, field, value, reason):
    w = World(tmp_path, stale_after=10_000.0)
    w.add_executor("exec-a", behaviours=[ok_behaviour("ok")])
    w.add_executor("exec-b", behaviours=[ok_behaviour("ok")])
    receipt = w.submit([task("t1")], key="binding-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    task_row = w.svc.get_task(SUBJECT, task_id)
    attempt = task_row["current_attempt"]
    bad = _payload(attempt, task_row, **{field: value})

    with pytest.raises(ResultRejected) as excinfo:
        w.svc.record_result(SUBJECT, bad)
    assert excinfo.value.reason == reason
    after = w.svc.get_task(SUBJECT, task_id)
    assert after["status"] == "running" and after["attempts_count"] == 1
    assert after["attempts"][0]["status"] == "running"
    assert after["attempts"][0]["result"] is None
    events = [e["event"] for e in w.svc.list_audit(SUBJECT, task_id=task_id)]
    assert "result_binding_rejected" in events


@pytest.mark.parametrize("missing", ["attempt_id", "executor_id", "requirement_version"])
def test_missing_identity_fields_are_rejected(tmp_path, missing):
    w = World(tmp_path, stale_after=10_000.0)
    w.add_executor("exec-a")
    w.submit([task("t1")], key="missing-plan")
    attempt_like = {"attempt_id": "a" * 32, "executor_id": "exec-a", "requirement_version": 1,
                    "status": "succeeded", "summary": "x", "tests": [], "files": []}
    attempt_like.pop(missing)
    with pytest.raises(ResultRejected) as excinfo:
        w.svc.record_result(SUBJECT, attempt_like)
    assert excinfo.value.reason == f"missing_{missing}"
    assert w.svc.list_tasks(SUBJECT)[0]["status"] == "queued"


def test_cross_subject_task_and_result_are_isolated(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    w.add_executor("exec-a", behaviours=[ok_behaviour("a"), ok_behaviour("b")])
    w.add_executor("exec-b", subject=OTHER_SUBJECT, projects=(PROJECT,), behaviours=[ok_behaviour("other")])
    receipt = w.submit([task("t1")], key="iso-plan", subject=SUBJECT)
    other_receipt = w.submit([task("t9")], key="iso-plan", subject=OTHER_SUBJECT)
    task_id = receipt["tasks"][0]["task_id"]
    other_task_id = other_receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=4)
    w.svc.dispatch_once(OTHER_SUBJECT, worker_id="w1", limit=4)
    # Subject A cannot dispatch its task on subject B's executor and vice versa.
    assert [t["local_key"] for t in w.svc.list_tasks(SUBJECT)] == ["t1"]
    assert [t["local_key"] for t in w.svc.list_tasks(OTHER_SUBJECT)] == ["t9"]
    assert task_by_key(w.svc, "t1", subject=SUBJECT)["current_attempt"]["executor_id"] == "exec-a"
    assert task_by_key(w.svc, "t9", subject=OTHER_SUBJECT)["current_attempt"]["executor_id"] == "exec-b"
    with pytest.raises(NotFoundError):
        w.svc.get_task(SUBJECT, other_task_id)
    with pytest.raises(NotFoundError):
        w.svc.get_task(OTHER_SUBJECT, task_id)
    polled = w.svc.poll_once(SUBJECT, worker_id="w1", limit=50)
    assert polled["polled"] == 1
    assert task_by_key(w.svc, "t1", subject=SUBJECT)["status"] == "completed"
    assert task_by_key(w.svc, "t9", subject=OTHER_SUBJECT)["status"] == "running"
    assert w.svc.list_audit(SUBJECT, task_id=other_task_id) == []


def test_attempt_number_is_unique_and_limited_to_three(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    w.add_executor("exec-a", behaviours=[ok_behaviour("ok")])
    receipt = w.submit([task("t1")], key="attempt-no-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    db = sqlite3.connect(w.db_path)
    row = db.execute("SELECT * FROM attempts WHERE task_id=?", (task_id,)).fetchone()
    cols = [c[1] for c in db.execute("PRAGMA table_info(attempts)").fetchall()]
    base = dict(zip(cols, row, strict=True))
    values = [base[c] for c in cols]
    insert_sql = f"INSERT INTO attempts({','.join(cols)}) VALUES({','.join('?' for _ in cols)})"
    # Duplicate (task_id, attempt_no) is rejected by the unique index.
    dup_values = list(values)
    dup_values[cols.index("attempt_id")] = "f" * 32
    dup_values[cols.index("attempt_no")] = base["attempt_no"]
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(insert_sql, dup_values)
    db.rollback()
    # attempt_no=4 and attempt_no=0 are outside the allowed 1..3 range.
    for bad_no in (4, 0):
        bad_values = list(values)
        bad_values[cols.index("attempt_id")] = "e" * 32
        bad_values[cols.index("attempt_no")] = bad_no
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(insert_sql, bad_values)
        db.rollback()
    db.close()


def test_attempts_one_to_three_have_full_identity_binding(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    w.add_executor("exec-a", behaviours=[
        ok_behaviour("one"), ok_behaviour("two"), ok_behaviour("three"),
    ])
    receipt = w.submit([task("t1", rules=("summary_present", "tests_passed", "manual_review"))], key="three-plan")
    task_id = receipt["tasks"][0]["task_id"]
    for round_no in (1, 2, 3):
        drain(w, rounds=1)
        current = w.svc.get_task(SUBJECT, task_id)
        assert current["status"] == "awaiting_review"
        list_attempts = attempts(w.svc, task_id)
        assert [a["attempt_no"] for a in list_attempts] == list(range(1, round_no + 1))
        newest = list_attempts[-1]
        assert newest["task_id"] == task_id
        assert newest["executor_id"] == "exec-a"
        assert newest["job_id"] and newest["idempotency_key"]
        assert newest["payload_digest"] and len(newest["payload_digest"]) == 64
        assert newest["requirement_version"] == 1
        assert len({a["attempt_id"] for a in list_attempts}) == round_no
        assert len({a["idempotency_key"] for a in list_attempts}) == round_no
        assert len({a["job_id"] for a in list_attempts}) == round_no
        if round_no < 3:
            w.svc.review_result(SUBJECT, task_id, decision="rework", reviewer="rev", notes="again")
    # Third review rejection exhausts attempts -> human decision required.
    final = w.svc.review_result(SUBJECT, task_id, decision="rework", reviewer="rev", notes="nope")
    assert final["status"] == "needs_user" and final["block_reason"] == "rework_exhausted"
    assert w.adapters["exec-a"].stats()["new_executions"] == 3
    w.clock.advance(1)
    assert w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=4)["outcomes"][0]["dispatched"] is False


# -------------------------------------------------------- crash / uncertainty
def test_crash_after_dispatch_intent_before_ack_recovers_as_unknown(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a", behaviours=[ok_behaviour("first")])
    receipt = w.submit([task("t1")], key="crash-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)

    def power_loss(*args, **kwargs):
        raise RuntimeError("simulated power loss before acknowledgement was persisted")

    svc = w.svc
    original = svc._apply_submit_ack
    svc._apply_submit_ack = power_loss
    with pytest.raises(RuntimeError):
        svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    svc._apply_submit_ack = original
    # External side really received the job; the local row is still 'dispatching'.
    assert a.stats()["new_executions"] == 1
    stuck = w.svc.get_task(SUBJECT, task_id)
    assert stuck["status"] == "running"
    assert stuck["current_attempt"]["status"] == "dispatching"
    assert stuck["current_attempt"]["job_id"] is None
    assert stuck["current_attempt"]["requirement_version"] == 1

    # Restart: recovery turns the intent-without-ack into UNKNOWN, never a new attempt.
    w.clock.advance(1)
    svc2 = w.restart()
    rec = svc2.recover(SUBJECT, startup=True)
    assert rec["recovered"] == 1
    after = svc2.get_task(SUBJECT, task_id)
    assert after["status"] == "needs_user" and after["block_reason"] == "dispatch_result_unknown"
    assert after["attempts"][0]["status"] == "unknown"
    assert after["attempts"][0]["job_id"] is None
    assert after["attempts_count"] == 1
    w.clock.advance(1)
    assert svc2.dispatch_once(SUBJECT, worker_id="w2", limit=4)["outcomes"][0]["dispatched"] is False
    assert a.stats()["new_executions"] == 1

    # Verification looks up the same idempotency key: same job, zero new executions.
    verified = svc2.verify_unknown(SUBJECT, task_id, actor="op-1")
    assert verified["verified"] is True
    assert a.stats()["new_executions"] == 1
    recovered_attempt = svc2.get_task(SUBJECT, task_id)["attempts"][0]
    assert recovered_attempt["job_id"] == list(a._jobs)[0]
    assert recovered_attempt["status"] == "passed" or recovered_attempt["status"] == "running"
    drain(w, svc=svc2, rounds=1)
    final = svc2.get_task(SUBJECT, task_id)
    assert final["status"] == "completed" and final["attempts_count"] == 1
    assert a.stats()["new_executions"] == 1


def test_lost_ack_is_unknown_not_a_second_execution(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a", behaviours=[
        {"submit": "lose_ack", "result": report("accepted but ack lost")},
    ])
    receipt = w.submit([task("t1")], key="lose-ack-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    assert out["dispatched"] is False and out["status"] == "unknown"
    assert a.stats()["new_executions"] == 1 and a.stats()["submit_acks"] == 0
    task_row = w.svc.get_task(SUBJECT, task_id)
    assert task_row["status"] == "needs_user" and task_row["block_reason"] == "dispatch_result_unknown"
    assert task_row["attempts"][0]["job_id"] is None
    # Nothing automatic retries it.
    w.clock.advance(1)
    assert w.svc.dispatch_once(SUBJECT, worker_id="w2", limit=4)["outcomes"][0]["dispatched"] is False
    # Verification looks up the idempotency key and recovers the original receipt.
    verified = w.svc.verify_unknown(SUBJECT, task_id, actor="op-1")
    assert verified["verified"] is True
    assert a.stats()["new_executions"] == 1
    assert a.stats()["submit_calls"] == 1  # receipt lookup must never submit
    assert w.svc.get_task(SUBJECT, task_id)["attempts"][0]["job_id"] is not None
    events = w.svc.list_audit(SUBJECT, task_id=task_id)
    replay_events = [e for e in events if e["event"] == "unknown_verified"]
    assert replay_events and replay_events[0]["detail"]["executions_added"] == 0


def test_status_error_and_result_lost_become_unknown(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    w.add_executor("exec-a", max_conc=2, behaviours=[
        {"status_sequence": ["error"], "result": report("never reached")},
        {"result": report("never delivered"), "result_error": True},
    ])
    w.submit([task("t1"), task("t2")], key="lost-plan")
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=2)
    w.clock.advance(1)
    poll = w.svc.poll_once(SUBJECT, worker_id="w1")
    assert {t["state"] for t in poll["transitions"]} == {"unknown"}
    for t in w.svc.list_tasks(SUBJECT):
        assert t["status"] == "needs_user" and t["block_reason"] == "result_unknown"
        assert t["current_attempt"]["status"] == "unknown"
        assert t["current_attempt"]["reason"].startswith(("status_error:", "result_lost:"))
    assert w.adapters["exec-a"].stats()["new_executions"] == 2
    assert w.svc.summary(SUBJECT)["counts"]["needs_user_decision"] == 2


def test_timeout_is_unknown_and_never_assumes_external_stop(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    behaviours = [{"status_sequence": ["running"] * 20, "cancel_confirm": True, "result": report("slow")}]
    a = w.add_executor("exec-a", behaviours=behaviours)
    receipt = w.submit([task("t1", timeout_seconds=30.0)], key="timeout-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    w.clock.advance(10)
    first = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
    assert first["state"] == "running"
    # 31s since submit with the executor still reporting "running".
    w.clock.advance(21)
    second = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
    assert second["state"] == "unknown" and second["reason"].startswith("execution_timeout_result_unknown")
    row = w.svc.get_task(SUBJECT, task_id)
    assert row["status"] == "needs_user" and row["block_reason"] == "result_unknown"
    attempt = row["attempts"][0]
    assert attempt["status"] == "unknown"
    # Timeout must not call cancel, must not assume the job stopped, must not re-dispatch.
    assert a.stats()["cancel_calls"] == 0
    job = next(iter(a._jobs.values()))
    assert job["state"] == "running" and job["cancel_confirmed"] is False
    events = w.svc.list_audit(SUBJECT, task_id=task_id)
    timeout_events = [e for e in events if e["event"] == "result_unknown"]
    detail = timeout_events[-1]["detail"]
    assert detail["timed_out"] is True and detail["external_state"] == "running"
    assert detail["external_stopped_assumed"] is False
    assert detail["timeout_seconds"] == 30.0
    assert detail["executed_seconds"] == pytest.approx(31.0, abs=1.0)
    # Poll interval/count is recorded separately from execution time.
    assert attempt["poll_count"] == 2 and attempt["poll_interval_seconds"] == 0.05
    assert attempt["executed_seconds"] if "executed_seconds" in attempt else True
    w.clock.advance(1)
    assert w.svc.dispatch_once(SUBJECT, worker_id="w2", limit=4)["outcomes"][0]["dispatched"] is False
    assert a.stats()["new_executions"] == 1
    # Cancelling an UNKNOWN attempt still asks the executor and waits for a real confirmation.
    cancelled = w.svc.cancel_task(SUBJECT, task_id, actor="user")
    assert a.stats()["cancel_calls"] == 1
    assert cancelled["status"] == "cancelled"
    assert cancelled["current_attempt"]["status"] == "cancelled"
    assert job["state"] == "cancelled" and job["cancel_confirmed"] is True


# --------------------------------------------------------------- cancel paths
def test_cancel_unconfirmed_waits_for_external_confirmation(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a", behaviours=[
        {"status_sequence": ["running"] * 20, "cancel_confirm": False, "result": report("slow")},
    ])
    receipt = w.submit([task("t1")], key="cancel-wait-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    w.clock.advance(1)
    row = w.svc.cancel_task(SUBJECT, task_id, actor="user")
    assert row["status"] == "cancelling" and row["cancel_requested"] is True
    assert row["current_attempt"]["status"] == "cancelling"
    assert row["block_reason"] != "cancelled"
    assert a.stats()["cancel_calls"] == 1
    # Poll sees the executor still running -> stays cancelling, never "cancelled".
    w.clock.advance(1)
    polled = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
    assert polled["state"] == "cancelling" and polled["external_state"] == "running"
    assert w.svc.get_task(SUBJECT, task_id)["status"] == "cancelling"
    events = w.svc.list_audit(SUBJECT, task_id=task_id)
    assert any(e["event"] == "cancel_unconfirmed" for e in events)
    # External side finally confirms.
    job = next(iter(a._jobs.values()))
    job["behaviour"]["cancel_confirm"] = True
    confirmed = w.svc.confirm_cancel(SUBJECT, task_id, actor="op-1")
    assert confirmed["status"] == "cancelled"
    assert confirmed["current_attempt"]["status"] == "cancelled"
    assert job["state"] == "cancelled"
    assert w.svc.summary(SUBJECT)["counts"]["completed"] == 0


def test_cancel_confirmed_cancels_task_and_blocks_dependents(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a", behaviours=[
        {"status_sequence": ["running"] * 20, "cancel_confirm": True, "result": report("slow")},
        ok_behaviour("never"),
    ])
    w.submit([task("t1"), task("t2", deps=("t1",))], key="cancel-cascade-plan")
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    t1 = task_by_key(w.svc, "t1")
    t2 = task_by_key(w.svc, "t2")
    assert t1["status"] == "running" and t2["status"] == "blocked"
    w.clock.advance(1)
    cancelled = w.svc.cancel_task(SUBJECT, t1["task_id"], actor="user")
    assert cancelled["status"] == "cancelled"
    assert cancelled["current_attempt"]["status"] == "cancelled"
    assert cancelled["current_attempt"]["finished_at"] is not None
    assert a.stats()["cancel_calls"] == 1 and a.stats()["new_executions"] == 1
    dependent = w.svc.get_task(SUBJECT, t2["task_id"])
    assert dependent["status"] == "needs_user" and dependent["block_reason"] == "dependency_failed"
    w.clock.advance(1)
    assert w.svc.dispatch_once(SUBJECT, worker_id="w2", limit=4)["outcomes"][0]["dispatched"] is False
    summary = w.svc.summary(SUBJECT)
    assert summary["counts"]["completed"] == 0 and summary["counts"]["needs_user_decision"] >= 1
    assert any(b["task_id"] == t2["task_id"] for b in summary["blocked"])


def test_cancel_before_dispatch_is_immediate_and_not_external(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a")
    receipt = w.submit([task("t1"), task("t2", deps=("t1",))], key="cancel-undispatched")
    by = {t["local_key"]: t for t in receipt["tasks"]}
    w.clock.advance(1)
    result = w.svc.cancel_task(SUBJECT, by["t1"]["task_id"], actor="user")
    assert result["status"] == "cancelled" and result["current_attempt"] is None
    dependent = w.svc.get_task(SUBJECT, by["t2"]["task_id"])
    assert dependent["status"] == "needs_user" and dependent["block_reason"] == "dependency_failed"
    assert dependent["current_attempt"] is None
    assert a.stats()["cancel_calls"] == 0 and a.stats()["new_executions"] == 0
    events = [e["event"] for e in w.svc.list_audit(SUBJECT, task_id=by["t1"]["task_id"])]
    assert "task_cancelled" in events and "cancel_requested" not in events


def test_cancel_racing_with_inflight_submit_asks_executor_to_stop(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    holder = {}

    def on_submit(request):
        # User cancellation arrives after dispatch intent committed but before ACK is stored.
        holder["cancel"] = holder["svc"].cancel_task(SUBJECT, request["task"]["task_id"], actor="user")

    adapter = SyntheticAdapter("exec-a", profile={"capabilities": ["code"], "tools": ["pytest"]},
                               behaviours=[{"result": report("should not be used"), "cancel_confirm": True}],
                               on_submit=on_submit)
    w.adapters["exec-a"] = adapter
    w.svc.register_adapter("exec-a", adapter)
    holder["svc"] = w.svc
    w.svc.register_executor(SUBJECT, {
        "executor_id": "exec-a", "platform": "synthetic", "model": "m", "capabilities": ["code"],
        "tools": ["pytest"], "authorized_projects": [PROJECT], "max_concurrency": 1,
        "online_state": "online", "remaining_percent": 100.0, "reserve_percent": 10.0,
        "source": "synthetic", "adapter_kind": "synthetic",
    })
    receipt = w.submit([task("t1")], key="race-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    assert holder["cancel"]["status"] in ("queued", "running", "cancelling")
    assert out["dispatched"] is True and out.get("cancel_race_resolved") is True
    assert out["status"] == "cancelled"
    final = w.svc.get_task(SUBJECT, task_id)
    # The job id was bound, the executor confirmed the stop -> cancelled, never running/completed.
    assert final["status"] == "cancelled"
    assert final["attempts"][0]["status"] == "cancelled"
    assert final["attempts"][0]["job_id"] == out["job_id"]
    assert adapter.stats()["new_executions"] == 1
    assert adapter.stats()["cancel_calls"] == 1
    assert adapter.stats()["result_calls"] == 0
    assert w.svc.summary(SUBJECT)["counts"]["completed"] == 0


def test_finished_job_cancelled_before_poll_settles_as_cancelled_not_completed(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a", behaviours=[ok_behaviour("already finished")])
    receipt = w.submit([task("t1")], key="finished-cancel-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    # The executor already produced its result (job succeeded) before anyone polled.
    job_id = w.svc.get_task(SUBJECT, task_id)["current_attempt"]["job_id"]
    assert a.status("exec-a", job_id)["state"] == "succeeded"
    w.clock.advance(1)
    row = w.svc.cancel_task(SUBJECT, task_id, actor="user")
    # The stop cannot be "confirmed" by the executor because it already finished; we wait.
    assert row["status"] == "cancelling"
    assert a.stats()["cancel_calls"] == 1
    assert a.stats()["result_calls"] == 0
    w.clock.advance(1)
    polled = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
    assert polled["state"] == "cancelled" and polled["external_state"] == "succeeded"
    final = w.svc.get_task(SUBJECT, task_id)
    assert final["status"] == "cancelled"
    assert final["attempts"][0]["status"] == "cancelled"
    assert final["attempts"][0]["result"] is None  # finished result is NOT applied after cancel
    assert a.stats()["result_calls"] == 0
    assert w.svc.summary(SUBJECT)["counts"]["completed"] == 0


# -------------------------------------------------------------- late results
def test_late_result_for_terminal_attempt_is_rejected_and_changes_nothing(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    w.add_executor("exec-a", behaviours=[ok_behaviour("accepted first")])
    receipt = w.submit([task("t1")], key="late-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    w.clock.advance(1)
    w.svc.poll_once(SUBJECT, worker_id="w1")
    completed = w.svc.get_task(SUBJECT, task_id)
    assert completed["status"] == "completed"
    attempt = completed["attempts"][0]
    before_result = attempt["result"]
    before_digest = attempt["result_digest"]

    late = _payload(attempt, completed, summary="late different payload", files=["late.md"])
    receipt_late = w.svc.record_result(SUBJECT, late)
    assert receipt_late["accepted"] is False
    assert receipt_late["reason"] == "late_result_terminal"
    assert receipt_late["attempt_status"] == "passed" and receipt_late["task_status"] == "completed"
    after = w.svc.get_task(SUBJECT, task_id)
    assert after["status"] == "completed"
    assert after["attempts"][0]["result"] == before_result
    assert after["attempts"][0]["result_digest"] == before_digest
    assert after["attempts_count"] == 1
    events = [e["event"] for e in w.svc.list_audit(SUBJECT, task_id=task_id)]
    assert "late_result_rejected" in events


def test_late_result_after_cancel_does_not_revive_task(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a", behaviours=[
        {"status_sequence": ["running"] * 10, "cancel_confirm": True, "result": report("late")},
    ])
    receipt = w.submit([task("t1")], key="late-cancel-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    w.clock.advance(1)
    w.svc.cancel_task(SUBJECT, task_id, actor="user")
    row = w.svc.get_task(SUBJECT, task_id)
    assert row["status"] == "cancelled"
    attempt = row["attempts"][0]
    late = _payload(attempt, row, summary="too late")
    receipt_late = w.svc.record_result(SUBJECT, late)
    assert receipt_late["accepted"] is False and receipt_late["reason"] == "late_result_terminal"
    assert w.svc.get_task(SUBJECT, task_id)["status"] == "cancelled"
    assert a.stats()["new_executions"] == 1


def test_result_replay_conflict_with_same_result_id(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a", behaviours=[ok_behaviour("done")])
    receipt = w.submit([task("t1")], key="result-id-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)
    row = w.svc.get_task(SUBJECT, task_id)
    attempt = row["current_attempt"]
    first = w.svc.record_result(SUBJECT, _payload(attempt, row, result_id="result-1", summary="first"))
    assert first["accepted"] is True and first["replayed"] is False
    same = w.svc.record_result(SUBJECT, _payload(attempt, row, result_id="result-1", summary="first"))
    assert same["replayed"] is True and same["accepted"] is True
    with pytest.raises(ConflictError):
        w.svc.record_result(SUBJECT, _payload(attempt, row, result_id="result-1", summary="changed"))
    assert w.svc.get_task(SUBJECT, task_id)["attempts"][0]["result"]["report"]["summary"] == "first"
    assert a.stats()["new_executions"] == 1


def test_task_level_identity_and_project_conflicts_rejected(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    w.add_executor("exec-a", max_conc=2, behaviours=[ok_behaviour("one"), ok_behaviour("two")])
    receipt = w.submit([task("t1"), task("t2")], key="cross-task-plan")
    by = {t["local_key"]: t for t in receipt["tasks"]}
    w.clock.advance(1)
    w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=2)
    t1 = w.svc.get_task(SUBJECT, by["t1"]["task_id"])
    t2 = w.svc.get_task(SUBJECT, by["t2"]["task_id"])
    attack = _payload(t1["current_attempt"], t1, task_id=t2["task_id"],
                      job_id=t2["current_attempt"]["job_id"])
    with pytest.raises(ResultRejected) as excinfo:
        w.svc.record_result(SUBJECT, attack)
    assert excinfo.value.reason in ("job_id_mismatch", "task_id_mismatch")
    assert w.svc.get_task(SUBJECT, by["t1"]["task_id"])["status"] == "running"
    assert w.svc.get_task(SUBJECT, by["t2"]["task_id"])["status"] == "running"


def test_duplicate_adapter_submit_reuses_job_but_rejects_other_attempt(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    a = w.add_executor("exec-a")
    request = {"executor_id": "exec-a", "attempt_id": "attempt-1", "attempt_no": 1,
               "idempotency_key": "idem-1", "task": {"task_id": "task-1"}}
    first = a.submit(request)
    second = a.submit(dict(request))
    assert first == second and a.stats()["new_executions"] == 1 and a.stats()["submit_calls"] == 2
    with pytest.raises(AdapterError):
        a.submit({**request, "attempt_id": "attempt-2"})
    assert a.stats()["new_executions"] == 1


@pytest.mark.parametrize("failure", ["raise", "lose_ack"])
def test_verify_unknown_after_executor_restart_never_submits(tmp_path, failure):
    w = World(tmp_path)
    original = w.add_executor("exec-a", behaviours=[{"submit": failure}])
    task_id = w.submit([task("t1")])["tasks"][0]["task_id"]
    assert w.svc.dispatch_once(SUBJECT)["outcomes"][0]["status"] == "unknown"
    assert original.stats()["new_executions"] == int(failure == "lose_ack")
    fresh = SyntheticAdapter("exec-a")
    svc = w.new_service()
    svc.register_adapter("exec-a", fresh)
    result = svc.verify_unknown(SUBJECT, task_id)
    assert fresh.stats()["new_executions"] == 0
    assert fresh.stats()["submit_calls"] == 0
    assert result["verified"] is False
    assert result["task"]["attempts"][0]["status"] == "unknown"
    assert result["task"]["status"] == "needs_user"


@pytest.mark.parametrize("fault", ["job", "confirmation", "state"])
def test_bad_cancel_receipt_never_confirms(tmp_path, fault):
    w = World(tmp_path)
    a = w.add_executor("exec-a")
    task_id = w.submit([task("t1")])["tasks"][0]["task_id"]
    out = w.svc.dispatch_once(SUBJECT)["outcomes"][0]
    ack = {"job_id": out["job_id"], "confirmed": True, "state": "cancelled"}
    ack.update({"job": {"job_id": "other"}, "confirmation": {"confirmed": "false"},
                "state": {"state": "running"}}[fault])
    a.cancel = lambda *_: ack
    assert w.svc.cancel_task(SUBJECT, task_id)["status"] == "cancelling"


@pytest.mark.parametrize("fault", ["status", "job_id", "attempt_id", "requirement_version"])
def test_poll_never_overwrites_conflicting_identity(tmp_path, fault):
    w = World(tmp_path)
    a = w.add_executor("exec-a")
    task_id = w.submit([task("t1")])["tasks"][0]["task_id"]
    w.svc.dispatch_once(SUBJECT)
    if fault == "status":
        a.status = lambda *_: {"job_id": "other", "state": "cancelled"}
    else:
        a.result = lambda *_: {**report(), fault: True if fault == "requirement_version" else "other"}
    w.svc.poll_once(SUBJECT)
    current = w.svc.get_task(SUBJECT, task_id)
    assert current["status"] == "needs_user"
    assert current["attempts"][0]["status"] == "unknown"


def test_lost_ack_cancellation_uses_lookup_not_submit(tmp_path):
    w = World(tmp_path)
    adapter = w.add_executor("exec-a", behaviours=[{"submit": "lose_ack"}])
    task_id = w.submit([task("t1")])["tasks"][0]["task_id"]
    assert w.svc.dispatch_once(SUBJECT)["outcomes"][0]["status"] == "unknown"
    assert w.svc.cancel_task(SUBJECT, task_id)["status"] == "cancelled"
    assert adapter.stats()["cancel_calls"] == adapter.stats()["submit_calls"] == 1


def test_unknown_keeps_pool_and_concurrency_until_confirmation(tmp_path):
    w = World(tmp_path)
    w.svc.register_quota_pool(SUBJECT, {"pool_id": "pool-1", "remaining_percent": 25.0,
                                       "reserve_percent": 10.0, "slot_percent": 10.0,
                                       "source": "adapter"})
    w.add_executor("exec-a", pool="pool-1", remaining=None,
                   behaviours=[{"status_sequence": ["running"] * 5}])
    w.add_executor("exec-b", pool="pool-1", remaining=None)
    w.submit([task("first", timeout_seconds=5.0), task("second", timeout_seconds=5.0)])
    first = w.svc.dispatch_once(SUBJECT)["outcomes"][0]
    w.clock.advance(6)
    assert w.svc.poll_once(SUBJECT)["transitions"][0]["state"] == "unknown"
    svc = w.restart()
    assert svc.dispatch_once(SUBJECT)["outcomes"][0]["dispatched"] is False
    assert svc.get_executor(SUBJECT, first["executor_id"])["active_attempts"] == 1
    assert svc.cancel_task(SUBJECT, first["task_id"])["status"] == "cancelled"
    assert svc.dispatch_once(SUBJECT)["outcomes"][0]["dispatched"] is True


@pytest.mark.parametrize("fault", ["unsupported", "attempt_id", "executor_id", "idempotency_key", "accepted"])
def test_missing_or_mismatched_lookup_keeps_unknown(tmp_path, fault):
    w = World(tmp_path)
    adapter = w.add_executor("exec-a", behaviours=[{"submit": "lose_ack"}])
    task_id = w.submit([task("t1")])["tasks"][0]["task_id"]
    w.svc.dispatch_once(SUBJECT)
    if fault == "unsupported":
        adapter.lookup_receipt = None
    else:
        lookup = adapter.lookup_receipt
        adapter.lookup_receipt = lambda *args: {**lookup(*args), fault: "wrong"}
    result = w.svc.verify_unknown(SUBJECT, task_id)
    assert result["verified"] is False
    assert result["task"]["attempts"][0]["job_id"] is None
    assert result["task"]["attempts"][0]["status"] == "unknown"
    assert adapter.stats()["submit_calls"] == 1 and adapter.stats()["status_calls"] == 0


def test_inflight_cancellation_and_lost_ack_stops_on_verification(tmp_path):
    w = World(tmp_path)
    adapter = w.add_executor("exec-a", behaviours=[{"submit": "lose_ack"}])
    task_id = w.submit([task("t1")])["tasks"][0]["task_id"]
    adapter.on_submit = lambda _: w.svc.cancel_task(SUBJECT, task_id)
    w.svc.dispatch_once(SUBJECT)
    result = w.restart().verify_unknown(SUBJECT, task_id)
    assert result["task"]["status"] == "cancelled"
    assert adapter.stats()["submit_calls"] == adapter.stats()["cancel_calls"] == 1
    assert adapter.stats()["result_calls"] == 0
