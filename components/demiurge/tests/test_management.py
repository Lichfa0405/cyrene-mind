"""Offline management v1 contract with real temporary demo stores."""
import asyncio
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from components.demiurge.management import OfflineView
from components.demiurge.runtime.reader import Reader
from components.demiurge.runtime.synthetic import create, initialize

UNAVAILABLE = {"v": 1, "error": "unavailable"}
STATUS = {"op": "status"}
JOBS = {"op": "jobs"}


def detail(key):
    return {"op": "detail", "job_id": key}


def submit(app, name):
    p = app.prepare_job({"request_id": name, "scope_id": "demo",
                         "question": "private-question-marker"})
    return app.scheduler.store.submit(name, p, p["fingerprint"], p["timeout"])["job_id"]


@pytest.fixture
def demo(tmp_path):
    root = tmp_path / "state"
    initialize(root)
    app = create(root)
    key = submit(app, "private-request-canary")
    return root, app, key, OfflineView(root, enabled=True)


@pytest.mark.parametrize("enabled", [False, 1, "true", None, {}])
def test_disabled_without_io(tmp_path, enabled, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected filesystem operation")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", forbidden)
        patch.setattr(sqlite3, "connect", forbidden)
        for view in (OfflineView(tmp_path), OfflineView(tmp_path, enabled=enabled)):
            assert view.query(STATUS) == {"v": 1, "error": "policy_denied"}


@pytest.mark.parametrize("request_data", [
    None, [], {}, {"op": []}, {"op": "submit"}, {"op": "cancel"}, {"op": "retry"},
    {"op": "serve"}, {"op": "init-demo"}, {"op": "detail"}, {"op": "jobs", "limit": 1},
    {**STATUS, "enabled": True}, {**STATUS, "root": "/"}, {**JOBS, "owner": "other"},
    {**JOBS, "page": False}, {**JOBS, "page": 0}, {**JOBS, "page": 1000001},
    {**JOBS, "page": 1.0}, detail("a" * 31), detail("A" * 32), detail("a" * 32 + "\n"),
    detail(2), {**detail("a" * 32), "include_raw": True},
])
def test_request_allowlist(demo, request_data, monkeypatch):
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: pytest.fail("opened database"))
    assert demo[-1].query(request_data) == {"v": 1, "error": "validation"}


def snapshot(root):
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.iterdir()}


def test_committed_only_and_readonly(demo, monkeypatch):
    root, _, key, view = demo
    before = snapshot(root)
    row = {"job_id": key, "status": "queued", "attempt_no": 0}
    real = sqlite3.connect
    connections = []

    def connect(dsn, **kwargs):
        assert dsn.endswith("?mode=ro") and kwargs["uri"] is True
        connections.append(dsn)
        return real(dsn, **kwargs)

    with closing(real(root / "thinker.db")) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE thinker_jobs SET status='cancelled'")
        monkeypatch.setattr(sqlite3, "connect", connect)
        assert view.query(STATUS) == {"v": 1, "data": {"counts": {"queued": 1}}}
        assert view.query(JOBS) == {"v": 1, "data": {"page": 1, "jobs": [row]}}
        assert view.query(detail(key)) == {
            "v": 1, "data": {**row, "model_calls": None, "citation_count": None}}
        assert len(connections) == 3
        db.rollback()
    assert snapshot(root) == before
    assert view.query({**JOBS, "page": 2})["data"] == {"page": 2, "jobs": []}


def test_other_owner_indistinguishable(demo):
    root, _, key, view = demo
    with closing(sqlite3.connect(root / "thinker.db")) as db:
        db.execute("UPDATE thinker_jobs SET owner='another'")
        db.commit()
    assert view.query(STATUS)["data"]["counts"] == {}
    assert view.query(JOBS)["data"]["jobs"] == []
    assert view.query(detail(key)) == view.query(detail("0" * 32)) == {
        "v": 1, "error": "not_found"}


@pytest.mark.parametrize("fault", ["permissions", "symlink", "replacement", "missing",
                                   "fixture", "state", "payload", "wal"])
def test_fail_closed(demo, fault):
    root, _, key, view = demo
    archive = root / "thinker.db"
    if fault == "permissions":
        root.chmod(0o755)
    elif fault in ("symlink", "replacement", "missing"):
        saved = archive.rename(root / "saved")
        if fault == "replacement":
            shutil.copy2(saved, archive)
        elif fault == "symlink":
            archive.symlink_to(saved)
    elif fault == "fixture":
        (root / "cyrene_memory.db").write_bytes(b"changed")
    else:
        with closing(sqlite3.connect(archive)) as db:
            if fault == "wal":
                assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
            else:
                col = "status" if fault == "state" else "payload"
                db.execute(f"UPDATE thinker_jobs SET {col}=?", ("private-canary",))
                db.commit()
    before = snapshot(root)
    for req in (JOBS, detail(key), STATUS):
        if fault == "payload" and req == STATUS:
            continue  # Counts do not inspect payloads.
        assert view.query(req) == UNAVAILABLE
    assert before == snapshot(root)


def test_missing_at_bind_never_rebinds(tmp_path):
    root = tmp_path / "new"
    view = OfflineView(root, enabled=True)
    assert not root.exists()
    initialize(root)
    assert view.query(STATUS) == UNAVAILABLE


def test_real_completion_and_redaction(demo):
    root, app, key, view = demo

    async def finish():
        app.start()
        try:
            async with asyncio.timeout(6):
                while view.query(detail(key)).get("data", {}).get("status") != "completed":
                    await asyncio.sleep(.05)
        finally:
            await app.close()

    asyncio.run(finish())
    raw = Reader(root).detail(key)
    assert raw["result"]["final_refs"] == ["event:1"]
    before = snapshot(root)
    assert view.query(detail(key)) == {"v": 1, "data": {
        "job_id": key, "status": "completed", "attempt_no": 1,
        "citation_count": 1, "model_calls": 1}}
    encoded = json.dumps([view.query(q) for q in (STATUS, JOBS, detail(key))], ensure_ascii=False)
    for marker in ("marker", "canary", "event:1", "蓝色", str(root), raw["run_id"], "demo", "payload"):
        assert marker not in encoded
    assert before == snapshot(root)
    with closing(sqlite3.connect(root / "thinker.db")) as db:
        original = db.execute("SELECT details FROM thinker_runs").fetchone()[0]
        for patch in ({"final_refs": ["event:7"]}, {"model_calls": "private-canary"},
                      {"sources": []}, {"model_calls": True}):
            db.execute("UPDATE thinker_runs SET details=json_patch(details,?)", (json.dumps(patch),))
            db.commit()
            assert view.query(detail(key)) == UNAVAILABLE
            db.execute("UPDATE thinker_runs SET details=?", (original,))
            db.commit()


def test_crossed_run_rejected(demo):
    root, app, key, view = demo
    store = app.scheduler.store
    other = submit(app, "second")
    for expected in (key, other):
        claim = store.claim("worker")
        assert claim["job_id"] == expected
        archive = store.bound_archive(expected, claim["token"])
        assert archive.transition(claim["run_id"], "completed", model_calls=1)
        assert store.finish(expected, claim["token"], "completed")
        assert view.query(detail(expected))["data"]["status"] == "completed"
    with closing(sqlite3.connect(root / "thinker.db")) as db:
        db.execute("UPDATE thinker_jobs SET run_id=NULL WHERE job_id=?", (other,))
        db.execute("UPDATE thinker_jobs SET run_id=? WHERE job_id=?", (claim["run_id"], key))
        db.commit()
    assert view.query(detail(key)) == UNAVAILABLE
    assert view.query(detail(other)) == UNAVAILABLE


@pytest.mark.parametrize("marked", [True, False])
def test_queries_never_recover_or_dispatch(demo, marked):
    root, app, key, view = demo
    store = app.scheduler.store
    claim = store.claim("first")
    if marked:
        assert store.may_dispatch(key, claim["token"])
    store.clock = lambda: claim["attempts"][0]["lease_until"] + 1
    before = snapshot(root)
    assert view.query(detail(key))["data"]["status"] == "running"
    assert view.query(STATUS)["data"]["counts"] == {"running": 1}
    assert before == snapshot(root)
    assert store.reconcile() == 1
    before = snapshot(root)
    expected = "review" if marked else "interrupted"
    assert view.query(detail(key))["data"]["status"] == expected
    assert view.query(JOBS)["data"]["jobs"][0]["attempt_no"] == 1
    assert before == snapshot(root)
    assert store.claim("another") is None


@pytest.mark.parametrize("state", ["completed", "insufficient"])
@pytest.mark.parametrize("fault", ["missing", "different"])
def test_terminal_receipt_matches_job(demo, state, fault):
    root, app, key, view = demo
    store = app.scheduler.store
    claim = store.claim("worker")
    archive = store.bound_archive(key, claim["token"])
    assert archive.transition(claim["run_id"], state, model_calls=2)
    assert store.finish(key, claim["token"], state)
    assert view.query(detail(key))["data"]["status"] == state
    assert view.query(detail(key))["data"]["model_calls"] == 2
    with closing(sqlite3.connect(root / "thinker.db")) as db:
        if fault == "missing":
            db.execute("DELETE FROM thinker_runs WHERE run_id=?", (claim["run_id"],))
        else:
            db.execute("UPDATE thinker_runs SET status='failed' WHERE run_id=?", (claim["run_id"],))
        db.commit()
    before = snapshot(root)
    assert view.query(detail(key)) == UNAVAILABLE
    assert snapshot(root) == before


@pytest.mark.parametrize("state", [
    "completed", "insufficient", "failed", "timed_out", "interrupted", "review"
])
@pytest.mark.parametrize("fault", ["attempt", "receipt", "missing"])
def test_settled_detail_consistency(demo, state, fault):
    root, app, key, view = demo
    store = app.scheduler.store
    claim = store.claim("worker")
    token = claim["token"]
    run = claim["run_id"]
    if state == "review":
        assert store.may_dispatch(key, token)
        store.clock = lambda: claim["attempts"][0]["lease_until"] + 1
        assert store.reconcile() == 1
    else:
        assert store.bound_archive(key, token).transition(run, state, model_calls=2)
        assert store.finish(key, token, state)
    assert view.query(detail(key))["data"]["status"] == state
    with closing(sqlite3.connect(root / "thinker.db")) as db:
        if fault == "attempt":
            db.execute("UPDATE thinker_job_attempts SET status='running' WHERE run_id=?", (run,))
        elif fault == "receipt":
            wrong = "failed" if state == "completed" else "completed"
            db.execute("UPDATE thinker_runs SET status=? WHERE run_id=?", (wrong, run))
        else:
            db.execute("DELETE FROM thinker_runs WHERE run_id=?", (run,))
        db.commit()
    before = snapshot(root)
    assert view.query(detail(key)) == UNAVAILABLE
    assert snapshot(root) == before


@pytest.mark.parametrize("path", [
    "queued_cancel", "active_cancel", "late_cancel", "review_cancel",
    "interrupted_cancel", "retry_cancel", "retry_finish", "archive_first",
])
def test_valid_transitions_stay_readable(demo, path):
    root, app, key, view = demo
    store = app.scheduler.store

    def expect(state):
        before = snapshot(root)
        response = view.query(detail(key))["data"]
        assert response["status"] == state
        assert snapshot(root) == before
        return response

    if path == "queued_cancel":
        store.cancel(key)
        assert expect("cancelled")["model_calls"] is None
        return
    claim = store.claim("worker")
    token = claim["token"]
    bound = store.bound_archive(key, token)
    if path == "archive_first":
        assert bound.transition(claim["run_id"], "completed", model_calls=1)
        expect("running")
        assert store.reconcile() == 1
        expect("completed")
        return
    if path in ("active_cancel", "late_cancel"):
        if path == "late_cancel":
            assert bound.transition(claim["run_id"], "failed", model_calls=1)
        store.cancel(key)
        expect("cancelling")
        assert store.finish(key, token, "cancelled")
        expect("cancelled")
        return
    if path != "interrupted_cancel":
        assert store.may_dispatch(key, token)
    store.clock = lambda: claim["attempts"][0]["lease_until"] + 1
    assert store.reconcile() == 1
    expect("interrupted" if path == "interrupted_cancel" else "review")
    if path.startswith("retry"):
        store.retry(key, 1, True)
        assert expect("queued")["model_calls"] is None
        if path == "retry_finish":
            second = store.claim("worker-b")
            bound = store.bound_archive(key, second["token"])
            assert bound.transition(second["run_id"], "completed", model_calls=1)
            assert store.finish(key, second["token"], "completed")
            assert expect("completed")["attempt_no"] == 2
            return
    store.cancel(key)
    expect("cancelled")


@pytest.mark.parametrize("phase", ["running", "cancelling", "cancelled"])
@pytest.mark.parametrize("fault", ["missing", "attempt", "receipt"])
def test_active_and_cancelled_faults(demo, phase, fault):
    root, app, key, view = demo
    store = app.scheduler.store
    claim = store.claim("worker")
    if phase != "running":
        store.cancel(key)
    if phase == "cancelled":
        assert store.finish(key, claim["token"], "cancelled")
    assert view.query(detail(key))["data"]["status"] == phase
    with closing(sqlite3.connect(root / "thinker.db")) as db:
        if fault == "missing":
            db.execute("DELETE FROM thinker_runs")
        elif fault == "attempt":
            db.execute("UPDATE thinker_job_attempts SET status='completed'")
        else:
            wrong = "invalid" if phase == "running" else "completed"
            db.execute("UPDATE thinker_runs SET status=?", (wrong,))
        db.commit()
    before = snapshot(root)
    assert view.query(detail(key)) == UNAVAILABLE
    assert snapshot(root) == before


@pytest.mark.parametrize("fault", [
    "cancelled_pointer", "missing_attempt", "wrong_attempt", "wrong_state",
    "new_job_counter", "unexpected_history",
])
def test_no_current_run_requires_consistent_attempt_history(demo, fault):
    root, app, key, view = demo
    store = app.scheduler.store
    if fault != "new_job_counter":
        claim = store.claim("worker")
        if fault == "cancelled_pointer":
            store.cancel(key)
            assert store.finish(key, claim["token"], "cancelled")
            assert view.query(detail(key))["data"]["model_calls"] == 0
        else:
            store.clock = lambda: claim["attempts"][0]["lease_until"] + 1
            assert store.reconcile() == 1
            store.retry(key, 1, True)
            assert view.query(detail(key))["data"]["model_calls"] is None
    statements = {
        "cancelled_pointer": "UPDATE thinker_jobs SET run_id=NULL",
        "missing_attempt": "DELETE FROM thinker_job_attempts",
        "wrong_attempt": "UPDATE thinker_job_attempts SET attempt_no=2",
        "wrong_state": "UPDATE thinker_job_attempts SET status='completed'",
        "new_job_counter": "UPDATE thinker_jobs SET attempt_no=1",
        "unexpected_history": "UPDATE thinker_jobs SET attempt_no=0",
    }
    with closing(sqlite3.connect(root / "thinker.db")) as db:
        db.execute(statements[fault])
        db.commit()
    before = snapshot(root)
    assert view.query(detail(key)) == UNAVAILABLE
    assert snapshot(root) == before


@pytest.mark.parametrize("marked", [False, True])
def test_repeated_retry_then_cancel_before_claim(demo, marked):
    root, app, key, view = demo
    store = app.scheduler.store
    now = 1800000000
    store.clock = lambda: now
    for number in (1, 2, 3):
        claim = store.claim("worker")
        if marked:
            assert store.may_dispatch(key, claim["token"])
        now = claim["attempts"][-1]["lease_until"] + 1
        assert store.reconcile() == 1
        store.retry(key, number, True)
        before = snapshot(root)
        assert view.query(detail(key))["data"] == {
            "job_id": key, "attempt_no": number, "status": "queued",
            "model_calls": None, "citation_count": None,
        }
        assert before == snapshot(root)
    store.cancel(key)
    before = snapshot(root)
    assert view.query(detail(key))["data"] == {
        "job_id": key, "attempt_no": 3, "status": "cancelled",
        "model_calls": None, "citation_count": None,
    }
    assert before == snapshot(root)
    assert store.claim("worker") is None
