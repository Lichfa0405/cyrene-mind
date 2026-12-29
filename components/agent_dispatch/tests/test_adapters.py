"""Adapters: loopback HTTP stub, fixed-script subprocess, manual handoff."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from agent_dispatch.adapters import ManualHandoffAdapter
from agent_dispatch.builtin_scripts import ALLOWED
from agent_dispatch.errors import AdapterError, ValidationError
from agent_dispatch.http_stub import LoopbackExecutorServer, LoopbackHttpAdapter
from agent_dispatch.script_adapter import FixedScriptAdapter
from support import PROJECT, SUBJECT, World, report, task


def _wait_for_state(adapter, executor_id, job_id, wanted=("succeeded", "failed", "cancelled"), timeout=8.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = adapter.status(executor_id, job_id)["state"]
        if last in wanted:
            return last
        time.sleep(0.02)
    raise AssertionError(f"job did not reach {wanted}; last state={last}")


# ------------------------------------------------------------- loopback HTTP
def test_loopback_http_full_flow_through_service(tmp_path):
    server = LoopbackExecutorServer("exec-http", profile={
        "platform": "loopback-http", "model": "stub-1", "capabilities": ["code"], "tools": ["pytest"],
    }, behaviours=[{"result": report("http result", files=("http.md",))}])
    try:
        adapter = LoopbackHttpAdapter("exec-http", server.url)
        w = World(tmp_path, stale_after=10_000.0)
        w.add_executor("exec-http", adapter=adapter, adapter_kind="loopback_http",
                       projects=(PROJECT,), caps=("code",), tools=("pytest",))
        caps = adapter.capabilities("exec-http")
        assert caps["adapter_kind"] == "loopback_http" and caps["executor_id"] == "exec-http"
        assert adapter.health("exec-http")["state"] == "online"
        receipt = w.submit([task("t1")], key="http-plan")
        task_id = receipt["tasks"][0]["task_id"]
        w.clock.advance(1)
        out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
        assert out["dispatched"] is True and out["job_id"]
        w.clock.advance(1)
        polled = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
        assert polled["state"] == "result_recorded"
        final = w.svc.get_task(SUBJECT, task_id)
        assert final["status"] == "completed"
        assert final["attempts"][0]["result"]["report"]["summary"] == "http result"
        stats = server.stats()
        assert stats["new_executions"] == 1 and stats["submit_acks"] == 1
        assert stats["result_calls"] == 1
    finally:
        server.close()


def test_loopback_http_idempotent_submit_and_errors(tmp_path):
    server = LoopbackExecutorServer("exec-http", behaviours=[
        {"submit": "raise"},
        {"result": report("after failure")},
    ])
    try:
        adapter = LoopbackHttpAdapter("exec-http", server.url)
        request = {"executor_id": "exec-http", "attempt_id": "attempt-a", "attempt_no": 1,
                   "idempotency_key": "http-idem-1", "task": {"task_id": "task-a"}}
        # 503 fault before acceptance surfaces as AdapterError and creates nothing.
        with pytest.raises(AdapterError):
            adapter.submit(request)
        assert server.stats()["new_executions"] == 0

        first = adapter.submit({**request, "idempotency_key": "http-idem-2"})
        replay = adapter.submit({**request, "idempotency_key": "http-idem-2"})
        assert first["job_id"] == replay["job_id"]
        assert server.stats()["new_executions"] == 1 and server.stats()["submit_calls"] == 3
        # Same key with a different attempt is refused by the stub (409 -> AdapterError).
        with pytest.raises(AdapterError):
            adapter.submit({**request, "attempt_id": "attempt-b", "idempotency_key": "http-idem-2"})
        # Unknown job id -> 404 -> AdapterError.
        with pytest.raises(AdapterError):
            adapter.status("exec-http", "no-such-job")
        with pytest.raises(AdapterError):
            adapter.result("exec-http", "no-such-job")
        # Result after job completion.
        state = adapter.status("exec-http", first["job_id"])["state"]
        assert state == "succeeded"
        result = adapter.result("exec-http", first["job_id"])
        assert result["status"] == "succeeded" and result["summary"] == "after failure"
    finally:
        server.close()


def test_loopback_http_adapter_rejects_non_loopback_urls():
    for url in ("http://example.com:8080", "https://127.0.0.1:1", "http://10.0.0.5:80",
                "file:///etc/passwd", "http://127.0.0.1.evil.example:80"):
        with pytest.raises(AdapterError):
            LoopbackHttpAdapter("exec-http", url)


def test_loopback_http_cancel_paths(tmp_path):
    server = LoopbackExecutorServer("exec-http", behaviours=[
        {"status_sequence": ["running"] * 10, "cancel_confirm": True, "result": report("slow")},
        {"status_sequence": ["running"] * 10, "cancel_confirm": False, "result": report("slow")},
    ])
    try:
        adapter = LoopbackHttpAdapter("exec-http", server.url)
        base = {"executor_id": "exec-http", "attempt_no": 1, "task": {"task_id": "t"}}
        job1 = adapter.submit({**base, "attempt_id": "a1", "idempotency_key": "k1"})["job_id"]
        job2 = adapter.submit({**base, "attempt_id": "a2", "idempotency_key": "k2"})["job_id"]
        assert adapter.status("exec-http", job1)["state"] == "running"
        confirmed = adapter.cancel("exec-http", job1)
        assert confirmed["confirmed"] is True and confirmed["state"] == "cancelled"
        unconfirmed = adapter.cancel("exec-http", job2)
        assert unconfirmed["confirmed"] is False and unconfirmed["detail"] == "cancel_unconfirmed"
        again = adapter.cancel("exec-http", job1)
        assert again["confirmed"] is False and again["detail"] == "already_terminal"
        with pytest.raises(AdapterError):
            adapter.cancel("exec-http", "missing-job")
    finally:
        server.close()


# -------------------------------------------------------------- fixed script
def test_fixed_script_only_allows_builtin_names(tmp_path):
    with pytest.raises(ValidationError):
        FixedScriptAdapter("exec-script", tmp_path, script="rm -rf /")
    with pytest.raises(ValidationError):
        FixedScriptAdapter("exec-script", tmp_path, script="ok; cat /etc/passwd")
    assert ALLOWED == {"ok", "fail", "slow", "bad_output"}
    for bad_name in ("ls", "ok;id", "../builtin_scripts", ""):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "agent_dispatch.builtin_scripts", bad_name, str(tmp_path / "x.json")],
            cwd=str(Path(__file__).resolve().parents[2]), capture_output=True, text=True, timeout=20,
        )
        assert proc.returncode == 2 and not (tmp_path / "x.json").exists()


def test_fixed_script_ok_through_service_records_execution_and_poll_separately(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    root = tmp_path / "jobs"
    adapter = FixedScriptAdapter("exec-script", root, script="ok")
    w.add_executor("exec-script", adapter=adapter, adapter_kind="fixed_script")
    receipt = w.submit([task("t1")], key="script-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    assert out["dispatched"] is True and out["job_id"]
    _wait_for_state(adapter, "exec-script", out["job_id"])
    # The script finished long before the scheduler polls; fake clock jumps 100s.
    w.clock.advance(100)
    polled = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
    assert polled["state"] == "result_recorded"
    final = w.svc.get_task(SUBJECT, task_id)
    assert final["status"] == "completed"
    attempt = final["attempts"][0]
    assert attempt["status"] == "passed"
    assert attempt["result"]["report"]["summary"] == "fixed ok script completed"
    # Execution duration (measured by the adapter) is distinct from scheduler timing.
    assert 0 <= attempt["execution_ms"] < 5000
    assert attempt["poll_count"] == 1 and attempt["poll_interval_seconds"] == 0.05
    assert attempt["submitted_at"] and attempt["finished_at"] and attempt["finished_at"] != attempt["submitted_at"]
    # Temporary job directory is cleaned up once the job is settled.
    assert list(root.iterdir()) == []
    assert adapter.stats()["new_executions"] == 1


def test_fixed_script_fail_produces_failed_attempt(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    root = tmp_path / "jobs"
    adapter = FixedScriptAdapter("exec-script", root, script="fail")
    w.add_executor("exec-script", adapter=adapter, adapter_kind="fixed_script")
    receipt = w.submit([task("t1")], key="script-fail-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    assert _wait_for_state(adapter, "exec-script", out["job_id"]) == "failed"
    w.clock.advance(1)
    w.svc.poll_once(SUBJECT, worker_id="w1")
    current = w.svc.get_task(SUBJECT, task_id)
    assert current["status"] == "rework"
    first = current["attempts"][0]
    assert first["status"] == "failed" and first["reason"] == "executor_failed_rework"
    assert first["result"]["report"]["failure_reason"]
    assert list(root.iterdir()) == []


def test_fixed_script_slow_cancel_reaps_process_group_and_tempdir(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    root = tmp_path / "jobs"
    adapter = FixedScriptAdapter("exec-script", root, script="slow")
    w.add_executor("exec-script", adapter=adapter, adapter_kind="fixed_script")
    receipt = w.submit([task("t1")], key="script-cancel-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    job_id = out["job_id"]
    job = adapter._jobs[job_id]
    pid = job["proc"].pid
    assert job["job_dir"] is not None and job["job_dir"].exists()
    w.clock.advance(1)
    row = w.svc.cancel_task(SUBJECT, task_id, actor="user")
    assert row["status"] == "cancelled"
    assert row["current_attempt"]["status"] == "cancelled"
    assert adapter.stats()["cancel_calls"] == 1
    # Process was really reaped (no zombie/live pid) and the job temp directory removed.
    assert job["proc"] is None
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert job["job_dir"] is None and list(root.iterdir()) == []
    assert w.adapters["exec-script"].stats()["new_executions"] == 1


def test_fixed_script_timeout_marks_unknown_but_leaves_real_process_running(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    root = tmp_path / "jobs"
    adapter = FixedScriptAdapter("exec-script", root, script="slow")
    w.add_executor("exec-script", adapter=adapter, adapter_kind="fixed_script")
    receipt = w.submit([task("t1", timeout_seconds=5.0)], key="script-timeout-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    job_id = out["job_id"]
    job = adapter._jobs[job_id]
    pid = job["proc"].pid
    try:
        w.clock.advance(6)  # past the 5s timeout while the slow script is still sleeping
        polled = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
        assert polled["state"] == "unknown"
        assert polled["reason"].startswith("execution_timeout_result_unknown")
        assert adapter.stats()["cancel_calls"] == 0
        os.kill(pid, 0)  # timeout did NOT stop the real process
        assert job["job_dir"].exists()
        row = w.svc.get_task(SUBJECT, task_id)
        assert row["status"] == "needs_user" and row["block_reason"] == "result_unknown"
        # Only an explicit cancel (or confirmation) reaps it.
        cancelled = w.svc.cancel_task(SUBJECT, task_id, actor="user")
        assert cancelled["status"] == "cancelled"
        assert adapter.stats()["cancel_calls"] == 1
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        assert list(root.iterdir()) == []
    finally:
        adapter.cleanup_all()


def test_fixed_script_bad_output_becomes_failed_result(tmp_path):
    w = World(tmp_path, stale_after=10_000.0)
    root = tmp_path / "jobs"
    adapter = FixedScriptAdapter("exec-script", root, script="bad_output")
    w.add_executor("exec-script", adapter=adapter, adapter_kind="fixed_script")
    w.submit([task("t1")], key="script-bad-plan")
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    assert _wait_for_state(adapter, "exec-script", out["job_id"]) == "failed"
    w.clock.advance(1)
    w.svc.poll_once(SUBJECT, worker_id="w1")
    row = w.svc.list_tasks(SUBJECT)[0]
    assert row["status"] == "rework"
    assert row["current_attempt"]["status"] == "failed"
    assert row["current_attempt"]["result"]["report"]["failure_reason"] == "missing_result_file"


# ------------------------------------------------------------- manual handoff
def _manual_world(tmp_path, max_conc=1):
    w = World(tmp_path, stale_after=10_000.0)
    adapter = ManualHandoffAdapter("exec-human", tmp_path / "handoff")
    w.add_executor("exec-human", adapter=adapter, adapter_kind="manual_handoff",
                   caps=("review",), tools=("browser",), projects=(PROJECT,), max_conc=max_conc)
    return w, adapter


def test_manual_handoff_not_running_before_receipt_is_imported(tmp_path):
    w, adapter = _manual_world(tmp_path)
    receipt = w.submit([task("t1", caps=("review",), tools=("browser",))], key="manual-plan")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    assert out["dispatched"] is True and out["status"] == "awaiting_acceptance"
    row = w.svc.get_task(SUBJECT, task_id)
    assert row["status"] == "awaiting_acceptance"
    assert row["current_attempt"]["status"] == "awaiting_acceptance"
    assert row["status"] != "running"
    assert adapter.stats()["new_executions"] == 0
    # Task sheet exists and holds the minimal payload only.
    task_files = list((tmp_path / "handoff").glob("*.task.json"))
    assert len(task_files) == 1
    text = task_files[0].read_text(encoding="utf-8")
    assert task_id in text and "Draft" not in text
    # Polling before acceptance never turns it into running or collects a result.
    w.clock.advance(1)
    polled = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
    assert polled["state"] == "awaiting_acceptance"
    assert w.svc.get_task(SUBJECT, task_id)["status"] == "awaiting_acceptance"
    summary = w.svc.summary(SUBJECT)
    assert summary["counts"]["running"] == 0
    assert summary["counts"]["awaiting_review"] == 0
    assert summary["current"][0]["attempt_status"] == "awaiting_acceptance"


def test_manual_handoff_receipt_accept_result_and_completion(tmp_path):
    w, adapter = _manual_world(tmp_path)
    receipt = w.submit([task("t1", caps=("review",), tools=("browser",))], key="manual-plan-2")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    job_id = out["job_id"]
    # Result before acceptance is refused by the adapter.
    with pytest.raises(ValidationError):
        adapter.import_result(job_id, report("too early"), operator="human-1")
    accepted = adapter.import_receipt(job_id, accepted=True, operator="human-1")
    assert accepted["state"] == "running" and accepted["accepted"] is True
    assert adapter.stats()["new_executions"] == 1
    assert adapter.stats()["receipts_imported"] == 1
    with pytest.raises(ValidationError):
        adapter.import_receipt(job_id, accepted=True, operator="human-1")  # receipt is one-shot
    w.clock.advance(1)
    polled = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
    assert polled["state"] == "running"
    assert w.svc.get_task(SUBJECT, task_id)["status"] == "running"
    imported = adapter.import_result(job_id, report("human delivered", files=("handoff.md",)),
                                     operator="human-1")
    assert imported["state"] == "succeeded"
    w.clock.advance(1)
    polled = w.svc.poll_once(SUBJECT, worker_id="w1")["transitions"][0]
    assert polled["state"] == "result_recorded"
    final = w.svc.get_task(SUBJECT, task_id)
    assert final["status"] == "completed"
    assert final["attempts"][0]["result"]["report"]["summary"] == "human delivered"
    assert final["attempts"][0]["status"] == "passed"


def test_manual_handoff_declined_receipt_and_cancel_before_acceptance(tmp_path):
    w, adapter = _manual_world(tmp_path, max_conc=2)
    receipt = w.submit([
        task("declined", caps=("review",), tools=("browser",)),
        task("withdrawn", caps=("review",), tools=("browser",)),
    ], key="manual-plan-3")
    by = {t["local_key"]: t for t in receipt["tasks"]}
    w.clock.advance(1)
    # Dispatch both so each has an external job awaiting a manual receipt.
    outcomes = {o["task_id"]: o for o in w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=2)["outcomes"]}
    assert set(outcomes) == {by["declined"]["task_id"], by["withdrawn"]["task_id"]}
    assert all(o["status"] == "awaiting_acceptance" for o in outcomes.values())
    declined_out = outcomes[by["declined"]["task_id"]]
    withdrawn_out = outcomes[by["withdrawn"]["task_id"]]
    declined = adapter.import_receipt(declined_out["job_id"], accepted=False, operator="human-1")
    assert declined["state"] == "failed"
    w.clock.advance(1)
    w.svc.poll_once(SUBJECT, worker_id="w1")
    first = w.svc.get_task(SUBJECT, by["declined"]["task_id"])
    assert first["status"] == "rework"
    assert first["attempts"][0]["status"] == "failed"
    assert first["attempts"][0]["result"]["report"]["failure_reason"] == "handoff_declined"
    assert adapter.stats()["new_executions"] == 0
    # The other job is still untouched by the declined one; cancellation before
    # any receipt is just a withdrawal.
    pending = w.svc.get_task(SUBJECT, by["withdrawn"]["task_id"])
    assert pending["status"] == "awaiting_acceptance"
    cancelled = w.svc.cancel_task(SUBJECT, by["withdrawn"]["task_id"], actor="user")
    assert cancelled["status"] == "cancelled"
    assert cancelled["current_attempt"]["status"] == "cancelled"
    cancel_result = adapter.cancel("exec-human", withdrawn_out["job_id"])
    assert cancel_result["confirmed"] is False and cancel_result["detail"] == "already_terminal"
    status = adapter.status("exec-human", withdrawn_out["job_id"])
    assert status["state"] == "cancelled"
    assert adapter.stats()["cancel_calls"] == 2  # service cancel + direct probe
    assert adapter.stats()["new_executions"] == 0


def test_manual_handoff_global_cancel_waits_for_external_confirmation(tmp_path):
    w, adapter = _manual_world(tmp_path)
    receipt = w.submit([task("t1", caps=("review",), tools=("browser",))], key="manual-plan-4")
    task_id = receipt["tasks"][0]["task_id"]
    w.clock.advance(1)
    out = w.svc.dispatch_once(SUBJECT, worker_id="w1", limit=1)["outcomes"][0]
    job_id = out["job_id"]
    adapter.import_receipt(job_id, accepted=True, operator="human-1")
    w.clock.advance(1)
    w.svc.poll_once(SUBJECT, worker_id="w1")
    assert w.svc.get_task(SUBJECT, task_id)["status"] == "running"
    # A human is working externally: cancel is requested but NOT assumed complete.
    row = w.svc.cancel_task(SUBJECT, task_id, actor="user")
    assert row["status"] == "cancelling"
    assert row["current_attempt"]["status"] == "cancelling"
    pending = adapter.cancel("exec-human", job_id)
    assert pending["confirmed"] is False and pending["detail"] == "awaiting_external_confirmation"
    events = [e["event"] for e in w.svc.list_audit(SUBJECT, task_id=task_id)]
    assert "cancel_unconfirmed" in events


def test_http_lost_ack_read_only_lookup(tmp_path):
    server = LoopbackExecutorServer("exec-http", behaviours=[{"submit": "lose_ack"}])
    try:
        w = World(tmp_path)
        adapter = LoopbackHttpAdapter("exec-http", server.url)
        w.add_executor("exec-http", adapter=adapter, adapter_kind="loopback_http")
        task_id = w.submit([task("t1")])["tasks"][0]["task_id"]
        assert w.svc.dispatch_once(SUBJECT)["outcomes"][0]["status"] == "unknown"
        attempt = w.svc.get_task(SUBJECT, task_id)["attempts"][0]
        with pytest.raises(AdapterError):
            adapter.lookup_receipt("exec-http", attempt["idempotency_key"], "wrong")
        with pytest.raises(AdapterError):
            adapter.lookup_receipt("exec-http", "absent", attempt["attempt_id"])
        assert w.restart().verify_unknown(SUBJECT, task_id)["verified"] is True
        assert server.stats()["new_executions"] == server.stats()["submit_calls"] == 1
    finally:
        server.close()
