# EXP-04-Fix02 整改记录

基线：EXP-04-Fix01 累计交付（`restore_drill.py` 1.1.0，本地提交
`3c33f911973f03c3bb8997ddbe1387110b050ad3`，基于主线基线 `e053e330fcfae5580cab304b16649bc54560533d`）。
本次只改 `experiments/exp04_restore_drill/`，保持标准库、合成数据库、完全离线；不增加生产数据库支持、
不扩展其他功能、不接入正式备份流程、不部署、不合并。

## 1. 逐条对照

| 要求 | Fix01 的问题 | Fix02 实现 | 落点（测试） |
|---|---|---|---|
| 1. Linux 下用 `fcntl.flock` 实现跨进程互斥 | 用 `O_CREAT\|O_EXCL` 的 `.restore.lock` 文件当锁，且释放时删除文件；cleanup 也能无锁删锁，无法阻止并发 | 新增 `_DrillMutex`：对演练目录本身（稳定 inode，永不删除/改名）加 `fcntl.flock(LOCK_EX\|LOCK_NB)`；失败即 `TARGET_BUSY`（19） | `MutexTests.test_restore_lock_contended_by_second_restore`、`test_two_simultaneous_restores_exactly_one_wins` |
| 1. restore 与 cleanup 共用稳定锁对象，删除锁文件不产生两个独立锁 | 锁就是文件，删掉即丢互斥 | `.restore.lock` 降级为持有者元数据（含 `kind=restore-lock`/token），互斥只靠目录 flock；restore 与 cleanup 都通过 `_DrillMutex(drill_dir)` 加同一把锁 | `test_concurrent_cleanup_during_restore_is_refused`、`test_killed_restore_then_cleanup_and_retry` |
| 1. 活跃恢复期间 cleanup 必须明确拒绝，不删临时目录或锁 | cleanup 无锁，会删掉活跃恢复的临时目录/锁 | `cleanup_leftovers` 先 `mutex.acquire("清理")`，失败抛 `TARGET_BUSY`（19），在加锁成功前不做任何删除 | `test_concurrent_cleanup_during_restore_is_refused`（hold 期间 cleanup 退出 19，临时目录/锁原样保留，恢复最终成功） |
| 1. 进程异常退出后允许安全清理并再次恢复 | 依赖文件锁存在性，强杀后语义与“锁文件冲突”混在一起 | 进程死亡内核自动释放 flock；遗留的临时目录 + 锁元数据由 cleanup 拿到锁后核对令牌清理，随后 restore 成功 | `test_killed_restore_then_cleanup_and_retry` |
| 1. 发布前重新检查整个临时目录中的数据库集合与完整性 | 只在每库恢复后各查一次，发布前不再复核 | 新增 `_verify_staging_before_publish`：目录身份（非符号链接、位于演练目录内）、标记与令牌属于本进程、条目恰为 `.staging.json` + `memory.db` + `aux.db`、每个库文件再次完整复验（摘要/行数/版本/schema_tag/完整性） | `PublishCheckTests.test_first_db_missing_before_publish_aborts`、`test_first_db_corrupted_before_publish_aborts` |
| 1. 临时目录意外消失时必须终止恢复，禁止自动重建后继续发布 | 发布直接 `os.rename(staging, target)`，staging 消失时报 `RESTORE_WRITE_FAILED` 且无明确语义 | 发布前复检先确认 staging 仍存在且是原目录；消失/被替换 → `STAGING_INVALID`（22），终止且不重建、不发布 | `test_staging_vanishes_before_publish_is_not_recreated`（退出 22；staging 数仍为 0；重试被 19 拦下，cleanup 后可恢复） |
| 2. 抽取 verify 与 restore 共用的快照及跨库一致性校验 | verify 与 restore 各写一套：restore 只看快照文件，不看跨库声明/result/写入线程 | 新增 `evaluate_restore_admission()`：快照逐库复验 + 从实际快照重算序号 + `check_cross_db_claims`；`verify_drill` 与 `restore_from_manifest` 都只通过它下结论 | `AdmissionTests.test_verify_and_restore_share_admission_findings` |
| 2. 拒绝失败清单、错误序号、矛盾停写证明、写入线程失败 | `restore` 对 `result=fail`、改过的序号、矛盾停写证明一律照常恢复 | `check_cross_db_claims` 增加：`result != pass`、`write_activity.writer_errors` 非空、`join_timeouts`/`all_writers_joined` 不完整、`stop_proof` 与 `write_activity` 互相矛盾；restore 准入发现任何 finding → `CROSS_DB_INCONSISTENT`（18） | `test_cross_db_seq_error_then_direct_restore_refused`、`test_stop_proof_contradiction_then_direct_restore_refused`、`test_claimed_writers_joined_but_write_activity_disagrees_refused`、`test_result_fail_manifest_direct_restore_refused`、`test_result_fail_concurrent_manifest_direct_restore_refused`、`test_join_timeout_fail_manifest_direct_restore_refused` |
| 2. 校验失败时不产生最终恢复目录 | 部分拒绝路径仍继续建目录 | 准入在 `_atomic_restore` 之前完成；任何拒绝返回/抛错都在创建目标之前，且连临时目录都不创建 | 各拒绝用例的 `assert_no_partial_target` |
| 2. 保留合法 concurrent 模式的恢复能力 | 有 | `same_point_in_time=false` 不是拒绝理由；恢复报告 `admission` 记录 `mode`/`same_point_in_time`/`recomputed_write_seq` | `NormalRestoreTests.test_normal_concurrent_snapshot_restore_succeeds` |
| 2. 不要求历史恢复目录必须存在，允许从完整有效备份重新恢复 | `load_manifest` 强制要求 `restore/` 子目录存在，删掉历史恢复目录后无法 restore | `load_manifest(require_restore_dir=False)` + `_validate_structure(require_restore_dir=False)`：restore 只要求 `source/`、`backups/` 完好（`restore/` 若存在仍拒绝符号链接）；verify 保持原要求（缺 `restore/` 报 16） | `test_restore_without_historical_restore_dir_succeeds`（verify 16 → restore 0） |
| 3. 校验标记、演练身份、恢复令牌和目录结构 | cleanup 只看 marker 的 tool/kind/drill_id，不核对令牌与目录内容，且 `shutil.rmtree` 递归删除 | `_staging_cleanup_blocker` 逐项校验：普通目录非符号链接、位于演练目录内、标记为普通文件且 JSON 合法、tool/kind/drill_id 匹配、token 为 32 位十六进制且与 `.restore.lock` 元数据的 token 一致、条目只能是 `.staging.json` 与各库 `.db` 的普通文件 | `CleanupScopeTests.test_marker_identity_or_token_mismatch_is_preserved`、`test_cleanup_never_deletes_foreign_entries`（Fix01，保持通过） |
| 3. 额外文件、未知子目录、符号链接、身份不匹配时保留现场并报告 | 只认 marker，目录里多出任何文件也会被递归删掉 | 任一条件不满足 → 整个临时目录保留，`skipped` 记录 `reason`（`unexpected-entries`/`symlink-in-staging`/`token-mismatch`/`not-created-by-this-tool`/`lock-missing-cannot-confirm-token` 等）；只要还有临时目录被保留，`.restore.lock` 也保留并记 `kept-because-staging-skipped` | `test_staging_with_extra_file_is_preserved_and_reported`、`test_staging_with_unknown_subdir_is_preserved_and_reported`、`test_staging_with_symlink_is_preserved_and_reported` |
| 3. 不得递归删除无法确认归属的内容 | 使用 `shutil.rmtree` | 清理改为对已逐项确认的普通文件逐个 `Path.unlink()` 再 `entry.rmdir()`，全程不再使用 `shutil.rmtree` 删用户目录 | 同上（额外文件/子目录/符号链接均保留原样） |
| 4. 强制新增回归测试（10 类场景） | 无 | 新增 `selftest_fix02_restore_drill.py` 21 项（见 ACCEPTANCE §G3） | 21 项全部通过 |
| 4. 保留原有 45 项测试 | 11 + 34 | 两个原有测试文件未改动，全量 66 项通过 | `evidence/fix02-full-after.log` |
| 4. 整改前失败证据、整改后完整日志、Ruff、累计补丁和 ZIP | 仅 Fix01 | `evidence/fix02-before.log`（Fix01 代码 + 新 21 项：17 failures + 2 errors，2 项原本通过）、`fix02-after.log`（新 21 项 OK）、`fix02-full-after.log`（66 项 OK）；Ruff 0.6.9 `All checks passed!`；累计补丁与 ZIP 随交付给出 | — |

## 2. 行为变化与兼容性

- `.restore.lock` 语义变化：Fix01 中它是互斥锁本体（`O_CREAT|O_EXCL`，释放时删除）；Fix02 中互斥由
  演练目录级 `fcntl.flock` 承担，它只是持有者元数据文件（`kind=restore-lock`）。遗留的 `.restore.lock`
  仍然使 `restore` 返回 `TARGET_BUSY`（提示先 cleanup），保证“中断后先清理再恢复”的既有流程不变。
- 失败（非强杀）时若临时目录已创建，锁元数据不再随 `finally` 删除，而是保留给 cleanup 核对令牌；
  未创建临时目录就失败时仍直接移除。Fix01 的 `test_disk_full_during_second_db_restore`、
  `test_crash_after_first_db_then_cleanup_then_retry` 等 45 项在未改动的情况下全部通过。
- 新增退出码 `STAGING_INVALID`（22）；其余 2–21 含义不变（19 `TARGET_BUSY` 扩展为含 flock 占用）。
- `verify_drill` 报告新增 `admission.passed`，且现在也会因 `result=fail` / 写入线程失败 / 停写证明
  与 `write_activity` 矛盾而返回 `CROSS_DB_INCONSISTENT`（18）；`concurrent` 正常清单不受影响。
- 工具版本 `1.1.0 → 1.2.0`；清单格式版本仍为 `manifest_version = 1`，清单字段未增删（完全向后兼容
  Fix01 生成的清单）。

## 3. cleanup 的保留原因码（`skipped[].reason`）

| reason | 含义 |
|---|---|
| `not-a-plain-directory` | 名字是 `.restore-staging-*` 但本身是符号链接或不是目录 |
| `outside-drill` | 父目录 realpath 不是演练目录 |
| `marker-missing` | 缺少 `.staging.json` 或它不是普通文件 |
| `marker-corrupt` | 标记不是合法 JSON |
| `not-created-by-this-tool` | 标记字段不符（tool/kind/drill_id/target_dir 或 token 格式） |
| `lock-missing-cannot-confirm-token` | 没有可核对的 `.restore.lock` 元数据 |
| `token-mismatch` | 标记里的恢复令牌与锁元数据的令牌不一致 |
| `staging-empty` | 临时目录为空（不含标记） |
| `symlink-in-staging` | 临时目录内出现符号链接 |
| `unexpected-entries` | 临时目录内出现额外文件、未知子目录或非普通文件 |
| `lock-not-plain-file` / `lock-corrupt` / `lock-not-created-by-this-tool` | `.restore.lock` 本身的归属问题 |
| `kept-because-staging-skipped` | 有临时目录被保留现场，锁元数据一并保留 |

## 4. 未做（保持边界）

- 未接入生产、未访问真实库、未部署、未合并、未开 PR；未增加生产数据库支持、未扩展其他功能。
- 互斥依赖 Linux/POSIX `fcntl.flock`；非 POSIX 平台没有降级为不安全的文件锁，而是明确拒绝 restore/cleanup。
- 与非协作进程（不使用本工具目录 flock 的进程）在检查与 `os.rename` 之间创建同名空目录的极端竞态
  仍未用 `renameat2(RENAME_NOREPLACE)` 处理，属未验证项。
- 故障注入开关 `EXP04_FAULT` 仍留在代码路径中（仅测试设置）。
