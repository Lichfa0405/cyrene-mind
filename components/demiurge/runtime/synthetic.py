"""Offline fixture. Never open an existing business database for initialization."""
import hashlib
import json
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from ..thinker import build

OWNER = "offline-demo"
MODEL = "synthetic-only"
MARKER = ".demiurge-demo-v1"


def private_dir(root: Path) -> None:
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("private directory required")


def initialize(root: Path) -> None:
    """Only create fresh directories. Partial initialization is never resumed."""
    root.mkdir(mode=0o700)
    db = root / "cyrene_memory.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE event_stream(id INTEGER PRIMARY KEY, user_id TEXT, "
                     "created_at REAL, role TEXT, content TEXT)")
        conn.executemany("INSERT INTO event_stream VALUES(?,?,?,?,?)", [
            (1, OWNER, 10, "user", "合成测试：选择蓝色方案。"),
            (2, OWNER, 20, "user", "out-of-scope-canary"),
            (3, "other", 30, "user", "foreign-owner-canary"),
        ])
        conn.commit()
    (root / "worker.lock").touch(mode=0o600, exist_ok=False)
    _build(root)
    (root / MARKER).write_text(hashlib.sha256(db.read_bytes()).hexdigest(), encoding="ascii")


# A POSIX process-associated SQLite lock may be released by closing ANY raw
# descriptor for the inode in that process, including a read-only descriptor.
# Keep raw fixture/header reads in one short-lived, isolated subprocess. It
# receives only fixed probe targets from this trusted host and emits no data.
_FILE_PROBE = r"""
import hashlib
import json
import os
import stat
import sys


def read_checked(entry, *, header=False):
    path, device, inode, *revision = entry
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid()
                or (info.st_dev, info.st_ino) != (device, inode)):
            raise ValueError
        if header:
            if not info.st_size or info.st_mode & 0o077:
                raise ValueError
            return os.pread(fd, 2, 18)
        if info.st_size > 65536 or revision != [info.st_size, info.st_mtime_ns]:
            raise ValueError
        # Bound the read even if a nonconforming writer grows the fixture.
        data = bytearray()
        while len(data) <= 65536:
            chunk = os.read(fd, 65537 - len(data))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > 65536 or len(data) != info.st_size:
            raise ValueError
        return data
    finally:
        os.close(fd)


marker, memory, archive = json.load(sys.stdin)
valid = read_checked(marker) == hashlib.sha256(read_checked(memory)).hexdigest().encode("ascii")
if archive is not None:
    valid = valid and read_checked(archive, header=True) == b"\x01\x01"
sys.exit(0 if valid else 1)
"""


def _fixture_entries(root: Path) -> tuple:
    entries = []
    for name in (MARKER, "cyrene_memory.db"):
        path = root / name
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid() or info.st_size > 65536):
            raise ValueError("invalid fixture")
        entries.append((str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    if any(root.glob("cyrene_memory.db-*")):
        raise ValueError("unexpected sidecar")
    return tuple(entries)


def _archive_entry(root: Path) -> tuple:
    path = root / "thinker.db"
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("invalid archive")
    # Unlike the immutable synthetic fixture, the archive has a live writer.
    # Its size/timestamps can change during a read; bind only its identity.
    return str(path), info.st_dev, info.st_ino


def _probe_files(fixture: tuple, archive: tuple | None = None) -> None:
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-c", _FILE_PROBE],
            input=json.dumps([*fixture, archive]), text=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, timeout=2,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError("fixture or archive header unavailable") from None
    if result.returncode != 0:
        raise ValueError("fixture or archive header unavailable")


def check_fixture(root: Path) -> None:
    fixture = _fixture_entries(root)
    _probe_files(fixture)
    if _fixture_entries(root) != fixture:
        raise ValueError("fixture changed")


class DemoModel:
    """Deterministic protocol check, not a language model."""
    model = MODEL

    async def complete(self, messages, tools=None, **kwargs):
        body = json.dumps(messages, ensure_ascii=False)
        if tools or "蓝色方案" not in body or "canary" in body:
            raise ValueError("unexpected model input")
        return {"content": json.dumps({
            "action": "final", "conclusion": "已选择蓝色方案。",
            "reason": "合成事件明确记录了选择。", "unknown": "没有上线记录。",
            "refs": ["event:1"],
        }, ensure_ascii=False)}


def check_state(root: Path, *, rollback_only: bool = False) -> tuple[int, int]:
    fixture = _fixture_entries(root)
    archive = _archive_entry(root)
    # SQLite can create WAL sidecars even for a read-only main file. In the
    # stricter management view, reject WAL header versions before any SQLite
    # connection is opened. immutable=1 cannot reliably distinguish WAL.
    _probe_files(fixture, archive if rollback_only else None)
    if _fixture_entries(root) != fixture:
        raise ValueError("fixture changed")
    if _archive_entry(root) != archive:
        raise ValueError("archive changed")
    return archive[1], archive[2]


def create(root: Path):
    check_state(root)
    return _build(root)


def _build(root: Path):
    settings = {
        "enabled": True, "model": MODEL,
        "scheduler": {"enabled": True, "concurrency": 1, "queue_limit": 8},
        "retrieval": {"max_rounds": 0},
        "scopes": {"demo": {"sources": ["event"], "since": 1, "until": 100,
                            "projects": {"demo": ["event:1"]}, "links": {}}},
    }
    app = build(root, OWNER, settings, {MODEL: DemoModel()})
    if app is None or app.scheduler is None:
        raise RuntimeError("unavailable")
    return app
