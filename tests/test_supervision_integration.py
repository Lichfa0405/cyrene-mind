"""Hermetic checks; see docs/SUPERVISION_INTEGRATION.md for the two-repo run."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.supervision_integration import run  # noqa: E402


def test_lock_and_frozen_manual_failure() -> None:
    raw = run.LOCK.read_bytes()
    assert run.sha(raw) == run.LOCK_SHA256
    lock = json.loads(raw)
    assert lock["mind"]["base_commit"] == run.BASE
    folder = ROOT / "eval/supervised_execution"
    for filename in ("receipt.json", "ticket.json", "authorization.json", "checks.log", "patch.json"):
        path = folder / filename
        assert lock["mind"]["files"][path.relative_to(ROOT).as_posix()] == run.sha(path.read_bytes())
    receipt = json.loads((folder / "receipt.json").read_bytes())
    patch = json.loads((folder / "patch.json").read_bytes())
    assert run.sha("\n".join(patch["lf_lines"]).encode()) == receipt["patch_sha256"]
    assert run.sha((folder / "checks.log").read_bytes()) == receipt["log_sha256"]
    assert receipt["status"] == "failed"
    assert receipt["head_sha"] is None and receipt["checks"] == []


def test_only_locked_bytes_are_staged(tmp_path: Path) -> None:
    (tmp_path / "good.py").write_bytes(b"# expected\n")
    (tmp_path / "stray.py").write_bytes(b"raise RuntimeError\n")
    pins = {"good.py": run.sha(b"# expected\n")}
    run.stage_files(tmp_path, tmp_path / "out", pins)
    assert list((tmp_path / "out").iterdir()) == [tmp_path / "out/good.py"]
    (tmp_path / "good.py").write_bytes(b"# changed\n")
    with pytest.raises(ValueError, match="digest_mismatch"):
        run.stage_files(tmp_path, tmp_path / "other", pins)
    assert not (tmp_path / "other").exists()


@pytest.mark.parametrize("bad", ["../a", "a/../b", "/tmp/file", "C:/file", "a\\b"])
def test_lock_path_escape_is_blocked(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="bad_lock_path"):
        run.stage_files(tmp_path, tmp_path / "out", {bad: run.sha(b"")})


def test_symlink_component_is_blocked(tmp_path: Path) -> None:
    (tmp_path / "dir").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "dir", target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        run.stage_files(tmp_path, tmp_path / "out", {"link/a.py": run.sha(b"")})


@pytest.mark.parametrize("checks", [{}, {"rollback": False}, {"rollback": 1}])
def test_partial_or_truthy_report_not_enough(checks: dict) -> None:
    with pytest.raises(ValueError, match="missing_or_failed"):
        run.checked_demo({"ok": True, "checks": checks}, {"rollback"})


def test_cli_fails_closed_without_pinned_inputs(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-ISB", str(Path(run.__file__)), "--memory", str(tmp_path)],
        capture_output=True,
        check=False,
        timeout=30,
        cwd=tmp_path,
    )
    assert proc.returncode == 1
    report = json.loads(proc.stdout)
    assert report["rehearsal"] == "BLOCKED" and report["authorized"] is False
    assert not list(tmp_path.iterdir())
