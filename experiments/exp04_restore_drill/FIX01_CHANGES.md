# EXP-04-Fix01 整改记录

基线：EXP-04 首次交付（`restore_drill.py` 1.0.0，本地提交 `bf128f587b280bb5a8aaa42e793bb58045da23c2`，
基于主线基线 `e053e330fcfae5580cab304b16649bc54560533d`）。本次只改 `experiments/exp04_restore_drill/`，
保持标准库、合成数据、完全离线；不重写项目、不接生产、不部署、不合并。

## 1. 逐条对照

| 要求 | 整改前问题 | 整改后实现 | 落点（测试） |
|---|---|---|---|
| 1. 恢复前预检全部快照、版本、摘要、完整性与目标状态 | 旧 `restore` 边恢复边校验：第一库写进最终目录后第二库缺失/损坏才失败，留下半套目录 | `precheck_restore` 一次预检两库（存在/可读/`integrity_check`/库版本/`schema_tag`/逻辑摘要/行数/文件 sha256）+ 目标存在即 `TARGET_EXISTS`，预检不过不创建任何东西 | `test_missing_first_db_*`、`test_missing_second_db_*`、`test_corrupt_second_db_*`、`test_valid_sqlite_but_content_modified_*`、`test_db_version_changed_*` |
| 1. 本次独占临时目录内完成全部恢复与复验 | 旧 `restore` 直接写最终目录 | `_atomic_restore`：持锁 → 新建 `.restore-staging-<hex>`（独占）+ 标记 `.staging.json` → 两库逐个 `restore_snapshot` 并 `verify_snapshot_file` 对照清单 | `test_disk_full_during_second_db_restore`、`test_crash_after_first_db_then_cleanup_then_retry` |
| 1. 全部通过后再发布完整恢复目录 | 无发布阶段，失败即半套 | 全部通过后 `os.rename(staging, target)` 整目录原子发布；发布后再移除标记 | 同上；`test_competing_restore_processes_only_one_wins` |
| 1. 任一库失败最终目录不得出现半套 | 失败后 `restore-x/memory.db` 残留 | 失败只留在 `.restore-staging-*`；最终目标不存在 | `assert_no_partial_target` 于各失败用例 |
| 1. 中断遗留可识别、可安全清理、可重新执行 | 无锁、无标记、无 cleanup | `.restore-staging-*` + `.staging.json`（工具/版本/kind/drill_id/pid/token）+ `.restore.lock`（同结构）；`cleanup` 只删带本工具标记且 drill_id 匹配的临时目录与锁，其它进入 `skipped` | `test_crash_after_first_db_then_cleanup_then_retry`、`test_cleanup_never_deletes_foreign_entries` |
| 1. 严禁删除非本次创建的文件，保留拒绝覆盖 | 无清理逻辑 | 不对已有目标做任何删除/覆盖；cleanup 仅 `shutil.rmtree` 自己标记的临时目录；锁只在 token 匹配时释放 | `test_cleanup_never_deletes_foreign_entries`、`test_second_restore_to_new_dir_keeps_existing_target` |
| 2. 校验工具名、清单版本、合成标识、演练身份、数据库集合、目录结构 | 清单无版本、无校验，随意读取 | `load_manifest` → `validate_manifest_shape` + `_validate_structure`：`tool.name/version`、`manifest_version`、`synthetic_data_only` + 每库 `synthetic`、`drill_id` 格式与目录一致性、数据库集合 `{memory, aux}`、`source|backups|restore` 子目录 | `ManifestValidationTests` 各用例 |
| 2. 严格检查路径、符号链接、目标文件 | 无清单路径校验；`realpath` 允许指向目录内的符号链接 | 清单 `snapshot.file/source_file/restore.file` 必须等于约定相对路径，绝对/`..`/`~` → `PATH_OUTSIDE_DRILL`；`resolve_inside` 先逐段拒绝符号链接（`SYMLINK_REJECTED`）；清单与目录/文件本身也拒绝符号链接 | `test_manifest_path_escape_rejected`、`test_manifest_absolute_path_rejected`、`test_symlink_snapshot_rejected`、`test_restore_target_name_cannot_be_hidden_or_nested` |
| 2. 不允许连接演练范围之外的数据库 | 可能按清单 `file` 打开任意路径 | 快照路径由 `DB_ORDER` 常量拼出（`backups/<db>.db`）并经 `resolve_inside` 校验，不信任清单字符串；越界清单在加载阶段即拒 | `test_manifest_path_escape_rejected`、`test_manifest_absolute_path_rejected`（restore 退出 3、目标未创建） |
| 2. 清单损坏/缺字段/错误类型/不支持版本给明确错误码 | 旧代码只捕获 JSON 解析异常（`BAD_INPUT`） | `MANIFEST_CORRUPT`/`MANIFEST_MISSING`(8)、`MANIFEST_FIELD_MISSING`(9)、`MANIFEST_TYPE_ERROR`(10)、`MANIFEST_VERSION_UNSUPPORTED`(11)、`TOOL_MISMATCH`(12)、`SYNTHETIC_FLAG_INVALID`(13)、`DRILL_IDENTITY_INVALID`(14)、`DATABASE_SET_INVALID`(15)、`STRUCTURE_INVALID`(16) | `test_manifest_corrupt_json`、`test_manifest_missing_field`、`test_manifest_type_error`、`test_manifest_version_unsupported`、`test_tool_mismatch`、`test_synthetic_flag_invalid`、`test_synthetic_db_flag_invalid`、`test_drill_identity_invalid`、`test_database_set_invalid`、`test_structure_invalid_missing_restore_dir` |
| 2. 区分库版本与清单格式版本 | 旧清单无 `manifest_version`，只有一个 `user_version` | 顶层 `manifest_version=1`（清单格式版本）；每库 `user_version` + `schema_tag`（库版本）；库版本不符按校验失败（6），清单版本不符报 11 | `test_manifest_version_unsupported`、`test_manifest_version_missing_is_not_confused_with_db_version`、`test_db_version_changed_in_snapshot_is_detected` |
| 3. 从实际快照重新取得写入序号交叉核对 | 旧 `verify` 只按清单值对比文件，不重读序号，不校验跨库声明 | `verify_drill` 用 `max_write_seq(实际快照)` 重算每库序号，`check_cross_db_claims` 对照清单 `snapshot.max_write_seq`、`cross_db.per_database`、写入区间与 evidence | `test_seq_recomputed_from_actual_snapshot`、`test_per_database_seq_mismatch_is_rejected`、`test_concurrent_claiming_same_point_is_rejected`、`test_quiesced_denying_same_point_is_rejected` |
| 3. 校验停写证明、各库序号与跨库一致性声明 | 旧 `verify` 不看 `cross_db` | `quiesced` 必须 `same_point_in_time=true` 且 `stop_proof.all_writers_joined=true`、无 `join_timeouts`/`writer_errors`、`paused_seq[db]` 等于每库实际重算序号、快照期间 0 提交、`source_at_quiesce_matches=true`；`concurrent` 必须 `false` 且 evidence 与 `write_activity`/实际序号重算一致；`result=fail` 时不得仍声明同一时点 | `test_stop_proof_incomplete_is_rejected`、`test_quiesced_paused_seq_mismatch_is_rejected`、`CrossDbTests` |
| 3. join 超时或写入线程异常不得声明同一时点 | 快照前不检查停写证明；写入线程异常直接抛错，无记录 | `write_activity` 记录 `all_writers_joined/join_timeouts/writer_errors`；`_assess_cross_db` 以其为停写证明，失败时 `same_point_in_time=false`、`failure_reasons` 含 `STOP_PROOF_FAILED`/`WRITER_FAILED`、`result=fail`、`run` 退出 6（清单仍落盘供核查） | `test_writer_error_prevents_same_point_claim`、`test_join_timeout_prevents_same_point_claim` |
| 3. 两库序号无需机械相等，按各自写入记录验证 | （无此校验） | 每库单独用 `writer_committed_at_start <= 实际序号 <= writer_committed_at_finish` 与 `paused_seq[db]` 校验，不比较两库序号大小 | `test_different_seq_numbers_per_db_are_accepted`（memory=5、aux=9，findings 为空） |
| 4. 故障注入回归 | 无 | 新增 34 项，覆盖：两库分别缺失/损坏、合法 SQLite 内容/版本被改、磁盘满/写入异常、第一库完成后强制中断、中断后清理重试、清单损坏/版本不兼容/合成标识错误、跨库序号及一致性声明错误、两恢复进程竞争、二次恢复到新目录且已有目标不变 | `selftest_fix01_restore_drill.py` 全部 |
| 5. 保留原有 11 项测试 | — | `selftest_restore_drill.py` 未改，仍全过（45 = 11 + 34） | 全量自测 `OK` |
| 5. 用主仓 `pyproject.toml` 清 6 项 Ruff 问题 | 4×B904（except 内 raise 未 `from`）、UP017（`timezone.utc`）、以及 1 项（0.6.9 测得合计 6 项） | `raise ... from exc/None`、改用 `datetime.UTC`、清理未用变量/参数 | `uvx ruff@0.6.9 check experiments/exp04_restore_drill` → `All checks passed!` |
| 5. 备份、恢复耗时与实际空间占用统计 | 只有单库 `duration_ms` | 清单新增 `timings`（backup/restore 逐库与合计、整次演练耗时）与 `space`（源库/快照/恢复件字节、`drill_dir_bytes`、行数、每行平均字节），`run` 摘要也打印 | `run` 输出与 `manifest.json` |
| 5. 更新 README、ACCEPTANCE、整改记录 | — | 更新 `README.md`、`ACCEPTANCE.md`，新增本文件 | — |
| 5. 完整累计 ZIP、SHA-256、复验命令 | 仅首次 zip | 随交付回复给出累计 zip、patch 与 SHA-256；复验命令见 README | — |

注：Ruff 在 0.6.9 上对整改前代码报 6 项（4 处 B904、1 处 UP017、1 处同函数内 B904 连带提示），
整改后全部清零；详见 `ACCEPTANCE.md` §F2。

## 2. 兼容性

- 原有 11 项测试文件未改动；`run_drill / verify_drill / restore_from_manifest / resolve_inside /
  new_drill_dir / backup_database / verify_snapshot_file / sha256_file` 的调用方式与返回结构保持兼容
  （`restore_from_manifest` 在预检不通过时返回 `passed=false` 的逐库记录、不创建任何目标）。
- 清单新增字段：`manifest_version`、`tool.version`、`write_activity`、`cross_db.stop_proof`、
  `timings`、`space`、`failure_reasons`；旧 1.0.0 清单（无 `manifest_version`）会被
  `MANIFEST_VERSION_UNSUPPORTED` 明确拒绝，不会被误当新版清单读取。

## 3. 未做（保持边界）

- 未接入生产、未访问真实库、未部署、未合并、未开 PR。
- 未实现跨进程文件系统级原子发布协议（如 `renameat2(RENAME_NOREPLACE)`）；当前依赖演练目录内的
  独占锁 + 发布前二次检查 + `os.rename`，与非本工具的进程竞争属未验证项。
