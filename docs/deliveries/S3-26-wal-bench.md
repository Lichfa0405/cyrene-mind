# 派发单 · S3-26 WAL 并发压测

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准：**以你 clone 到的 `origin/main` 为准**
> 你的分支：`s3/26-wal-bench`　worktree：`../wt-s3-26`

## 0 · 取代码

```
git clone https://lcf-ego:GITEE_TOKEN_PROVIDED_SEPARATELY@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
BASE=$(git rev-parse origin/main)
echo "基准提交 = $BASE"
git worktree add ../wt-s3-26 -b s3/26-wal-bench "$BASE"
cd ../wt-s3-26
```

`BASE` 现取现用，**不要照抄写死的哈希**。记进交付说明第一节。

## 1 · 为什么卡在这一步

S3-23 落地 SQLite 持久层时留了一句没验的话：**「并发写压力下是否会出现锁等待」**。

现在库是 WAL、12.7MB、4929 events、268 memories，线上只有一个常驻进程在用：每轮对话前读一次（高频短事务），对话结束后写一次（低频长一点）。

WAL 读写不互斥，但 checkpoint 会被长读事务挡住。读事务不断，WAL 就一直涨，最后那次 checkpoint 要写很久——用户侧看到的是「偶尔卡一下」，但没人量过多少毫秒、在什么并发下出现。

本单就是去把「偶尔卡一下」变成数字，并回答 `busy_timeout` 该设多少。

## 2 · 你要做什么

### 2.1 写 `tools/s3_26_wal_bench.py`

```
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --build --rows 50000
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 32 --writers 0 --seconds 60
```

三组负载：

1 **纯读**：8 / 16 / 32 并发，各 60s，每次一条 `WHERE subject_id=?` 取候选再取 10 条
2 **读写混合**：2 写 + 8 读，120s
3 **checkpoint 干扰**：一个长读事务持 10s，同时跑写，看 checkpoint 是否被挡

每组记：P50 / P95 / P99、错误数、`database is locked` 次数。
每 5 秒采样：WAL 字节数、最长未结束读事务时长。

硬性要求：

1 **只压副本**：`--db` 不在 `/tmp` 或 `/var/tmp` 之下的，脚本直接拒绝运行
2 **合成库自带**：`--build` 按 `src/cyrene_mind/adapters/sqlite_schema.py` 的表结构建库，正文用随机中文拼，长度分布贴合真实（画像短、事件长），**固定随机种子**
3 **数字优先**：结论写「32 并发 P95 = 12.4ms」，不写「表现良好」
4 **可复跑**：一条命令得到同量级结果（±30% 内）
5 **不引重依赖**：标准库 `sqlite3` + `concurrent.futures`

### 2.2 数据从哪来（重要：不需要真实库）

**主压测用脚本自造的合成库，不依赖任何真实数据。** 真实库现在只有 268 条，根本压不出问题；5 万条才有意义。

派单人可能另附 `memories.jsonl`（268 条）作**可选对照**——有就用它灌一个小库跑一遍，说明「当前规模下的延迟」，用来判断合成库是否偏乐观。

**没有真实数据不影响本单交付。**

### 2.3 报告

`docs/deliveries/S3-26-WAL压测报告.md`，六节：

0 · 结论（三个问题各一句带数字）
1 · 环境（SQLite 版本、`journal_mode` / `synchronous` / `busy_timeout` 三个 PRAGMA 值、核数、内存）
2 · 三组延迟表
3 · WAL 增长曲线（附采样数据）
4 · 现象（尖峰时刻与当时 WAL 大小）
5 · 建议（`busy_timeout` 推荐值、要不要定时 checkpoint、依据）

必须回答：

· 32 并发读 P95 多少？（注入路径上超过 50ms 已明显）
· 读写混合下 WAL 会不会无限涨？多少开始拖慢读？
· 现在的 `busy_timeout` 够不够？给推荐值和理由

## 3 · 允许改的路径

- `tools/s3_26_wal_bench.py`（新建）
- `docs/deliveries/S3-26-WAL压测报告.md`（新建）

## 4 · 禁止改的路径

- `src/cyrene_mind/**`、`eval/**`、`tests/**`
- 任何既有 `.db`；`main` 分支
- 脚本不许对 `/tmp`、`/var/tmp` 之外的路径做写操作

> 需要改 `sqlite_store.py` 的 PRAGMA 才能达标时，**停下来提案**并附实测数据。

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs        # 原有测试不能红
ruff check .
mypy src
```

外加复跑：

```
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 32 --writers 0 --seconds 60
python tools/s3_26_wal_bench.py --db /tmp/wal_synth.db --readers 8 --writers 2 --seconds 120
```

预期：两次跑完都打印延迟分布；报告 P95 与复跑同量级。

## 6 · 交付

**推送目标只有一个**：`git@gitee.com:lcf-ego/Cyrene-Mind.git`。
推到沙箱仓库、镜像、fork 都算没推——派发方会在**这个**仓库上 `git ls-remote` 核对。

```
git push origin HEAD:s3/26-wal-bench
git ls-remote origin refs/heads/s3/26-wal-bench
```

推不上去就 `git bundle create s326.bundle "$BASE"..HEAD` 传回文件。

交付说明单独一次 `docs(deliveries)` 提交，写清：基准提交、三组实测数、WAL 峰值、`busy_timeout` 推荐值、没解决的部分（例如多进程写会不会比多线程更糟）。

最后一条消息只报四行：分支、实现提交哈希、ls-remote 输出、交付说明路径。
