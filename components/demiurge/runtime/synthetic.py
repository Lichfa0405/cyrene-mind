"""Offline fixture. Never open an existing business database for initialization."""
import hashlib
import json
import os
import sqlite3
import stat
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


def check_fixture(root: Path) -> None:
    for name in (MARKER, "cyrene_memory.db"):
        info = (root / name).lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid != os.getuid() or info.st_size > 65536):
            raise ValueError("invalid fixture")
    if any(root.glob("cyrene_memory.db-*")):
        raise ValueError("unexpected sidecar")
    digest = hashlib.sha256((root / "cyrene_memory.db").read_bytes()).hexdigest()
    if (root / MARKER).read_text(encoding="ascii") != digest:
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


def check_state(root: Path) -> None:
    check_fixture(root)
    info = (root / "thinker.db").lstat()
    if (not stat.S_ISREG(info.st_mode) or not info.st_size or info.st_nlink != 1
            or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ValueError("invalid archive")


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
