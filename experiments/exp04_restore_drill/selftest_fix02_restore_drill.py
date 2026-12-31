#!/usr/bin/env python3
"""EXP-04-Fix02 回归：恢复/清理互斥、统一恢复准入校验、收紧的 cleanup 删除范围。

运行（仓库根目录）：
    python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_*.py" -v

只使用标准库与合成数据；进程级故障通过环境变量 EXP04_FAULT 注入（仅测试用）：
    crash-after-first-db            第一库恢复并复验后立即 os._exit(137)
    slow-restore                    进入临时目录后停 0.4s
    hold-after-first-db             第一库恢复完成后停 1.2s（供并发 cleanup 竞争）
    vanish-staging-before-publish   发布前整个临时目录消失
    remove-first-db-before-publish  发布前第一库文件消失
    corrupt-first-db-before-publish 发布前第一库文件被改写
    writer-error                    写入线程抛异常
    join-hang                       写入线程忽略停写信号，触发 join 超时
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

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


def spawn_cli(args: list[str], extra_env: dict | None = None) -> subprocess.Popen:
    env = dict(os.environ)
    env.pop("EXP04_FAULT", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.Popen(
        [sys.executable, str(TOOL), *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    )


def staging_dirs(drill_dir: Path) -> list[Path]:
    return sorted(p for p in drill_dir.iterdir() if p.name.startswith(STAGING_PREFIX))


def wait_for_staging(drill_dir: Path, timeout: float = 8.0) -> Path:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = staging_dirs(drill_dir)
        if found and (found[0] / STAGING_MARKER).is_file():
            return found[0]
        time.sleep(0.02)
    raise AssertionError(f"等待临时恢复目录超时: {drill_dir}")


class _Fix02Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="exp04-fix02-")
        self.root = Path(self._tmp.name)
        self.out = self.root / "out"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_drill(self, mode: str = "quiesced", extra: dict | None = None) -> Path:
        proc = run_cli(["run", "--root", str(self.out), "--mode", mode,
                        "--prewarm-ms", "30", "--write-interval-ms", "0.5"], extra_env=extra)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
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


class MutexTests(_Fix02Base):
    def test_concurrent_cleanup_during_restore_is_refused(self) -> None:
        d = self.make_drill()
        proc = spawn_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-hold"],
                         extra_env={"EXP04_FAULT": "hold-after-first-db"})
        try:
            stage = wait_for_staging(d)
            self.assertTrue((stage / "memory.db").is_file(), "第一库应已在临时目录恢复完成")
            self.assertTrue((d / LOCK_NAME).is_file())
            clean = run_cli(["cleanup", "--drill-dir", str(d)])
            self.assertEqual(clean.returncode, 19, clean.stdout + clean.stderr)
            self.assertIn("TARGET_BUSY", clean.stderr)
            # 活跃恢复期间 cleanup 不得删除临时目录或锁
            self.assertTrue(stage.is_dir(), "临时恢复目录不应被 cleanup 删除")
            self.assertTrue((stage / "memory.db").is_file())
            self.assertTrue((stage / STAGING_MARKER).is_file())
            self.assertTrue((d / LOCK_NAME).is_file(), "锁文件不应被 cleanup 删除")
            self.assertFalse(os.path.lexists(d / "restore-hold"))
        finally:
            out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, out + err)
        self.assertEqual(sorted(p.name for p in (d / "restore-hold").iterdir()),
                         ["aux.db", "memory.db"])
        self.assertEqual(staging_dirs(d), [])
        self.assertEqual(run_cli(["verify", "--drill-dir", str(d)]).returncode, 0)

    def test_restore_lock_contended_by_second_restore(self) -> None:
        d = self.make_drill()
        first = spawn_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-one"],
                          extra_env={"EXP04_FAULT": "hold-after-first-db"})
        try:
            wait_for_staging(d)
            second = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-two"])
            self.assertEqual(second.returncode, 19, second.stdout + second.stderr)
            self.assertIn("TARGET_BUSY", second.stderr)
            self.assertFalse(os.path.lexists(d / "restore-two"))
        finally:
            out, err = first.communicate(timeout=60)
        self.assertEqual(first.returncode, 0, out + err)
        self.assertEqual(sorted(p.name for p in (d / "restore-one").iterdir()),
                         ["aux.db", "memory.db"])
        self.assertEqual(staging_dirs(d), [])

    def test_killed_restore_then_cleanup_and_retry(self) -> None:
        d = self.make_drill()
        killed = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-kill"],
                         extra_env={"EXP04_FAULT": "crash-after-first-db"})
        self.assertEqual(killed.returncode, 137, killed.stderr)
        self.assert_no_partial_target(d, "restore-kill")
        stages = staging_dirs(d)
        self.assertEqual(len(stages), 1)
        self.assertTrue((d / LOCK_NAME).is_file())
        # 被强杀后内核已释放 flock：cleanup 可以拿到同一把锁并清理
        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        report = json.loads(clean.stdout)
        self.assertEqual(report["skipped"], [])
        self.assertIn(stages[0].name, report["removed"])
        self.assertIn(LOCK_NAME, report["removed"])
        self.assertEqual(staging_dirs(d), [])
        self.assertFalse((d / LOCK_NAME).exists())
        retry = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-kill"])
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(sorted(p.name for p in (d / "restore-kill").iterdir()),
                         ["aux.db", "memory.db"])
        self.assertEqual(run_cli(["verify", "--drill-dir", str(d)]).returncode, 0)

    def test_two_simultaneous_restores_exactly_one_wins(self) -> None:
        d = self.make_drill()
        env = {"EXP04_FAULT": "slow-restore"}
        procs = [spawn_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-both"], env)
                 for _ in range(2)]
        results = []
        for p in procs:
            out, err = p.communicate(timeout=60)
            results.append((p.returncode, out, err))
        codes = sorted(r[0] for r in results)
        self.assertEqual(codes.count(0), 1, f"应恰有一个成功: {results}")
        self.assertIn(codes[1], (4, 19), f"失败方应为 TARGET_EXISTS(4) 或 TARGET_BUSY(19): {results}")
        self.assertEqual(sorted(p.name for p in (d / "restore-both").iterdir()),
                         ["aux.db", "memory.db"])
        self.assertEqual(staging_dirs(d), [])


class PublishCheckTests(_Fix02Base):
    def test_first_db_missing_before_publish_aborts(self) -> None:
        d = self.make_drill()
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-lost"],
                       extra_env={"EXP04_FAULT": "remove-first-db-before-publish"})
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("STAGING_INVALID", proc.stderr)
        self.assert_no_partial_target(d, "restore-lost")
        stages = staging_dirs(d)
        self.assertEqual(len(stages), 1)
        self.assertFalse((stages[0] / "memory.db").exists())
        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        self.assertEqual(staging_dirs(d), [])
        retry = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-lost"])
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(sorted(p.name for p in (d / "restore-lost").iterdir()),
                         ["aux.db", "memory.db"])

    def test_first_db_corrupted_before_publish_aborts(self) -> None:
        d = self.make_drill()
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-badpub"],
                       extra_env={"EXP04_FAULT": "corrupt-first-db-before-publish"})
        self.assertEqual(proc.returncode, 6, proc.stdout + proc.stderr)
        self.assertIn("VERIFY_FAILED", proc.stderr)
        self.assert_no_partial_target(d, "restore-badpub")
        stages = staging_dirs(d)
        self.assertEqual(len(stages), 1)
        self.assertTrue((stages[0] / "memory.db").is_file())

    def test_staging_vanishes_before_publish_is_not_recreated(self) -> None:
        d = self.make_drill()
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-vanish"],
                       extra_env={"EXP04_FAULT": "vanish-staging-before-publish"})
        self.assertEqual(proc.returncode, 22, proc.stdout + proc.stderr)
        self.assertIn("STAGING_INVALID", proc.stderr)
        self.assertIn("不重建", proc.stderr)
        self.assert_no_partial_target(d, "restore-vanish")
        self.assertEqual(staging_dirs(d), [], "临时目录消失后不得自动重建")
        # 锁元数据仍在 → 直接重试被拒，cleanup 后可恢复
        blocked = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-vanish"])
        self.assertEqual(blocked.returncode, 19, blocked.stderr)
        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        self.assertEqual(json.loads(clean.stdout)["removed"], [LOCK_NAME])
        retry = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-vanish"])
        self.assertEqual(retry.returncode, 0, retry.stderr)


class AdmissionTests(_Fix02Base):
    def test_cross_db_seq_error_then_direct_restore_refused(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-f2-seq")

        def mutate(m: dict) -> None:
            m["cross_db"]["per_database"]["aux"]["snapshot_max_write_seq"] += 1

        self.edit_manifest(d, mutate)
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-seq"])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)
        self.assertIn("CROSS_DB_INCONSISTENT", proc.stderr)
        self.assert_no_partial_target(d, "restore-seq")

    def test_stop_proof_contradiction_then_direct_restore_refused(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-f2-stop")

        def mutate(m: dict) -> None:
            m["cross_db"]["stop_proof"]["all_writers_joined"] = False

        self.edit_manifest(d, mutate)
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-stop"])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)
        self.assertIn("CROSS_DB_INCONSISTENT", proc.stderr)
        self.assert_no_partial_target(d, "restore-stop")

    def test_claimed_writers_joined_but_write_activity_disagrees_refused(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-f2-contra")

        def mutate(m: dict) -> None:
            m["write_activity"]["all_writers_joined"] = False

        self.edit_manifest(d, mutate)
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-contra"])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)
        self.assert_no_partial_target(d, "restore-contra")

    def test_result_fail_manifest_direct_restore_refused(self) -> None:
        proc_run = run_cli(["run", "--root", str(self.out), "--mode", "quiesced",
                            "--prewarm-ms", "30", "--write-interval-ms", "0.5"],
                           extra_env={"EXP04_FAULT": "writer-error"})
        self.assertEqual(proc_run.returncode, 6, proc_run.stdout + proc_run.stderr)
        d = sorted(self.out.glob("drill-*"), key=lambda p: p.stat().st_mtime_ns)[-1]
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["result"], "fail")
        self.assertIn("WRITER_FAILED", manifest["failure_reasons"])
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-fail"])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)
        self.assertIn("CROSS_DB_INCONSISTENT", proc.stderr)
        self.assert_no_partial_target(d, "restore-fail")

    def test_result_fail_concurrent_manifest_direct_restore_refused(self) -> None:
        proc_run = run_cli(["run", "--root", str(self.out), "--mode", "concurrent",
                            "--prewarm-ms", "30", "--write-interval-ms", "0.5"],
                           extra_env={"EXP04_FAULT": "writer-error"})
        self.assertEqual(proc_run.returncode, 6, proc_run.stdout + proc_run.stderr)
        d = sorted(self.out.glob("drill-*"), key=lambda p: p.stat().st_mtime_ns)[-1]
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["result"], "fail")
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-cfail"])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)
        self.assert_no_partial_target(d, "restore-cfail")

    def test_join_timeout_fail_manifest_direct_restore_refused(self) -> None:
        proc_run = run_cli(["run", "--root", str(self.out), "--mode", "quiesced",
                            "--prewarm-ms", "30", "--write-interval-ms", "0.5",
                            "--join-timeout-s", "0.3"],
                           extra_env={"EXP04_FAULT": "join-hang"})
        self.assertEqual(proc_run.returncode, 6, proc_run.stdout + proc_run.stderr)
        d = sorted(self.out.glob("drill-*"), key=lambda p: p.stat().st_mtime_ns)[-1]
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-hang"])
        self.assertEqual(proc.returncode, 18, proc.stdout + proc.stderr)
        self.assert_no_partial_target(d, "restore-hang")

    def test_restore_without_historical_restore_dir_succeeds(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-f2-nohist")
        shutil.rmtree(d / "restore")
        verify_proc = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(verify_proc.returncode, 16, verify_proc.stdout + verify_proc.stderr)
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-nohist"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(sorted(p.name for p in (d / "restore-nohist").iterdir()),
                         ["aux.db", "memory.db"])
        report = json.loads(proc.stdout)
        self.assertTrue(report["published"])
        self.assertEqual(report["admission"]["mode"], "quiesced")

    def test_verify_and_restore_share_admission_findings(self) -> None:
        d = self.copy_drill(self.make_drill("quiesced"), "drill-f2-share")

        def mutate(m: dict) -> None:
            m["databases"]["memory"]["snapshot"]["max_write_seq"] += 3
            m["cross_db"]["per_database"]["memory"]["snapshot_max_write_seq"] += 3

        self.edit_manifest(d, mutate)
        verified = run_cli(["verify", "--drill-dir", str(d)])
        self.assertEqual(verified.returncode, 18, verified.stdout + verified.stderr)
        findings = json.loads(verified.stdout)["cross_db"]["findings"]
        self.assertTrue(findings)
        self.assertTrue(any("snapshot_max_write_seq" in item for item in findings))
        restored = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-share"])
        self.assertEqual(restored.returncode, 18, restored.stderr)
        self.assertIn("snapshot_max_write_seq", restored.stderr)
        self.assertIn("恢复准入校验未通过", restored.stderr)
        self.assert_no_partial_target(d, "restore-share")


class CleanupScopeTests(_Fix02Base):
    def _crash_restore(self, d: Path, to_dir: str) -> Path:
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", to_dir],
                       extra_env={"EXP04_FAULT": "crash-after-first-db"})
        self.assertEqual(proc.returncode, 137, proc.stderr)
        stages = staging_dirs(d)
        self.assertEqual(len(stages), 1)
        return stages[0]

    def _assert_foreign_lock_kept(self, field: str) -> None:
        d = self.make_drill()
        stage = self._crash_restore(d, "restore-test")
        lock = d / LOCK_NAME
        original = lock.read_bytes()
        data = json.loads(original)
        data[field] = "unrelated"
        lock.write_text(json.dumps(data), encoding="utf-8")
        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        report = json.loads(clean.stdout)
        self.assertEqual(report["removed"], [])
        self.assertEqual({x["name"] for x in report["skipped"]}, {stage.name, LOCK_NAME})
        self.assertTrue((stage / "memory.db").is_file())
        self.assertEqual(json.loads(lock.read_bytes()), data)
        lock.write_bytes(original)
        self.assertEqual(run_cli(["cleanup", "--drill-dir", str(d)]).returncode, 0)
        self.assertFalse(stage.exists())
        self.assertFalse(lock.exists())

    def test_wrong_lock_kind_preserves_stage(self) -> None:
        self._assert_foreign_lock_kept("kind")

    def test_wrong_lock_target_preserves_stage(self) -> None:
        self._assert_foreign_lock_kept("to_dir")

    def test_staging_with_extra_file_is_preserved_and_reported(self) -> None:
        d = self.make_drill()
        stage = self._crash_restore(d, "restore-extra")
        (stage / "notes.txt").write_text("not ours", encoding="utf-8")
        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        report = json.loads(clean.stdout)
        self.assertEqual(report["removed"], [])
        reasons = {item["name"]: item["reason"] for item in report["skipped"]}
        self.assertEqual(reasons.get(stage.name), "unexpected-entries")
        self.assertEqual(reasons.get(LOCK_NAME), "kept-because-staging-skipped")
        self.assertTrue((stage / "notes.txt").is_file())
        self.assertTrue((stage / "memory.db").is_file())
        self.assertTrue((d / LOCK_NAME).is_file())
        # 人工移除无关文件后，cleanup 才能确认归属并清理，随后可重新恢复
        (stage / "notes.txt").unlink()
        clean2 = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean2.returncode, 0, clean2.stderr)
        report2 = json.loads(clean2.stdout)
        self.assertIn(stage.name, report2["removed"])
        self.assertIn(LOCK_NAME, report2["removed"])
        retry = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-extra"])
        self.assertEqual(retry.returncode, 0, retry.stderr)

    def test_staging_with_unknown_subdir_is_preserved_and_reported(self) -> None:
        d = self.make_drill()
        stage = self._crash_restore(d, "restore-subdir")
        (stage / "unknown").mkdir()
        (stage / "unknown" / "keep.txt").write_text("keep", encoding="utf-8")
        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        report = json.loads(clean.stdout)
        self.assertEqual(report["removed"], [])
        reasons = {item["name"]: item["reason"] for item in report["skipped"]}
        self.assertEqual(reasons.get(stage.name), "unexpected-entries")
        self.assertTrue((stage / "unknown" / "keep.txt").is_file())

    def test_staging_with_symlink_is_preserved_and_reported(self) -> None:
        d = self.make_drill()
        stage = self._crash_restore(d, "restore-link")
        outside = self.root / "outside.txt"
        outside.write_text("outside", encoding="utf-8")
        (stage / "link.txt").symlink_to(outside)
        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        report = json.loads(clean.stdout)
        self.assertEqual(report["removed"], [])
        reasons = {item["name"]: item["reason"] for item in report["skipped"]}
        self.assertEqual(reasons.get(stage.name), "symlink-in-staging")
        self.assertTrue((stage / "link.txt").is_symlink())
        self.assertTrue(outside.is_file())

    def test_marker_identity_or_token_mismatch_is_preserved(self) -> None:
        d = self.make_drill()
        stage = self._crash_restore(d, "restore-ident")
        marker = json.loads((stage / STAGING_MARKER).read_text(encoding="utf-8"))

        wrong_id = d / (STAGING_PREFIX + "wrongid")
        wrong_id.mkdir()
        (wrong_id / STAGING_MARKER).write_text(
            json.dumps({**marker, "drill_id": "drill-20000101t000000z-deadbeef"}), encoding="utf-8")
        wrong_token = d / (STAGING_PREFIX + "wrongtok")
        wrong_token.mkdir()
        (wrong_token / STAGING_MARKER).write_text(
            json.dumps({**marker, "token": "0" * 32}), encoding="utf-8")

        clean = run_cli(["cleanup", "--drill-dir", str(d)])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        report = json.loads(clean.stdout)
        reasons = {item["name"]: item["reason"] for item in report["skipped"]}
        self.assertEqual(reasons.get(wrong_id.name), "not-created-by-this-tool")
        self.assertEqual(reasons.get(wrong_token.name), "token-mismatch")
        self.assertEqual(report["removed"], [stage.name])
        self.assertTrue(wrong_id.is_dir())
        self.assertTrue(wrong_token.is_dir())
        # 有临时目录被保留现场 → 锁元数据也保留
        self.assertTrue((d / LOCK_NAME).is_file())
        self.assertEqual(reasons.get(LOCK_NAME), "kept-because-staging-skipped")


class NormalRestoreTests(_Fix02Base):
    def test_normal_concurrent_snapshot_restore_succeeds(self) -> None:
        d = self.make_drill("concurrent")
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertFalse(manifest["cross_db"]["same_point_in_time"])
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-conc"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["passed"])
        self.assertTrue(report["published"])
        self.assertEqual(report["admission"]["mode"], "concurrent")
        self.assertFalse(report["admission"]["same_point_in_time"])
        for db in rd.DB_ORDER:
            restored = d / "restore-conc" / f"{db}.db"
            self.assertEqual(rd.sha256_file(restored),
                             manifest["databases"][db]["snapshot"]["file_sha256"])
        self.assertEqual(run_cli(["verify", "--drill-dir", str(d)]).returncode, 0)
        self.assertEqual(staging_dirs(d), [])
        self.assertFalse((d / LOCK_NAME).exists())

    def test_normal_quiesced_snapshot_restore_succeeds(self) -> None:
        d = self.make_drill("quiesced")
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["cross_db"]["same_point_in_time"])
        proc = run_cli(["restore", "--drill-dir", str(d), "--to-dir", "restore-quiesced"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["published"])
        self.assertEqual(report["admission"]["mode"], "quiesced")
        self.assertTrue(report["admission"]["same_point_in_time"])
        for db in rd.DB_ORDER:
            restored = d / "restore-quiesced" / f"{db}.db"
            self.assertEqual(rd.sha256_file(restored),
                             manifest["databases"][db]["snapshot"]["file_sha256"])
        self.assertEqual(run_cli(["verify", "--drill-dir", str(d)]).returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
