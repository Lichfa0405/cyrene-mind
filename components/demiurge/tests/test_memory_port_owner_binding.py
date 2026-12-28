"""Two trusted synthetic hosts sharing an archive and a source, never a grant."""
import asyncio
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from components.demiurge.memory_port.contracts import AccessDenied
from components.demiurge.memory_port.host import build_reader
from components.demiurge.thinker.wake_evidence import fingerprint


class Offline:
    model = "offline"

    def __init__(self):
        self.calls = []

    async def complete(self, messages, **kwargs):
        self.calls.append(str(messages))
        return {"content": '{"conclusion":"test","reason":"event","unknown":"date",'
                           '"refs":["event:1"]}'}


@pytest.fixture
def shared(tmp_path):
    database = tmp_path / "source.db"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE event_stream(id INTEGER, user_id TEXT, role TEXT,
                                      content TEXT, created_at REAL);
            INSERT INTO event_stream VALUES(1,'alpha','user','first-only',1),
                                           (2,'beta','user','second-only',2);
        """)
    config = {
        "enabled": True, "model": "offline", "scheduler": {"enabled": True},
        "scopes": {
            "legacy": {"event_ids": [1, 2], "task_ids": [], "since": 0, "until": 5},
            "project": {"sources": ["event"], "since": 0, "until": 5,
                        "projects": {"trial": ["event:1", "event:2"]}},
        },
    }
    model = Offline()

    def build(owner):
        return build_reader(tmp_path, owner, config, {"offline": model}, database=database)

    return build, model


def prepare(app, scope):
    return app.prepare_job({"request_id": "trial", "scope_id": scope, "question": "choice?"})


@pytest.mark.parametrize("owner", [True, 42, "", " ", None, "\ud800"])
def test_bad_owner_rejected_before_archive(shared, tmp_path, owner):
    build, _ = shared
    with pytest.raises(AccessDenied):
        build(owner)
    assert not (tmp_path / "thinker.db").exists()


@pytest.mark.parametrize("scope", ["legacy", "project"])
def test_owner_change_invalidates_scan_but_restart_preserves_it(shared, scope):
    build, model = shared
    a, b = build("alpha"), build("beta")
    payload = prepare(a, scope)
    expected = fingerprint(a, payload)
    assert expected and expected == fingerprint(build("alpha"), payload)
    assert expected != fingerprint(b, prepare(b, scope))
    with pytest.raises(ValueError, match="changed"):
        fingerprint(b, payload)
    assert not model.calls


@pytest.mark.parametrize("scope", ["legacy", "project"])
def test_misrouted_prepared_job_does_not_dispatch(shared, scope):
    build, model = shared
    a, b = build("alpha"), build("beta")
    payload = prepare(a, scope)
    store = b.scheduler.store
    store.submit("trial", payload, payload["fingerprint"], payload["timeout"])
    assert a.scheduler.store.list() == []
    claim = store.claim("local")
    asyncio.run(b.execute_job(claim, store, asyncio.Event()))
    assert not model.calls
    result = b.archive.read(claim["run_id"])
    assert result["status"] == "failed" and result["error_code"] == "job_authority_changed"
    assert "first-only" not in str(result) and "second-only" not in str(result)


@pytest.mark.parametrize("scope", ["legacy", "project"])
def test_same_owner_restart_reads_fresh_visible_material(shared, scope, tmp_path):
    build, model = shared
    app = build("alpha")
    payload = prepare(app, scope)
    assert "alpha" not in str(payload)
    initial = fingerprint(app, payload)
    app.scheduler.store.submit("trial", payload, payload["fingerprint"], payload["timeout"])
    with closing(sqlite3.connect(tmp_path / "source.db")) as con:
        con.execute("UPDATE event_stream SET content='hidden-change' WHERE id=2")
        con.commit()
        assert fingerprint(app, payload) == initial
        con.execute("UPDATE event_stream SET content='fresh-change' WHERE id=1")
        con.commit()
    restarted = build("alpha")
    assert fingerprint(restarted, payload) != initial
    store = restarted.scheduler.store
    claim = store.claim("local")
    asyncio.run(restarted.execute_job(claim, store, asyncio.Event()))
    assert len(model.calls) == 1 and "fresh-change" in model.calls[0]
    assert "first-only" not in model.calls[0] and "hidden-change" not in model.calls[0]
    assert restarted.archive.read(claim["run_id"])["status"] == "completed"


def test_bound_host_does_not_reassign_reader_owner(shared):
    build, _ = shared
    app = build("alpha")
    with pytest.raises(AccessDenied):
        app._memory.open("beta", app.scopes["project"])
