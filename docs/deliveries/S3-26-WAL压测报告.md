# S3-26 WAL 并发压测报告

> 分支：`s3/26-wal-bench`　实现提交：`4304f29`　实现：`tools/s3_26_wal_bench.py`　日期：2026-12-05
> 基准：`BASE = git rev-parse origin/main` = `1a8f93b1e132dee630f38add20cfa2fc5f8c42a1`（clone 时现取，未写死）

## 0 · 结论

三个问题各一句话，带数：

1. **32 并发读 P95 = 285.6ms**（1 读 2.53ms / 8 读 60.1ms / 16 读 139.4ms / 32 读 285.6ms；`database is locked` 0 次，SQL-only P95 284.9ms）。本机只有 2 vCPU，这个数主要由 CPU/排队决定，不是 WAL 锁等待；换生产核数必须重跑。
2. **读写混合下 WAL 会无限涨**：8 读 + 2 写连续 120s，WAL 从 0 线性涨到 **2296.40MiB**，没有平台；但读 P95 在 WAL 96MiB→2296MiB 期间一直在 **54.7–62.5ms**，没有“WAL 越大读越慢”的拐点。拖慢读的是读并发（1 读 2.5ms / 8 读 60ms / 32 读 286ms），不是 WAL 字节数。
3. **5000ms 在正常混合负载够用，但多写 + 长读挡住 checkpoint 时不够**：8 读 + 2 写 120s 内 0 次 locked、锁等待 max 1.33s；2 写 + 10s 长读时出现 **3 次 `database is locked`**、写等待 max **4838.9ms**。建议 **10000ms**，并把 `TRUNCATE` 放到空闲窗口（依据见 §5）。

## 1 · 环境

### 1.1 基准与数据来源

- **BASE**：`1a8f93b1e132dee630f38add20cfa2fc5f8c42a1`，`git rev-parse origin/main` 现取。分支从该提交拉出。
- **主数据是脚本自造的合成库**，按新派发单不依赖真实库：`--build --rows 50000`，50,000 memories + 5,000 events，200 个 subject，主 subject `cyrene` 有 **250** 条候选，固定 `--seed 26`。
- 正文长度分布：short 12,663 条（20–80 字）、medium 24,920 条（100–400 字）、long 12,417 条（500–2000 字）；events 为 500–2000 字长载荷。整体 139,628,544 B（133.15MiB），WAL 初始 0。
- 可选 `memories.jsonl`（268 条真实数据）本次没有提供，因此没有做“当前规模”的对照；这不影响主交付。

### 1.2 机器与 SQLite

| 项 | 值 |
|---|---|
| SQLite | 3.45.1（Python 3.14.8 的 `sqlite3`） |
| CPU | 2 vCPU（Xeon 6986P-C，1 core / 2 threads，cgroup `200000 100000`） |
| 内存 | 3.84GiB（`MemTotal 4018140 kB`） |
| 磁盘 | overlay 59G，压测时可用 27G |

### 1.3 副本 PRAGMA

只读探针（`mode=ro` 打开合成库）读到：

| PRAGMA | 值 | 说明 |
|---|---|---|
| `journal_mode` | `wal` | 持久化在库文件里 |
| `synchronous` | `2`（FULL） | **连接级**，文件不持久化；`SQLiteStore` 没有覆盖，走编译默认 FULL |
| `busy_timeout` | `5000` | **连接级**，文件不持久化；`SQLiteStore` 每个连接显式设 5000ms。Python 探针连接默认 `timeout=5.0`，所以也显示 5000，不是从文件读出来的 |

> 路径硬检查：`--db` 必须 `Path.resolve()` 到 `/tmp` 或 `/var/tmp`，否则直接退出；对非 /tmp 路径不写一个字节。写线程用 `subject_id='bench_writer'`、`bench-` 前缀，跑完删除并 VACUUM，复跑行数仍是 50,000/5,000。

## 2 · 三组延迟

复跑命令：

```bash
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --build --rows 50000
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 1  --writers 0 --seconds 60
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 8  --writers 0 --seconds 60
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 16 --writers 0 --seconds 60
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 32 --writers 0 --seconds 60
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 8  --writers 2 --seconds 120
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 0  --writers 2 \
    --scenario checkpoint --long-reader-seconds 10 --seconds 60
```

每次读操作是一条 `SELECT ... FROM memories WHERE subject_id = ?` 取该 subject 的全部候选（`cyrene` 250 行），再在 Python 里打分、排序、取前 10。**这不含 `SQLiteStore.recall` 对每行 `source_refs` 的 250 次附加查询**，真实召回只会更慢，本表是下界。

### 2.1 纯读（每组 60s，WAL 全程 0B）

| readers | 成功读 | 吞吐 | P50 | P95 | P99 | max | SQL-only P95¹ | locked | 错误 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1（对照） | 37,333 | 618.1/s | 1.338ms | 2.530ms | 3.157ms | 5.670ms | 1.446ms | 0 | 0 |
| 8 | 20,742 | 343.4/s | 21.213ms | 60.092ms | 79.964ms | 134.377ms | 59.247ms | 0 | 0 |
| 16 | 19,457 | 322.1/s | 42.014ms | 139.433ms | 191.123ms | 337.830ms | 138.707ms | 0 | 0 |
| 32 | 19,907 | 329.6/s | 75.969ms | 285.596ms | 395.236ms | 688.110ms | 284.894ms | 0 | 0 |

¹ SQL-only = 只计 `execute+fetchall`（仍构建 250 个 Row），不含 Python 打分/排序。它和全路径几乎一样，说明时间花在取数和取数后的竞争上，不是打分。

**读放大**：1→8 读 P95 从 2.53ms 跳到 60.1ms，8→16→32 继续到 139ms/286ms；吞吐却从 618/s 掉到 322–343/s。2 vCPU 被打满，加线程只加排队。三组 WAL 都是 0，`database is locked` 都是 0。

### 2.2 读写混合（8 读 + 2 写，120s）

| 方向 | 成功操作 | 吞吐 | P50 | P95 | P99 | max | locked | 错误 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 读 | 34,177 | 283.1/s | 27.848ms | 59.098ms | 77.140ms | 158.697ms | 0 | 0 |
| 写 | 57,885 | 479.4/s | 1.392ms | 8.003ms | 38.771ms | 1331.683ms | 0 | 0 |

写的锁等待单独计时：

| 指标 | P50 | P95 | P99 | max |
|---|---:|---:|---:|---:|
| `BEGIN IMMEDIATE` 等锁 | 0.010ms | 2.214ms | 35.138ms | 1330.687ms |

- 读 P95 59.098ms 与纯读 8 并发的 60.092ms 基本一致：**有写的时候读没有额外变慢**。
- 写 P99 38.8ms、max 1.333s；1.3s 的尖峰来自某一刻的自动 checkpoint，不是 `database is locked`（0 次）。
- WAL 峰值 **2,407,946,392 B = 2296.40MiB**，120s 内线性增长，未出现平台（§3.1）。

### 2.3 checkpoint 干扰（1 长读 10s + 2 写，60s）

长读在约 1.2s 时 `BEGIN` + 读 250 行，持 10s 后 `COMMIT`；另起一个连接每秒执行 `PRAGMA wal_checkpoint(TRUNCATE)`。

| 方向 | 成功操作 | 吞吐 | P50 | P95 | P99 | max | locked | 错误 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 写 | 20,979 | 347.3/s | 1.968ms | 14.288ms | 17.056ms | **4883.655ms** | 3 | 3 |

| 指标 | P50 | P95 | P99 | max |
|---|---:|---:|---:|---:|
| 写锁等待 | 0.005ms | 3.131ms | 3.184ms | **4838.909ms** |

- 长读事务采样：t=5s 已持 **3299.6ms**，t=10s **8299.6ms**。
- WAL：t=5s **89.87MiB**，t=10s **125.41MiB**，长读释放后 t=15s 掉到 **4.73MiB**。长读在，checkpoint 清不掉；读一走立刻回落。
- 第一次 checkpoint（t=6.01s 完成）：`busy=1`，`log=26451` 帧，只 checkpoint 了 **6494** 帧，耗时 **5009.5ms**——一个 `busy_timeout` 用完也没能完成。
- 对照组（同场景只开 **1 写**）：43,318 次写、715.1/s、P95 1.978ms、max 331.2ms、**0 次 locked**。多一个写者就把写等待推到 4.84s 并触发 3 次 locked。

## 3 · WAL 增长曲线（采样数据）

采样周期 5s：WAL 字节数取 `-wal` 文件大小；`read_P95` 是该 5s 窗口内读操作（全路径）的 P95；`longest_read` 是采样瞬间最长未结束读事务。

### 3.1 混合 8 读 + 2 写，120s

| t (s) | WAL (MiB) | 本窗口读 P95 | 最长读事务 |
|---:|---:|---:|---:|
| 5 | 96.30 | 60.805ms | 52.067ms |
| 10 | 200.41 | 59.301ms | 48.326ms |
| 15 | 301.44 | 58.964ms | 37.455ms |
| 20 | 395.28 | 59.170ms | 53.145ms |
| 25 | 494.75 | 58.544ms | 40.895ms |
| 30 | 588.20 | 57.869ms | 37.775ms |
| 35 | 678.23 | 57.587ms | 66.136ms |
| 40 | 772.58 | 60.661ms | 38.368ms |
| 45 | 874.22 | 59.531ms | 39.577ms |
| 50 | 966.41 | 60.208ms | 83.768ms |
| 55 | 1068.52 | 59.517ms | 41.828ms |
| 60 | 1162.86 | 58.125ms | 37.313ms |
| 65 | 1250.32 | 59.277ms | 45.734ms |
| 70 | 1347.65 | 57.113ms | 53.225ms |
| 75 | 1446.81 | 56.798ms | 55.951ms |
| 80 | 1533.90 | 62.501ms | 70.991ms |
| 85 | 1635.00 | 59.270ms | 25.641ms |
| 90 | 1729.87 | 61.563ms | 71.375ms |
| 95 | 1823.34 | 62.167ms | 40.152ms |
| 100 | 1919.94 | 59.128ms | 29.618ms |
| 105 | 2019.62 | 56.212ms | 44.927ms |
| 110 | 2116.96 | 60.438ms | 36.123ms |
| 115 | 2215.42 | 56.780ms | 40.798ms |
| 120 | 2296.40 | 54.666ms | 59.567ms |

- 增长斜率约 **19.1MiB/s**（2296.40 / 120）。
- 读 P95 在 54.7–62.5ms 之间波动，**没有随 WAL 变大而上升**。
- 跑完停止工作线程后 WAL 归零；`cleanup`（删 57,885 行 + VACUUM 139MB 库）共 6.81s，显式 `TRUNCATE` 0.4ms（WAL 已在连接关闭时被清掉）。**“最后一次 checkpoint 写很久”在本机没有复现**；复现出来的是下面 checkpoint 干扰里的 5s 阻塞。

### 3.2 checkpoint 干扰（2 写）60s

| t (s) | WAL (MiB) | 最长读事务 |
|---:|---:|---:|
| 5 | 89.87 | 3299.576ms |
| 10 | 125.41 | 8299.615ms |
| 15 | 4.73 | 0ms |
| 20 | 31.55 | 0ms |
| 25 | 124.35 | 0ms |
| 30 | 3.28 | 0ms |
| 35 | 90.31 | 0ms |
| 40 | 176.01 | 0ms |
| 45 | 231.10 | 0ms |
| 50 | 237.27 | 0ms |
| 55 | 14.15 | 0ms |
| 60 | 21.86 | 0ms |

关键 checkpoint 尝试（`PRAGMA wal_checkpoint(TRUNCATE)`）：

| 完成时刻 | busy | log 帧 | 已 checkpoint | 耗时 |
|---:|---:|---:|---:|---:|
| 6.01s | 1 | 26451 | 6494 | 5009.5ms |
| 12.04s | 0 | 0 | 0 | 5033.0ms |
| 13.04s | 1 | -1 | -1 | 0.04ms |
| 24.79s | 1 | 31002 | 31002 | 5014.9ms |
| 30.16s | 0 | 0 | 0 | 4372.7ms |
| 36.18s | 1 | 27379 | 27379 | 5011.7ms |
| 42.19s | 1 | 54428 | 54428 | 5012.2ms |

`busy=1` 表示这一轮没能重置 WAL；`log=-1` 是 TRUNCATE 连写锁都没拿到就返回。长读结束后（15s 起）WAL 本可回落，但每秒一次的 TRUNCATE 又和持续写抢锁，出现 3.28–237.27MiB 的锯齿，并把写等待推到 4.84s。**这是压测主动每秒 TRUNCATE 的产物，不是生产默认 auto-checkpoint 的行为。**

## 4 · 现象（尖峰出现的时刻与当时 WAL）

1. **32 读的尖峰与 WAL 无关**：WAL 全程 0B；12 个 5s 窗口里 P95 最高 **298.6ms @ t=5s**，最低 271.2ms @ t=10s。max 688.1ms 也是排队。
2. **8 读 + 2 写的读尖峰不随 WAL 走**：WAL 从 96.30MiB 到 2296.40MiB，读 P95 一直在 54.7–62.5ms；最高窗口 **62.5ms @ t=80s，WAL 1533.90MiB**，最低 **54.7ms @ t=120s，WAL 2296.40MiB**。本实验范围内没有“WAL 到某个阈值读开始变慢”的拐点。
3. **长读挡 checkpoint 的尖峰有明确时间**：t=5s WAL 89.87MiB、长读 3.3s；t=10s WAL 125.41MiB、长读 8.3s；t=6.01s 那次 checkpoint `busy=1`，只推进 6494/26451 帧，耗时 5009.5ms。t=15s 长读释放后 WAL 从 125.41MiB 掉到 4.73MiB。
4. **写侧最痛的尖峰**：checkpoint 干扰（2 写）写 max **4883.7ms**、锁等待 max **4838.9ms**，并出现 3 次 `database is locked`；混合组写 max 1.333s（自动 checkpoint），0 次 locked。
5. **`busy_timeout=0` 的对照**：8 读 + 2 写、20s，成功写 6,022 次，`database is locked` **157,848 次**；同一负载 5000ms 时 120s 内 0 次。0 不可用。

## 5 · 建议

### 5.1 busy_timeout 该设多少

**建议 10000ms**（现状 5000ms），理由按数据：

- 正常混合（8 读 + 2 写，120s）：5000ms 够用，0 次 locked，锁等待 P99 35.1ms、max 1.33s。
- 多写 + 长读挡住 checkpoint（2 写 + 10s 长读）：5000ms 下出现 **3 次 locked**，写 max 4.884s；单写同场景 0 次、max 0.331s。10000ms 给多写留一倍余量。
- 写发生在对话结束后的反思器，不在用户读路径上；多等几秒比丢一次写好。WAL 下读不被写阻塞，这个值不会拖慢召回。
- 不要把 0 当默认：同负载 20s 出现 157,848 次 locked。

### 5.2 要不要定时 checkpoint

**要，但只能在空闲窗口做；不要固定每秒 `TRUNCATE`。**

- 依据 1：长读在，`TRUNCATE` 就不动——t=6.01s 那次 `busy=1`，5009ms 只推进 6494/26451 帧；长读一走，WAL 125.41→4.73MiB。
- 依据 2：在线每秒 `TRUNCATE` 会和写抢锁，制造 4.84s 写等待和 3 次 locked（§2.3）；生产默认 auto-checkpoint 是 PASSIVE，不阻塞写，但也不能在持续读时重置。
- 建议策略：保留 `wal_autocheckpoint` 默认 1000 页；另加一个**低峰/空闲触发**的 `PRAGMA wal_checkpoint(TRUNCATE)`（例如连续 5 分钟无读事务，或 WAL > 64MiB 且当前无活跃读），不要在对话进行中按固定秒数跑。
- 监控：对 `-wal` 文件大小做告警；本次 8 读 + 2 写连续 120s 能到 2.3GiB。

### 5.3 读路径

- 32 并发 P95 285.6ms 的成因是 **2 vCPU 上的 CPU/排队**：SQL-only 284.9ms、0 次 locked、纯读 WAL=0；1 读只有 2.53ms，8 读就跳到 60ms。要压到 50ms 以下，优先加核/降每操作用量，而不是调 SQLite 锁参数。
- 候选集大小比表总行数更关键：本库 50k 行分散在 200 个 subject，`cyrene` 只有 250 条。若把 5 万条全放一个 subject，预跑（2 读、45k 候选）是 **P50 984.7ms / P95 1202ms**——单 subject 增长到 5 万时，召回路径先崩，而不是 WAL。
- 本脚本按派发单只做一条候选查询；真实 `SQLiteStore.recall` 还会对 250 行逐个查 `source_refs`（N+1），实际注入路径会更慢。这一条属于实现改动的另一单，本单未改 `src/**`。

### 5.4 没解决的部分

- **多进程写没测**：本单只测多线程/多连接；多进程（AstrBot 插件与维护脚本同时写）在 WAL 下是另一套锁行为，可能比多线程更糟。
- **正式硬件没上**：数据是 2 vCPU 沙箱 + 合成库；正式库/正式盘复跑绝对值可能明显不同。
- **单 subject 5 万条的召回只做了 2 读预跑**（P50 985ms），没有做 32 并发全组；如果要评估“单用户记忆涨到 5 万”，需要另一单。
- **没改 `sqlite_store.py`**：把 `busy_timeout` 调到 10000ms 或加定时 checkpoint 需要另一单改 PRAGMA/运行时；本单按规则停在这里。
- **“最后 checkpoint 写很久”没复现**：停止后 WAL 很快归零，cleanup 6.8s（含删 5.8 万行 + VACUUM）；生产 12.7MB 库是否会出现秒级写回，需要正式数据复测。

## 附：复跑

```bash
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --build --rows 50000
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 32 --writers 0 --seconds 60
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 8 --writers 2 --seconds 120
```

固定 `--seed 26`；写线程用 `bench-` 前缀并在结束时删除 + VACUUM，复跑行数仍是 50,000/5,000。

验收复跑（同一命令、同一 50k 库）：

| 指标 | 报告值 | 复跑值 | 偏差 |
|---|---:|---:|---:|
| 32 读 P95 | 285.596ms | 276.269ms | -3.3% |
| 混合读 P95 | 59.098ms | 59.254ms | +0.3% |
| 混合写 P95 | 8.003ms | 7.924ms | -1.0% |
| 混合 WAL 峰值 | 2296.40MiB | 2355.94MiB | +2.6% |

复跑后 `memories=50000`、`events=5000`、`cyrene=250`、`bench-%` 行 0。
