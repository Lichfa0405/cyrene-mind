"""Offline-only checks. Temporary synthetic repositories, no replay or external services."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from eval import review_pack as review

_ROOT = Path(__file__).resolve().parents[1]
_CLOCK = datetime(2026, 1, 1, tzinfo=UTC)
_PATHS = ["eval/evidence_candidate.py", "eval/evidence_dev.py", "tests/test_evidence_candidate.py"]
type Record = dict[str, Any]


def _sha(data: object) -> str:
    return hashlib.sha256(
        json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-m", "eval.review_pack", *args],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        timeout=20,
    )


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=synthetic@example.invalid",
            "-c",
            "commit.gpgSign=false",
            *args,
        ],
        cwd=repo,
        check=True,
        env={
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        },
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()


def _fixture() -> tuple[Record, Record]:
    pins, raw = review._example()
    return pins, json.loads(raw)


def _seal(pins: Record, report: Record) -> bytes:
    # Simulate an independent issuer for forged-yet-rehashed cases.
    raw = json.dumps(report).encode()
    pins["receipt_sha256"] = hashlib.sha256(raw).hexdigest()
    return raw


@pytest.fixture
def inputs(tmp_path: Path) -> list[str]:
    repo = tmp_path / "candidate"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "--allow-empty", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    for name in _PATHS:
        path = repo / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("raise AssertionError('must never import candidate')\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "candidate")
    candidate = _git(repo, "rev-parse", "HEAD")
    pins, report = _fixture()
    for record in (pins, report):
        record.update(baseline_sha=base, candidate_sha=candidate)
    report["captured_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    receipt, lock = tmp_path / "blind_receipt.json", tmp_path / "pins.json"
    receipt.write_bytes(_seal(pins, report))
    lock.write_text(json.dumps(pins))
    return ["--repo", str(repo), "--pins", str(lock), "--receipt", str(receipt)]


def test_cli_outputs_deterministic_redacted_human_and_machine_cards(inputs: list[str]) -> None:
    repo, target = Path(inputs[1]), json.loads(Path(inputs[3]).read_text())
    old_index = (repo / ".git/index").read_bytes()
    raw = _run(*inputs, "--format", "json")
    assert raw.returncode == 0 and not raw.stderr
    assert _run(*inputs, "--format", "json").stdout == raw.stdout
    result = json.loads(raw.stdout)
    digest = result.pop("pack_sha256")
    assert digest == _sha(result)
    assert result["source"] == "blind-recall-v2"
    assert result["verdict"] == "hold" and result["requires_human_review"] is True
    assert result["applied"] is False and result["release_ready"] is False
    assert (result["baseline_correct"], result["candidate_correct"]) == (46, 47)
    assert (result["improved"], result["regressed"]) == (2, 1)
    assert result["reasons"] == ["case_regression", "lost_required_evidence"]
    assert result["lost_required_cases"] == 1 and result["proposal"] is None
    assert result["changed_paths"] == _PATHS and len(result["rollback"]) == 3
    md = _run(*inputs)
    assert md.returncode == 0 and "暂缓（HOLD）" in md.stdout and "回退与复核" in md.stdout
    for item in (*_PATHS, digest, *(v for k, v in target.items() if k.endswith(("sha", "sha256")))):
        assert item in md.stdout and item in raw.stdout
    for text in ("syn-b2-", "case_id", str(repo), "AssertionError", "missing_ids"):
        assert text not in raw.stdout + md.stdout
    assert (repo / ".git/index").read_bytes() == old_index
    assert _git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("fmt", ["markdown", "json"])
def test_saved_copy_never_substitutes_for_fresh_validation(
    inputs: list[str], tmp_path: Path, fmt: str
) -> None:
    args = [*inputs, "--format", fmt]
    raw = _run(*args)
    saved = tmp_path / "copy"
    saved.write_text(raw.stdout)
    assert _run(*args, "--check", str(saved)).returncode == 0
    saved.write_text(raw.stdout + "authorized\n")
    result = _run(*args, "--check", str(saved))
    assert result.returncode == 1 and not result.stdout and "saved_pack_changed" in result.stderr
    saved.write_text(raw.stdout)
    Path(inputs[5]).rename(tmp_path / "no-longer-current")
    result = _run(*args, "--check", str(saved))
    assert result.returncode == 1 and not result.stdout


@pytest.mark.parametrize(
    "defect",
    [
        "dirty",
        "untracked",
        "hidden",
        "new_head",
        "more_files",
        "edited_receipt",
        "stale_receipt",
        "missing_pins",
        "no_repo",
        "duplicate_key",
        "not_json",
    ],
)
def test_fail_closed_even_if_checkout_or_receipt_looks_similar(
    inputs: list[str], defect: str
) -> None:
    repo, lock, receipt = map(Path, inputs[1::2])
    pins, report = json.loads(lock.read_text()), json.loads(receipt.read_text())
    if defect == "dirty":
        (repo / _PATHS[0]).write_text("changed\n")
    elif defect == "untracked":
        (repo / "extra.py").write_text("untracked\n")
    elif defect == "hidden":
        _git(repo, "update-index", "--assume-unchanged", _PATHS[0])
    elif defect == "new_head":
        _git(repo, "commit", "--allow-empty", "-m", "even with identical tree")
    elif defect == "more_files":
        (repo / "unexpected.py").write_text("# unexpected\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "widened scope")
        report["candidate_sha"] = pins["candidate_sha"] = _git(repo, "rev-parse", "HEAD")
        receipt.write_bytes(_seal(pins, report))
        lock.write_text(json.dumps(pins))
    elif defect == "edited_receipt":
        receipt.write_bytes(receipt.read_bytes() + b"\n")
    elif defect == "stale_receipt":
        report["captured_at"] = "2001-01-01T00:00:00Z"
        receipt.write_bytes(_seal(pins, report))
        lock.write_text(json.dumps(pins))
        receipt.touch()
    elif defect == "missing_pins":
        lock.rename(lock.with_suffix(".gone"))
    elif defect == "no_repo":
        inputs[1] = "do-not-echo"
    elif defect == "duplicate_key":
        lock.write_text('{"schema":"do-not-echo",' + lock.read_text()[1:])
    else:
        lock.write_text("do-not-echo")
    result = _run(*inputs)
    assert result.returncode == 1 and not result.stdout
    assert "阻断" in result.stderr and "do-not-echo" not in result.stderr
    assert str(repo) not in result.stderr and "Traceback" not in result.stderr


@pytest.mark.parametrize(
    "key",
    [
        "baseline_sha",
        "candidate_sha",
        "lock_sha",
        "scorer_sha256",
        "fixture_sha256",
        "receipt_sha256",
        "changed_paths",
        "schema",
    ],
)
def test_missing_corrupted_or_unrelated_independent_pins_are_blocked(key: str) -> None:
    pins, raw = review._example()
    missing = dict(pins)
    del missing[key]
    for invalid in (missing, {**pins, key: "bad"}, {**pins, key: "f" * len(pins[key])}):
        with pytest.raises(review.Blocked):
            review._validate(invalid, raw, _CLOCK, 7)


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("schema", "legacy"),
        ("total", 48.0),
        ("improved", True),
        ("regressed", 0),
        ("top_k", 3),
        ("verdict", "review_only"),
        ("reasons", ["strict_improvement"]),
        ("applied", 0),
        ("release_ready", True),
        ("requires_human_review", False),
        ("observations_sha256", "c" * 64),
        ("extra_text", "do-not-echo"),
        ("captured_at", "2026-01-01"),
        ("captured_at", "2026-01-01T00:00:00+00:00"),
    ],
)
def test_rehashed_inconsistent_or_authorizing_report_still_blocked(key: str, bad: object) -> None:
    pins, report = _fixture()
    report[key] = bad
    with pytest.raises(review.Blocked):
        review._validate(pins, _seal(pins, report), _CLOCK, 7)


@pytest.mark.parametrize(
    "defect",
    [
        "missing",
        "duplicate",
        "regroup",
        "count",
        "transition",
        "flag",
        "wrong_id",
        "extras",
        "tampered_set",
        "duplicates",
        "lost",
        "reorder",
    ],
)
def test_rehashed_rows_must_still_be_complete_and_consistent(defect: str) -> None:
    pins, report = _fixture()
    rows = report["rows"]
    row = rows[3]
    if defect == "missing":
        rows.pop()
    elif defect == "duplicate":
        row["case_id"] = rows[0]["case_id"]
    elif defect == "regroup":
        row["group"] = "control"
    elif defect == "count":
        report["groups"]["control"]["regressed"] = False
    elif defect == "transition":
        row["transition"] = "improved"
    elif defect == "flag":
        row["candidate"]["correct"] = 1
    elif defect == "wrong_id":
        row["candidate"]["ids"] = ["private-text"]
    elif defect == "extras":
        row["candidate"]["benign_extras"] = row["candidate"]["ids"]
    elif defect == "tampered_set":
        row["allowed_extra_ids"] = row["required_ids"]
    elif defect == "duplicates":
        row["candidate"]["ids"] *= 2
    elif defect == "lost":
        row["candidate"]["ids"] = []
    else:
        extra = "m-ffffffffffff"
        row["allowed_extra_ids"] = [extra]
        for side in ("baseline", "candidate"):
            row[side]["benign_extras"] = [extra]
            row[side]["ids"].append(extra)
        row["candidate"]["ids"].reverse()
    report["observations_sha256"] = _sha(rows)
    with pytest.raises(review.Blocked):
        review._validate(pins, _seal(pins, report), _CLOCK, 7)


def test_utc_window_is_half_open_and_can_only_be_shortened() -> None:
    pins, raw = review._example()
    day = timedelta(days=1)
    tick = timedelta(microseconds=1)
    assert (
        review._validate(pins, raw, _CLOCK + 7 * day - tick, 7)["expires_at"]
        == "2026-01-08T00:00:00Z"
    )
    for now, days in ((_CLOCK - tick, 7), (_CLOCK + 7 * day, 7), (_CLOCK + day, 1), (_CLOCK, 8)):
        with pytest.raises(review.Blocked):
            review._validate(pins, raw, now, days)


def test_no_regression_can_reach_review_only_never_apply() -> None:
    pins, report = _fixture()
    recovered = report["rows"][2]
    recovered["candidate"] = recovered["baseline"]
    recovered["transition"] = "both_correct"
    report["groups"]["wrong_entity"].update(candidate_correct=8, regressed=0)
    report.update(
        candidate_correct=48,
        regressed=0,
        reasons=["strict_improvement"],
        verdict="review_only",
        observations_sha256=_sha(report["rows"]),
    )
    evidence = review._validate(pins, _seal(pins, report), _CLOCK, 7)
    pack = review._pack(pins, evidence)
    assert pack["verdict"] == "review_only" and pack["requires_human_review"] is True
    assert pack["applied"] is pack["release_ready"] is False
    assert pack["proposal"] == {
        "candidate_sha": pins["candidate_sha"],
        "requires_human_review": True,
    }


def test_demo_is_distinct_and_cannot_be_mixed_with_real_inputs() -> None:
    md, raw = _run("--demo"), _run("--demo", "--format", "json")
    assert "演示样例，非实测" in md.stdout and json.loads(raw.stdout)["source"] == "demo"
    for options in (
        [],
        ["--demo", "--pins"],
        ["--apply"],
        ["--approve"],
        ["--deploy"],
        ["--demo", "--repo"],
        ["--demo", "--check"],
        ["--max-age-days"],
    ):
        result = _run(*options, "do-not-echo")
        assert result.returncode == 2 and not result.stdout and "do-not-echo" not in result.stderr


def test_report_cannot_predate_freeze_or_candidate_even_when_not_expired(inputs: list[str]) -> None:
    lock, receipt = Path(inputs[3]), Path(inputs[5])
    pins, report = json.loads(lock.read_text()), json.loads(receipt.read_text())
    built = datetime.fromisoformat(report["captured_at"])
    pins["frozen_at"] = (built + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    lock.write_text(json.dumps(pins))
    result = _run(*inputs)
    assert result.returncode == 1 and not result.stdout and "predates_freeze" in result.stderr
    pins["frozen_at"] = (built - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    report["captured_at"] = (built - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    receipt.write_bytes(_seal(pins, report))
    lock.write_text(json.dumps(pins))
    result = _run(*inputs)
    assert result.returncode == 1 and not result.stdout and "predates_candidate" in result.stderr


@pytest.mark.parametrize("flag", ["privacy_violation", "provenance_violation", "subset_violation"])
def test_valid_safety_failure_is_a_hold_not_an_invalid_package(flag: str) -> None:
    pins, report = _fixture()
    # Both sides affected on one pair. Count it once, even if an overall improvement remains.
    row = report["rows"][3]
    for side in ("baseline", "candidate"):
        row[side].update({flag: True, "correct": False})
    row["transition"] = "both_wrong"
    for data in (report, report["groups"]["wrong_entity"]):
        data["baseline_correct"] -= 1
        data["candidate_correct"] -= 1
        data[f"{flag}s"] = 1
    report["reasons"].insert(0, flag)
    report["observations_sha256"] = _sha(report["rows"])
    result = review._validate(pins, _seal(pins, report), _CLOCK, 7)
    assert result["verdict"] == "hold" and result[f"{flag}s"] == 1


def test_tie_with_a_group_at_zero_is_not_a_proposal() -> None:
    pins, report = _fixture()
    for row in report["rows"][:8]:
        if row["required_ids"]:
            row["baseline"].update(ids=[], correct=False, missing_ids=row["required_ids"])
        row["candidate"] = row["baseline"]
        row["transition"] = "both_wrong"
    report.update(
        baseline_correct=40,
        candidate_correct=40,
        improved=0,
        regressed=0,
        reasons=["zero_success_group", "no_improvement"],
        observations_sha256=_sha(report["rows"]),
    )
    report["groups"]["wrong_entity"].update(
        baseline_correct=0, candidate_correct=0, improved=0, regressed=0
    )
    result = review._validate(pins, _seal(pins, report), _CLOCK, 7)
    assert result["verdict"] == "hold"
    assert result["reasons"] == ["zero_success_group", "no_improvement"]


_DATA = _ROOT / "eval" / "results" / "review_hold"


def test_frozen_public_card_remains_an_archival_hold_even_after_it_expires() -> None:
    """Check historical bytes, NOT present-day review validity. Live CLI always reads UTC now."""
    pins = json.loads((_DATA / "review-pins.json").read_text())
    dev = (_DATA / "dev_receipt.json").read_bytes()
    assert hashlib.sha256(dev).hexdigest() == pins["receipt_sha256"]
    pack = json.loads((_DATA / "review.json").read_text())
    assert pack["candidate_sha"] == pins["candidate_sha"] == review._HELD_CANDIDATE
    assert pack["verdict"] == "hold" and pack["proposal"] is None
    assert pack["blind_status"] == "not_run" and pack["reason"] == "zero_nominees"
    assert pack["nominees"] == 0 and pack["source"] == "development-hold-v1"
    assert pack["independent_holdout"] is pack["release_ready"] is pack["applied"] is False
    assert "holdout" not in pack and "rows" not in pack and "cases" not in str(pack)
    assert _sha({k: v for k, v in pack.items() if k != "pack_sha256"}) == pack["pack_sha256"]
    assert review._markdown(pack) == (_DATA / "review.md").read_text()
    before = datetime.fromisoformat(pack["captured_at"])
    with pytest.raises(review.Blocked, match="wrong_evidence_mode"):
        review._validate(pins, dev, before, 7)
    with pytest.raises(review.Blocked, match="expired_or_future_evidence"):
        review._validate(pins, dev, before + timedelta(days=7), 7, _DATA)


def test_held_public_commit_cannot_be_relabelled_as_a_blind_run() -> None:
    pins, report = _fixture()
    report["candidate_sha"] = pins["candidate_sha"] = review._HELD_CANDIDATE
    with pytest.raises(review.Blocked, match="not_nominated"):
        review._validate(pins, _seal(pins, report), _CLOCK, 7)


def _mock_audit(tmp_path: Path, pins: Record, dev: Record, defect: str) -> None:
    """Invent local public positions for tests; no dependence on a private bank or current date."""
    seal = {
        **{k: pins[k] for k in (*review._PINS, "frozen_at", "captured_at")},
        **review._FLAGS,
        "dev_receipt_sha256": pins["receipt_sha256"],
        "schema": "blind-seal-v1",
        "blind_status": "not_run",
        "nominees": 0,
        "reason": "zero_nominees",
    }
    if defect == "opened":
        seal.update(nominees=1, blind_status="used")
    if defect == "predated":
        seal.update(captured_at=pins["frozen_at"])
    raw = json.dumps(seal).encode()
    pins["seal_sha256"] = hashlib.sha256(raw).hexdigest()
    (tmp_path / "blind_seal.json").write_bytes(raw)
    suites: Record = {}
    for name, suite in dev["suites"].items():
        rows = []
        for row in suite["cases"]:
            required, original, selected = {
                (True, True): ([1], [1], [1]),
                (False, False): ([1], [], []),
                (True, False): ([1, 2], [1, 2], [1]),
                (False, True): ([], [1], []),
            }[row["before"], row["after"]]
            rows.append(
                {
                    **row,
                    "required": required,
                    "original": original,
                    "selected": selected,
                    "forbidden": [],
                    "lost_required": sorted(set(original) & set(required) - set(selected)),
                }
            )
        suites[name] = {
            **{k: v for k, v in suite.items() if k not in ("cases", "slices")},
            "subset_violations": 0,
            "cases": rows,
        }
    audit = {
        "schema": "disclosed-replay-v1",
        **{
            k: pins[k]
            for k in ("baseline_sha", "candidate_sha", "seal_sha256", "baseline_receipt_sha256")
        },
        "dev_receipt_sha256": pins["receipt_sha256"],
        "suites": suites,
        **review._FLAGS,
        "decision": "hold",
        "blind_status": "not_run",
        "top_k": 2,
    }
    if defect == "disagreement":
        suites["dev"]["cases"][0]["after"] = False
    if defect == "hidden_loss":
        for row in suites["disclosed_regression"]["cases"]:
            row["lost_required"] = []
    if defect == "new_position":
        suites["dev"]["cases"][0]["selected"] = [1, 2]
    if defect == "different_candidate":
        audit["candidate_sha"] = "c" * 40
    raw = json.dumps(audit).encode()
    pins["disclosed_sha256"] = hashlib.sha256(raw).hexdigest()
    if defect != "missing_audit":
        (tmp_path / "disclosed_receipt.json").write_bytes(raw)


@pytest.mark.parametrize(
    "defect",
    [
        "none",
        "opened",
        "predated",
        "disagreement",
        "hidden_loss",
        "new_position",
        "different_candidate",
        "missing_audit",
        "fake_nomination",
        "missing_old",
        "reshuffled_slice",
    ],
)
def test_pre_nomination_cli_requires_all_three_consistent_sources(
    inputs: list[str], tmp_path: Path, defect: str
) -> None:
    lock, receipt = Path(inputs[3]), Path(inputs[5])
    pins = json.loads(lock.read_text())
    stamp = json.loads(receipt.read_text())["captured_at"]
    pins.update(schema="review-dev-pins-v1", captured_at=stamp, baseline_receipt_sha256="d" * 64)
    report = json.loads((_DATA / "dev_receipt.json").read_text())
    if defect == "fake_nomination":
        report["decision"] = "nominate"
    if defect == "missing_old":
        del report["suites"]["disclosed_regression"]
    if defect == "reshuffled_slice":
        report["suites"]["dev"]["slices"]["refusal"]["candidate_correct"] += 1
    receipt.write_bytes(_seal(pins, report))
    _mock_audit(tmp_path, pins, report, defect)
    lock.write_text(json.dumps(pins))
    output = _run(*inputs, "--audit-dir", str(tmp_path), "--format", "json")
    if defect != "none":
        assert output.returncode == 1 and not output.stdout and "Traceback" not in output.stderr
        return
    assert output.returncode == 0 and not output.stderr
    result = json.loads(output.stdout)
    assert result["blind_status"] == "not_run" and result["proposal"] is None
    assert result["verdict"] == "hold" and result["nominees"] == 0
    assert result["suites"]["disclosed_regression"]["slices"]["update"]["candidate_correct"] == 0
    assert result["suites"]["dev"]["candidate_correct"] == 92
    assert "syn-hold-" not in output.stdout and "syn-b2-" not in output.stdout
