"""CLI contract, exit codes, one-shot demo and redaction checks."""
from __future__ import annotations

import json
import os
import subprocess
import sys

from agent_dispatch.http_stub import LoopbackExecutorServer
from support import ROOT

REPO_ROOT = ROOT.parent


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    env.pop("AGENT_DISPATCH_DB", None)
    return env


def _run(*args: str, timeout: float = 40.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "agent_dispatch", *args],
        cwd=str(REPO_ROOT), env=_env(), capture_output=True, text=True, timeout=timeout,
    )


def _ok(proc: subprocess.CompletedProcess[str]) -> dict:
    assert proc.returncode == 0, f"exit={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    return json.loads(proc.stdout)


def _err(proc: subprocess.CompletedProcess[str]) -> dict:
    assert proc.returncode == 2, f"exit={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    payload = json.loads(proc.stderr)
    assert payload["ok"] is False and payload["error"]["type"] and payload["error"]["message"]
    return payload


def _assert_no_secrets_or_host_paths(text: str) -> None:
    forbidden = ("/home/", "/tmp/", "/Users/", "C:\\", "Bearer ", "sk-", "password", "api_key", "secret")
    for marker in forbidden:
        assert marker.lower() not in text.lower(), f"output leaked {marker!r}: {text[:300]}"


def _cli_task(key: str, *, deps=()) -> dict:
    return {
        "key": key, "title": f"Task {key}", "description": f"Description for {key}",
        "required_capabilities": ["code"], "required_tools": ["pytest"],
        "acceptance_rules": ["summary_present", "tests_passed"],
        "depends_on": list(deps), "allowed_executors": [], "priority": 50,
        "timeout_seconds": 300.0,
    }


def _cli_plan() -> dict:
    return {"goal": "CLI loopback plan", "project_id": "proj-cli", "tasks": [_cli_task("t1")]}


def _executor_spec(adapter_kind: str = "loopback_http") -> dict:
    return {
        "executor_id": "exec-http", "platform": "loopback-http", "model": "stub-1",
        "capabilities": ["code"], "tools": ["pytest"], "authorized_projects": ["proj-cli"],
        "max_concurrency": 1, "online_state": "online", "remaining_percent": 100.0,
        "adapter_kind": adapter_kind,
    }


def test_cli_help_lists_supported_commands():
    proc = _run("--help")
    assert proc.returncode == 0
    for command in (
        "init", "demo", "register-executor", "register-pool", "report-quota", "submit-plan",
        "dispatch", "poll", "status", "summary", "task", "cancel", "pause", "resume",
        "add-requirement", "set-priority", "assign", "review", "verify-unknown",
        "retry-unknown", "export-contract",
    ):
        assert command in proc.stdout
    assert "no real executors" in proc.stdout


def test_cli_init_register_quota_plan_status_and_summary(tmp_path):
    db = str(tmp_path / "cli.db")
    init = _ok(_run("--db", db, "init"))
    assert init == {"ok": True, "initialized": True, "contract_version": "agent_dispatch.matrix.v1"}

    pool = _ok(_run("--db", db, "--subject", "s1", "register-pool",
                    "--spec", json.dumps({"pool_id": "pool-1", "remaining_percent": 60.0,
                                          "reserve_percent": 10.0, "slot_percent": 10.0})))
    assert pool["pool_id"] == "pool-1" and pool["remaining_percent"] == 60.0

    executor = _ok(_run("--db", db, "--subject", "s1", "register-executor",
                        "--spec", json.dumps({
                            "executor_id": "exec-a", "capabilities": ["code"], "tools": ["pytest"],
                            "authorized_projects": ["proj-cli"], "max_concurrency": 1,
                            "online_state": "online", "quota_pool_id": "pool-1",
                        })))
    assert executor["executor_id"] == "exec-a" and executor["quota_pool_id"] == "pool-1"

    quota = _ok(_run("--db", db, "--subject", "s1", "report-quota", "--pool", "pool-1",
                     "--remaining", "45.5", "--source", "manual"))
    assert quota["remaining_percent"] == 45.5

    receipt = _ok(_run("--db", db, "--subject", "s1", "submit-plan",
                       "--plan", json.dumps(_cli_plan()), "--key", "cli-plan-1"))
    assert receipt["replayed"] is False and len(receipt["tasks"]) == 1
    task_id = receipt["tasks"][0]["task_id"]
    assert receipt["tasks"][0]["status"] == "queued"

    # Options may also follow the subcommand.
    status = _ok(_run("status", "--db", db, "--subject", "s1"))
    assert status["contract_version"] == "agent_dispatch.matrix.v1"
    assert status["subject_id"] == "s1"
    assert status["counts"]["total"] == 1 and status["counts"]["queued"] == 1
    assert set(status) == {
        "contract_version", "generated_at", "subject_id", "project_id", "counts", "current",
        "queue", "pending_approvals", "rework", "blocked", "failures", "todo",
    }

    summary = _ok(_run("--db", db, "--subject", "s1", "summary"))
    assert summary["contract_version"] == "agent_dispatch.matrix.v1"
    for field in ("generated_at", "subject_id", "project_id", "counts", "completed", "current",
                  "queue", "pending_approvals", "rework", "blocked", "failures", "todo",
                  "executors", "quota_pools", "plans", "adapter_stats"):
        assert field in summary
    assert summary["queue"][0]["task_id"] == task_id
    assert summary["executors"][0]["executor_id"] == "exec-a"
    assert summary["quota_pools"][0]["pool_id"] == "pool-1"

    detail = _ok(_run("--db", db, "--subject", "s1", "task", "--task-id", task_id, "--audit"))
    assert detail["task_id"] == task_id and detail["status"] == "queued"
    assert detail["attempts"] == []
    assert isinstance(detail["audit"], list)
    assert all("event" in e and "at" in e for e in detail["audit"])

    paused = _ok(_run("--db", db, "--subject", "s1", "pause", "--task-id", task_id))
    assert paused["status"] == "paused"
    resumed = _ok(_run("--db", db, "--subject", "s1", "resume", "--task-id", task_id))
    assert resumed["status"] == "queued"
    reprioritised = _ok(_run("--db", db, "--subject", "s1", "set-priority",
                             "--task-id", task_id, "--priority", "77"))
    assert reprioritised["priority"] == 77
    assigned = _ok(_run("--db", db, "--subject", "s1", "assign",
                        "--task-id", task_id, "--executor", "exec-a"))
    assert assigned["pinned_executor_id"] == "exec-a"
    unassigned = _ok(_run("--db", db, "--subject", "s1", "assign", "--task-id", task_id))
    assert unassigned["pinned_executor_id"] is None

    bumped = _ok(_run("--db", db, "--subject", "s1", "add-requirement",
                      "--task-id", task_id, "--requirement", "add a regression test"))
    assert bumped["requirement_version"] == 2

    cancelled = _ok(_run("--db", db, "--subject", "s1", "cancel", "--task-id", task_id))
    assert cancelled["status"] == "cancelled"


def test_cli_errors_exit_2_with_json_and_no_traceback(tmp_path):
    db = str(tmp_path / "cli-err.db")
    _ok(_run("--db", db, "init"))

    # Missing task -> state/not-found error, exit 2.
    missing = _ok(_run("--db", db, "summary"))
    assert missing["counts"]["total"] == 0
    proc = _run("--db", db, "task", "--task-id", "does-not-exist")
    payload = _err(proc)
    assert payload["error"]["type"] == "NotFoundError"
    assert "Traceback" not in proc.stderr

    # Invalid plan (unknown dependency) -> validation error, exit 2.
    bad_plan = {"goal": "bad", "project_id": "proj-cli", "tasks": [_cli_task("t1", deps=["nope"])]}
    proc = _run("--db", db, "--subject", "s1", "submit-plan", "--plan", json.dumps(bad_plan))
    payload = _err(proc)
    assert payload["error"]["type"] == "ValidationError"
    assert "Traceback" not in proc.stderr

    # Mutually exclusive quota target is rejected.
    proc = _run("--db", db, "--subject", "s1", "report-quota", "--remaining", "10",
                "--executor", "a", "--pool", "b")
    assert _err(proc)["error"]["type"] == "CliError"

    # Unknown executor for quota report, JSON on stderr with exit 2.
    proc = _run("--db", db, "--subject", "s1", "report-quota", "--executor", "ghost", "--remaining", "10")
    payload = _err(proc)
    assert payload["error"]["type"] == "NotFoundError"
    assert "Traceback" not in proc.stderr

    # Invalid JSON spec is a CLI error, not a stack trace.
    proc = _run("--db", db, "register-pool", "--spec", "{not-json")
    payload = _err(proc)
    assert payload["error"]["type"] == "CliError" and "invalid JSON" in payload["error"]["message"]


def test_cli_loopback_http_dispatch_and_poll_across_processes(tmp_path):
    server = LoopbackExecutorServer("exec-http", profile={
        "platform": "loopback-http", "model": "stub-1", "capabilities": ["code"], "tools": ["pytest"],
    }, behaviours=[{"result": {
        "summary": "cli loopback result",
        "tests": [{"name": "unit", "exit_code": 0}],
        "files": ["out.md"],
    }}])
    try:
        db = str(tmp_path / "loop.db")
        adapters_path = tmp_path / "adapters.json"
        adapters_path.write_text(json.dumps({
            "exec-http": {"kind": "loopback_http", "url": server.url, "timeout": 2.0},
        }), encoding="utf-8")
        _ok(_run("--db", db, "init"))
        _ok(_run("--db", db, "--subject", "s1", "register-executor",
                 "--spec", json.dumps(_executor_spec())))
        receipt = _ok(_run("--db", db, "--subject", "s1", "submit-plan",
                           "--plan", json.dumps(_cli_plan()), "--key", "cli-loop-1"))
        task_id = receipt["tasks"][0]["task_id"]

        dispatched = _ok(_run("--db", db, "--subject", "s1", "dispatch",
                              "--worker", "w1", "--limit", "1", "--adapters", str(adapters_path)))
        outcome = dispatched["outcomes"][0]
        assert outcome["dispatched"] is True and outcome["task_id"] == task_id and outcome["job_id"]

        # A brand new CLI process polls the persistent stub; the job survives because
        # the loopback HTTP adapter is stateless on the scheduler side.
        polled = _ok(_run("--db", db, "--subject", "s1", "poll",
                          "--worker", "w1", "--adapters", str(adapters_path)))
        assert polled["transitions"][0]["state"] == "result_recorded"

        detail = _ok(_run("--db", db, "--subject", "s1", "task", "--task-id", task_id))
        assert detail["status"] == "completed"
        attempt = detail["attempts"][0]
        assert attempt["status"] == "passed" and attempt["attempt_no"] == 1
        assert attempt["result"]["report"]["summary"] == "cli loopback result"
        assert attempt["result"]["evidence"]["evidence_level"] == "executor_self_report"
        assert server.stats()["new_executions"] == 1
        assert server.stats()["submit_acks"] == 1 and server.stats()["result_calls"] == 1

        summary = _ok(_run("--db", db, "--subject", "s1", "summary"))
        assert summary["counts"]["completed"] == 1 and summary["counts"]["running"] == 0
    finally:
        server.close()


def test_cli_demo_one_shot_json_and_redaction(tmp_path):
    db = str(tmp_path / "demo.db")
    result = _ok(_run("--db", db, "demo"))
    assert result["ok"] is True
    assert result["summary_counts"]["completed"] == 3 and result["summary_counts"]["total"] == 3
    assert result["summary_counts"]["running"] == 0
    assert result["adapter_stats"]["exec-alpha"]["new_executions"] >= 2
    assert result["adapter_stats"]["exec-beta"]["new_executions"] >= 2
    assert result["recovery"]["recovered"] == 0 and result["recovery"]["startup"] is True
    raw = json.dumps(result)
    _assert_no_secrets_or_host_paths(raw)
    assert str(tmp_path) not in raw and db not in raw

    # Default (no --db) uses a temporary database and still prints no host path.
    default = _ok(_run("demo"))
    assert default["ok"] is True and "db_path" not in default
    _assert_no_secrets_or_host_paths(json.dumps(default))


def test_cli_export_contract_is_stable_and_data_free(tmp_path):
    contract = _ok(_run("--db", str(tmp_path / "contract.db"), "export-contract"))
    assert contract["contract_version"] == "agent_dispatch.matrix.v1"
    for field in contract["required_fields"]:
        assert field in contract["template"]
    assert set(contract["template"]) == set(contract["required_fields"])
    assert set(contract["counts_fields"]) == set(contract["template"]["counts"])
    assert all(value == 0 for value in contract["template"]["counts"].values())
    assert contract["template"]["subject_id"] is None and contract["template"]["project_id"] is None
    for key in ("completed", "current", "queue", "pending_approvals", "rework", "blocked",
                "failures", "todo", "executors", "quota_pools", "plans"):
        assert contract["template"][key] == []
    assert contract["template"]["adapter_stats"] == {}
    assert "no credentials" in contract["redaction"]
    _assert_no_secrets_or_host_paths(json.dumps(contract))


def test_cli_summary_output_has_no_secrets_or_host_paths(tmp_path):
    db = str(tmp_path / "redact.db")
    _ok(_run("--db", db, "init"))
    _ok(_run("--db", db, "--subject", "s1", "register-executor",
             "--spec", json.dumps({
                 "executor_id": "exec-a", "platform": "synthetic", "model": "synthetic-model",
                 "capabilities": ["code"], "tools": ["pytest"], "authorized_projects": ["proj-cli"],
                 "online_state": "online", "remaining_percent": 80.0,
             })))
    raw = _run("--db", db, "--subject", "s1", "summary").stdout
    _assert_no_secrets_or_host_paths(raw)
    assert db not in raw
    assert "api_key" not in raw
