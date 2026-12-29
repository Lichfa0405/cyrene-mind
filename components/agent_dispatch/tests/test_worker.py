"""Real process boundaries. Codex responses are produced by a contract fixture."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from support import plan, task

ROOT = Path(__file__).resolve().parents[2]


def call(folder, *args, data=None, rc=0, worker=False):
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_dispatch.worker" if worker else "agent_dispatch",
            "--db",
            str(folder / "d.db"),
            "--subject",
            "s",
            "--project",
            "p",
            *args,
        ],
        input=json.dumps(data) if data else "",
        capture_output=True,
        text=True,
        timeout=15,
        cwd=folder,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
    )
    assert proc.returncode == rc, (proc.stdout, proc.stderr)
    return json.loads(proc.stdout or proc.stderr)


def prepare(folder, syntax=True, description="raise SystemExit(99)"):
    cfg = folder / "cfg.json"
    cfg.write_text(json.dumps({"agent": {"kind": "pull", "subject": "s", "project": "p"}}))
    caps = ["python_syntax" if syntax else "text_review"]
    spec = {
        "executor_id": "agent",
        "adapter_kind": "pull",
        "authorized_projects": ["p"],
        "capabilities": caps,
        "online_state": "online",
        "remaining_percent": 100,
    }
    call(folder, "register-executor", "--spec", json.dumps(spec))
    rules = ["summary_present", "manual_review"] + (["tests_passed"] if syntax else [])
    doc = plan(task("a", caps=caps, tools=(), rules=rules, description=description), project="p")
    call(folder, "submit-plan", "--plan", json.dumps(doc), "--key", "request-1")
    outcome = call(folder, "dispatch", "--adapters", "cfg.json")["outcomes"][0]
    assert outcome["dispatched"], outcome
    return outcome


def launch(folder, attempt, runner="syntax", rc=0):
    return call(
        folder,
        "--executor",
        "agent",
        "--runner",
        runner,
        "--approve-attempt",
        attempt,
        worker=True,
        rc=rc,
    )["state"]


def collect(folder, out):
    call(folder, "poll", "--adapters", "cfg.json")
    return call(folder, "task", "--task-id", out["task_id"])


def test_cli_exchange(tmp_path):
    out = prepare(tmp_path)

    def pull(op, **kwargs):
        return call(tmp_path, "pull", "--executor", "agent", op, **kwargs)

    msg = pull("claim")
    auth = {k: msg[k] for k in ("job_id", "token")}
    assert not pull("claim")["claimed"]
    assert not pull("check", data=auth)["stop"]
    pull(
        "finish",
        data=dict(
            auth,
            report={
                "status": "succeeded",
                "summary": "ok",
                "tests": [{"name": "check", "exit_code": 0}],
            },
        ),
    )
    assert collect(tmp_path, out)["status"] == "awaiting_review"
    call(
        tmp_path,
        "review",
        "--task-id",
        out["task_id"],
        "--decision",
        "pass",
        "--reviewer",
        "operator",
    )
    assert collect(tmp_path, out)["status"] == "completed"


def test_syntax_no_execution(tmp_path):
    marker = tmp_path / "must-not-exist"
    out = prepare(tmp_path, description=f"open({str(marker)!r}, 'w').close()")
    assert launch(tmp_path, "different", rc=2) == "not_claimed"
    assert launch(tmp_path, out["attempt_id"]) == "succeeded"
    assert not marker.exists()
    assert launch(tmp_path, out["attempt_id"], rc=2) == "not_claimed"
    assert collect(tmp_path, out)["status"] == "awaiting_review"


def test_syntax_failure(tmp_path):
    out = prepare(tmp_path, description="if (")
    assert launch(tmp_path, out["attempt_id"], rc=2) == "failed"
    assert collect(tmp_path, out)["status"] == "rework"


@pytest.mark.parametrize("answer", ["reviewed", "", "x" * 4001])
def test_codex_contract(tmp_path, monkeypatch, answer):
    fixture = tmp_path / "codex"
    fixture.write_text(f"""#!{sys.executable}
import os, sys
assert sys.argv[1:9]==['exec','--sandbox','read-only','--ephemeral','--disable','shell_tool','--skip-git-repo-check','--ignore-user-config']
assert sys.argv[9]=='--output-last-message' and sys.argv[-1]=='-'
assert 'SECRET_CANARY' not in os.environ
assert 'test data --fake-flag' not in str(sys.argv)
prompt=sys.stdin.read()
assert 'test data --fake-flag' in prompt and 'idempotency_key' not in prompt
open(sys.argv[10],'w').write({answer!r})
print('private trace')
""")
    fixture.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("SECRET_CANARY", "do-not-forward")
    out = prepare(tmp_path, False, "test data --fake-flag")
    aid = out["attempt_id"]
    assert launch(tmp_path, aid, "syntax", 2) == "not_claimed"
    if answer == "reviewed":
        assert launch(tmp_path, aid, "codex") == "succeeded"
        item = collect(tmp_path, out)
        assert item["status"] == "awaiting_review"
        assert "private trace" not in str(item)
        assert item["attempts"][0]["result"]["report"]["summary"] == answer
    else:
        assert launch(tmp_path, aid, "codex", 2) == "unconfirmed"
        assert launch(tmp_path, aid, "codex", 2) == "not_claimed"


def test_running_cancel(tmp_path, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    marker = tmp_path / "started"
    fixture = tmp_path / "codex"
    fixture.write_text(f"""#!{sys.executable}
import time
open({str(marker)!r},"w").close()
time.sleep(9)
""")
    fixture.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    out = prepare(tmp_path, False)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(launch, tmp_path, out["attempt_id"], "codex", 2)
        until = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < until:
            time.sleep(0.03)
        assert marker.exists()
        call(tmp_path, "cancel", "--task-id", out["task_id"], "--adapters", "cfg.json")
        assert result.result(timeout=4) == "cancelled"
    assert collect(tmp_path, out)["status"] == "cancelled"
