# EXP-04 / Fix02 · 独立备份与恢复演练原型（合成数据）

本目录是任务书 EXP-04 及其整改 EXP-04-Fix01、EXP-04-Fix02 的离线原型：用 **SQLite backup API** 在
写入期间分别给两个合成库取快照，记录库版本、逻辑行数、文件摘要、创建时间与校验结果，标明跨库快照
是否同一时点；**整组原子恢复**（先做与 verify 共用的准入校验，在独占临时目录内恢复并复验，发布前
重新检查整个临时目录的数据库集合与完整性，全部通过才整目录发布）；**恢复与清理共用演练目录级
`fcntl.flock` 互斥锁**；清理只删归属完全确认的遗留物；清单严格校验；从实际快照重算写入序号交叉
核对跨库声明；并带故障注入回归。
只使用 Python 标准库（`sqlite3` / `hashlib` / `json` / `threading` / `fcntl` / `unittest` 等），
不联网、不读写任何真实聊天、凭据或生产库。

## 文件

| 文件 | 作用 |
|---|---|
| `restore_drill.py` | 演练主程序（CLI：`run` / `verify` / `restore` / `cleanup`） |
| `selftest_restore_drill.py` | 原有 11 个正反例（保持原样；标准库 `unittest`，文件名不用 `test_` 前缀以免被主仓 pytest 误收） |
| `selftest_fix01_restore_drill.py` | Fix01 新增 34 个回归：原子性、清单验证、跨库复验、故障注入 |
| `selftest_fix02_restore_drill.py` | Fix02 新增 21 个回归：恢复/清理互斥、统一恢复准入校验、收紧的 cleanup 删除范围、发布前复检、正常并发/停写恢复 |
| `evidence/fix01-before.log` / `fix01-after.log` | Fix01 新增 34 项在 Fix01 整改前（`restore_drill.py` 1.0.0）的失败记录（30 failures + 4 errors）与整改后通过记录 |
| `evidence/fix02-before.log` / `fix02-after.log` | Fix02 新增 21 项在 Fix01 代码（1.1.0）上的失败记录（17 failures + 2 errors，2 项原本已通过）与 Fix02 后通过记录 |
| `evidence/fix02-full-after.log` | Fix02 后全部 66 项（11 + 34 + 21）的完整通过日志 |
| `README.md` | 本文件：输入输出、命令、边界、移除办法 |
| `ACCEPTANCE.md` | 验收记录：环境、命令、预期 vs 实际、失败样本、未验证项、建议接入点 |
| `FIX01_CHANGES.md` / `FIX02_CHANGES.md` | 整改记录：逐条对照 EXP-04-Fix01 / Fix02 要求与实现/测试落点 |

## 最小运行命令

在仓库根目录执行（需要 Linux/POSIX 的 `fcntl.flock` 与 Python ≥ 3.11，因为用到 `datetime.UTC`；
实测 Python 3.11.2 / SQLite 3.40.1）：

```shell
# 1) 一组演练：并发写入期间逐库取快照 -> 整组原子恢复 -> 校验，结果写到 <root>/drill-*/manifest.json
python3 experiments/exp04_restore_drill/restore_drill.py run --root /tmp/exp04-out

# 2) 只读复验：清单校验 + 快照/恢复件复验 + 从实际快照重算写入序号交叉核对跨库声明
python3 experiments/exp04_restore_drill/restore_drill.py verify --drill-dir /tmp/exp04-out/drill-xxxx

# 3) 准入校验后整组原子恢复到演练目录内的新子目录（默认 restore-manual；目标已存在即拒绝）
python3 experiments/exp04_restore_drill/restore_drill.py restore --drill-dir /tmp/exp04-out/drill-xxxx

# 4) 清理本工具中断遗留的临时恢复目录与锁元数据（活跃恢复期间会被拒绝，TARGET_BUSY）
python3 experiments/exp04_restore_drill/restore_drill.py cleanup --drill-dir /tmp/exp04-out/drill-xxxx

# 5) 全部自测（原有 11 + Fix01 34 + Fix02 21 = 66 项）
python3 -m unittest discover -s experiments/exp04_restore_drill -p "selftest_*.py" -v

# 6) 用主仓 pyproject.toml 跑 Ruff（需主仓 dev 依赖，或 uvx ruff==0.6.9）
uvx ruff@0.6.9 check experiments/exp04_restore_drill   # 期望：All checks passed!
```

`run` 可选参数：`--mode concurrent|quiesced`（默认 `concurrent`）、`--writers N`、
`--write-interval-ms`、`--prewarm-ms`、`--join-timeout-s`（默认 10）、`--json`。

## 输入与输出

**输入**（全部由工具自己生成为合成数据，不接受外部数据文件）：

- `source/memory.db`：合成 `meta` / `l0_profile` / `l1_working` / `l2_events` / `auto_facts` / `write_log`
- `source/aux.db`：合成 `meta` / `tasks` / `relationship_state` / `write_log`
- 伪随机内容带「合成」字样，不含任何真实数据；`PRAGMA user_version = 1`（库版本），
  `meta.schema_tag = exp04-synthetic-v1`

**输出**（`<root>/drill-<utc时间>-<8位随机>/`，目录独占新建）：

```text
drill-.../
├── source/            合成源库（WAL）
├── backups/           快照（SQLite backup API 产物，单文件）
├── restore/           整组恢复发布目录（由临时目录原子改名而来）
├── manifest.json      机器可读记录（清单格式版本 manifest_version = 1）
└── reports/           预留；正常结束后不留下临时恢复目录或锁元数据
```

运行中/失败后可能短暂出现：`.restore-staging-<hex>/`（本次恢复的独占临时目录，带 `.staging.json`
标记与已恢复的库文件）与 `.restore.lock`（当前/上次恢复持有者的元数据文件，不是互斥锁本身）。
正常成功发布后两者都不存在；中断或失败时保留，供 `cleanup` 核对归属后清理。

### 清单版本 vs 库版本（两个不同概念）

| 名称 | 字段 | 含义 | 不支持时的错误码 |
|---|---|---|---|
| 清单格式版本 | 顶层 `manifest_version`（当前 `1`） | 本工具清单 JSON 的结构版本 | `MANIFEST_VERSION_UNSUPPORTED`（退出 11） |
| 库版本 | 每库 `user_version` 与快照内 `user_version`/`schema_tag` | 被备份 SQLite 库的 `PRAGMA user_version` 与应用 schema 标识 | 与清单不一致按校验失败处理（退出 6），**不**报清单版本错误 |

### `manifest.json` 关键字段

| 字段 | 含义 |
|---|---|
| `manifest_version` / `tool.name` / `tool.version` | 清单格式版本、工具名与工具版本 |
| `drill_id` | 演练身份（`drill-<utc>-<hex8>`；目录名形如该模式时必须与之一致） |
| `synthetic_data_only` / 每库 `synthetic` | 合成数据标识，必须为 `true` |
| `databases.<db>.user_version` / `schema_tag` | 库版本 |
| `snapshot.started_at_utc` / `finished_at_utc` / `created_at_utc` / `duration_ms` | 快照创建时间与耗时 |
| `snapshot.file_sha256` / `file_size_bytes` | 快照文件摘要与大小 |
| `snapshot.logical_row_counts` / `logical_total_rows` | 逐表逻辑行数与合计（含 `meta`、`write_log`） |
| `snapshot.logical_digest` | 逻辑摘要：按表名排序、按 `rowid` 取行，`sha256` 覆盖每行 JSON |
| `snapshot.integrity_check` | `PRAGMA integrity_check` 结果 |
| `snapshot.max_write_seq` | 快照内 `write_log` 最大 seq（verify 会从实际快照重算核对） |
| `snapshot.verification` | `passed` + 逐项 `checks` |
| `write_activity`（每库） | 取该库快照窗口内写入线程的 `committed seq`、提交次数、快照起止时间 |
| `restore.*` | 发布目录内恢复件路径、时间、逐项复验结果（对照快照逻辑摘要/行数/版本/schema_tag） |
| `cross_db.same_point_in_time` / `basis` / `skew_ms` | 跨库快照是否同一时点及依据 |
| `cross_db.stop_proof` | `all_writers_joined`、`join_timeouts`、`writer_errors`、`writers_per_db`、`join_timeout_s` |
| `cross_db.per_database` | 各库自己的序号与写入记录（两库序号**不要求相等**，按各自记录验证） |
| `cross_db.evidence` | 停写序号/并发写入进度等佐证 |
| `timings` | 备份/恢复逐库与合计耗时（ms）及整次演练耗时 |
| `space` | 源库、快照、恢复件字节数，`drill_dir_bytes`，行数，每行平均字节数 |
| `failure_reasons` / `result` | 失败原因码列表（如 `WRITER_FAILED`、`STOP_PROOF_FAILED`）与 `pass`/`fail` |

### 跨库是否同一时点的口径与复验

- `concurrent`（默认，写入期间取快照）：`same_point_in_time = false`。backup API 只保证单库内部一致，
  不提供跨库原子事务；`verify` 若发现清单声称 `true` → `CROSS_DB_INCONSISTENT`（退出 18）。
- `quiesced`（先停写再取快照）：只有同时满足下列条件才声明 `true`：
  所有写入线程在取任何快照前已 join 且无 join 超时、无写入线程异常；两个快照之间无提交；
  各库快照内 `max(write_log.seq)` 等于停写时该库已提交的最大 seq；快照逻辑摘要等于静止源库。
  任一条件不满足（例如 join 超时或写入线程异常）→ 清单 `same_point_in_time=false`、
  `failure_reasons` 含 `STOP_PROOF_FAILED`/`WRITER_FAILED`、`result=fail`、`run` 退出 6。
- `verify` 总是**从实际快照文件重新读取 `write_log` 最大序号**，与清单中的
  `snapshot.max_write_seq`、`cross_db.per_database.<db>.snapshot_max_write_seq`、停写证明
  `evidence.paused_seq`、并发证据逐项交叉核对；并对每个库单独检查
  `writer_committed_at_start <= 实际序号 <= writer_committed_at_finish`。
  两个独立库的序号各自校验，不要求机械相等。

## 恢复准入校验（verify 与 restore 共用，Fix02）

`evaluate_restore_admission()` 是 `verify` 与 `restore` 共用的校验入口，内容一致：

- **快照逐库复验**：对照清单检查存在性、可读性、`integrity_check`、文件 sha256、逻辑摘要、逻辑行数、
  库版本 `user_version`、`schema_tag`。`restore` 对缺失/不可读快照直接 `SNAPSHOT_INVALID`（5）；
  可读但不符的返回 `passed=false`（CLI 退出 6），不创建任何目标。
- **跨库一致性**（`check_cross_db_claims`）：从实际快照重算每库 `write_log` 最大序号，与清单
  `snapshot.max_write_seq`、`cross_db.per_database`、停写证明 `paused_seq`、写入区间与并发证据
  逐项核对；并交叉核对 `cross_db.stop_proof` 与 `write_activity` 是否一致。
- **拒绝以下清单作为恢复来源**（`CROSS_DB_INCONSISTENT`，退出 18，最终目录不创建）：
  `result != "pass"`（失败清单，含 `WRITER_FAILED` / `STOP_PROOF_FAILED`）；`write_activity.writer_errors`
  非空（写入线程失败）；`join_timeouts` 非空或 `all_writers_joined != true`（停写证明不完整/矛盾）；
  `stop_proof` 与 `write_activity` 互相矛盾；序号与重算结果不符；`concurrent` 声明同一时点；
  `quiesced` 未声明同一时点或快照期间仍有提交。
- **合法 `concurrent` 模式允许恢复**：`same_point_in_time=false` 是如实声明，不是拒绝理由；恢复结果
  的 `admission` 字段会记录 `mode`、`same_point_in_time` 与重算序号。
- **不要求历史 `restore/` 目录存在**：`restore` 只要求 `source/`、`backups/` 完好；`verify` 仍按
  结构完整性要求 `restore/` 存在（缺失报 `STRUCTURE_INVALID` 16）。因此删掉历史恢复目录后仍可从
  完整有效的备份重新恢复。

## 整组恢复原子性与互斥

1. **准入校验**：见上节；失败不创建任何目标目录或临时目录。
2. **互斥锁**：`restore` 与 `cleanup` 共用演练目录级 `fcntl.flock` 排他锁（对演练目录本身加锁——
   稳定 inode，永不删除/改名）。`.restore.lock` 只是持有者元数据（工具、版本、`kind=restore-lock`、
   `drill_id`、pid、token、目标名、时间），不参与互斥，因此删除/重建它不会产生两个独立锁。
   活跃恢复期间执行 `cleanup`、或两个 `restore` 竞争，都会得到 `TARGET_BUSY`（19），且不删除任何东西。
   进程被强杀时内核自动释放 flock，遗留的元数据文件与临时目录由 `cleanup` 在拿到同一把锁后处理。
3. **独占临时目录**：持锁后确认没有遗留 `.restore.lock`（有则 `TARGET_BUSY`，需先 cleanup），
   再新建 `.restore-staging-<hex>`（独占 mkdir）并写标记 `.staging.json`（工具/版本/
   `kind=restore-staging`/`drill_id`/`target_dir`/pid/token/时间；token 与锁元数据一致）。
4. **全部恢复并复验**：所有库在临时目录内逐个恢复并对照清单复验（完整性、文件摘要、逻辑摘要、
   行数、库版本、schema_tag）。
5. **发布前复检**：发布前重新检查整个临时目录——目录仍是演练目录内的普通目录（不是符号链接）、
   标记与令牌属于本进程、条目**恰好**是 `.staging.json` + `memory.db` + `aux.db`（无多余文件、
   无子目录、无符号链接）、每个库文件再次通过完整性/摘要/版本复验。临时目录在发布前消失或被替换
   → `STAGING_INVALID`（22）直接终止，**绝不自动重建后继续发布**；第一库文件缺失 → `STAGING_INVALID`（22），
   损坏 → `VERIFY_FAILED`（6）。
6. **发布**：全部通过后 `os.rename(临时目录 -> 目标目录)` 整目录原子发布，发布成功后移除目录内的
   标记文件与本进程的锁元数据。任一库失败 → **最终目录不出现**；本次创建的临时目录与锁元数据保留，
   供 `cleanup` 核对令牌后清理（未创建临时目录就失败时直接移除锁元数据）。
7. **cleanup 收紧的删除范围**：只清理名字为 `.restore-staging-*` 且同时满足以下全部条件的遗留目录——
   普通目录（非符号链接，位于演练目录内）；标记 `.staging.json` 是普通文件、JSON 合法，
   `tool/kind/drill_id` 属于本工具本演练，token 为 32 位十六进制且与 `.restore.lock` 元数据中的
   恢复令牌一致；目录内只有标记与各库 `.db` 文件（允许中断时的子集），全部是普通文件，无符号链接、
   无子目录、无额外文件。删除方式是逐个 `unlink` 已确认的普通文件再 `rmdir`，**不做递归删除**。
   任一条不满足（额外文件、未知子目录、符号链接、身份不符、令牌不符、锁缺失无法核对令牌等）→
   保留现场并在 `skipped` 中写明原因；只要还有临时目录被保留，`.restore.lock` 也一并保留
   （`kept-because-staging-skipped`）。`.restore.lock` 只有在归属与令牌格式合法且没有临时目录被保留时
   才被移除。已发布的恢复目录从不被 cleanup 触碰；已有目标仍拒绝覆盖（`TARGET_EXISTS` 4）。

## 清单校验与错误码

`verify` / `restore` 会先严格校验清单与目录结构：

| 退出码 | 错误码 | 触发 |
|---|---|---|
| 0 | — | 成功 |
| 2 | `OVERWRITE_REFUSED` | 演练目录同名已存在 |
| 3 | `PATH_OUTSIDE_DRILL` | 路径越出演练目录（`..`、绝对路径、`~`、清单里的越界路径）——不连接演练范围外的数据库 |
| 4 | `TARGET_EXISTS` | 备份/恢复目标已存在，拒绝覆盖 |
| 5 | `SNAPSHOT_INVALID` | 快照缺失、损坏、不可读（含从快照拷贝时发现损坏） |
| 6 | `VERIFY_FAILED` | 快照/恢复件与清单不符（摘要、行数、库版本、schema_tag、完整性）；`run` 结果为 fail |
| 7 | `BAD_INPUT` | 参数非法（模式、目标名含路径分隔符或隐藏名等） |
| 8 | `MANIFEST_CORRUPT` / `MANIFEST_MISSING` | 清单 JSON 无法解析 / 清单文件缺失 |
| 9 | `MANIFEST_FIELD_MISSING` | 清单缺字段 |
| 10 | `MANIFEST_TYPE_ERROR` | 清单字段类型/取值错误 |
| 11 | `MANIFEST_VERSION_UNSUPPORTED` | 不支持的清单格式版本（含缺 `manifest_version`） |
| 12 | `TOOL_MISMATCH` | 清单 `tool.name` 不是本工具 |
| 13 | `SYNTHETIC_FLAG_INVALID` | 合成数据标识不为 `true` |
| 14 | `DRILL_IDENTITY_INVALID` | 演练身份非法或（目录名符合演练目录格式时）与清单不一致 |
| 15 | `DATABASE_SET_INVALID` | 清单数据库集合不是 `{memory, aux}` |
| 16 | `STRUCTURE_INVALID` | 目录结构不完整（`verify` 要求 `source/`、`backups/`、`restore/`；`restore` 只要求前两者）或文件不在约定路径 |
| 17 | `SYMLINK_REJECTED` | 路径/文件包含符号链接（清单、快照、目录、锁） |
| 18 | `CROSS_DB_INCONSISTENT` | 跨库声明、停写证明、写入线程记录、各库序号与实际快照不符；`result=fail` 清单恢复准入被拒 |
| 19 | `TARGET_BUSY` | 目录 flock 被另一恢复/清理进程持有；或发现遗留 `.restore.lock` 元数据（需先 cleanup） |
| 20 | `RESTORE_WRITE_FAILED` | 恢复写入失败（磁盘空间不足、磁盘 I/O 错误、发布改名失败） |
| 21 | `MANIFEST_FIELD_INVALID` | 保留 |
| 22 | `STAGING_INVALID` | 发布前复检发现临时目录消失/被替换、标记或令牌不符、数据库集合缺失或含无关条目/符号链接 |

## 故障注入（仅测试用）

环境变量 `EXP04_FAULT`（测试外不要设置）：

| 值 | 注入点 | 用途 |
|---|---|---|
| `crash-after-first-db` | 第一库在临时目录恢复并复验完成后、第二库开始前 `os._exit(137)` | 验证中断不留半套最终目录、遗留可识别清理、可重新执行 |
| `slow-restore` | 进入临时目录后停 0.4s | 制造两个恢复进程竞争同一目标 |
| `hold-after-first-db` | 第一库恢复完成后停 1.2s | 活跃恢复期间并发执行 cleanup / 第二个 restore，验证互斥拒绝（`TARGET_BUSY`） |
| `vanish-staging-before-publish` | 发布前复检之前删除整个临时目录 | 验证终止恢复且不自动重建（`STAGING_INVALID`） |
| `remove-first-db-before-publish` | 发布前复检之前删除临时目录内的第一库文件 | 验证数据库集合缺失即终止（`STAGING_INVALID`） |
| `corrupt-first-db-before-publish` | 发布前复检之前改写临时目录内第一库文件内容 | 验证完整性复验失败即终止（`VERIFY_FAILED`） |
| `writer-error` | memory 写入线程在第 3 笔事务前抛异常 | 验证写入线程异常时不得声明同一时点（`WRITER_FAILED`），且该失败清单不能用于恢复 |
| `join-hang` | aux 写入线程忽略停写信号 | 验证 join 超时时不得声明同一时点（`STOP_PROOF_FAILED`），且该失败清单不能用于恢复 |

磁盘空间不足/写入异常在测试里用 `unittest.mock` 让内部 `_copy_via_backup_api` 对第二个库抛出
`sqlite3.OperationalError("database or disk is full")` 模拟（`RESTORE_WRITE_FAILED`）。

## 边界（刻意不做的事）

- **只操作本次演练自己生成的 `drill-*` 目录**：`run` 在 `--root` 下独占新建目录；`verify` 只读；
  `restore` 目标只能是演练目录内的新子目录名，不覆盖、不嵌套、不以 `.` 开头。
- **纯合成数据 + 本地替身**：不读取真实 `cyrene_memory.db` / `livingmemory.db` / `data_v4.db`，
  不访问网络、不装服务、不改根配置/共享依赖/正式库/CI。
- **不声称生产可用**：见 `ACCEPTANCE.md` 的未验证项。
- 只读对照了基线 `docs/archive/08_外审包_v2/cyrene-memory/storage.py` 的表名与用途，
  **没有** import 或复制 `cyrene-memory` 代码，也没有把成果写进 Memory 目录。

## 移除办法

本目录自包含，不接入任何运行路径：

```shell
rm -rf experiments/exp04_restore_drill
```

演练产物都在 `--root` 指定的目录（如 `/tmp/exp04-out/drill-*`），直接 `rm -rf <root>` 即可；
工具没有写注册表、服务、环境变量或其它目录。
