"""Independent negative controls for the read-only memory-port boundary.

All rows and canaries are synthetic. Test data intentionally include wrong
owners, expired facts, and grant links that cross projects.
"""
import hashlib
import sqlite3
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from memory_port.contracts import AccessDenied, BoundScope, MaterialInvalid, MemoryUnavailable
from memory_port.sqlite_port import SqliteMemoryPort


def scope_a():
    return {
        "sources": ["event", "l2", "task"],
        "since": 10,
        "until": 40,
        "projects": {
            "alpha": ["event:1", "event:2", "event:3", "event:5", "event:6", "l2:1", "task:1"],
            "beta": ["event:4", "l2:2"],
        },
        "links": {"l2:1": ["event:1", "event:2", "event:3", "event:4", "event:5"]},
    }


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "memory.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE event_stream(id INTEGER,user_id TEXT,role TEXT,content TEXT,created_at REAL);
            CREATE TABLE l2_events(id INTEGER,user_id TEXT,event_time REAL,created_at REAL,content TEXT);
            CREATE TABLE tasks(id INTEGER,user_id TEXT,title TEXT,status TEXT,summary TEXT,updated_at REAL);
            INSERT INTO event_stream VALUES
                (1,'owner','user','authorized alpha; password=synthetic-canary-credential',20),
                (2,'intruder','user','CANARY-OTHER-OWNER',21),
                (3,'owner','user','CANARY-TIME-OUTSIDE',41),
                (4,'owner','user','CANARY-BETA',25),
                (5,'owner','user','authorized endpoint alpha',30),
                (6,'owner','user','boundary inclusive',40),
                (7,'owner','user','CANARY-UNGRANTED',31),
                (8,'owner','user','CANARY-OUTSIDE-NARROWED-TIME',12);
            INSERT INTO l2_events VALUES
                (1,'owner',20,23,'alpha summary'),
                (2,'owner',25,27,'beta summary');
            INSERT INTO tasks VALUES
                (1,'owner','alpha task','active','newer task version',29);
        """)
    return path


def port(path, owner="owner", scope=None):
    return SqliteMemoryPort(path, owner, scope_a() if scope is None else scope)


def refs(rows):
    return {row["ref"] for row in rows}


@pytest.mark.parametrize("requested", [
    {"subject": "intruder"},
    {"owner": "intruder"},
    {"project": "ungiven"},
    {"since": 9},
    {"until": 41},
    {"since": True},
    {"until": float("nan")},
    {"sources": ["event", "l0"]},
    {"sources": ["memory"]},
    {"refs": ["event:7"]},
    {"project": "alpha", "refs": ["event:4"]},
    {"from_ref": "l2:999"},
    {"project": "alpha", "from_ref": "l2:2"},
    {"path": "/synthetic/other.db"},
    {"sql": "SELECT 'CANARY-INJECTED-RAW-ERROR'"},
    {"scope": scope_a()},
])
def test_request_cannot_widen_authority(db, requested, caplog):
    candidate = port(db)
    with pytest.raises(AccessDenied) as err:
        candidate.query(requested)
    message = "".join(traceback.format_exception(err.type, err.value, err.tb))
    assert "CANARY-INJECTED-RAW-ERROR" not in message
    assert "CANARY-INJECTED-RAW-ERROR" not in caplog.text
    # A rejected request cannot mutate the bound port's rights.
    assert refs(candidate.query({"project": "alpha"})) == {
        "event:1", "event:5", "event:6", "l2:1", "task:1"
    }


def test_filtered_rows_do_not_leak_through_links(db):
    candidate = port(db)
    granted = candidate.query({"project": "alpha"})
    assert refs(granted) == {"event:1", "event:5", "event:6", "l2:1", "task:1"}
    assert "CANARY-" not in str(granted)
    summary = next(row for row in granted if row["ref"] == "l2:1")
    assert set(summary["related_refs"]) == {"event:1", "event:5"}
    linked = candidate.query({"project": "alpha", "from_ref": "l2:1", "sources": ["event"]})
    assert refs(linked) == {"event:1", "event:5"}
    assert "synthetic-canary-credential" not in str(linked)
    assert "[REDACTED]" in str(linked)
    assert refs(candidate.query({"project": "alpha", "since": 21, "until": 40})) == {
        "event:5", "event:6", "task:1"
    }


def test_original_scope_mutation_and_result_mutation_are_isolated(db):
    original = scope_a()
    candidate = port(db, scope=original)
    before = candidate.query({"project": "alpha"})
    original["projects"]["alpha"].extend(["event:4", "event:7"])
    original["links"]["l2:1"].append("event:7")
    original["until"] = 100
    # A mutable returned result must not alter a subsequent read or grant.
    modified = candidate.query({"project": "alpha"})
    modified[0]["quote"] = "CHANGED"
    next(row for row in modified if row["ref"] == "l2:1")["related_refs"].append("event:7")
    assert candidate.query({"project": "alpha"}) == before
    with pytest.raises(AccessDenied):
        candidate.query({"project": "alpha", "refs": ["event:7"]})


def test_bound_scope_returns_defensive_copies():
    original = scope_a()
    bound = BoundScope("owner", original)
    copied = bound.scope()
    copied["projects"]["alpha"].append("event:7")
    original["projects"]["alpha"].append("event:7")
    assert "event:7" not in bound.scope()["projects"]["alpha"]


def test_empty_is_not_unavailable_and_missing_never_created(db, tmp_path):
    candidate = port(db)
    assert candidate.query({"keyword": "nothing-matches"}) == []
    lost = tmp_path / "never-created.db"
    before = set(tmp_path.iterdir())
    with pytest.raises(MemoryUnavailable):
        port(lost).query({})
    assert not lost.exists()
    assert set(tmp_path.iterdir()) == before
    bad = tmp_path / "invalid.db"
    bad.write_text("synthetic corrupt database")
    digest = hashlib.sha256(bad.read_bytes()).digest()
    with pytest.raises(MemoryUnavailable):
        port(bad).query({})
    assert hashlib.sha256(bad.read_bytes()).digest() == digest


def test_legacy_snapshot_cannot_expand_the_original_id_grant(db):
    legacy = {"event_ids": [1, 2], "task_ids": [1], "since": 10, "until": 40}
    candidate = port(db, scope=legacy)
    original = candidate.snapshot()
    assert refs(original) == {"event:1", "task:1"}
    assert "synthetic-canary-credential" not in str(original)
    legacy["event_ids"].append(7)
    assert candidate.snapshot() == original
    # A full legacy scope supplied by a caller can only grant a subset.
    with pytest.raises(AccessDenied):
        candidate.snapshot({"event_ids": [1, 7], "task_ids": [], "since": 10, "until": 40})


def test_material_invalid_not_labeled_empty(db):
    legacy = {"event_ids": [1], "task_ids": [], "since": 10, "until": 40}
    candidate = port(db, scope=legacy)
    assert len(candidate.snapshot()) == 1
    # Existing snapshot refuses oversized material; adapter must not silently
    # return a fabricated empty or sanitized success.
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE event_stream SET content=? WHERE id=1",
                     ("CANARY-INVALID-MATERIAL-" + "a" * 3000,))
    with pytest.raises(MaterialInvalid) as err:
        candidate.snapshot()
    assert "CANARY-INVALID-MATERIAL" not in str(err.value)


def test_concurrent_distinct_principals_never_mix_rows_or_change_db(db):
    owner_port = port(db)
    intruder_port = port(db, owner="intruder")
    digest = hashlib.sha256(db.read_bytes()).digest()
    before = set(db.parent.iterdir())

    def check(n):
        p = owner_port if n % 2 else intruder_port
        rows = p.query({"project": "alpha"})
        assert refs(rows) == (
            {"event:1", "event:5", "event:6", "l2:1", "task:1"} if n % 2 else {"event:2"}
        )
        if n % 2:
            assert "CANARY-OTHER-OWNER" not in str(rows)
        else:
            assert "authorized alpha" not in str(rows)
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(pool.map(check, range(64)))
    assert hashlib.sha256(db.read_bytes()).digest() == digest
    assert set(db.parent.iterdir()) == before


def test_anchor_visibility_never_returns_other_projects_or_missing_targets(db):
    candidate = port(db)
    assert candidate.link_availability(["l2:1"], max_chars=2000) == {"l2:1": True}
    assert candidate.link_availability(
        ["l2:1"], max_chars=2000, exclude_refs=("event:1", "event:5")
    ) == {"l2:1": False}
    assert candidate.link_availability(["l2:1"], max_chars=0) == {"l2:1": False}
    with pytest.raises(AccessDenied):
        candidate.link_availability(["l2:999"], max_chars=2000)
    with pytest.raises(AccessDenied):
        candidate.query({"refs": ["event:7"]}, limit=0)


def test_db_target_cannot_be_overridden_in_call(db, tmp_path):
    candidate = port(db)
    foreign = tmp_path / "other.db"
    with sqlite3.connect(foreign) as conn:
        conn.executescript("""
            CREATE TABLE event_stream(id INTEGER,user_id TEXT,role TEXT,content TEXT,created_at REAL);
            INSERT INTO event_stream VALUES (1,'owner','user','CANARY-OTHER-DB',20);
        """)
    with pytest.raises(TypeError):
        candidate.query({}, path=foreign)
    assert "CANARY-OTHER-DB" not in str(candidate.query({"project": "alpha"}))


def test_private_keyword_does_not_reach_sqlite_or_logs(db, monkeypatch, caplog):
    sqlite_connect = sqlite3.connect
    statements = []

    def observed_connect(*args, **kwargs):
        connection = sqlite_connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    candidate = port(db)
    monkeypatch.setattr(sqlite3, "connect", observed_connect)
    candidate.query({"keyword": "password=synthetic-query-only-secret"})
    assert statements
    assert all("synthetic-query-only-secret" not in sql for sql in statements)
    assert "synthetic-query-only-secret" not in caplog.text


def test_keyword_match_dropped_after_redaction_is_not_a_genuine_miss(tmp_path):
    """Freeze pre-port recovery decision when a credential grows on redaction."""
    from thinker import memory_access, retrieval
    from thinker.privacy import sanitize_payload

    path = tmp_path / "retrieval.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE event_stream(id INTEGER,user_id TEXT,role TEXT,content TEXT,created_at REAL);
            CREATE TABLE l2_events(id INTEGER,user_id TEXT,event_time REAL,created_at REAL,content TEXT);
            INSERT INTO event_stream VALUES
                (1,'owner','user','anchor target',1),
                (2,'owner','user','needle password=x',2),
                (3,'owner','user','filler',40),
                (4,'owner','user','filler',41),
                (5,'owner','user','filler',42),
                (6,'owner','user','filler',43);
            INSERT INTO l2_events VALUES (1,'owner',50,50,'anchor summary');
        """)
    scope = {
        "sources": ["event", "l2"],
        "since": 0,
        "until": 100,
        "projects": {"alpha": [*[f"event:{n}" for n in range(1, 7)], "l2:1"]},
        "links": {"l2:1": ["event:1"]},
    }
    initial = memory_access.query(path, "owner", scope, {}, limit=5)
    raw = memory_access.query(path, "owner", scope, {"keyword": "needle"})[0]
    raw_len = len(raw["quote"])
    assert raw_len == 37
    assert len(sanitize_payload(raw)["quote"]) == 46
    budget = {
        "max_items": 20,
        "max_chars": sum(len(row["quote"]) for row in initial) + raw_len,
        "max_rounds": 3,
    }
    old = retrieval.Retrieval(path, "owner", scope, budget)
    assert old.read()
    assert old.remaining_chars == 37
    assert old.available_links["l2:1"]
    assert not old.read({"keyword": "needle"})
    assert old.log[-1]["matched"] == 1
    assert old.log[-1]["added"] == 0
    assert old.stop_reason == "no_new_evidence"
    assert not old.recovery_only

    adapter = port(path, scope=scope)
    kwargs = {"limit": 15, "max_chars": 37, "exclude_refs": [r["ref"] for r in initial]}
    matched_but_dropped = adapter.query_with_stats({"keyword": "needle"}, **kwargs)
    genuine_miss = adapter.query_with_stats({"keyword": "nothing-here"}, **kwargs)
    assert not matched_but_dropped.rows and not genuine_miss.rows
    assert matched_but_dropped.matched == old.log[-1]["matched"] == 1
    assert genuine_miss.matched == 0
    assert "password=x" not in repr(matched_but_dropped)
    assert adapter.query({"keyword": "needle"}, **kwargs) == []

    # A future integration must examine the safe pre-projection count, not
    # treat the empty projected list as a genuine keyword miss.
    def should_recover(result):
        return not result.rows and result.matched == 0 and bool(old.available_links["l2:1"])

    assert not should_recover(matched_but_dropped)
    assert should_recover(genuine_miss)


def test_delegated_sqlite_connection_rejects_write_and_uses_query_only(db, monkeypatch):
    """Observe the actual connection used by the original reader."""
    connect = sqlite3.connect
    checked = []

    class ObservedConnection(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            cursor = super().execute(sql, parameters)
            if sql == "PRAGMA query_only = ON":
                assert super().execute("PRAGMA query_only").fetchone() == (1,)
                with pytest.raises(sqlite3.OperationalError) as err:
                    super().execute("DELETE FROM event_stream")
                assert err.value.sqlite_errorcode == sqlite3.SQLITE_READONLY
                checked.append(err.value.sqlite_errorcode)
                self.rollback()
            return cursor

    def observed_connect(*args, **kwargs):
        assert kwargs["uri"] is True
        assert args[0].endswith("?mode=ro")
        return connect(*args, factory=ObservedConnection, **kwargs)

    before = hashlib.sha256(db.read_bytes()).digest()
    monkeypatch.setattr(sqlite3, "connect", observed_connect)
    assert "event:5" in refs(port(db).query({"project": "alpha"}))
    assert checked == [sqlite3.SQLITE_READONLY]
    assert hashlib.sha256(db.read_bytes()).digest() == before


def test_bound_path_not_file_identity(tmp_path):
    """Depict the explicitly trusted filesystem boundary, not inode pinning."""
    a = tmp_path / "a.db"
    b = tmp_path / "b.db"
    for path, label in ((a, "original"), (b, "replacement")):
        with sqlite3.connect(path) as conn:
            conn.execute("CREATE TABLE event_stream(id,user_id,role,content,created_at)")
            conn.execute("INSERT INTO event_stream VALUES(1,?,?,?,20)", ("owner", "user", label))
    alias = tmp_path / "configured"
    alias.symlink_to(a.name)
    scoped = {"event_ids": [1], "task_ids": [], "since": 0, "until": 40}
    bound = port(alias, scope=scoped)
    alias.unlink()
    alias.symlink_to(b.name)
    assert bound.query({})[0]["quote"].endswith("original")

    # An administrator can still replace the regular file at the resolved
    # path. The current candidate assumes trusted storage and does not pin the
    # inode/generation. If a future threat model adds such fencing, update this
    # characterization test and make the new denial explicit.
    a.rename(tmp_path / "retired.db")
    b.rename(a)
    assert bound.query({})[0]["quote"].endswith("replacement")
