"""Secondary freeze: immutable source fixture must not lose local SQLite locks.

The synthetic fixture is immutable; no changes to its persisted state are allowed.
"""

import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest
from test_fix04_security import STATUS, UNAVAILABLE, contender, expected
from test_fix04_security import fixture as fixture_factory

from components.demiurge.management import OfflineView
from components.demiurge.runtime.reader import Reader

fixture = fixture_factory

EXCLUSIVE_PROBE = """import sys, sqlite3
db=sqlite3.connect(sys.argv[1],timeout=.02)
try:
    db.execute('BEGIN EXCLUSIVE')
    print('acquired')
    db.rollback()
except sqlite3.OperationalError as e:
    print(e.sqlite_errorname)
finally:
    db.close()
"""


def exclusive_contender(path):
    return subprocess.check_output(
        [sys.executable, "-B", "-I", "-S", "-c", EXCLUSIVE_PROBE, str(path)], text=True, timeout=5
    ).strip()


@pytest.mark.parametrize("tx", ["reserved", "shared"])
@pytest.mark.parametrize("operation", ["status", "jobs", "detail", "bind", "reader"])
def test_fixture_locks_preserved(fixture, tx, operation):
    root, key, view = fixture
    path = root / "cyrene_memory.db"
    original = path.read_bytes()
    check = contender if tx == "reserved" else exclusive_contender
    with closing(sqlite3.connect(path)) as held:
        if tx == "reserved":
            held.execute("BEGIN IMMEDIATE")
        else:
            held.execute("BEGIN")
            held.execute("SELECT count(*) FROM event_stream").fetchone()
        assert check(path) == "SQLITE_BUSY"
        if operation == "reader":
            assert Reader(root).stats() == {"queued": 1}
        elif operation == "bind":
            view = OfflineView(root, enabled=True)
            assert view.query(STATUS) == expected(key)[0][1]
        else:
            req, want = next((rq, w) for rq, w in expected(key) if rq["op"] == operation)
            assert view.query(req) == want
        assert held.in_transaction
        assert check(path) == "SQLITE_BUSY"
        held.rollback()
    assert check(path) == "acquired"
    assert path.read_bytes() == original
    assert not list(root.glob("cyrene_memory.db-*"))


def test_changed_fixture_pending_write_is_denied_without_releasing_lock(fixture):
    root, key, view = fixture
    path = root / "cyrene_memory.db"
    original = path.read_bytes()
    with closing(sqlite3.connect(path)) as held:
        held.execute("BEGIN IMMEDIATE")
        held.execute("UPDATE event_stream SET content='synthetic transient'")
        assert (root / "cyrene_memory.db-journal").is_file()
        assert contender(path) == "SQLITE_BUSY"
        for req, _ in expected(key):
            assert view.query(req) == UNAVAILABLE
            assert contender(path) == "SQLITE_BUSY"
        held.rollback()
    assert contender(path) == "acquired"
    assert path.read_bytes() == original
    assert not list(root.glob("cyrene_memory.db-*"))
