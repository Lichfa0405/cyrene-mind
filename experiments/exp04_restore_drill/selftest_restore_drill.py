#!/usr/bin/env python3
"""EXP-04 演练程序的正反例（标准库 unittest）。

运行：
    python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_*.py" -v
文件名刻意用 selftest_ 前缀，避免被仓库默认的 pytest 收集规则误收。
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import restore_drill as rd  # noqa: E402


class _TempRoot(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="exp04-selftest-")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @staticmethod
    def _run_cli(argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rd.main(argv)
        return code, out.getvalue(), err.getvalue()


class ConcurrentDrillTests(_TempRoot):
    def test_concurrent_snapshot_is_marked_not_same_point_and_restore_verifies(self) -> None:
        manifest = rd.run_drill(self.root, mode="concurrent", writers=1,
                                write_interval_ms=0.5, prewarm_ms=80.0)
        self.assertEqual(manifest["result"], "pass")
        drill_dir = Path(manifest["drill_dir"])

        for db in rd.DB_ORDER:
            entry = manifest["databases"][db]
            snap = entry["snapshot"]
            self.assertTrue(snap["verification"]["passed"], snap["verification"])
            self.assertEqual(snap["integrity_check"], "ok")
            self.assertTrue(entry["restore"]["verification"]["passed"])
            # 记录项齐全：库版本、逻辑行数、文件摘要、创建时间、校验结果
            self.assertEqual(entry["user_version"], rd.USER_VERSION)
            self.assertEqual(entry["schema_tag"], rd.SCHEMA_TAG)
            self.assertEqual(len(snap["file_sha256"]), 64)
            self.assertIn("created_at_utc", snap)
            self.assertGreater(snap["logical_total_rows"], 0)
            self.assertTrue(snap["verification"]["checks"]["file_sha256_match"])
            self.assertTrue(entry["restore"]["verification"]["checks"]["logical_digest_match"])
            # 合成基线 + 并发写入，行数应多于基线
            baseline = sum(rd._SCHEMAS[db]["baseline"].values())
            self.assertGreater(snap["logical_total_rows"], baseline)

        # 并发写期间取快照：跨库不是同一时点
        self.assertFalse(manifest["cross_db"]["same_point_in_time"])
        self.assertIn("evidence", manifest["cross_db"])
        for db in rd.DB_ORDER:
            self.assertGreater(manifest["write_summary"][db]["commits"], 0)

        # manifest 落盘且只读复验通过
        on_disk = json.loads((drill_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["drill_id"], manifest["drill_id"])
        self.assertTrue(rd.verify_drill(drill_dir)["passed"])


class QuiescedDrillTests(_TempRoot):
    def test_quiesced_snapshot_is_same_point_and_matches_source(self) -> None:
        manifest = rd.run_drill(self.root, mode="quiesced", writers=2,
                                write_interval_ms=0.5, prewarm_ms=60.0)
        self.assertEqual(manifest["result"], "pass")
        self.assertTrue(manifest["cross_db"]["same_point_in_time"])
        self.assertTrue(manifest["cross_db"]["evidence"]["snapshot_max_seq_equals_paused"])
        self.assertTrue(manifest["cross_db"]["evidence"]["no_writes_committed_during_snapshots"])
        for db in rd.DB_ORDER:
            snap = manifest["databases"][db]["snapshot"]
            self.assertTrue(snap["source_at_quiesce_matches"])
            self.assertEqual(snap["max_write_seq"], manifest["cross_db"]["evidence"]["paused_seq"][db])
            self.assertEqual(
                snap["logical_digest"],
                snap["source_at_quiesce_logical_digest"],
            )
        self.assertTrue(rd.verify_drill(Path(manifest["drill_dir"]))["passed"])


class NegativeTests(_TempRoot):
    def _passed_drill(self) -> Path:
        manifest = rd.run_drill(self.root, mode="quiesced", prewarm_ms=40.0, write_interval_ms=0.5)
        return Path(manifest["drill_dir"])

    def _copy_drill(self, src: Path, name: str) -> Path:
        dst = self.root / name
        shutil.copytree(src, dst)
        return dst

    def test_refuse_overwriting_existing_drill_dir(self) -> None:
        existing = self.root / "drill-taken"
        existing.mkdir()
        sentinel = existing / "keep.txt"
        sentinel.write_text("do not overwrite", encoding="utf-8")
        with self.assertRaises(rd.DrillError) as ctx:
            rd.new_drill_dir(self.root, "drill-taken")
        self.assertEqual(ctx.exception.code, "OVERWRITE_REFUSED")
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "do not overwrite")

    def test_refuse_restoring_over_existing_target(self) -> None:
        drill_dir = self._passed_drill()
        ok = rd.restore_from_manifest(drill_dir, "restore-manual")
        self.assertTrue(ok["passed"])
        target = drill_dir / "restore-manual" / "memory.db"
        before = rd.sha256_file(target)

        with self.assertRaises(rd.DrillError) as ctx:
            rd.restore_from_manifest(drill_dir, "restore-manual")
        self.assertEqual(ctx.exception.code, "TARGET_EXISTS")
        self.assertEqual(rd.sha256_file(target), before)

        # 默认恢复目录在 run 时已被占用，同样拒绝
        with self.assertRaises(rd.DrillError) as ctx2:
            rd.restore_from_manifest(drill_dir, rd.RESTORE_REL)
        self.assertEqual(ctx2.exception.code, "TARGET_EXISTS")

    def test_cli_exit_code_when_restore_target_exists(self) -> None:
        drill_dir = self._passed_drill()
        code1, out1, _ = self._run_cli(["restore", "--drill-dir", str(drill_dir), "--to-dir", "restore-cli"])
        self.assertEqual(code1, 0, out1)
        code2, _, err2 = self._run_cli(["restore", "--drill-dir", str(drill_dir), "--to-dir", "restore-cli"])
        self.assertEqual(code2, rd.EXIT_CODES["TARGET_EXISTS"])
        self.assertIn("TARGET_EXISTS", err2)

    def test_refuse_path_outside_drill_dir(self) -> None:
        drill_dir = self._passed_drill()
        for bad in ("../escape.db", "/tmp/escape.db", "restore/../../escape", "~/escape.db", ""):
            with self.assertRaises(rd.DrillError) as ctx:
                rd.resolve_inside(drill_dir, bad)
            self.assertEqual(ctx.exception.code, "PATH_OUTSIDE_DRILL", bad)
        with self.assertRaises(rd.DrillError) as ctx:
            rd.restore_from_manifest(drill_dir, "../outside")
        self.assertEqual(ctx.exception.code, "PATH_OUTSIDE_DRILL")
        self.assertFalse((self.root / "outside").exists())

    def test_refuse_backup_target_overwrite(self) -> None:
        src = self.root / "src.db"
        rd.create_source_db(src, "memory", seed=7)
        dst = self.root / "existing-snapshot.db"
        dst.write_bytes(b"existing")
        with self.assertRaises(rd.DrillError) as ctx:
            rd.backup_database(src, dst)
        self.assertEqual(ctx.exception.code, "TARGET_EXISTS")
        self.assertEqual(dst.read_bytes(), b"existing")

    def test_tampered_snapshot_is_detected(self) -> None:
        drill_dir = self._copy_drill(self._passed_drill(), "drill-tampered")
        snap = drill_dir / "backups" / "memory.db"
        data = bytearray(snap.read_bytes())
        mid = len(data) // 2
        data[mid] ^= 0xFF
        snap.write_bytes(bytes(data))

        report = rd.verify_drill(drill_dir)
        self.assertFalse(report["passed"])
        self.assertFalse(report["databases"]["memory"]["snapshot"]["passed"])
        # 干净拷贝的 aux 仍应通过，证明失败定位到具体库
        self.assertTrue(report["databases"]["aux"]["snapshot"]["passed"])

        restored = rd.restore_from_manifest(drill_dir, "restore-tampered")
        self.assertFalse(restored["passed"])
        self.assertFalse(restored["databases"]["memory"]["passed"])
        self.assertTrue(restored["databases"]["aux"]["passed"])

    def test_corrupt_snapshot_fails_cleanly_without_partial_target(self) -> None:
        drill_dir = self._copy_drill(self._passed_drill(), "drill-corrupt")
        snap = drill_dir / "backups" / "memory.db"
        snap.write_bytes(b"this is definitely not a sqlite database")

        check = rd.verify_snapshot_file(snap, expected={
            "file_sha256": "0" * 64, "logical_digest": "sha256:" + "0" * 64,
            "logical_row_counts": {}, "logical_total_rows": 0,
            "user_version": 1, "schema_tag": rd.SCHEMA_TAG,
        })
        self.assertFalse(check["passed"])
        self.assertFalse(check["checks"]["readable_sqlite_file"])

        with self.assertRaises(rd.DrillError) as ctx:
            rd.restore_from_manifest(drill_dir, "restore-corrupt")
        self.assertEqual(ctx.exception.code, "SNAPSHOT_INVALID")
        self.assertFalse((drill_dir / "restore-corrupt" / "memory.db").exists())
        self.assertFalse(rd.verify_drill(drill_dir)["passed"])

    def test_bad_inputs_rejected(self) -> None:
        with self.assertRaises(rd.DrillError) as ctx:
            rd.run_drill(self.root, mode="whatever")
        self.assertEqual(ctx.exception.code, "BAD_INPUT")
        for bad_id in ("../evil", "drill-x/../y", "other-prefix", ""):
            with self.assertRaises(rd.DrillError) as ctx2:
                rd.new_drill_dir(self.root, bad_id)
            self.assertEqual(ctx2.exception.code, "BAD_INPUT", bad_id)

    def test_cli_verify_reports_failure_exit_code(self) -> None:
        drill_dir = self._copy_drill(self._passed_drill(), "drill-verify-bad")
        code_ok, _, _ = self._run_cli(["verify", "--drill-dir", str(drill_dir)])
        self.assertEqual(code_ok, 0)
        snap = drill_dir / "backups" / "aux.db"
        data = bytearray(snap.read_bytes())
        data[len(data) // 2] ^= 0x01
        snap.write_bytes(bytes(data))
        code_bad, out, _ = self._run_cli(["verify", "--drill-dir", str(drill_dir)])
        self.assertEqual(code_bad, rd.EXIT_CODES["VERIFY_FAILED"])
        self.assertFalse(json.loads(out)["passed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
