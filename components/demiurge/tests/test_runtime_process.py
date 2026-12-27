"""Black-box process checks using only the checked-in Mind component."""
import json
import os
import selectors
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux worker contract")


@pytest.fixture
def cli(tmp_path):
    component = Path(__file__).resolve().parents[1]
    for folder in ("thinker", "runtime"):
        shutil.copytree(component / folder, tmp_path / "components" / "demiurge" / folder,
                        ignore=shutil.ignore_patterns("__pycache__"))
    state = tmp_path / "demo"
    base = [sys.executable, "-B", "-S", "-m", "components.demiurge.runtime",
            "--state", str(state)]

    def run(*args, ok=True):
        proc = subprocess.run([*base, *args], cwd=tmp_path, env={"LC_ALL": "C.UTF-8"},
                              capture_output=True, timeout=8, text=True)
        if not ok:
            assert proc.returncode == 2 and "Traceback" not in proc.stderr
            return proc.stderr
        assert proc.returncode == 0, proc.stderr
        result = json.loads(proc.stdout)
        assert result["mode"] == "synthetic-only"
        return result.get("data", result)

    @contextmanager
    def worker(*, barrier=False):
        command = [*base, "serve", "--synthetic-only"]
        if barrier:
            # Only the isolated child gets a model barrier and short lease.
            inject = """
import asyncio
from pathlib import Path
from components.demiurge.runtime import __main__ as runtime
from components.demiurge.runtime.synthetic import DemoModel
async def hold(*args, **kwargs):
    Path("invoked").touch()
    await asyncio.Event().wait()
original = runtime.create
def fixture(root):
    app = original(root)
    app.scheduler.lease_seconds = 2
    return app
DemoModel.complete = hold
runtime.create = fixture
raise SystemExit(runtime.main())
"""
            command = [*base[:3], "-c", inject, *command[5:]]
        with subprocess.Popen(command, cwd=tmp_path,
                              env={"LC_ALL": "C.UTF-8"}, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                with selectors.DefaultSelector() as poll:
                    poll.register(proc.stdout, selectors.EVENT_READ)
                    assert poll.select(6)
                    assert json.loads(proc.stdout.readline())["started"]
                yield proc
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        assert proc.wait(timeout=6) == 0, proc.stderr.read()
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        raise

    return run, worker, state


def completed(run, job):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        result = run("detail", job)
        if result["status"] not in ("queued", "running"):
            assert result["status"] == "completed", result
            return result
        time.sleep(.04)
    pytest.fail("worker did not complete")


def test_queue_restart_and_archive(cli):
    run, worker, state = cli
    run("init-demo")
    before = (state / "cyrene_memory.db").read_bytes()
    job = run("submit", "demo-1")
    assert job["status"] == "queued"
    assert run("status") == {"worker_lock_held": False, "counts": {"queued": 1}}
    with worker():
        first = completed(run, job["job_id"])
        assert first["model_calls"] == first["attempt_no"] == 1
        assert "蓝色方案" in str(first["result"]) and "canary" not in str(first)
        assert "event:1" in str(first["result"])
        assert run("status")["worker_lock_held"]
        assert "already active" in run("serve", "--synthetic-only", ok=False)
    assert run("detail", job["job_id"]) == first
    with worker():
        assert run("submit", "demo-1")["job_id"] == job["job_id"]
        second = run("submit", "demo-2")
        assert completed(run, second["job_id"])["model_calls"] == 1
        assert run("detail", job["job_id"]) == first
    assert (state / "cyrene_memory.db").read_bytes() == before


def test_concurrent_clients_and_cancel(cli):
    run, worker, _ = cli
    run("init-demo")
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda _: run("submit", "same")["job_id"], range(8)))
    assert len(set(ids)) == 1
    doomed = run("submit", "cancel")
    assert run("cancel", doomed["job_id"])["status"] == "cancelled"
    with worker():
        assert completed(run, ids[0])["model_calls"] == 1
    assert len(run("jobs")["jobs"]) == 2
    assert run("detail", doomed["job_id"])["attempt_no"] == 0


def test_kill_releases_worker_and_preserves_archive(cli):
    run, worker, _ = cli
    run("init-demo")
    with worker() as proc:
        first = completed(run, run("submit", "first")["job_id"])
        proc.kill()
        assert proc.wait(timeout=5) < 0
    queued = run("submit", "after")
    with worker():
        assert completed(run, queued["job_id"])["attempt_no"] == 1
        assert run("detail", first["job_id"]) == first


def test_no_implicit_start_or_overwrite(cli):
    run, _, state = cli
    run("status", ok=False)
    assert not state.exists()
    run("init-demo")
    run("init-demo", ok=False)
    run("serve", ok=False)
    assert run("jobs")["jobs"] == []
    run("submit", "../invalid", ok=False)
    run("detail", "unknown", ok=False)
    assert run("jobs")["jobs"] == []


@pytest.mark.parametrize("fault", ["permissions", "fixture", "link", "sidecar", "missing"])
def test_refuse_unsafe_or_changed_state(cli, fault):
    run, _, state = cli
    run("init-demo")
    before = (state / "thinker.db").read_bytes()
    db = state / "cyrene_memory.db"
    if fault == "permissions":
        state.chmod(0o755)
    elif fault == "fixture":
        db.write_bytes(b"unexpected")
    elif fault == "link":
        os.link(db, state / "other")
    elif fault == "sidecar":
        (state / "cyrene_memory.db-wal").touch()
    else:
        db.unlink()
    run("serve", "--synthetic-only", ok=False)
    assert (state / "thinker.db").read_bytes() == before


def test_kill_after_dispatch_requires_review(cli):
    run, worker, state = cli
    run("init-demo")
    job = run("submit", "uncertain")
    queued = run("submit", "next")
    with worker(barrier=True) as proc:
        deadline = time.monotonic() + 6
        while not (state.parent / "invoked").exists():
            assert time.monotonic() < deadline
            time.sleep(.02)
        proc.kill()
        proc.wait(timeout=5)
    with worker():
        assert completed(run, queued["job_id"])["attempt_no"] == 1
        old = run("detail", job["job_id"])
        assert old["status"] == "review"
        assert old["attempt_no"] == 1 and old["attempts"][0]["may_dispatch"] == 1
        assert run("submit", "uncertain")["status"] == "review"


def test_missing_archive_never_reinitialized(cli):
    run, _, state = cli
    run("init-demo")
    archive = state / "thinker.db"
    archive.rename(state / "saved.db")
    run("submit", "test", ok=False)
    assert not archive.exists()


def test_observers_do_not_request_write_locks(cli):
    import sqlite3
    from contextlib import closing

    run, worker, state = cli
    run("init-demo")
    job = run("submit", "observer")
    with worker():
        expected = completed(run, job["job_id"])
    with closing(sqlite3.connect(state / "thinker.db")) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE thinker_jobs SET status='running'")
        try:
            assert run("detail", job["job_id"]) == expected
            assert run("jobs")["jobs"][0]["status"] == "completed"
            assert run("status")["counts"] == {"completed": 1}
        finally:
            db.rollback()
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_observer_connection_is_read_only(cli):
    run, _, state = cli
    run("init-demo")
    probe = """
import sqlite3, sys
from pathlib import Path
from components.demiurge.runtime.reader import Reader
with Reader(Path(sys.argv[1])).archive.connect() as db:
    assert db.execute('PRAGMA query_only').fetchone() == (1,)
    db.execute('PRAGMA query_only=OFF')
    try:
        db.execute('CREATE TABLE forbidden(x)')
    except sqlite3.OperationalError as exc:
        assert exc.sqlite_errorcode == sqlite3.SQLITE_READONLY
    else:
        raise AssertionError("writable database")
"""
    subprocess.run([sys.executable, "-B", "-S", "-c", probe, str(state)],
                   cwd=state.parent, env={"LC_ALL": "C.UTF-8"}, check=True, timeout=5)


def test_observers_refuse_unknown_columns(cli):
    import sqlite3
    from contextlib import closing

    run, _, state = cli
    run("init-demo")
    with closing(sqlite3.connect(state / "thinker.db")) as db:
        db.execute("ALTER TABLE thinker_jobs ADD COLUMN private TEXT")
    run("jobs", ok=False)
    run("status", ok=False)
