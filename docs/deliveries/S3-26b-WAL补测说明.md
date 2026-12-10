# S3-26b WAL 压测补测说明

> 分支：`s3/26b-wal-supplement`
> 基准：`BASE = e89e403c8bd512928ef6c2045a54c940fc0e7208`（`git rev-parse origin/main` 现取，未写死）
> 实现提交：`98f2eef8f523a48fd7f349a801771357e8148af1`
> 交付说明单独提交（`docs(deliveries)`），哈希指向上面的实现提交。
> 日期：2026-12-05

## 0 · 结论

1. **268 条现网规模下，32 并发读的劣化仍然存在**：P95 = **253.34ms**（3 次 253.25 / 253.34 / 257.65），而 1 读 1.44ms、8 读 47.31ms、16 读 122.61ms。50k 合成库同档 281.07ms（4 次中位），两者只差约 10%。因此 S3-26 的「32 并发线性劣化」**不能收窄成“仅大规模下成立”**。
2. **决定这条曲线的是“单次候选集 × 并发数”，不是表总行数**：真实库 268 行、合成库 `cyrene` 250 行，候选数量级相同；读 SQL 是 `WHERE subject_id = ?`，总表从 268 涨到 50,000 不改变每次取多少行。正文变短（真实均 69 字 / 合成约 450 字）只把单读 P95 从 2.66ms 降到 1.44ms，32 线程下仍被 2 vCPU 的排队吃掉。
3. **`busy_timeout` 5000→10000 的建议成立**：2 写 + 10s 长读时，locked 中位从 3 次（2–5）降到 0 次（0–1），写 P95 不变（14.68ms）；20000 可把 locked 压到 0，但最大写等待从 7.0s 拉到 10.8s，收益递减，**没有必要上 20000**。
4. **32 并发读这一组里 `busy_timeout` 完全不起作用**：5000/10000/20000 三档都是 0 次 locked、0 错误、WAL 0B，P95 中位 280.55 / 277.44 / 278.95ms。纯读不抢写锁，这档的退化只能靠加核或降单次成本解决，调锁参数无效。

## 1 · 环境与数据

### 1.1 基准与工具来源

- **BASE**：`e89e403c8bd512928ef6c2045a54c940fc0e7208`。
- 派发单写“`tools/s3_26_wal_bench.py` 已在 main 上”，但实际 `git cat-file -e origin/main:tools/s3_26_wal_bench.py` 在该 BASE 上失败（main 没有这个文件）。为遵守“不要重写第二份”，实现提交把 `s3/26-wal-bench` 分支（HEAD `9c30564`）的同一文件原样带入，再增量改两处（见 §4）；没有另起一份脚本，也没有改 `src/**`。

### 1.2 机器与 SQLite

| 项 | 值 |
|---|---|
| SQLite | 3.45.1（Python 3.14.8 的 `sqlite3`） |
| Python | 3.14.8 |
| CPU | 2 vCPU（Intel Xeon 6986P-C，1 core / 2 threads；cgroup `cpu.max=200000 100000`） |
| 内存 | cgroup `memory.max=4294967296`（4GiB 上限），`MemTotal` 约 3.83GiB（3,924MiB） |
| 内核 | Linux 5.15.120.byteatom-ck.16 x86_64 |
| 文件系统 | overlay，`/tmp` 与工作树同盘，剩余约 27GiB |

`PRAGMA` 实际值从连接里读出（不是照抄配置）：

| PRAGMA | 读连接 | 写连接 |
|---|---|---|
| `journal_mode` | `wal` | `wal` |
| `synchronous` | `2`（FULL） | `2`（FULL） |
| `busy_timeout` | 5000 / 10000 / 20000（随档位） | 同左 |
| `cache_size` | `-2000`（约 2MiB） | `-2000` |
| `page_size` | `4096` | `4096` |
| `foreign_keys` | `1` | `1` |
| `query_only` | `1` | `0` |
| `wal_autocheckpoint` | `1000` 页 | `1000` 页 |

三档 timeout 的读连接各自读回 `busy_timeout = 5000 / 10000 / 20000`，见 `S3-26b-data/env.json`。

### 1.3 两份数据

| 项 | 真实库 | 合成库 |
|---|---|---|
| 文件 | `memories.jsonl`（附件，`sha256[:16]=92c1360a419718c1`） | `--build --rows 50000` |
| memories | **268** | 50,000 |
| events | **0**（附件没有 events，导入时未造） | 5,000 |
| subject 数 | 1（`100000000`） | 200（`cyrene` 250 条） |
| 正文长度 | min 3 / max 295 / mean **69** 字 | 25% 20–80、50% 100–400、25% 500–2000 |
| kind 分布 | semantic 45 / episodic 223 | semantic/episodic/procedural/affective/relational |
| DB 大小 | 335,872 B | 139,628,544 B |

真实数据没有 `source_refs`，导入时按 `eval/generate_from_db.py::_to_record` 的现成写法合成：`SourceRef(source_system="memories-jsonl", source_id=<记忆 id>, content_hash=<正文 sha256>)`；`confidence` 缺失，取该文件同款的 `0.9`。没有另造一套 provenance 方案。

### 1.4 串行与受控

全部 32 次运行由两个串行脚本驱动，每次启动前打印 `serial run, no parallel heavy jobs` 与当前 `loadavg`。运行期间没有编译、测试、其它压测或重活。相邻两次之间只间隔约 1 秒，所以启动时的 1 分钟 `loadavg` 可能带着上一次运行的尾部（最高 17）；这是上一轮的线程退出，不是外部任务。原始 JSON 里保留了每次的 `elapsed_s`、`wal_samples`、`checkpoint_samples`。

## 2 · 真实 268 条 vs 合成 50k

复跑见 §附。纯读每次操作仍是：一条 `SELECT ... WHERE subject_id = ?` 取该 subject 全部候选，再在 Python 里打分排序取前 10。

### 2.1 纯读（每组 60s，WAL 全程 0B）

| 并发 | 268 真实 P50 / P95 / P99 | 50k 合成 P50 / P95 / P99 | locked（真实/合成） |
|---:|---|---|---:|
| 1 | 0.879 / 1.438 / 1.556ms | 1.408 / 2.655 / 2.793ms | 0 / 0 |
| 8 | 14.625 / 47.305 / 62.695ms | 23.873 / 58.929 / 75.768ms | 0 / 0 |
| 16 | 27.022 / 122.613 / 165.163ms | 42.784 / 139.116 / 195.155ms | 0 / 0 |
| 32 | 28.077 / **253.336** / 367.853ms¹ | 80.804 / **281.067** / 393.672ms² | 0 / 0 |

¹ 真实 32 读跑了 3 次，取中位；P95 三次为 253.248 / 253.336 / 257.654ms，P50 为 19.881 / 28.077 / 29.569ms。
² 合成 32 读共 4 次（本组 1 次 + timeout 组 3 次），取中位；P95 范围 280.161–283.227ms。

**回答派发单的问题：现网 268 条规模下，32 并发读那档 285.6ms 的劣化还存不存在？**

**存在。** 真实库 P95 253.34ms，是 1 读（1.44ms）的约 176 倍；和 50k 合成库的 281.07ms 只差 9.9%。这不是“数据量大了才有”的现象：两库每次读都只取 268 / 250 行，表总行数不参与这条 SQL 的成本。所以 S3-26 的「32 并发线性劣化」结论**不应收窄**；要收窄的是解释——它是 **2 vCPU 上的取数/评分排队**（同组 SQL-only P95 与全路径几乎相同、0 locked、WAL=0），不是 WAL 锁，也不是“库大于某个阈值”。真实数据正文更短，只把单读从 2.66ms 压到 1.44ms，压不住 32 线程的尾巴。

### 2.2 混合与 checkpoint

| 负载 | 指标 | 268 真实 | 50k 合成 |
|---|---|---|---:|
| 8 读 + 2 写，120s | 读 P50 / P95 / P99 | 17.246 / 45.545 / 62.219ms | 30.191 / 59.782 / 77.053ms |
| | 写 P50 / P95 / P99 | 1.443 / 7.272 / 36.206ms | 1.480 / 7.796 / 41.042ms |
| | 写 max | 1434.542ms | 2136.554ms |
| | locked | 0 | 0 |
| | WAL 峰值 | **2248.98MiB** | **2178.49MiB** |
| 2 写 + 10s 长读，60s | 写 P50 / P95 / P99 | 1.971 / 14.275 / 17.003ms | 1.968 / 14.678 / 17.118ms |
| | 写 max / 锁等待 max | 4753.093 / 4734.211ms | 5006.216 / 5004.143ms |
| | locked / 错误 | **2 / 2** | **3 / 3** |
| | locked 发生时的 WAL | 20.93 / 43.96MiB | 31.87 / 66.40 / 123.47MiB |
| | WAL 峰值 | 119.01MiB | 113.26MiB |

- 混合组两库都是 0 次 locked，写 P95 都在 7.3–7.8ms；真实库读 P95 45.5ms 低于合成库 59.8ms，但相对各自 8 读纯读（47.3 / 58.9ms）没有额外变慢。WAL 仍线性涨到 2.1–2.2GiB，没有平台。
- checkpoint 组复现了 S3-26 的核心现象：长读持 10s，`wal_checkpoint(TRUNCATE)` 拿不到锁，写等待到 `busy_timeout` 上限后报 `database is locked`。真实库 2 次 locked、合成库 3 次，和 S3-26 的 3 次同量级。
- locked 时刻的 WAL 已按要求逐次记录：真实库 20.93 / 43.96MiB，合成库 31.87 / 66.40 / 123.47MiB（完整列表在 `raw/*.json` 的 `write.locked_marks`）。

## 3 · busy_timeout 三档（每组 3 次，60s）

三档都在 **50k 合成库**上跑，目的是直接对照 S3-26 里“2 写 + 10s 长读出现 3 次 locked”的原始证据；真实库 5000ms 的 checkpoint 结果在 §2.2 作为同档交叉验证（2 次 locked）。

### 3.1 32 并发读

| `busy_timeout` | 读 P95 中位 [区间] | 读 P99 中位 | locked（3 次） | 错误 | 最大锁等待 | WAL 峰值 |
|---:|---|---|---:|---:|---|---:|
| 5000ms | 280.552 [280.161, 281.582]ms | 389.369ms | 0 / 0 / 0 | 0 | 无写 | 0B |
| 10000ms | 277.440 [272.605, 281.734]ms | 391.569ms | 0 / 0 / 0 | 0 | 无写 | 0B |
| 20000ms | 278.953 [278.891, 284.115]ms | 396.180ms | 0 / 0 / 0 | 0 | 无写 | 0B |

三档的 P95 落在 272.6–284.1ms，彼此没有可分辨差异；SQL-only P95 在 271.7–283.4ms。**纯读不抢写锁，调 `busy_timeout` 对这一档没有任何作用。**

### 3.2 2 写 + 10s 长读

| `busy_timeout` | locked（3 次） | 错误 | 写 P95 中位 [区间] | 写 max 中位 [区间] | 成功写锁等待 max 中位 [区间] | WAL 峰值中位 [区间] | locked 时 WAL |
|---:|---|---:|---|---|---|---|---|
| 5000ms | 3 / 2 / 5 | 3 / 2 / 5 | 14.683 [14.665, 15.046]ms | 3872.475 [3535.387, 5013.096]ms | 3832.100 [3533.513, 5011.751]ms | 112.593 [109.218, 229.701]MiB | 10 次，**3.94–185.67MiB** |
| 10000ms | 0 / 1 / 0 | 0 / 1 / 0 | 14.681 [14.264, 15.012]ms | 7071.100 [6537.899, 9138.186]ms | 7035.177 [6535.939, 9135.996]ms | 157.562 [115.729, 170.446]MiB | 1 次，**20.66MiB** |
| 20000ms | 0 / 0 / 0 | 0 | 13.831 [13.484, 15.059]ms | 10862.311 [10851.030, 12552.341]ms | 10837.857 [10837.497, 12541.434]ms | 189.899 [184.061, 247.842]MiB | 0 次 |

- 5000ms 的 10 次 locked 逐次都等满约 **5004–5009ms** 才报错，发生时 WAL 从 3.94MiB 到 185.67MiB 都有。
- 10000ms 三场合计只余 1 次 locked（t=10.018s，WAL 20.66MiB，等满 10008.8ms）；另两场 0 locked，但成功写已经出现 6.5–9.1s 的锁等待。
- 20000ms 全部成功，但最大写等待到 **10.8–12.5s**，locked 不再下降，只是把超时换成了更长的阻塞。

**回答派发单的问题：提到 10000 之后 locked 是否真的下降？**

**下降明显，建议成立。** 三次运行里 locked 从 2–5 次/60s 降到 0–1 次/60s，错误同步降到 0–1；写 P95 不变（14.68ms），受影响的只有长尾。代价是最坏写等待从约 3.5–5.0s 变成 6.5–9.1s。考虑到写发生在对话结束后的反思器、不在用户读路径上，这个交换合理。**20000ms 不建议**：locked 已到 0，但写 max 到 12.55s，比 10000 多等 37–66%，没有额外收益。

## 4 · 工具改动

`tools/s3_26_wal_bench.py` 增量两处，旧行为不动：

1. **真实数据导入**：新增 `--import-memories PATH` 与 `--import-subject`（默认 `cyrene`）。逐行校验 `id/content/kind/created_at`，kind 必须在 `MemoryKind` 六个值内，`created_at` 统一成 UTC 秒级；写 `memories` + `source_refs`，**不写 events**；重复 id 会因主键冲突直接报错。导入信息（行数、kind 分布、正文长度、源文件 sha256）打印为 JSON。
2. **locked 时刻 WAL 采样**：`_record_error` 增加 `db / started_at / op_started_ns`，每次 `database is locked` 往 `Tally.locked_marks` 追加 `{t_s, wal_bytes, waited_ms, error}`。结果 JSON 的 `read.locked_marks` / `write.locked_marks` 可直接取用；报告会逐条打印。

**向后兼容**：`--build`、`--rows`、`--subjects`、`--events`、`--readers`、`--writers`、`--seconds`、`--scenario`、`--long-reader-seconds`、`--busy-timeout-ms`、`--subject`、`--seed`、`--sample-interval`、`--json-out` 的名称、默认值、语义全部未改（`--busy-timeout-ms` 是 S3-26 已有的参数，本单只使用，未新增）。旧命令实测：

```bash
python tools/s3_26_wal_bench.py --db /tmp/wal_synth50k.db --readers 2 --writers 0 --seconds 3
# read: ops=1141 errors=0 locked=0 rows/op=250.0; P95=9.796ms
```

本单全部 §2/§3 运行也都走旧参数组合，只有新导入用了新参数。路径守卫未动：`--db` / `--json-out` 仍必须解析到 `/tmp` 或 `/var/tmp`。未改 `src/**`、`adapters/sqlite_store.py`、迁移脚本。

## 5 · 原始数据

`docs/deliveries/S3-26b-data/`：

| 文件 | 内容 |
|---|---|
| `env.json` | 机器、SQLite/Python、连接里读出的 PRAGMA（含三档 timeout）、两库行数与 `integrity_check` |
| `part1-runs.csv` | §2 的 14 行（12 次 + 真实 32 读重复 2 次）逐次汇总 |
| `part2-timeout-runs.csv` | §3 的 18 行逐次汇总 |
| `part2-timeout-summary.json` | 6 个配置的中位/最小/最大，含每次 locked 值 |
| `raw/*.json` | 32 份原始结果，含 5s WAL 采样、checkpoint 尝试、`locked_marks` |

原始数据里只有延迟、WAL 字节和错误信息，不含任何记忆正文；`memories.jsonl` 未复制进工作树，导入用的 `/tmp` 库在交付前删除。

## 6 · 边界

- 只测单 subject 的线程/多连接，不测多进程写；2 vCPU 沙箱的绝对延迟不能直接外推到正式硬件。
- 真实库只有 268 条、没有 events；`source_refs` 是合成的，不改变读路径成本（读 SQL 不 join `source_refs`）。
- checkpoint 组的 locked 是“每秒主动 `TRUNCATE` + 长读”造出来的，不是生产默认 auto-checkpoint（PASSIVE）行为；它用于回答锁等待上限，不代表日常必现。
- `locked_marks` 的 WAL 字节是错误抛出瞬间对 `-wal` 文件取 `stat`，与 checkpoint 线程不是同一把锁，数值可能略滞后于实际时刻。

## 附 · 复跑

```bash
# 真实 268（导入时保留原 subject id；库必须落在 /tmp）
python tools/s3_26_wal_bench.py --db /tmp/wal_real268.db \
  --import-memories memories.jsonl --import-subject 100000000
python tools/s3_26_wal_bench.py --db /tmp/wal_real268.db --subject 100000000 \
  --readers 32 --writers 0 --seconds 60 --scenario read

# 50k 合成
python tools/s3_26_wal_bench.py --db /tmp/wal_synth50k.db --build --rows 50000
python tools/s3_26_wal_bench.py --db /tmp/wal_synth50k.db --subject cyrene \
  --readers 32 --writers 0 --seconds 60 --busy-timeout-ms 10000

# 2 写 + 10s 长读
python tools/s3_26_wal_bench.py --db /tmp/wal_synth50k.db --subject cyrene \
  --readers 0 --writers 2 --scenario checkpoint --long-reader-seconds 10 \
  --seconds 60 --busy-timeout-ms 10000
```
