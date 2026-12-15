"""Append-only offline dispatch and evidence ledger. Never runs a worker or a trial."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

Record = dict[str, Any]
Key = tuple[str, int]
_APP_ID = 0x43595331  # CYS1, dedicated scratch database, not a Core migration
_KEY = {"task_id", "version"}
_BINDING = _KEY | {"ticket_sha256", "executor_id"}
_MAX_SIZE = 524288


class Blocked(ValueError):
    """Invalid evidence, conflicting replay, or an unavailable transition."""


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise Blocked(code)


def _canonical(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def digest(value: object) -> str:
    """SHA-256 of canonical UTF-8 JSON. This detects drift; it is not authentication."""
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _load(raw: bytes) -> Record:
    def unique(pairs: list[tuple[str, Any]]) -> Record:
        result = dict(pairs)
        _require(len(result) == len(pairs), "duplicate_key")
        return result

    _require(0 < len(raw) <= _MAX_SIZE, "invalid_size")
    data = json.loads(raw.decode(), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise Blocked("expected_object")
    return data


def _identifier(value: object) -> bool:
    return isinstance(value, str) and (
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value) is not None
    )


def _hash(value: object, length: int = 64) -> bool:
    return (
        isinstance(value, str)
        and value != "0" * length
        and re.fullmatch(rf"[a-f0-9]{{{length}}}", value) is not None
    )


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "\0" not in value


def _strings(value: object, *, empty: bool = False) -> bool:
    return isinstance(value, list) and (empty or bool(value)) and all(map(_text, value))


def _files(value: object, *, empty: bool = False) -> bool:
    if not isinstance(value, list) or not _strings(value, empty=empty):
        return False
    return len(set(value)) == len(value) and all(
        re.fullmatch(r"[A-Za-z0-9._/-]+", path)
        and all(part.lower() not in {"", ".", "..", ".git"} for part in path.split("/"))
        for path in value
    )


def _key(task_id: object, version: object) -> Key:
    if not isinstance(task_id, str) or type(version) is not int:
        raise Blocked("invalid_key")
    _require(_identifier(task_id) and 1 <= version < 2**63, "invalid_key")
    return task_id, version


def _bound(data: Record, key: Key) -> None:
    _require(isinstance(data, dict) and _KEY <= data.keys(), "missing_identity")
    _require(_key(data["task_id"], data["version"]) == key, "wrong_identity")


def _task(data: Record) -> None:
    _require(
        data.keys() == _KEY | {"defect", "base_sha", "allowed_files", "limits", "stop_conditions"}
        and _text(data["defect"])
        and _hash(data["base_sha"], 40)
        and _files(data["allowed_files"])
        and _strings(data["limits"])
        and _strings(data["stop_conditions"]),
        "invalid_task",
    )


def _authorization(data: Record, task: Record) -> None:
    fields = _BINDING | {"actor", "allow_dispatch"}
    _require(
        data.keys() in (fields, fields | {"expires_at"})
        and data["allow_dispatch"] is True
        and data["ticket_sha256"] == digest(task)
        and _identifier(data["actor"])
        and _identifier(data["executor_id"])
        and data["executor_id"].casefold() != data["actor"].casefold()
        and ("expires_at" not in data or type(data["expires_at"]) is int),
        "invalid_authorization",
    )


def _receipt(data: Record, snapshot: Record) -> None:
    auth = snapshot["authorization"]
    fields = {
        "claim_id", "status", "base_sha", "head_sha", "changed_files",
        "patch_sha256", "log_sha256", "checks", "limits",
    }
    _require(
        data.keys() == _BINDING | fields
        and all(data[k] == auth[k] for k in _BINDING)
        and data["base_sha"] == snapshot["task"]["base_sha"]
        and _identifier(data["claim_id"]),
        "unbound_receipt",
    )
    if snapshot["origin"] == "manual":
        _require(data["claim_id"].startswith("manual-"), "not_manual")
    else:
        _require(data["claim_id"] == snapshot["claim"]["claim_id"], "wrong_claim")
    _require(data["status"] in ("succeeded", "failed", "timeout", "cancelled"), "invalid_status")
    for name, size in (("head_sha", 40), ("patch_sha256", 64), ("log_sha256", 64)):
        if data[name] is not None or data["status"] == "succeeded":
            _require(_hash(data[name], size), "invalid_evidence_hash")
    files = data["changed_files"]
    _require(_files(files, empty=True) and files == sorted(files), "invalid_changes")
    _require(_strings(data["limits"], empty=True), "invalid_limits")
    _require(isinstance(data["checks"], list), "invalid_checks")
    names: set[str] = set()
    for check in data["checks"]:
        _require(
            isinstance(check, dict)
            and check.keys() == {"name", "exit_code"}
            and _text(check["name"])
            and check["name"] not in names
            and type(check["exit_code"]) is int,
            "invalid_checks",
        )
        names.add(check["name"])


def _review(data: Record, snapshot: Record) -> None:
    receipt = snapshot["receipt"]
    fields = {"reviewer_id", "receipt_sha256", "decision", "evidence_sha256", "reasons"}
    _require(
        data.keys() == _KEY | fields
        and _identifier(data["reviewer_id"])
        and data["reviewer_id"].casefold() != receipt["executor_id"].casefold()
        and data["receipt_sha256"] == digest(receipt)
        and _hash(data["evidence_sha256"])
        and data["decision"] in ("hold", "no_go", "approval_pending")
        and _strings(data["reasons"], empty=data["decision"] == "approval_pending"),
        "invalid_review",
    )
    if data["decision"] == "approval_pending":
        _require(
            receipt["status"] == "succeeded"
            and receipt["head_sha"] != receipt["base_sha"]
            and bool(receipt["changed_files"])
            and set(receipt["changed_files"]) <= set(snapshot["task"]["allowed_files"])
            and bool(receipt["checks"])
            and all(check["exit_code"] == 0 for check in receipt["checks"]),
            "blocked_promotion",
        )


def _gate(data: Record, snapshot: Record) -> None:
    task, receipt, review = snapshot["task"], snapshot["receipt"], snapshot["review"]
    _authorization(snapshot["authorization"], task)
    _receipt(receipt, snapshot)
    _review(review, snapshot)
    _require(
        snapshot["origin"] == "sqlite"
        and task["task_id"].startswith("fixture-")
        and data.get("fixture") is True
        and data.get("decision") in ("approved", "refused")
        and _identifier(data.get("actor"))
        and data["actor"].casefold() not in {
            receipt["executor_id"].casefold(), review["reviewer_id"].casefold()
        },
        "invalid_fixture_gate",
    )
    from .supervisor_gate import verify_fixture_gate

    _require(verify_fixture_gate(task, receipt, review, data) is True, "invalid_fixture_gate")


def _stage(snapshot: Record) -> str:
    if snapshot["gate"]:
        return "fixture_" + str(snapshot["gate"]["decision"])
    if snapshot["review"]:
        return str(snapshot["review"]["decision"])
    if snapshot["receipt"]:
        return "evaluation_pending"
    if snapshot["claim"]:
        return "claimed"
    if snapshot["authorization"]:
        return "authorized"
    return "awaiting_authorization"


def _read(db: sqlite3.Connection, key: Key) -> tuple[Record, str]:
    fields = ("task", "authorization", "claim", "receipt", "review", "gate")
    snapshot: Record = dict.fromkeys(fields)
    snapshot["origin"] = "sqlite"
    previous = ""
    rows = db.execute(
        "SELECT kind, body, recorded_at, link FROM supervisor_event "
        "WHERE task_id=? AND version=? ORDER BY seq", key,
    )
    for kind, body, stamp, link in rows:
        _require(digest([key, kind, body, stamp, previous]) == link, "ledger_corrupt")
        data = _load(body.encode())
        if kind == "manual":
            snapshot["origin"] = "manual"
            snapshot.update(data)
        else:
            snapshot[kind] = data
        previous = link
    snapshot["claim_success"] = snapshot["claim"] is not None
    snapshot["stage"] = _stage(snapshot) if previous else "missing"
    return snapshot, previous


def _append(db: sqlite3.Connection, key: Key, kind: str, data: Record, previous: str) -> None:
    body = _canonical(data)
    _require(len(body.encode()) <= _MAX_SIZE, "oversized_record")
    stamp = datetime.now(UTC).isoformat()
    link = digest([key, kind, body, stamp, previous])
    db.execute(
        "INSERT INTO supervisor_event (task_id,version,kind,body,recorded_at,link) "
        "VALUES (?,?,?,?,?,?)",
        (*key, kind, body, stamp, link),
    )


class SupervisorStore:
    """One immutable dispatch per ticket version in a trusted local SQLite file.

    Each call commits before returning. A claimed ticket without a receipt requires
    reconciliation; it is never automatically requeued, even after expiry.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path).absolute()
        _require(
            str(path) not in ("", ":memory:") and not self.path.is_symlink(),
            "use_dedicated_file",
        )
        with self._db(initialize=True) as db:
            if db.execute("PRAGMA application_id").fetchone()[0] == 0:
                _require(db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None,
                         "not_supervisor_database")
                db.execute(
                    "CREATE TABLE supervisor_event ("
                    "seq INTEGER PRIMARY KEY, task_id TEXT NOT NULL, version INTEGER NOT NULL, "
                    "kind TEXT NOT NULL, body TEXT NOT NULL, recorded_at TEXT NOT NULL, "
                    "link TEXT NOT NULL, UNIQUE(task_id,version,kind))"
                )
                for action in ("UPDATE", "DELETE"):
                    db.execute(
                        f"CREATE TRIGGER reject_{action} BEFORE {action} ON supervisor_event "
                        "BEGIN SELECT RAISE(ABORT,'append_only'); END"
                    )
                db.execute(f"PRAGMA application_id={_APP_ID}")

    @contextmanager
    def _db(self, *, initialize: bool = False, write: bool = True) -> Iterator[sqlite3.Connection]:
        mode = "rwc" if initialize else "rw"
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            owner = db.execute("PRAGMA application_id").fetchone()[0]
            _require(owner == _APP_ID or (initialize and owner == 0), "not_supervisor_database")
            yield db

    def get(self, task_id: str, version: int) -> Record:
        """Return a detached historical snapshot, not permission to run anything."""
        with self._db(write=False) as db:
            snapshot, previous = _read(db, _key(task_id, version))
            _require(bool(previous), "unknown_task")
            return snapshot

    def _list(self, stage: str) -> list[Record]:
        with self._db(write=False) as db:
            keys = db.execute(
                "SELECT DISTINCT task_id, version FROM supervisor_event ORDER BY task_id,version"
            )
            return [s for key in keys if (s := _read(db, key)[0])["stage"] == stage]

    def pending(self) -> list[Record]:
        """Find durable receipts still waiting for independent evaluation."""
        return self._list("evaluation_pending")

    def reconcile(self) -> list[Record]:
        """Find claims without a known outcome; never grants another dispatch."""
        return self._list("claimed")

    def _put(self, key: Key, kind: str, data: Record) -> Record:
        # Freeze before validating. A caller mutating its dictionary cannot change the event.
        data = _load(_canonical(data).encode())
        _bound(data, key)
        with self._db() as db:
            snapshot, previous = _read(db, key)
            if snapshot[kind] is not None:
                _require(_canonical(snapshot[kind]) == _canonical(data), "conflicting_replay")
                return snapshot
            expected = {
                "task": "missing",
                "authorization": "awaiting_authorization",
                "receipt": "claimed",
                "review": "evaluation_pending",
                "gate": "approval_pending",
            }
            _require(snapshot["stage"] == expected[kind], "out_of_order")
            if kind == "task":
                _task(data)
            elif kind == "authorization":
                _authorization(data, snapshot["task"])
            elif kind == "receipt":
                _receipt(data, snapshot)
            elif kind == "review":
                _review(data, snapshot)
            else:
                _gate(data, snapshot)
            _append(db, key, kind, data, previous)
            return _read(db, key)[0]

    def register(self, task: Record) -> Record:
        """Freeze the defect, baseline, allowlist, limits and stop conditions."""
        _require(isinstance(task, dict), "invalid_task")
        return self._put(_key(task.get("task_id"), task.get("version")), "task", task)

    def authorize(self, task_id: str, version: int, authorization: Record) -> Record:
        """Store explicit dispatch-only permission bound to the exact task hash."""
        return self._put(_key(task_id, version), "authorization", authorization)

    def claim(self, task_id: str, version: int, executor_id: str) -> Record | None:
        """Return a new claim once. Replays return None, never a second permission."""
        key = _key(task_id, version)
        with self._db() as db:
            snapshot, previous = _read(db, key)
            auth = snapshot["authorization"]
            _require(auth is not None, "not_authorized")
            if snapshot["stage"] != "authorized":
                return None
            _require(executor_id == auth["executor_id"], "wrong_executor")
            _require("expires_at" not in auth or time.time() < auth["expires_at"], "expired")
            claim = {name: auth[name] for name in _BINDING}
            claim["claim_id"] = "sqlite-" + uuid4().hex
            _append(db, key, "claim", claim, previous)
            return claim

    def record_receipt(self, task_id: str, version: int, receipt: Record) -> Record:
        """Persist the bound worker result, including failure, timeout or cancellation."""
        return self._put(_key(task_id, version), "receipt", receipt)

    def record_review(self, task_id: str, version: int, review: Record) -> Record:
        """Bind independent evidence to the complete immutable receipt."""
        return self._put(_key(task_id, version), "review", review)

    def record_gate(self, task_id: str, version: int, gate: Record) -> Record:
        """Record a fixture-only decision, never launch a trial or deploy a change."""
        return self._put(_key(task_id, version), "gate", gate)

    def import_manual(self, task: Record, authorization: Record, receipt: Record) -> Record:
        """Archive an already completed manual relay. No backdated claim or dispatch."""
        raw = {"task": task, "authorization": authorization, "receipt": receipt}
        bundle = _load(_canonical(raw).encode())
        task, auth, receipt = bundle["task"], bundle["authorization"], bundle["receipt"]
        _require(isinstance(task, dict), "invalid_task")
        key = _key(task.get("task_id"), task.get("version"))
        for item in (task, auth, receipt):
            _bound(item, key)
        _task(task)
        _authorization(auth, task)
        _receipt(receipt, {**bundle, "origin": "manual"})
        with self._db() as db:
            snapshot, previous = _read(db, key)
            if previous:
                _require(
                    snapshot["origin"] == "manual"
                    and _canonical({k: snapshot[k] for k in bundle}) == _canonical(bundle),
                    "conflicting_replay",
                )
                return snapshot
            _append(db, key, "manual", bundle, previous)
            return _read(db, key)[0]


def _run(store: SupervisorStore, action: str, data: Record) -> object:
    if action == "pending":
        return store.pending()
    if action == "reconcile":
        return store.reconcile()
    if action == "register":
        return store.register(data)
    if action == "import-manual":
        _require(data.keys() == {"task", "authorization", "receipt"}, "invalid_bundle")
        return store.import_manual(data["task"], data["authorization"], data["receipt"])
    key = _key(data.get("task_id"), data.get("version"))
    if action == "show":
        _require(data.keys() == _KEY, "invalid_query")
        return store.get(*key)
    if action == "claim":
        _require(data.keys() == _KEY | {"executor_id"}, "invalid_query")
        return store.claim(*key, data["executor_id"])
    handlers = {
        "authorize": store.authorize,
        "receipt": store.record_receipt,
        "review": store.record_review,
        "gate": store.record_gate,
    }
    return handlers[action](*key, data)


def main(argv: Sequence[str] | None = None) -> int:
    """Read one JSON object from stdin; write one snapshot/claim, null, or a list."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument(
        "action",
        choices=(
            "register", "authorize", "claim", "receipt", "review", "gate",
            "import-manual", "show", "pending", "reconcile",
        ),
    )
    args = parser.parse_args(argv)
    try:
        data = {} if args.action in ("pending", "reconcile") else _load(
            sys.stdin.buffer.read(_MAX_SIZE + 1)
        )
        if args.action not in ("register", "import-manual"):
            _require(args.db.is_file(), "missing_ledger")
        result = _run(SupervisorStore(args.db), args.action, data)
        print(_canonical(result))
        return 0
    except (
        ValueError, TypeError, LookupError, ImportError, RecursionError, OSError, sqlite3.Error
    ) as exc:
        print(str(exc) if isinstance(exc, Blocked) else "invalid_input_or_ledger", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
