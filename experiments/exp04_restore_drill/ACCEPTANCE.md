# EXP-04 验收记录 · 独立备份与恢复演练

> 性质：**合成数据 + 本地替身的原型演练记录**。凡未在真实运行库上跑过的，一律写「待验收」，
> 不写「已修复 / 已验收」。本记录只证明流程与校验口径，不代表生产可用。

## 1. 交付状态

| 项 | 状态 | 说明 |
|---|---|---|
| 本地提交（基线 `e053e330fcfae5580cab304b16649bc54560533d` 之上，分支 `agent/external/exp-04-restore-drill`） | 已完成 | SHA 见交付回复与随附补丁 `exp-04-restore-drill.patch` |
| 推送到 `Lichfa0405/cyrene-mind` 并开 Draft PR | **远端交付受阻** | 执行环境对 `https://github.com/Lichfa0405/cyrene-mind.git` 无写权限/凭据（`git push` 报 `could not read Username for 'https://github.com': terminal prompts disabled`，未伪造成功）。按任务书改为提供基于固定提交的补丁和仅含 `experiments/exp04_restore_drill/` 的压缩包 |
| 变更范围 | 已核对 | 仅 `experiments/exp04_restore_drill/` 下新增文件，其余目录零改动（见 §3 git 检查） |

## 2. 环境（实测）

| 项 | 值 |
|---|---|
| OS | Linux 6.18.39（x86_64 容器，非作者本机） |
| Python | 3.11.2 |
| SQLite（`sqlite3.sqlite_version`） | 3.40.1 |
| 第三方依赖 | 无（仅标准库：`sqlite3`、`hashlib`、`json`、`argparse`、`threading`、`unittest` 等） |
| 数据 | 工具内生成的合成库，无真实聊天/凭据/生产库 |
| 基线 | `cyrene-mind` @ `e053e330fcfae5580cab304b16649bc54560533d`（已读 `PROJECT_INDEX.md`、`PROJECT_STATUS.md`、`AGENT_RULES.md`；只读对照了 `docs/archive/08_外审包_v2/cyrene-memory/storage.py` 的表名，未 import/复制其代码） |

## 3. 完整命令、预期与实际（实测）

以下命令均在基线提交上的仓库根目录执行，`OUT` 为任意临时目录。

| # | 命令 | 预期 | 实际 |
|---|---|---|---|
| C1 | `python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_*.py" -v` | 11 个用例全过 | `Ran 11 tests in 0.63s` / `OK`；连续 5 次重复均 `OK` |
| C2 | `python3 experiments/exp04_restore_drill/restore_drill.py run --root "$OUT" --mode concurrent` | 退出 0，`result: pass`，跨库 `same_point_in_time=False` | 退出 0；memory 快照 136 行（`auto_facts 17, l0_profile 20, l1_working 26, l2_events 38, meta 3, write_log 32`），aux 85 行；两库 `snap_ok=True restore_ok=True`；`skew_ms≈3.3`；快照期间两库各有写入提交（`writes_committed_during_snapshots` 非零） |
| C3 | `... run --root "$OUT" --mode quiesced` | 退出 0，`result: pass`，跨库 `same_point_in_time=True`，快照逻辑摘要等于静止源库 | 退出 0；memory 136 行 / aux 83 行；`snap_ok=True restore_ok=True`；`evidence.snapshot_max_seq_equals_paused=True`、`no_writes_committed_during_snapshots=True`；`source_at_quiesce_matches=True` |
| C4 | `... verify --drill-dir "$QD"` | 退出 0，`passed=true` | 退出 0；`{'memory': (True, True), 'aux': (True, True)}`（快照/恢复件均通过） |
| C5 | `... restore --drill-dir "$QD" --to-dir restore-manual`（首次） | 退出 0，逐项 `checks` 全 `true` | 退出 0；`file_sha256_match / logical_digest_match / logical_row_counts_match / logical_total_rows_match / user_version_match / schema_tag_match / integrity_check_ok` 全 `true` |
| C6 | `... run --json` 检查 manifest | 含 `user_version`、`schema_tag`、`file_sha256`、`created_at_utc`、`logical_row_counts`、`verification`、`cross_db` | 字段齐全，见 §4 片段 |
| C7 | `git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD` | 无输出，退出 0 | 退出 0，无输出 |
| C8 | `git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD` | 仅 `experiments/exp04_restore_drill/` 下文件 | 仅 `experiments/exp04_restore_drill/{README.md,ACCEPTANCE.md,restore_drill.py,selftest_restore_drill.py}` |

> 行数、`skew_ms`、`file_sha256` 随写入线程时序略有浮动；上表是其中一次真实运行的数值，不是写死的期望值。

## 4. 失败样本（反例，均为实测）

| # | 样本 | 命令/调用 | 预期 | 实际 |
|---|---|---|---|---|
| N1 | 演练目录同名已存在 | `new_drill_dir(root, "drill-taken")`（目录内已有 `keep.txt`） | `OVERWRITE_REFUSED`，不碰原文件 | 抛出 `[OVERWRITE_REFUSED]`；`keep.txt` 内容不变（selftest） |
| N2 | 恢复目标已存在 | `restore --drill-dir "$QD" --to-dir restore`（该目录 run 时已写入） | 退出 4，`TARGET_EXISTS`，不覆盖 | 退出 **4**；stderr `[TARGET_EXISTS] 恢复目标已存在，拒绝覆盖: [.../restore/memory.db, .../restore/aux.db]` |
| N3 | 再次恢复到同一新目录 | `restore --to-dir restore-cli` 第二次 | 退出 4，文件哈希不变 | 退出 **4**，前后 `sha256` 相同（selftest） |
| N4 | 快照被改动 1 字节 | 拷贝演练目录后翻转 `backups/memory.db` 中间 1 字节，再 `verify` | 退出 6，`passed=false`，且只报 memory 失败 | 退出 **6**；`memory` 快照/恢复复验失败，`aux` 仍通过（定位到具体库）；`restore_from_manifest` 返回 `passed=false` 且 `memory` 失败、`aux` 通过 |
| N5 | 快照被整体替换为垃圾 | `backups/memory.db` 写入 `this is definitely not a sqlite database` | `verify` 返回 `passed=false` 不崩溃；恢复报 `SNAPSHOT_INVALID` 且不留半成品 | `checks.readable_sqlite_file=false`；`restore_from_manifest` 抛 `[SNAPSHOT_INVALID]`，`restore-corrupt/memory.db` 不存在 |
| N6 | 目标路径逃出演练目录 | `restore --to-dir ../outside`；`resolve_inside(d, "../x")`、`"/tmp/x"`、`"~/x"`、`""` | 退出 3，`PATH_OUTSIDE_DRILL`，不创建目录 | 退出 **3**；stderr `[PATH_OUTSIDE_DRILL] 路径逃出演练目录，拒绝: '../outside'`；`root/outside` 未创建 |
| N7 | 备份目标已存在 | `backup_database(src, existing)` | `TARGET_EXISTS`，原文件不变 | 抛出 `[TARGET_EXISTS]`，`existing` 内容仍为 `existing`（selftest） |
| N8 | 非法参数 | `--mode whatever`；目录名 `../evil`、`other-prefix`、`""` | `BAD_INPUT` | 均抛 `[BAD_INPUT]`（selftest） |

损坏快照恢复失败时只删除**本次刚创建**的半成品目标文件，不触碰任何既有文件。

## 5. 实测 / 模拟 / 估算的区分

| 类别 | 内容 |
|---|---|
| **实测** | §3、§4 全部命令与退出码；`backup API` 快照的内部一致性（`integrity_check=ok`、`file_sha256` 与恢复件一致、逻辑摘要/行数一致）；并发模式下跨库 `same_point_in_time=false`；停写模式下 `same_point_in_time=true` 且快照与静止源库逻辑摘要一致；各类拒绝路径的退出码 |
| **模拟** | 整个演练对象——两个合成库（简化表结构、小数据量、单机本地盘、写入线程每 0.5–2 ms 一笔小事务）是对真实写入负载的**模拟**，不是真实 `cyrene_memory.db` / `livingmemory.db` / `data_v4.db` 的负载；`meta.tag=exp04-synthetic-v1` 标明 |
| **估算** | 「恢复件与快照 `file_sha256` 一致」在本次小库上成立；大库、不同 page_size / WAL 未 checkpoint、加密页等条件下是否仍逐字节一致**未验证**，不能据此推断 |

## 6. 未验证项（均写「待验收」）

- 真实库（`cyrene_memory.db`、`livingmemory.db`、`data_v4.db`）上的快照与恢复：未做，也不允许在本任务中做。
- 真实 schema 的兼容性：向量表 / FTS 虚表 / 触发器 / 生成列 / `WITHOUT ROWID` 表 —— 本原型的逻辑摘要按 `rowid` 取行，对 `WITHOUT ROWID` 表会失败，未处理。
- 大库（GB 级）耗时、内存、`backup(pages=…)` 分步拷贝与进度、回填重试：未做。
- 异常中断：备份中途断电/杀进程、磁盘写满、恢复中途失败后的现场与重试：未做。
- 备份的加密、签名、异地存放、保留策略与轮转：未做。
- 跨库同一时点的更强方案（停写协调、写锁、跨库事务日志）：只实现了「停写即视为同一时点」这一最小口径，并明确 `concurrent` 不做保证。
- `verify` 只校验本工具生成的 manifest 所列文件；对非本工具产物不做通用备份校验。
- Windows / macOS、Python 3.9/3.12/3.13 上未跑过（实测仅 Linux + Python 3.11.2 + SQLite 3.40.1）。

## 7. 建议接入点（提案，未改任何现有代码）

1. 备份触发：在 `src/cyrene_mind/` 的存储 Port 实现旁增加只读备份入口，调用本原型的 `backup_database` + `inspect_database`（或等价实现），把快照写入独立备份目录并生成 manifest。
2. 校验：日常巡检复用 `verify_snapshot_file` 的口径（`integrity_check` + 逐表逻辑行数 + 逻辑摘要 + 文件摘要 + 库版本），结果落盘留痕。
3. 多库一致性：若需要跨库同一时点，优先采用本原型的 `quiesced` 口径（停写/关写闸门后再取快照），不要用顺序取快照冒充原子一致。
4. 恢复演练：把 `restore` 的「目标已存在即拒绝」「只清理本次半成品」规则带入正式恢复脚本，避免覆盖现场。

## 8. 风险与回滚 / 移除

- 风险：原型逻辑摘要按 `rowid` 排序，遇到 `WITHOUT ROWID` 或非确定排序的表会不兼容；只在小合成库验证，不能直接当生产备份工具。
- 回滚：删除 `experiments/exp04_restore_drill/` 即可，无其它文件或配置改动；演练产物在 `--root` 下，`rm -rf <root>` 清除。

---

# EXP-04-Fix01 整改验收（恢复原子性与故障验收）

> 本节记录 Fix01 的实测证据；上文 §1–§8 为首次交付记录，保留原文。工具版本 1.0.0 → 1.1.0，
> 清单新增 `manifest_version = 1`。逐条对照见 `FIX01_CHANGES.md`。

## F1. 环境（实测，与首次相同）

Linux 6.18.39 x86_64 容器 / Python 3.11.2 / SQLite 3.40.1 / 仅标准库 / 合成数据 / 完全离线。

## F2. 整改前失败 → 整改后通过（实测）

| # | 命令 | 期望 | 实际 |
|---|---|---|---|
| B1 | 旧 `restore_drill.py`(1.0.0) + 新 `selftest_fix01_restore_drill.py`：`python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_fix01_*.py" -v` | 新增 34 项在整改前失败 | `Ran 34 tests in 3.499s` → `FAILED (failures=30, errors=4)`；完整输出见 `evidence/fix01-before.log` |
| B2 | 同上，整改后（`restore_drill.py` 1.1.0） | 新增 34 项全过 | `evidence/fix01-after.log`：`Ran 34 tests in …s` → `OK` |
| B3 | 全量：`python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_*.py" -v` | 原有 11 + 新增 34 = 45 项全过 | `Ran 45 tests` → `OK`，连续 3 次重复均 `OK` |
| B4 | 主仓 `pyproject.toml` 下 Ruff 0.6.9：`uvx ruff@0.6.9 check experiments/exp04_restore_drill` | 整改前 6 项 → 整改后 0 项 | 整改前 `Found 6 errors`（4×B904 相关、1×UP017 等）；整改后 `All checks passed!` |

整改前的典型失败原因（摘自 `evidence/fix01-before.log`，均为实际行为差异而非仅 API 缺失）：
第二库缺失/损坏时旧恢复在最终目录留下 `restore-*/memory.db`（`最终恢复目录不应存在` 断言失败）；
旧 CLI 无 `cleanup`、无 `restore` 锁（竞争用例两进程都成功或报错不符）；
旧 `verify` 对清单篡改一律返回 0（退出码 `0 != 18/13/11/8…`）；
`KeyError: 'stop_proof'`、`KeyError: 'manifest_version'`（旧清单没有这些字段）；
`AttributeError: check_cross_db_claims / _copy_via_backup_api`（旧代码无对应函数）。

## F3. 新增回归覆盖清单（34 项，均实测通过）

| 要求 | 用例（`selftest_fix01_restore_drill.py`） |
|---|---|
| 第一库 / 第二库分别缺失 | `test_missing_first_db_refused_without_partial_target`、`test_missing_second_db_leaves_no_partial_target`（退出 5，最终目录不存在） |
| 第二库损坏 | `test_corrupt_second_db_leaves_no_partial_target`（退出 5，最终目录不存在） |
| SQLite 仍合法但内容被改 | `test_valid_sqlite_but_content_modified_is_detected`（verify/restore 退出 6，目标未创建） |
| SQLite 仍合法但库版本被改 | `test_db_version_changed_in_snapshot_is_detected`（退出 6，且不报清单版本错误） |
| 磁盘空间不足 / 写入异常 | `test_disk_full_during_second_db_restore`（`RESTORE_WRITE_FAILED`，无最终目录，遗留临时目录带标记 → cleanup → 重试成功） |
| 第一库完成后进程强制中断 | `test_crash_after_first_db_then_cleanup_then_retry`（子进程 `os._exit(137)`；最终目录不存在；`.restore-staging-*` 仅含 `memory.db` + `.staging.json`；锁存在） |
| 中断后的清理与重新恢复 | 同上 + `test_cleanup_never_deletes_foreign_entries`（无标记/他人标记/普通文件一律保留） |
| 清单损坏 | `test_manifest_corrupt_json`（退出 8 `MANIFEST_CORRUPT`） |
| 缺字段 / 错误类型 | `test_manifest_missing_field`（9）、`test_manifest_type_error`（10） |
| 版本不兼容 / 缺 `manifest_version` | `test_manifest_version_unsupported`（11，restore 也不创建目标）、`test_manifest_version_missing_is_not_confused_with_db_version`（11） |
| 工具名、合成标识、演练身份、数据库集合、目录结构 | `test_tool_mismatch`（12）、`test_synthetic_flag_invalid` / `test_synthetic_db_flag_invalid`（13）、`test_drill_identity_invalid`（14）、`test_database_set_invalid`（15）、`test_structure_invalid_missing_restore_dir`（16） |
| 路径越界与符号链接 | `test_manifest_path_escape_rejected` / `test_manifest_absolute_path_rejected`（3，restore 不创建目标）、`test_symlink_snapshot_rejected`（17）、`test_restore_target_name_cannot_be_hidden_or_nested`（7） |
| 跨库声明错误 | `test_concurrent_claiming_same_point_is_rejected`、`test_quiesced_denying_same_point_is_rejected`、`test_stop_proof_incomplete_is_rejected`（均 18） |
| 各库序号被改 / 序号从实际快照重算 | `test_quiesced_paused_seq_mismatch_is_rejected`、`test_per_database_seq_mismatch_is_rejected`、`test_seq_recomputed_from_actual_snapshot`（均 18） |
| 两库序号不同仍合法 | `test_different_seq_numbers_per_db_are_accepted`（memory=5、aux=9，findings 为空） |
| 写入线程异常不得声明同一时点 | `test_writer_error_prevents_same_point_claim`（`run` 退出 6；`same_point_in_time=false`；`failure_reasons` 含 `WRITER_FAILED`；`result=fail`） |
| join 超时不得声明同一时点 | `test_join_timeout_prevents_same_point_claim`（`run --join-timeout-s 0.3` 退出 6；`all_writers_joined=false`；`failure_reasons` 含 `STOP_PROOF_FAILED`） |
| 两个恢复进程竞争同一目标 | `test_competing_restore_processes_only_one_wins`（恰一个退出 0，另一个 4 或 19；最终目录两库齐全；无遗留临时目录；verify 通过） |
| 二次恢复到不同新目录，已有目标不变 | `test_second_restore_to_new_dir_keeps_existing_target`（restore-a 文件 sha256 前后一致；再次恢复 restore-a 退出 4） |

## F4. 实测命令行片段（整改后）

```text
$ python3 experiments/exp04_restore_drill/restore_drill.py run --root "$OUT" --mode quiesced
manifest_version: 1  mode: quiesced  result: pass
  [memory] user_version=1 rows=136 {...} snap_ok=True restore_ok=True
  [aux]    user_version=1 rows=83  {...} snap_ok=True restore_ok=True
  cross_db same_point_in_time=True skew_ms=3.058
  timings_ms backup=2.233 restore=2.272 total=103.768
  space snapshots_bytes=65536 restored_bytes=65536 drill_dir_bytes=262144
$ ... verify --drill-dir "$QD"      # exit 0；passed True；recomputed_write_seq {'memory': 32, 'aux': 32}
$ EXP04_FAULT=crash-after-first-db ... restore --drill-dir "$QD" --to-dir restore-demo   # exit 137
$ ls -a "$QD"                        # 多出 .restore-staging-ed1c3e9e1e36 与 .restore.lock；无 restore-demo
$ ... cleanup --drill-dir "$QD"     # removed: ['.restore-staging-ed1c3e9e1e36', '.restore.lock']
$ ... restore --drill-dir "$QD" --to-dir restore-demo   # exit 0；restore-demo/ 只有 aux.db memory.db
$ 两个并发 restore（EXP04_FAULT=slow-restore）  # 一个成功；另一个 [TARGET_BUSY] 退出 19
```

清单新增统计（同一次 quiesced 运行，实测）：`timings` = `{"backup_ms": {"memory": 1.381, "aux": 0.852,
"total": 2.233}, "restore_ms": {"memory": 1.219, "aux": 1.053, "total": 2.272}, "drill_total_ms": 103.768}`；
`space` = `{"source_bytes": 65536, "snapshots_bytes": 65536, "restored_bytes": 65536,
"drill_dir_bytes": 262144, "snapshot_rows": 219, "snapshot_bytes_per_row": 299.3}`。
这些数值是小合成库（每库 32–48 KB）单次运行结果，**只能说明统计字段可用，不能外推到大库**。

## F5. 未验证项与限制（Fix01 范围内，均「待验收」）

- 真实库、真实 schema（向量表 / FTS / `WITHOUT ROWID` / 触发器）、大库（GB 级）与真实磁盘耗尽：
  仍只在合成小库 + 注入的 `database or disk is full` 上验证，未在真实大库或真实满盘上跑过。
- 与非本工具进程的发布竞争：原子发布依赖演练目录内的独占锁 + 发布前二次检查 + `os.rename`，
  未使用 `renameat2(RENAME_NOREPLACE)` 等内核级 no-replace 原语；非协作进程在检查与改名之间
  创建空目录的极端竞态未验证。
- 锁的陈旧判定：当前任何带本工具标记的锁都视为可被 `cleanup` 清理（由人决定何时执行 cleanup）；
  若另一恢复进程正在运行，执行 `cleanup` 会移除其锁文件，属需人工协调的操作边界，未做租约/心跳。
- 清理中断后的临时目录只支持同一文件系统上的普通目录与文件；符号链接、挂载点等一律跳过不删。
- 跨库同一时点仍只提供「停写即同一时点」这一口径；更强方案（写锁协调、全局事务日志）未实现。
- Windows / macOS、Python 3.12+ 上未跑过（`datetime.UTC` 要求 Python ≥ 3.11，README 已注明）。
- 故障注入开关 `EXP04_FAULT` 留在生产代码路径中（仅测试设置）；若正式接入应移除或编译期剔除。

---

# EXP-04-Fix02 整改验收（恢复原子性与清理互斥最终整改）

> 本节记录 Fix02 的实测证据；上文 §1–§8 与 F1–F5 为首次交付与 Fix01 记录，保留原文。
> 工具版本 1.1.0 → 1.2.0，清单格式版本仍为 `manifest_version = 1`（字段未增删）。逐条对照见 `FIX02_CHANGES.md`。
> 起点为 Fix01 累计交付包 `exp-04-restore-drill-fix01.zip`（提交 `3c33f911973f03c3bb8997ddbe1387110b050ad3`）。

## G1. 环境（实测，与首次相同）

Linux 6.18.39 x86_64 容器 / Python 3.11.2 / SQLite 3.40.1 / 仅标准库（含 `fcntl.flock`）/ 合成数据 / 完全离线。

## G2. 整改前失败 → 整改后通过（实测）

| # | 命令 | 期望 | 实际 |
|---|---|---|---|
| V1 | Fix01 代码（1.1.0，取自 `exp-04-restore-drill-fix01.zip`）+ 新 `selftest_fix02_restore_drill.py`：`python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_fix02_*.py" -v` | 新 21 项在整改前失败 | `Ran 21 tests in 19.679s` → `FAILED (failures=17, errors=2)`（2 项原本已通过：强杀后清理重试、两个恢复进程竞争；完整输出见 `evidence/fix02-before.log`） |
| V2 | 同上，Fix02 后（`restore_drill.py` 1.2.0） | 新 21 项全过 | `evidence/fix02-after.log`：`Ran 21 tests in 6.465s` → `OK` |
| V3 | 全量：`python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_*.py" -v` | 原有 45 + 新增 21 = 66 项全过 | `evidence/fix02-full-after.log`：`Ran 66 tests in 12.304s` → `OK`；另连续 3 次重复 `Ran 66 tests … OK` |
| V4 | 分组：`-p "selftest_restore_drill.py"` / `-p "selftest_fix01_*.py"` / `-p "selftest_fix02_*.py"` | 11 / 34 / 21 全过 | `Ran 11 … OK`、`Ran 34 … OK`、`Ran 21 … OK`（原有 45 项测试文件未改动） |
| V5 | 主仓 `pyproject.toml` 下 Ruff 0.6.9：`uvx ruff@0.6.9 check experiments/exp04_restore_drill` | 0 项 | `All checks passed!` |

整改前典型失败原因（摘自 `evidence/fix02-before.log`）：活跃恢复期间 cleanup 照常成功并删掉临时目录/锁
（期望 19，实际 0）；并发第二个 restore 未被互斥拦下；发布前删掉/改写/清除临时目录后旧代码仍继续发布或
报错不符（期望 22/6）；对改过序号的清单、矛盾停写证明、`result=fail` 清单直接 restore 返回 0（期望 18）；
cleanup 会递归删掉带额外文件/子目录/符号链接的临时目录（期望保留并报告）；`restore` 在缺少历史
`restore/` 目录时报 16；修复前的报告没有 `admission` 字段（`KeyError: 'admission'`）。

## G3. 新增 21 项回归覆盖（均实测通过，`selftest_fix02_restore_drill.py`）

| 任务书场景 | 用例 | 断言要点 |
|---|---|---|
| 第一库完成后并发执行 cleanup | `MutexTests.test_concurrent_cleanup_during_restore_is_refused` | `hold-after-first-db` 期间 cleanup 退出 19 `TARGET_BUSY`；临时目录（含 memory.db/标记）与 `.restore.lock` 原样保留；恢复最终成功且 verify 0 |
| 恢复锁被竞争领取 | `MutexTests.test_restore_lock_contended_by_second_restore`、`test_two_simultaneous_restores_exactly_one_wins` | 第二个 restore 退出 19 且目标未创建；两个同时启动的 restore 恰一个成功，另一个 4 或 19，最终目录完整、无遗留临时目录 |
| 恢复进程被强制终止后清理与重试 | `MutexTests.test_killed_restore_then_cleanup_and_retry` | `crash-after-first-db` 退出 137；无最终目录；flock 被内核释放后 cleanup 拿锁清理（`removed` 含临时目录与锁、`skipped` 空）；重试成功且 verify 0 |
| 发布前第一库消失 | `PublishCheckTests.test_first_db_missing_before_publish_aborts` | `remove-first-db-before-publish` 退出 22 `STAGING_INVALID`；无最终目录；临时目录保留（无 memory.db）；cleanup 后重试成功 |
| 发布前第一库损坏 | `PublishCheckTests.test_first_db_corrupted_before_publish_aborts` | `corrupt-first-db-before-publish` 退出 6 `VERIFY_FAILED`；无最终目录；临时目录保留 |
| 临时目录意外消失，禁止重建 | `PublishCheckTests.test_staging_vanishes_before_publish_is_not_recreated` | `vanish-staging-before-publish` 退出 22 且 stderr 含“不重建”；无最终目录；staging 数仍为 0；锁元数据在 → 直接重试 19；cleanup 后重试成功 |
| 跨库序号错误后直接 restore | `AdmissionTests.test_cross_db_seq_error_then_direct_restore_refused` | `per_database.aux.snapshot_max_write_seq + 1` → restore 退出 18 `CROSS_DB_INCONSISTENT`，无目标 |
| 停写证明矛盾后直接 restore | `test_stop_proof_contradiction_then_direct_restore_refused`、`test_claimed_writers_joined_but_write_activity_disagrees_refused` | `stop_proof.all_writers_joined=false` → 18；`write_activity` 与 `stop_proof` 矛盾 → 18；均无目标 |
| `result=fail` 清单直接 restore | `test_result_fail_manifest_direct_restore_refused`（quiesced + `writer-error`）、`test_result_fail_concurrent_manifest_direct_restore_refused`（concurrent + `writer-error`）、`test_join_timeout_fail_manifest_direct_restore_refused`（quiesced + `join-hang`） | run 退出 6、`result=fail`；restore 一律退出 18 `CROSS_DB_INCONSISTENT`，无目标 |
| 临时目录包含无关文件 | `CleanupScopeTests.test_staging_with_extra_file_is_preserved_and_reported`、`test_staging_with_unknown_subdir_is_preserved_and_reported`、`test_staging_with_symlink_is_preserved_and_reported` | cleanup 退出 0：`removed=[]`；`skipped` 原因分别为 `unexpected-entries`/`unexpected-entries`/`symlink-in-staging`；额外文件、子目录、符号链接与其目标全部保留；`.restore.lock` 记 `kept-because-staging-skipped` 并保留；人工移除无关文件后 cleanup 才清理并恢复成功 |
| 清理校验标记/演练身份/恢复令牌 | `test_marker_identity_or_token_mismatch_is_preserved` | 他人 `drill_id` → `not-created-by-this-tool`；他人 token → `token-mismatch`；两者均保留；合法临时目录被清理但锁因另有保留现场而保留 |
| 正常并发快照恢复 | `NormalRestoreTests.test_normal_concurrent_snapshot_restore_succeeds` | concurrent 演练（`same_point_in_time=false`）restore 退出 0、`published=true`、`admission.mode=concurrent`、恢复件 sha256 等于快照 sha256、verify 0、无遗留临时目录/锁 |
| 正常停写快照恢复 | `NormalRestoreTests.test_normal_quiesced_snapshot_restore_succeeds` | quiesced 演练 restore 退出 0、`admission.same_point_in_time=true`、恢复件 sha256 等于快照、verify 0 |
| 历史恢复目录不要求存在 | `AdmissionTests.test_restore_without_historical_restore_dir_succeeds` | 删除 `restore/`：verify 退出 16 `STRUCTURE_INVALID`；restore 退出 0 并发布新目录 |
| verify 与 restore 共用准入校验 | `test_verify_and_restore_share_admission_findings` | 同一处序号篡改：verify 与 restore 都退出 18，restore stderr 含同一 `snapshot_max_write_seq` finding 且无目标 |

## G4. 实测命令行片段（Fix02 后）

```text
$ python3 .../restore_drill.py run --root "$OUT" --mode quiesced
  cross_db same_point_in_time=True skew_ms=2.874
  timings_ms backup=2.307 restore=2.167 total=101.988
$ rm -rf "$QD/restore"; ... verify --drill-dir "$QD"          # [STRUCTURE_INVALID] 缺少子目录: restore/（退出 16）
$ ... restore --drill-dir "$QD" --to-dir restore-nohist       # 退出 0；published True；admission {'mode': 'quiesced', 'same_point_in_time': True, 'recomputed_write_seq': {'memory': 32, 'aux': 33}, 'findings': []}
$ EXP04_FAULT=hold-after-first-db ... restore --to-dir restore-hold &   # 活跃恢复中
$ ... cleanup --drill-dir "$QD"                               # 退出 19；[TARGET_BUSY] 演练目录正被另一恢复/清理进程占用（flock 互斥），拒绝清理
$ wait                                                        # restore 退出 0；restore-hold/ 只有 aux.db memory.db
$ EXP04_FAULT=vanish-staging-before-publish ... restore --to-dir restore-vanish
                                                              # 退出 22；[STAGING_INVALID] 临时恢复目录在发布前消失或被替换，终止恢复（不重建）: .restore-staging-…
$ ls -a "$QD"                                                 # 只有 .restore.lock 与原有目录；无 staging、无 restore-vanish
$ ... cleanup --drill-dir "$QD"                               # removed: ['.restore.lock']；skipped: []
$ EXP04_FAULT=corrupt-first-db-before-publish ... restore --to-dir restore-corrupt
                                                              # 退出 6；[VERIFY_FAILED] 发布前检查失败，临时恢复目录内 memory.db 已损坏或与清单不符
$ ... cleanup --drill-dir "$QD2"                              # removed: ['.restore-staging-…', '.restore.lock']
```

互斥实现说明：`restore` 与 `cleanup` 对**演练目录本身**加 `fcntl.flock(LOCK_EX|LOCK_NB)`（稳定 inode，
永不删除/改名），`.restore.lock` 仅为持有者元数据文件；因此删除/重建锁文件不会产生两个独立锁，
进程被强杀时内核释放 flock，cleanup 拿到同一把锁后才清理。

## G5. 未验证项与限制（Fix02 范围内，均「待验收」）

- 互斥依赖 POSIX `fcntl.flock`（Linux 实测）；非 POSIX 平台不会降级为不安全的文件锁，而是明确拒绝
  restore/cleanup；Windows / macOS 未实测。
- 与非协作进程（不使用本工具目录 flock 的进程）在最后检查与 `os.rename` 之间创建同名空目录的极端
  竞态仍未用 `renameat2(RENAME_NOREPLACE)` 处理。
- 活跃恢复期间若进程收到 SIGKILL，flock 由内核释放；此时 `.restore.lock` + `.restore-staging-*` 保留，
  需执行 cleanup 才能再次恢复（不会自动清理）。
- 真实库、真实 schema（向量表/FTS/`WITHOUT ROWID`/触发器）、GB 级大库、真实磁盘耗尽仍未验证
  （与 F5 相同：仅合成小库 + `EXP04_FAULT` / mock 注入）。
- 故障注入开关 `EXP04_FAULT` 仍留在代码路径中（仅测试设置），正式接入前应移除。
