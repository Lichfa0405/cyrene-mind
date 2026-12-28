"""SQLite account identity must be preserved by the stored row and the query."""
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from components.demiurge.thinker import evidence, memory_access


@pytest.mark.parametrize(("schema", "a", "b", "usable"), [
    ("TEXT", "001", "1", True),
    ("TEXT", "同学甲", "同学乙", True),
    ("TEXT COLLATE NOCASE", "Ada", "ada", True),
    ("TEXT COLLATE RTRIM", "Ada", "Ada ", True),
    ("INTEGER", "001", "1", False),
    ("NUMERIC", "1e0", "1", False),
])
@pytest.mark.parametrize("mode", ["legacy", "project", "link"])
def test_account_equality(tmp_path, schema, a, b, usable, mode):
    path = tmp_path / "synthetic.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(f"""
            CREATE TABLE event_stream(id INTEGER,user_id {schema},role TEXT,content TEXT,created_at REAL);
            CREATE TABLE tasks(id INTEGER,user_id {schema},title TEXT,status TEXT,summary TEXT,updated_at REAL);
            CREATE TABLE l2_events(id INTEGER,user_id {schema},event_time REAL,created_at REAL,content TEXT);
        """)
        for i, owner in enumerate([a, b], 1):
            db.execute("INSERT INTO event_stream VALUES(?,?,'user','example',1)", (i, owner))
            db.execute("INSERT INTO tasks VALUES(?,?,'task','open','summary',1)", (i, owner))
            db.execute("INSERT INTO l2_events VALUES(?,?,1,1,'summary')", (i, owner))
        db.commit()
    before = path.read_bytes()
    legacy = dict(since=0, until=2, event_ids=[1, 2], task_ids=[1, 2])
    scope = dict(since=0, until=2, sources=["event", "task", "l2"],
                 projects={"both": ["event:1", "event:2", "task:1", "task:2", "l2:1", "l2:2"]},
                 links={"l2:1": ["event:1", "event:2"], "l2:2": ["event:1", "event:2"]})
    for i, owner in enumerate([a, b], 1):
        expected = {f"event:{i}", f"task:{i}"} if usable else set()
        if mode == "legacy":
            rows = evidence.snapshot(path, owner, legacy)
        elif mode == "project":
            rows = memory_access.query(path, owner, scope, {"project": "both"})
            if usable:
                expected.add(f"l2:{i}")
        else:
            for j in (1, 2):
                rows = memory_access.query(path, owner, scope, {"from_ref": f"l2:{j}"})
                assert {r["ref"] for r in rows} == ({f"event:{i}"} if usable and i == j else set())
            continue
        assert {r["ref"] for r in rows} == expected
    assert path.read_bytes() == before
