# S3 SQLite busy_timeout 调整与写锁回归

> 分支：`s3/sqlite-busy-timeout`
> 基准：`b0f0820c654e7174d9399c5bce811bc028ba511f`（执行时 `origin/main`，即派单基准）
> 实现提交：`3e8cab27c2c4f6053c62b49e00a465e00ecba160`
> 交付说明单独提交，哈希指向上面的实现提交。
> 日期：2026-12-06

## 0 · 结论

1. **默认值已从 5000ms 调到 10000ms**：`DEFAULT_BUSY_TIMEOUT_MS` 改为 `10_000`，连接建立后 `PRAGMA busy_timeout` 实际返回 10000；调用方显式传入的 `busy_timeout_ms` 仍然覆盖默认值。
2. **写锁回归复跑成立**：50k 合成库、2 写 + 10s 长读、60s，各跑 3 次。5000ms 档 `database is locked` 为 3 / 3 / 1 次（中位 3），10000ms 档为 1 / 0 / 1 次（中位 1）。方向与 S3-26b 一致。
3. **代价是最坏写等待变长**：5000ms 档失败写约等满 5005–5008ms 报错；10000ms 档成功写的最坏等待到 9.95–10.01s。10000ms 仍有 1 次运行出现 1 次 locked（等满 10008.5ms 时，持锁读恰好在同一窗口释放/未释放），说明它是“把超时换成长等待”，不是消除锁竞争。
4. 本次只改超时默认值与直接相关测试，未改召回、迁移、其他 SQLite 参数、同步脚本、CI、子模块或分支保护；未推 main、未强推、未访问生产库。

## 1 · 变更

| 文件 | 变更 |
|---|---|
| `src/cyrene_mind/adapters/sqlite_store.py` | `DEFAULT_BUSY_TIMEOUT_MS` 由 `5_000` 改为 `10_000`。`sqlite3.connect(timeout=...)` 与 `PRAGMA busy_timeout` 都使用该值；`busy_timeout_ms` 构造参数与正数校验未动。 |
| `tests/test_sqlite_store.py` | 默认连接断言由 `busy_timeout_ms > 0` 收紧为 `== 10_000`；新增 `test_explicit_busy_timeout_overrides_the_default`，显式传 `2500` 时读回 2500。 |
| `docs/deliveries/S3-sqlite-busy-timeout.md` | 本说明。 |

`tools/s3_26_wal_bench.py` 未改。它自带的 `--busy-timeout-ms` 默认值仍是 5000，属于压测脚本参数、不是 `SQLiteStore` 默认值；本次对照通过显式传参区分两档。

## 2 · 验证

Python 3.12.15（仓库 `requires-python >= 3.12`，`mypy.python_version = 3.12`），命令均在 `/workspace` 下执行：

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python -m pytest -q tests/test_sqlite_store.py tests/test_store_contract.py` | 0 | 32 passed |
| `python -m ruff check src tests` | 0 | All checks passed |
| `python -m mypy src` | 0 | Success: no issues found in 24 source files |
| `python tools/s3_26_wal_bench.py --help` | 0 | 正常输出用法 |
| `git diff --check` | 0 | 无输出 |

连接生效值由测试直接读回：默认连接 `SQLiteStore(...).busy_timeout_ms == 10000`，显式 `busy_timeout_ms=2500` 时 `== 2500`。

## 3 · 写锁回归（临时库）

### 3.1 运行条件

| 项 | 值 |
|---|---|
| 机器 | Linux 5.15.120.byteatom-ck.16，2 vCPU（cgroup `cpu.max=200000 100000`） |
| 内存 | cgroup `memory.max=4294967296`（4GiB），`MemTotal` 约 3.83GiB |
| Python / SQLite | 3.12.15 / 3.45.1 |
| 数据库 | `/tmp/wal_synth50k_s3timeout.db`，`--build --rows 50000 --seed 26`，50,000 memories + 5,000 events，200 subjects，`cyrene` 250 条；139,628,544 B |
| 负载 | `--subject cyrene --readers 0 --writers 2 --scenario checkpoint --long-reader-seconds 10 --seconds 60` |
| 对照 | 同一库、同一负载，仅 `--busy-timeout-ms` 分别取 5000 / 10000；每档串行跑 3 次 |
| 原始结果 | `/tmp/s3timeout_5000*.json`、`/tmp/s3timeout_10000*.json`（临时文件，未入库） |

该场景每秒主动 `PRAGMA wal_checkpoint(TRUNCATE)`，同时一个读事务持锁 10s，用来把写等待推到超时上限；它不是生产默认 auto-checkpoint 行为。

### 3.2 结果

`locked` / `errors` 来自 `database is locked` 计数；`写 max` 含失败操作；`成功锁等待 max` 只统计成功写。

| timeout | 运行 | 写 ops | locked | errors | 写 P95 | 写 max | 成功锁等待 max | WAL 峰值 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 5000ms | 1 | 20615 | 1 | 1 | 14.689ms | 5435.525ms | 5006.171ms | 273.12MiB |
| 5000ms | 2 | 20645 | 3 | 3 | 14.698ms | 4960.564ms | 4834.290ms | 242.78MiB |
| 5000ms | 3 | 21776 | 3 | 3 | 14.285ms | 3434.841ms | 3432.452ms | 250.13MiB |
| 10000ms | 1 | 18883 | 1 | 1 | 15.027ms | 9948.312ms | 9935.962ms | 121.62MiB |
| 10000ms | 2 | 25613 | 0 | 0 | 12.259ms | 9950.331ms | 9939.265ms | 220.50MiB |
| 10000ms | 3 | 15498 | 1 | 1 | 15.423ms | 10012.045ms | 10009.758ms | 43.20MiB |

`locked` 时刻的 WAL（`t_s`, 等待, WAL 大小）：

- 5000ms：`(8.94s, 5006.4ms, 169.42MiB)`；`(52.05s, 5005.6ms, 120.56MiB)`、`(9.34s, 5005.1ms, 152.20MiB)`、`(17.77s, 5007.5ms, 105.29MiB)`；`(6.71s, 5006.8ms, 103.50MiB)`、`(11.54s, 5005.3ms, 196.00MiB)`、`(27.12s, 5006.0ms, 120.97MiB)`。
- 10000ms：`(11.71s, 10008.5ms, 28.92MiB)`；`(11.72s, 10010.2ms, 10.53MiB)`。

### 3.3 解读

- 5000ms 档 3 次里 locked 中位 3 次，每次都等满约 5005–5008ms 后失败；10000ms 档 locked 中位 1 次，其中一次为 0。
- 10000ms 档的改善来自延长等待窗口，不来自减少竞争：成功写的 lock-wait 最大值随之从 3.4–5.0s 升到 9.94–10.01s；出现 locked 的那两次，等待时间也正好是 10008–10010ms。
- 写 P95 基本不变（5000ms 档 14.29–14.70ms，10000ms 档 12.26–15.42ms）；变化集中在长尾。
- 本次 WAL 峰值与 S3-26b（约 112–157MiB）不完全同档，属运行间抖动；本任务只把 locked / 写等待作为回归指标，读延迟变化不作为门槛。

## 4 · 剩余问题

1. 10000ms 仍不能保证零 locked：若读事务或 checkpoint 竞争持续超过 10s，写操作仍会报错。若要进一步压低，需要缩短长读事务、调整 checkpoint 策略或重试，而不是继续抬高超时（S3-26b 实测 20000ms 只把失败换成 10.8–12.5s 的阻塞）。
2. 本压测是单 subject、多线程/多连接，2 vCPU 沙箱的绝对延迟不能外推到正式硬件；未测多进程写。
3. `locked` 计数在 60s 窗口内有随机性，本次每档只有 3 次；结论看方向与量级，不应把单次数值当稳定指标。
4. 临时库和原始 JSON 位于 `/tmp`，交付前未复制进工作树。

## 附 · 复跑

```bash
PY=/root/.pyenv/versions/3.12.15/bin/python

$PY tools/s3_26_wal_bench.py --db /tmp/wal_synth50k_s3timeout.db \
  --build --rows 50000

for t in 5000 10000; do
  $PY tools/s3_26_wal_bench.py --db /tmp/wal_synth50k_s3timeout.db \
    --subject cyrene --readers 0 --writers 2 --scenario checkpoint \
    --long-reader-seconds 10 --seconds 60 --busy-timeout-ms "$t" \
    --json-out "/tmp/s3timeout_${t}.json"
done
```
