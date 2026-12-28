"""Independent synthetic acceptance for management's header and POSIX lock gate.

No direct file reads of an archive while a same-process SQLite writer owns a
transaction in these tests (that is the very defect being investigated).
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from components.demiurge.management import OfflineView
from components.demiurge.runtime import synthetic
from components.demiurge.runtime.reader import Reader
from components.demiurge.runtime.synthetic import create, initialize

STATUS = {"op": "status"}
UNAVAILABLE = {"v": 1, "error": "unavailable"}

PROBE = """
import sqlite3, sys
c = sqlite3.connect(sys.argv[1], timeout=.02)
try:
    c.execute('BEGIN IMMEDIATE')
except sqlite3.Error as e:
    print(e.sqlite_errorname)
else:
    print('acquired')
    c.rollback()
finally:
    c.close()
"""

WRITER = """
import sqlite3, sys
c = sqlite3.connect(sys.argv[1], timeout=2)
c.execute('BEGIN IMMEDIATE')
c.execute("UPDATE thinker_jobs SET status='cancelled'")
print('held', flush=True)
op = sys.stdin.readline().strip()
assert op in ('commit','rollback')
getattr(c, op)()
print('released', flush=True)
c.close()
"""


def contender(path: Path) -> str:
    return subprocess.check_output(
        [sys.executable, "-B", "-I", "-S", "-c", PROBE, str(path)],
        text=True,
        timeout=5,
    ).strip()


def snapshot(root):
    return {
        p.name: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in root.iterdir()
        if p.is_file() and not p.is_symlink()
    }


@pytest.fixture
def fixture(tmp_path):
    root = tmp_path / "state"
    initialize(root)
    app = create(root)
    p = app.prepare_job(dict(request_id="trial", scope_id="demo", question="test"))
    key = app.scheduler.store.submit("trial", p, p["fingerprint"], p["timeout"])["job_id"]
    view = OfflineView(root, enabled=True)
    return root, key, view


def expected(key, state="queued"):
    row = dict(job_id=key, status=state, attempt_no=0)
    return [
        (STATUS, {"v": 1, "data": {"counts": {state: 1}}}),
        ({"op": "jobs"}, {"v": 1, "data": {"page": 1, "jobs": [row]}}),
        (
            {"op": "detail", "job_id": key},
            {"v": 1, "data": dict(**row, model_calls=None, citation_count=None)},
        ),
    ]


@pytest.mark.parametrize("action", ["status", "jobs", "detail", "bind", "reader", "none"])
@pytest.mark.parametrize("settlement", ["commit", "rollback"])
def test_same_process_writer_lock_survives_read(fixture, action, settlement):
    root, key, view = fixture
    path = root / "thinker.db"
    before = snapshot(root)
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE thinker_jobs SET status='cancelled'")
        assert contender(path) == "SQLITE_BUSY"
        if action == "bind":
            bound = OfflineView(root, enabled=True)
            assert bound.query(STATUS) == expected(key)[0][1]
        elif action == "reader":
            assert Reader(root).stats() == {"queued": 1}
        elif action != "none":
            req, want = next((rq, w) for rq, w in expected(key) if rq["op"] == action)
            assert view.query(req) == want
        assert writer.in_transaction
        # Separate process must still be unable to start a write transaction.
        # If unexpectedly successful, it still only rolls back, never writes.
        assert contender(path) == "SQLITE_BUSY"
        assert writer.execute("SELECT status FROM thinker_jobs").fetchone() == ("cancelled",)
        getattr(writer, settlement)()
    assert contender(path) == "acquired"
    state = "cancelled" if settlement == "commit" else "queued"
    for req, want in expected(key, state):
        assert view.query(req) == want
    if settlement == "rollback":
        after = snapshot(root)
        # Rollback can touch file mtime; compare actual durable bytes and names.
        assert {k: v[0] for k, v in after.items()} == {k: v[0] for k, v in before.items()}
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)


@pytest.mark.parametrize("settlement", ["commit", "rollback"])
def test_external_writer_lock_survives_management_reads(fixture, settlement):
    root, key, view = fixture
    path = root / "thinker.db"
    with subprocess.Popen(
        [sys.executable, "-B", "-I", "-S", "-c", WRITER, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    ) as writer:
        try:
            assert writer.stdout.readline().strip() == "held"
            assert contender(path) == "SQLITE_BUSY"
            for req, want in expected(key):
                assert view.query(req) == want
                assert contender(path) == "SQLITE_BUSY"
            writer.stdin.write(settlement + "\n")
            writer.stdin.flush()
            out, err = writer.communicate(timeout=5)
            assert not err and out.strip() == "released" and writer.returncode == 0
        finally:
            if writer.poll() is None:
                writer.kill()
                writer.wait()
    assert contender(path) == "acquired"
    for req, want in expected(key, "cancelled" if settlement == "commit" else "queued"):
        assert view.query(req) == want


@pytest.mark.parametrize("phase", ["existing", "bind"])
@pytest.mark.parametrize("active", [True, False])
def test_wal_refusal_does_not_create_sidecars(fixture, phase, active):
    root, key, view = fixture
    path = root / "thinker.db"
    db = sqlite3.connect(path)
    try:
        assert db.execute("pragma journal_mode=wal").fetchone() == ("wal",)
        db.execute("UPDATE thinker_jobs SET status='cancelled'")
        db.commit()
        if not active:
            db.close()
        before = snapshot(root)
        if not active:
            assert not any(p.endswith(("-shm", "-wal")) for p in before)
        if phase == "bind":
            view = OfflineView(root, enabled=True)
        for req, _ in expected(key):
            assert view.query(req) == UNAVAILABLE
        assert snapshot(root) == before
    finally:
        db.close()


@pytest.mark.parametrize(
    "case",
    [
        "archive-hardlink",
        "archive-symlink",
        "archive-replaced",
        "root-symlink",
        "root-relative",
        "root-mode",
        "archive-mode",
        "sidecar-symlink",
        "sidecar-hardlink",
        "bad-header",
    ],
)
def test_identity_or_filetype_rejected(fixture, tmp_path, case):
    root, key, view = fixture
    path = root / "thinker.db"
    if case == "archive-hardlink":
        os.link(path, root / "extra")
    elif case == "archive-symlink":
        saved = path.rename(root / "saved")
        path.symlink_to(saved)
    elif case == "archive-replaced":
        saved = path.rename(root / "saved")
        shutil.copy2(saved, path)
    elif case == "root-symlink":
        alias = tmp_path / "alias"
        alias.symlink_to(root, target_is_directory=True)
        view = OfflineView(alias, enabled=True)
    elif case == "root-relative":
        view = OfflineView(Path("state"), enabled=True)
    elif case == "root-mode":
        root.chmod(0o755)
    elif case == "archive-mode":
        path.chmod(0o644)
    elif case == "sidecar-symlink":
        (root / "thinker.db-journal").symlink_to(root / "worker.lock")
    elif case == "sidecar-hardlink":
        os.link(root / "worker.lock", root / "thinker.db-journal")
    else:
        with path.open("r+b") as f:
            f.seek(18)
            f.write(b"\x02\x01")
    before = snapshot(root)
    # A replaced file could bind a fresh view, so check the original bound view.
    for req, _ in expected(key):
        assert view.query(req) == UNAVAILABLE
    assert snapshot(root) == before


@pytest.mark.parametrize("enabled", [None, False, 1, "true", [], {}])
def test_disabled_without_files_subprocess_or_db(tmp_path, enabled, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("disabled path touched IO")

    for name in ("resolve", "lstat", "stat", "open", "read_bytes", "read_text", "iterdir", "glob"):
        monkeypatch.setattr(Path, name, forbidden)
    monkeypatch.setattr(os, "open", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    view = OfflineView(tmp_path / "state", enabled=enabled)
    assert view.query(STATUS) == {"v": 1, "error": "policy_denied"}


@pytest.mark.parametrize(
    "fault", ["timeout", "oserror", "nonzero", "signal", "subprocess", "badstatus"]
)
@pytest.mark.parametrize("phase", ["query", "bind"])
def test_helper_failure_closed(fixture, fault, phase, monkeypatch, capsys):
    root, key, view = fixture
    before = snapshot(root)
    marker = "synthetic_PRIVATE_path"
    calls = []

    def failure(*args, **kwargs):
        calls.append((args, kwargs))
        if fault == "timeout":
            raise subprocess.TimeoutExpired(marker, 2, output=marker, stderr=marker)
        if fault == "oserror":
            raise OSError(marker)
        if fault == "subprocess":
            raise subprocess.CalledProcessError(1, marker, output=marker, stderr=marker)
        return SimpleNamespace(
            returncode={"nonzero": 7, "signal": -9, "badstatus": "garbled"}[fault]
        )

    monkeypatch.setattr(synthetic.subprocess, "run", failure)
    if phase == "bind":
        view = OfflineView(root, enabled=True)
    for req, _want in expected(key):
        got = view.query(req)
        assert got == UNAVAILABLE
        assert marker not in repr(got)
    assert len(calls) == (1 if phase == "bind" else 3)  # no retry, no lazy bind
    assert snapshot(root) == before
    out = capsys.readouterr()
    assert not out.out and not out.err


def test_child_invocation_sanitized(fixture, monkeypatch, capsys):
    root, key, view = fixture
    before = snapshot(root)
    real = synthetic.subprocess.run
    observed = []

    def capture(args, **kwargs):
        assert type(args) is list and args[:4] == [sys.executable, "-I", "-S", "-B"]
        assert args[4] == "-c" and kwargs.get("shell", False) is False
        assert kwargs["stdout"] == subprocess.DEVNULL and kwargs["stderr"] == subprocess.DEVNULL
        assert kwargs["close_fds"] is True
        assert 0 < kwargs["timeout"] <= 5
        assert str(root) not in repr(args)  # path metadata only via stdin
        targets = json.loads(kwargs["input"])
        assert [t[0] for t in targets] == [
            str(root / ".demiurge-demo-v1"),
            str(root / "cyrene_memory.db"),
            str(root / "thinker.db"),
        ]
        observed.append(1)
        return real(args, **kwargs)

    monkeypatch.setattr(synthetic.subprocess, "run", capture)
    for req, want in expected(key):
        assert view.query(req) == want
    assert len(observed) == 3
    assert snapshot(root) == before
    output = capsys.readouterr()
    assert not output.out and not output.err


@pytest.mark.parametrize("badinput", ["{", "null", "[]", "[[],[],[]]"])
def test_malformed_child_stdin_fails_without_content(fixture, badinput, monkeypatch, capsys):
    root, key, view = fixture
    real = synthetic.subprocess.run
    before = snapshot(root)

    def mutate(args, **kwargs):
        kwargs["input"] = badinput
        return real(args, **kwargs)

    monkeypatch.setattr(synthetic.subprocess, "run", mutate)
    for req, _ in expected(key):
        assert view.query(req) == UNAVAILABLE
    assert snapshot(root) == before
    output = capsys.readouterr()
    assert not output.out and not output.err


@pytest.mark.parametrize("target", ["thinker.db", "cyrene_memory.db"])
def test_helper_inode_replacement_detected(fixture, target, monkeypatch):
    """Force replacement after the parent supplies identity but before child opens."""
    root, key, view = fixture
    real = synthetic.subprocess.run
    path = root / target
    once = False

    def replace(args, **kwargs):
        nonlocal once
        if not once:
            once = True
            saved = path.rename(root / "saved")
            shutil.copy2(saved, path)
        return real(args, **kwargs)

    monkeypatch.setattr(synthetic.subprocess, "run", replace)
    assert view.query(STATUS) == UNAVAILABLE and once
    # The test only replaces a disposable file. No read result from new inode
    # is allowed on the operation that witnessed substitution.
    before = snapshot(root)
    if target == "thinker.db":
        assert view.query(STATUS) == UNAVAILABLE  # existing view is bound to old inode
        assert snapshot(root) == before
