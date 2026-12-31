#!/usr/bin/env python3
"""EXP-04-Fix01 回归：恢复原子性、清单验证、跨库一致性复验与故障注入。

运行（仓库根目录）：
    python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_*.py" -v

只使用标准库与合成数据；进程级故障通过环境变量 EXP04_FAULT 注入（仅测试用）：
    crash-after-first-db  第一库恢复并复验后立即 os._exit(137)
    slow-restore          进入临时目录后停 0.4s，便于制造两个恢复进程竞争
    writer-error          写入线程抛异常
    join-hang             写入线程忽略停写信号，触发 join 超时
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restore_drill as rd  # noqa: E402

TOOL = Path(rd.__file__).resolve()
STAGING_PREFIX = ".restore-staging-"
STAGING_MARKER = ".staging.json"
LOCK_NAME = ".restore.lock"


def run_cli(args: list[str], extra_env: dict | None = None,
            timeout: float = 60.0) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("EXP04_FAULT", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True, text=True, env=env, timeout=timeout, check=False,
    )


def staging_dirs(drill_dir: Path) -> list[Path]:
    return sorted(p for p in drill_dir.iterdir() if p.name.startswith(STAGING_PREFIX))


class _FixBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="exp04-fix01-")
        self.root = Path(self._tmp.name)
        self.out = self.root / "out"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_drill(self, mode: str = "quiesced") -> Path:
        proc = run_cli(["run", "--root", str(self.out), "--mode", mode,
                        "--prewarm-ms", "30", "--write-interval-ms", "0.5"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        dirs = sorted(self.out.glob("drill-*"), key=lambda p: p.stat().st_mtime_ns)
        return dirs[-1]

    def copy_drill(self, src: Path, name: str) -> Path:
        dst = self.root / name
        shutil.copytree(src, dst)
        return dst

    def edit_manifest(self, drill_dir: Path, mutate) -> None:
        path = drill_dir / "manifest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        mutate(data)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def assert_no_partial_target(self, drill_dir: Path, to_dir: str) -> None:
        target = drill_dir / to_dir
        self.assertFalse(os.path.lexists(target), f"最终恢复目录不应存在: {target}")


class AtomicityTests(_FixBase):
    def test_missing_first_db_refused_without_partial_target(self) -> None:
        d = self.make_drill()
        (d / "backups" / "memory.db").unlink()
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-miss1"])
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertIn("SNAPSHOT_INVALID", proc.stderr)
        self.assert_no_partial_target(d, "restore-miss1")

    def test_missing_second_db_leaves_no_partial_target(self) -> None:
        d = self.make_drill()
        (d / "backups" / "aux.db").unlink()
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-miss2"])
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assert_no_partial_target(d, "restore-miss2")

    def test_corrupt_second_db_leaves_no_partial_target(self) -> None:
        d = self.make_drill()
        (d / "backups" / "aux.db").write_bytes(b"corrupted by test, not a sqlite file")
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-bad2"])
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assert_no_partial_target(d, "restore-bad2")

    def test_valid_sqlite_but_content_modified_is_detected(self) -> None:
        d = self.make_drill()
        conn = sqlite3.connect(str(d / "backups" / "memory.db"))
        conn.execute("UPDATE l2_events SET content = content || ' (被篡改)' WHERE id = (SELECT MIN(id) FROM l2_events)")
        conn.commit()
        conn.close()
        v = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(v.returncode, 6, v.stdout + v.stderr)
        r = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-content"])
        self.assertEqual(r.returncode, 6, r.stderr)
        self.assert_no_partial_target(d, "restore-content")

    def test_db_version_changed_in_snapshot_is_detected(self) -> None:
        d = self.make_drill()
        conn = sqlite3.connect(str(d / "backups" / "aux.db"))
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
        conn.close()
        v = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(v.returncode, 6, v.stdout + v.stderr)
        self.assertNotIn("MANIFEST_VERSION_UNSUPPORTED", v.stderr)
        r = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-ver"])
        self.assertEqual(r.returncode, 6, r.stderr)
        self.assert_no_partial_target(d, "restore-ver")

    def test_disk_full_during_second_db_restore(self) -> None:
        d = self.make_drill()
        real_copy = rd._copy_via_backup_api

        def fake_copy(src_path: Path, dst_path: Path) -> None:
            if Path(dst_path).name.startswith("aux"):
                raise sqlite3.OperationalError("database or disk is full")
            real_copy(src_path, dst_path)

        with mock.patch.object(rd, "_copy_via_backup_api", side_effect=fake_copy):
            with self.assertRaises(rd.DrillError) as ctx:
                rd.restore_from_manifest(d, "restore-diskfull")
        self.assertEqual(ctx.exception.code, "RESTORE_WRITE_FAILED")
        self.assertFalse(os.path.lexists(d / "restore-diskfull"))
        leftovers = staging_dirs(d)
        self.assertEqual(len(leftovers), 1)
        self.assertTrue((leftovers[0] / STAGING_MARKER).is_file())

        cleaned = rd.cleanup_leftovers(d)
        self.assertIn(leftovers[0].name, [Path(x).name for x in cleaned["removed"]])
        self.assertEqual(staging_dirs(d), [])
        report = rd.restore_from_manifest(d, "restore-diskfull")
        self.assertTrue(report["passed"])
        self.assertEqual(sorted(p.name for p in (d / "restore-diskfull").iterdir()),
                         ["aux.db", "memory.db"])

    def test_crash_after_first_db_then_cleanup_then_retry(self) -> None:
        d = self.make_drill()
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-crash"],
                       extra_env={"EXP04_FAULT": "crash-after-first-db"})
        self.assertEqual(proc.returncode, 137, proc.stderr)
        self.assert_no_partial_target(d, "restore-crash")
        leftovers = staging_dirs(d)
        self.assertEqual(len(leftovers), 1, "中断后应留下可识别的临时目录")
        self.assertTrue((leftovers[0] / STAGING_MARKER).is_file())
        self.assertTrue((leftovers[0] / "memory.db").is_file())
        self.assertFalse((leftovers[0] / "aux.db").exists())
        self.assertTrue((d / LOCK_NAME).is_file(), "中断后应留下可识别锁文件")

        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        self.assertEqual(staging_dirs(d), [])
        self.assertFalse((d / LOCK_NAME).exists())

        retry = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-crash"])
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(sorted(p.name for p in (d / "restore-crash").iterdir()),
                         ["aux.db", "memory.db"])
        self.assertEqual(run_cli(["verify", "--drill-dir", str(d)]).returncode, 0)
        again = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(again.returncode, 0)
        self.assertIn("removed", json.loads(again.stdout))
        # 已发布的恢复目录不受 cleanup 影响；已有目标仍拒绝覆盖
        self.assertTrue((d / "restore-crash" / "memory.db").is_file())
        blocked = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-crash"])
        self.assertEqual(blocked.returncode, 4, blocked.stderr)

    def test_competing_restore_processes_only_one_wins(self) -> None:
        d = self.make_drill()
        env = dict(os.environ, EXP04_FAULT="slow-restore")
        cmd = [sys.executable, str(TOOL), "restore", "--drill-dir", str(d), "--to-dir", "restore-race"]
        procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
                 for _ in range(2)]
        results = []
        for p in procs:
            out, err = p.communicate(timeout=60)
            results.append((p.returncode, out, err))
        codes = sorted(r[0] for r in results)
        self.assertEqual(codes.count(0), 1, f"应恰有一个进程成功: {results}")
        self.assertIn(codes[1], (4, 19), f"失败方应为 TARGET_EXISTS(4) 或 TARGET_BUSY(19): {results}")
        self.assertEqual(sorted(p.name for p in (d / "restore-race").iterdir()),
                         ["aux.db", "memory.db"])
        self.assertEqual(staging_dirs(d), [])
        self.assertEqual(run_cli(["verify", "--drill-dir", str(d)]).returncode, 0)

    def test_second_restore_to_new_dir_keeps_existing_target(self) -> None:
        d = self.make_drill()
        first = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-a"])
        self.assertEqual(first.returncode, 0, first.stderr)
        before = {p.name: rd.sha256_file(p) for p in (d / "restore-a").iterdir()}
        second = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-b"])
        self.assertEqual(second.returncode, 0, second.stderr)
        after = {p.name: rd.sha256_file(p) for p in (d / "restore-a").iterdir()}
        self.assertEqual(before, after)
        self.assertEqual(sorted(p.name for p in (d / "restore-b").iterdir()), ["aux.db", "memory.db"])
        third = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-a"])
        self.assertEqual(third.returncode, 4, third.stderr)
        self.assertEqual(before, {p.name: rd.sha256_file(p) for p in (d / "restore-a").iterdir()})

    def test_cleanup_never_deletes_foreign_entries(self) -> None:
        d = self.make_drill()
        fake = d / (STAGING_PREFIX + "foreign")
        fake.mkdir()
        (fake / "keep.txt").write_text("not ours", encoding="utf-8")
        wrong_marker = d / (STAGING_PREFIX + "other-drill")
        wrong_marker.mkdir()
        (wrong_marker / STAGING_MARKER).write_text(
            json.dumps({"tool": "restore_drill.py", "drill_id": "drill-someone-else"}),
            encoding="utf-8",
        )
        notes = d / "notes.txt"
        notes.write_text("user file", encoding="utf-8")
        proc = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["removed"], [])
        self.assertTrue((fake / "keep.txt").is_file())
        self.assertTrue(wrong_marker.is_dir())
        self.assertTrue(notes.is_file())
        self.assertIn(fake.name, [p.name for p in d.iterdir()])


class ManifestValidationTests(_FixBase):
    def _expect_verify_code(self, mutate, code: int, token: str) -> Path:
        d = self.make_drill()
        copy = self.copy_drill(d, f"drill-bad-{code}-{token.lower()}")
        self.edit_manifest(copy, mutate)
        proc = run_cli(["verify", "--drill-dir", str(copy)])
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        self.assertIn(token, proc.stderr + proc.stdout)
        return copy

    def test_manifest_corrupt_json(self) -> None:
        d = self.make_drill()
        copy = self.copy_drill(d, "drill-corrupt-json")
        (copy / "manifest.json").write_text("{ not valid json", encoding="utf-8")
        proc = run_cli(["verify", "--drill-dir", str(copy)])
        self.assertEqual(proc.returncode, 8, proc.stderr)
        self.assertIn("MANIFEST_CORRUPT", proc.stderr)

    def test_manifest_missing_field(self) -> None:
        self._expect_verify_code(lambda m: m.pop("tool"), 9, "MANIFEST_FIELD_MISSING")

    def test_manifest_type_error(self) -> None:
        self._expect_verify_code(
            lambda m: m["databases"]["memory"]["snapshot"].__setitem__("logical_total_rows", "many"),
            10, "MANIFEST_TYPE_ERROR",
        )

    def test_manifest_version_unsupported(self) -> None:
        copy = self._expect_verify_code(
            lambda m: m.__setitem__("manifest_version", 2), 11, "MANIFEST_VERSION_UNSUPPORTED")
        proc = run_cli(["restore", "--drill-dir", str(copy), "--to-dir", "restore-v2"])
        self.assertEqual(proc.returncode, 11, proc.stderr)
        self.assertFalse(os.path.lexists(copy / "restore-v2"))

    def test_manifest_version_missing_is_not_confused_with_db_version(self) -> None:
        self._expect_verify_code(
            lambda m: m.pop("manifest_version"), 11, "MANIFEST_VERSION_UNSUPPORTED")

    def test_tool_mismatch(self) -> None:
        self._expect_verify_code(
            lambda m: m["tool"].__setitem__("name", "someone-elses-tool.py"), 12, "TOOL_MISMATCH")

    def test_synthetic_flag_invalid(self) -> None:
        self._expect_verify_code(
            lambda m: m.__setitem__("synthetic_data_only", False), 13, "SYNTHETIC_FLAG_INVALID")

    def test_synthetic_db_flag_invalid(self) -> None:
        self._expect_verify_code(
            lambda m: m["databases"]["aux"].__setitem__("synthetic", False), 13,
            "SYNTHETIC_FLAG_INVALID")

    def test_drill_identity_invalid(self) -> None:
        self._expect_verify_code(
            lambda m: m.__setitem__("drill_id", "not-a-valid-drill-id"), 14,
            "DRILL_IDENTITY_INVALID")

    def test_database_set_invalid(self) -> None:
        self._expect_verify_code(lambda m: m["databases"].pop("aux"), 15, "DATABASE_SET_INVALID")

    def test_structure_invalid_missing_restore_dir(self) -> None:
        d = self.make_drill()
        copy = self.copy_drill(d, "drill-struct")
        shutil.rmtree(copy / "restore")
        proc = run_cli(["verify", "--drill-dir", str(copy)])
        self.assertEqual(proc.returncode, 16, proc.stdout + proc.stderr)
        self.assertIn("STRUCTURE_INVALID", proc.stderr + proc.stdout)

    def test_manifest_path_escape_rejected(self) -> None:
        outside = self.root / "outside.db"
        outside.write_bytes(b"not to be connected")
        copy = self._expect_verify_code(
            lambda m: m["databases"]["memory"]["snapshot"].__setitem__("file", "../outside.db"),
            3, "PATH_OUTSIDE_DRILL")
        proc = run_cli(["restore", "--drill-dir", str(copy), "--to-dir", "restore-abs"])
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertFalse(os.path.lexists(copy / "restore-abs"))

    def test_manifest_absolute_path_rejected(self) -> None:
        outside = self.root / "outside2.db"
        outside.write_bytes(b"not to be connected")
        copy = self._expect_verify_code(
            lambda m: m["databases"]["memory"]["snapshot"].__setitem__("file", str(outside)),
            3, "PATH_OUTSIDE_DRILL")
        self.assertEqual(run_cli(["restore", "--drill-dir", str(copy), "--to-dir", "r2"]).returncode, 3)

    def test_symlink_snapshot_rejected(self) -> None:
        d = self.make_drill()
        copy = self.copy_drill(d, "drill-symlink")
        real = self.root / "real-memory.db"
        shutil.copy2(copy / "backups" / "memory.db", real)
        (copy / "backups" / "memory.db").unlink()
        (copy / "backups" / "memory.db").symlink_to(real)
        proc = run_cli(["verify", "--drill-dir", str(copy)])
        self.assertEqual(proc.returncode, 17, proc.stdout + proc.stderr)
        self.assertIn("SYMLINK_REJECTED", proc.stderr + proc.stdout)
        r = run_cli(["restore", "--drill-dir", str(copy), "--to-dir", "restore-link"])
        self.assertEqual(r.returncode, 17, r.stderr)
        self.assertFalse(os.path.lexists(copy / "restore-link"))

    def test_restore_target_name_cannot_be_hidden_or_nested(self) -> None:
        d = self.make_drill()
        for bad in (".restore-staging-x", "a/b", "..", "."):
            proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", bad])
            self.assertEqual(proc.returncode, 7, f"{bad}: {proc.stderr}")


class CrossDbTests(_FixBase):
    def test_concurrent_claiming_same_point_is_rejected(self) -> None:
        d = self.copy_drill(self.make_drill("concurrent"), "drill-concurrent-lie")
        self.edit_manifest(d, lambda m: m["cross_db"].__setitem__("same_point_in_time", True))
        proc = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)
        self.assertIn("CROSS_DB_INCONSISTENT", proc.stderr + proc.stdout)

    def test_quiesced_denying_same_point_is_rejected(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-quiesced-lie")
        self.edit_manifest(d, lambda m: m["cross_db"].__setitem__("same_point_in_time", False))
        proc = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)

    def test_quiesced_paused_seq_mismatch_is_rejected(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-paused-lie")

        def mutate(m: dict) -> None:
            m["cross_db"]["evidence"]["paused_seq"]["aux"] += 1

        self.edit_manifest(d, mutate)
        proc = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)

    def test_per_database_seq_mismatch_is_rejected(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-seq-lie")

        def mutate(m: dict) -> None:
            m["cross_db"]["per_database"]["memory"]["snapshot_max_write_seq"] += 1

        self.edit_manifest(d, mutate)
        proc = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)

    def test_seq_recomputed_from_actual_snapshot(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-seq-both")

        def mutate(m: dict) -> None:
            m["databases"]["memory"]["snapshot"]["max_write_seq"] += 5
            m["cross_db"]["per_database"]["memory"]["snapshot_max_write_seq"] += 5
            m["cross_db"]["evidence"]["paused_seq"]["memory"] += 5

        self.edit_manifest(d, mutate)
        proc = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)

    def test_stop_proof_incomplete_is_rejected(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-stop-lie")

        def mutate(m: dict) -> None:
            m["cross_db"]["stop_proof"]["all_writers_joined"] = False

        self.edit_manifest(d, mutate)
        proc = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)

    def test_different_seq_numbers_per_db_are_accepted(self) -> None:
        base = json.loads((self.make_drill("quiesced") / "manifest.json").read_text(encoding="utf-8"))
        base["databases"]["memory"]["snapshot"]["max_write_seq"] = 5
        base["databases"]["aux"]["snapshot"]["max_write_seq"] = 9
        base["databases"]["memory"]["write_activity"]["writer_committed_at_start"] = 5
        base["databases"]["memory"]["write_activity"]["writer_committed_at_finish"] = 5
        base["databases"]["memory"]["write_activity"]["writer_commits_during_backup"] = 0
        base["databases"]["aux"]["write_activity"]["writer_committed_at_start"] = 9
        base["databases"]["aux"]["write_activity"]["writer_committed_at_finish"] = 9
        base["databases"]["aux"]["write_activity"]["writer_commits_during_backup"] = 0
        base["cross_db"]["per_database"]["memory"]["snapshot_max_write_seq"] = 5
        base["cross_db"]["per_database"]["memory"]["writer_committed_at_start"] = 5
        base["cross_db"]["per_database"]["memory"]["writer_committed_at_finish"] = 5
        base["cross_db"]["per_database"]["memory"]["writer_commits_during_backup"] = 0
        base["cross_db"]["per_database"]["aux"]["snapshot_max_write_seq"] = 9
        base["cross_db"]["per_database"]["aux"]["writer_committed_at_start"] = 9
        base["cross_db"]["per_database"]["aux"]["writer_committed_at_finish"] = 9
        base["cross_db"]["per_database"]["aux"]["writer_commits_during_backup"] = 0
        # 两个独立库的序号不同（5 与 9）是合法的：按各自写入记录验证，不要求相等
        base["cross_db"]["evidence"]["paused_seq"] = {"memory": 5, "aux": 9}
        findings = rd.check_cross_db_claims(base, {"memory": 5, "aux": 9})
        self.assertEqual(findings, [])

    def test_writer_error_prevents_same_point_claim(self) -> None:
        proc = run_cli(["run", "--root", str(self.out), "--mode", "quiesced",
                        "--prewarm-ms", "30", "--write-interval-ms", "0.5"],
                       extra_env={"EXP04_FAULT": "writer-error"})
        self.assertEqual(proc.returncode, 6, proc.stdout + proc.stderr)
        d = sorted(self.out.glob("drill-*"), key=lambda p: p.stat().st_mtime_ns)[-1]
        m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertFalse(m["cross_db"]["same_point_in_time"])
        self.assertTrue(m["write_activity"]["writer_errors"])
        self.assertIn("WRITER_FAILED", m["failure_reasons"])
        self.assertEqual(m["result"], "fail")

    def test_join_timeout_prevents_same_point_claim(self) -> None:
        proc = run_cli(["run", "--root", str(self.out), "--mode", "quiesced",
                        "--prewarm-ms", "30", "--write-interval-ms", "0.5",
                        "--join-timeout-s", "0.3"],
                       extra_env={"EXP04_FAULT": "join-hang"})
        self.assertEqual(proc.returncode, 6, proc.stdout + proc.stderr)
        d = sorted(self.out.glob("drill-*"), key=lambda p: p.stat().st_mtime_ns)[-1]
        m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertFalse(m["cross_db"]["same_point_in_time"])
        self.assertFalse(m["write_activity"]["all_writers_joined"])
        self.assertTrue(m["write_activity"]["join_timeouts"])
        self.assertIn("STOP_PROOF_FAILED", m["failure_reasons"])
        self.assertEqual(m["result"], "fail")


if __name__ == "__main__":
    unittest.main(verbosity=2)
