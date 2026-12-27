"""Independent temporary stores. No model adapter or runtime dependency."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from components.demiurge import thinker
from components.demiurge.memory_port.contracts import MemoryUnavailable
from components.demiurge.memory_port.host import build_reader
from components.demiurge.thinker import wake_evidence


class Model:
    model = "offline"

    def __init__(self):
        self.seen = []

    async def complete(self, messages, **kwargs):
        self.seen.append(str(messages))
        return {"content": json.dumps({"conclusion": "selected",
                                      "reason": "event", "unknown": "date", "refs": ["event:1"]})}


def populate(path, word):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE event_stream(id INTEGER,user_id TEXT,role TEXT,content TEXT,created_at REAL);
            CREATE TABLE l2_events(id INTEGER,user_id TEXT,event_time REAL,created_at REAL,content TEXT);
            INSERT INTO l2_events VALUES(1,'owner',50,50,'summary');
            INSERT INTO event_stream VALUES (2,'owner','user','needle password=x',2),
              (3,'owner','user','filler',40),(4,'owner','user','filler',41),
              (5,'owner','user','filler',42),(6,'owner','user','filler',43),
              (7,'owner','user','sibling-canary',55),(8,'other','user','other-canary',56);
        """)
        db.execute("INSERT INTO event_stream VALUES(1,'owner','user',?,1)", (word,))
        db.commit()


@pytest.fixture
def case(tmp_path):
    db = tmp_path / "selected.sqlite"
    populate(db, "selected")
    populate(tmp_path / "cyrene_memory.db", "fallback-canary")
    config = {"enabled": True, "model": "offline", "scheduler": {"enabled": True},
              "scopes": {"old": {"event_ids": [1], "task_ids": [], "since": 0, "until": 100},
                         "new": {"sources": ["event", "l2"], "since": 0, "until": 100,
                                 "projects": {"one": ["l2:1", "event:8", *[f"event:{i}" for i in range(1, 7)]],
                                              "two": ["event:7"]},
                                 "links": {"l2:1": ["event:1", "event:7"]}}}}
    model = Model()

    def make(path=db):
        return build_reader(tmp_path, "owner", config, {"offline": model}, database=path)

    return make, db, model, config


def prepare(app, scope="new"):
    body = {"request_id": "trial", "question": "choice?", "scope_id": scope}
    if scope == "new":
        body["filters"] = {"project": "one"}
    return app.prepare_job(body)


def test_clean_import():
    subprocess.run([sys.executable, "-B", "-S", "-c",
                    "from components.demiurge.memory_port import host, demo, synthetic_port"],
                   cwd=Path(__file__).resolve().parents[3], env={}, check=True)


def test_denied_by_default(case):
    make, db, _, cfg = case
    cfg["enabled"] = False
    assert make(db.with_name("absent")) is None
    cfg["enabled"] = True
    cfg["reflection"] = {"enabled": True}
    with pytest.raises(ValueError):
        make()


def test_forbid_job_selected_path(case):
    app = case[0]()
    with pytest.raises(ValueError):
        app.prepare_job({"request_id": "a", "question": "hi", "scope_id": "old", "database": "/tmp"})


def test_no_archive_alias(case):
    make, db, *_ = case
    make()
    archive = db.with_name("thinker.db")
    alias = db.with_name("alias")
    os.link(archive, alias)
    for source in (archive, alias):
        with pytest.raises(MemoryUnavailable):
            make(source)


def test_bound_link_and_match_counts(case):
    app = case[0]()
    prepared = prepare(app)
    scope = prepared["selected_scope"]
    assert scope["links"] == {"l2:1": ["event:1"]}
    reader = app._reader(scope)
    assert reader.read() and reader.available_links["l2:1"]
    assert "canary" not in str(reader.rows)
    assert wake_evidence.fingerprint(app, prepared) == wake_evidence.wire_digest(
        app, reader.payload("choice?", ""))
    app.budget["max_chars"] = reader.chars + 37
    for keyword, matched, recovery in (("needle", 1, False), ("missing", 0, True)):
        current = app._reader(scope)
        assert current.read() and not current.read({"keyword": keyword})
        assert current.log[-1]["matched"] == matched
        assert current.log[-1]["added"] == 0
        assert current.recovery_only is recovery
        if recovery:
            assert current.read({"from_ref": "l2:1"})
            assert "selected" in str(current.rows) and "canary" not in str(current.rows)
        else:
            assert current.stop_reason == "no_new_evidence"


@pytest.mark.parametrize("scope", ["old", "new"])
def test_replacement_and_missing(case, scope):
    make, db, *_ = case
    app = make()
    prepared = prepare(app, scope)
    assert wake_evidence.fingerprint(app, prepared)
    db.rename(db.with_suffix(".previous"))
    with pytest.raises(MemoryUnavailable):
        wake_evidence.fingerprint(app, prepared)
    assert not db.exists()
    populate(db, "changed")
    with pytest.raises(MemoryUnavailable):
        wake_evidence.fingerprint(app, prepared)
    with pytest.raises(ValueError, match="changed"):
        wake_evidence.fingerprint(make(), prepared)


@pytest.mark.parametrize("scenario", ["legacy", "removed", "switched", "default"])
def test_worker(case, scenario):
    make, db, model, config = case
    app = make()
    payload = prepare(app, "old" if scenario == "legacy" else "new")
    store = app.scheduler.store
    store.submit("trial", payload, payload["fingerprint"], payload["timeout"])
    if scenario == "removed":
        db.unlink()
    if scenario == "switched":
        app = make(db.with_name("cyrene_memory.db"))
    if scenario == "default":
        app = thinker.build(db.parent, "owner", config, {"offline": model})

    async def execute():
        app.start()
        try:
            async with asyncio.timeout(6):
                while (job := store.list()[0])["status"] in ("queued", "running"):
                    await asyncio.sleep(0.08)
                return job
        finally:
            await app.close()

    job = asyncio.run(execute())
    if scenario == "legacy":
        assert job["status"] == "completed"
        assert len(model.seen) == 1 and "selected" in model.seen[0]
        assert "canary" not in model.seen[0]
    else:
        assert job["status"] == "failed" and not model.seen
        if scenario != "removed":
            assert job["error_code"] == "job_authority_changed"
    assert str(db).encode() not in db.with_name("thinker.db").read_bytes()
