"""Non-deployable scratch drill. Only two constant text payloads can be tried."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .supervisor_gate import (
    Record,
    _digest,
    _require,
    fixture_gate,
    gate_digest,
    verify_fixture_gate,
)

_BASE = b"synthetic baseline\n"
_CANDIDATE = b"synthetic candidate\n"
_FILE = "fixture.txt"


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _git(root: Path, *args: str, data: bytes = b"") -> bytes:
    """No inherited repository, templates, hooks, signing, lazy fetch or remotes."""
    env = {
        "PATH": os.defpath,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ALLOW_PROTOCOL": "",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_CEILING_DIRECTORIES": str(root.parent),
    }
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "Synthetic fixture"
        env[f"GIT_{role}_EMAIL"] = "fixture@example.invalid"
        env[f"GIT_{role}_DATE"] = "2001-01-01T00:00:00Z"
    return subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", *args],
        input=data,
        cwd=root,
        env=env,
        capture_output=True,
        check=True,
        timeout=15,
    ).stdout


def _revision(repo: Path, raw: bytes, parent: str | None = None) -> str:
    blob = _git(repo, "hash-object", "-w", "--stdin", data=raw).strip()
    entry = b"100644 blob " + blob + b"\tfixture.txt\n"
    tree = _git(repo, "mktree", data=entry).decode().strip()
    args = ("-p", parent) if parent else ()
    return _git(repo, "commit-tree", tree, *args, data=b"fixture\n").decode().strip()


def _inputs(repo: Path) -> tuple[Record, Record, Record]:
    repo.mkdir()
    _git(repo, "init", "--bare", "--template=", "--object-format=sha1")
    base = _revision(repo, _BASE)
    head = _revision(repo, _CANDIDATE, base)
    blob = _git(repo, "cat-file", "blob", f"{head}:{_FILE}")
    _require(blob == _CANDIDATE)
    task: Record = {
        "task_id": "fixture-gate-drill",
        "version": 1,
        "defect": "Synthetic scratch text only",
        "base_sha": base,
        "allowed_files": [_FILE],
        "limits": ["no execution"],
        "stop_conditions": ["mismatched pin"],
    }
    receipt: Record = {
        "task_id": task["task_id"],
        "version": task["version"],
        "ticket_sha256": _digest(task),
        "claim_id": "fixture-scratch",
        "executor_id": "fixture-executor",
        "status": "succeeded",
        "base_sha": base,
        "head_sha": head,
        "changed_files": [_FILE],
        "patch_sha256": _sha(_git(repo, "diff", "--no-ext-diff", "--binary", base, head)),
        "log_sha256": _sha(blob),
        "checks": [{"name": "fixture-blob-equality", "exit_code": 0}],
        "limits": task["limits"],
    }
    review: Record = {
        "task_id": task["task_id"],
        "version": task["version"],
        "reviewer_id": "fixture-reviewer",
        "receipt_sha256": _digest(receipt),
        "decision": "approval_pending",
        "evidence_sha256": _digest([_sha(_BASE), _sha(blob)]),
        "reasons": ["synthetic-only"],
    }
    return task, receipt, review


def _permits(task: Record, receipt: Record, review: Record, gate: Record) -> bool:
    return verify_fixture_gate(task, receipt, review, gate) and gate["decision"] == "approved"


def _refusal(task: Record, receipt: Record, review: Record) -> Record:
    # A separate ticket, never superseded by the positive fixture below.
    task = {**task, "task_id": "fixture-gate-refusal"}
    receipt = {
        **receipt,
        "task_id": task["task_id"],
        "claim_id": "fixture-refusal",
        "ticket_sha256": _digest(task),
    }
    review = {**review, "task_id": task["task_id"], "receipt_sha256": _digest(receipt)}
    refused = fixture_gate(
        task, receipt, review, actor="fixture-owner", decision="refused",
        expires_at=int(time.time()) + 300,
    )
    _require(verify_fixture_gate(task, receipt, review, refused))
    _require(not _permits(task, receipt, review, refused))
    return refused


def _negatives(
    task: Record, receipt: Record, review: Record, gate: Record, other_head: str,
) -> Record:
    # Rebind lower-level links after each change: the old approval itself must fail.
    def stale(t: Record, r: Record, v: Record) -> bool:
        r = {**r, "ticket_sha256": _digest(t)}
        v = {**v, "receipt_sha256": _digest(r)}
        return not _permits(t, r, v, gate)

    expired = {**gate, "expires_at": 1}
    expired["fingerprint"] = gate_digest(
        task, receipt, review, actor=gate["actor"], decision=gate["decision"],
        target=gate["target"], rollback_point=gate["rollback_point"], expires_at=1,
    )
    return {
        "missing_stops": not _permits(task, receipt, review, {}),
        "candidate_drift": stale(task, {**receipt, "head_sha": other_head}, review),
        "evidence_drift": stale(task, receipt, {**review, "evidence_sha256": "e" * 64}),
        "scope_drift": stale({**task, "allowed_files": [_FILE, "other.txt"]}, receipt, review),
        "target_drift": not _permits(task, receipt, review, {**gate, "target": "other"}),
        "expired_stops": not _permits(task, receipt, review, expired),
    }


def _event(stage: str, revision: str, raw: bytes, gate: Record, previous: str) -> Record:
    body = {
        "stage": stage,
        "revision": revision,
        "payload_sha256": _sha(raw),
        "gate_sha256": gate["fingerprint"],
        "previous": previous,
    }
    return {**body, "event_sha256": _digest(body)}


# The isolated verifier loads no candidate modules, takes no paths or commands
# from evidence and checks the restored bytes AND exact ordered journal on disk.
_REOPEN = """
import hashlib, json, sys
from pathlib import Path
pinned = json.load(sys.stdin)
active = Path('active.txt')
journal = Path('journal.jsonl')
if (active.is_symlink() or journal.is_symlink() or Path('paused.txt').exists()
    or hashlib.sha256(active.read_bytes()).hexdigest() != pinned['restored_sha256']
    or hashlib.sha256(journal.read_bytes()).hexdigest() != pinned['journal_sha256']):
    sys.exit(1)
"""


def _verify_reopen(root: Path, gate: Record, base: str, head: str) -> list[Record]:
    events: list[Record] = []
    previous = "0" * 64
    for stage, revision, raw in (
        ("baseline", base, _BASE),
        ("trial", head, _CANDIDATE),
        ("paused", head, _CANDIDATE),
        ("rolled_back", base, _BASE),
    ):
        event = _event(stage, revision, raw, gate, previous)
        events.append(event)
        previous = event["event_sha256"]
    expected = b"".join(json.dumps(e, sort_keys=True).encode() + b"\n" for e in events)
    pins = {"restored_sha256": _sha(_BASE), "journal_sha256": _sha(expected)}
    subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", _REOPEN],
        cwd=root,
        input=json.dumps(pins).encode(),
        capture_output=True,
        timeout=15,
        check=True,
    )
    return events


def rehearse() -> Record:
    """Fresh private Git objects and a disposable target. No external inputs."""
    with TemporaryDirectory(prefix="cyrene-fixture-") as temp:
        root = Path(temp)
        repo = root / "objects.git"
        task, receipt, review = _inputs(repo)
        refused = _refusal(task, receipt, review)
        gate = fixture_gate(
            task, receipt, review, actor="fixture-owner", decision="approved",
            expires_at=int(time.time()) + 300,
        )
        # A real second commit with identical file bytes is still a different revision.
        other_head = _revision(repo, _CANDIDATE, receipt["head_sha"])
        _require(other_head != receipt["head_sha"])
        checks = _negatives(task, receipt, review, gate, other_head)
        checks["refusal_stops"] = refused["task_id"] != gate["task_id"]
        _require(all(checks.values()))
        base, head = gate["rollback_point"], receipt["head_sha"]
        active, paused = root / "active.txt", root / "paused.txt"
        previous = "0" * 64

        def record(stage: str, revision: str, path: Path) -> None:
            nonlocal previous
            event = _event(stage, revision, path.read_bytes(), gate, previous)
            with (root / "journal.jsonl").open("ab") as journal:
                journal.write(json.dumps(event, sort_keys=True).encode() + b"\n")
            previous = event["event_sha256"]

        baseline = _git(repo, "cat-file", "blob", f"{base}:{_FILE}")
        _require(baseline == _BASE)
        active.write_bytes(baseline)
        record("baseline", base, active)
        trial = _git(repo, "cat-file", "blob", f"{head}:{_FILE}")
        _require(trial == _CANDIDATE and _permits(task, receipt, review, gate))
        active.write_bytes(trial)
        checks["immutable_trial"] = active.read_bytes() == _CANDIDATE
        record("trial", head, active)
        active.replace(paused)
        checks["paused"] = not active.exists() and paused.read_bytes() == trial
        record("paused", head, paused)
        # An expired decision must never block restoration of the pinned baseline.
        restored = _git(repo, "cat-file", "blob", f"{base}:{_FILE}")
        _require(restored == _BASE)
        paused.write_bytes(restored)
        paused.replace(active)
        checks["rolled_back"] = active.read_bytes() == baseline and not paused.exists()
        record("rolled_back", base, active)
        events = _verify_reopen(root, gate, base, head)
        checks["audit_reopened"] = previous == events[-1]["event_sha256"]
        _require(all(checks.values()))
    return {
        "ok": True,
        "fixture": True,
        "authorized": False,
        "release_ready": False,
        "active_trial": False,
        "checks": checks,
        "task": task,
        "receipt": receipt,
        "review": review,
        "refusal": refused,
        "gate": gate,
        "events": events,
        "unapproved_revision": other_head,
        "restored_revision": base,
    }
