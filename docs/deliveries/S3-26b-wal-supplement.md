# 派发单 · S3-26b WAL 压测补测

> 自包含补单。仓库：Cyrene-Mind（私有）　基准：**以你 clone 到的 `origin/main` 为准**
> 你的分支：`s3/26b-wal-supplement`（新分支，从 `origin/main` 起）
> 前置：S3-26 已交 `s3/26-wal-bench`（工具 + 报告，5 万条合成库结论已收）。本单只补两处缺口。

## 0 · 取代码

```
git clone https://lcf-ego:GITEE_TOKEN_PROVIDED_SEPARATELY@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
BASE=$(git rev-parse origin/main)
echo "基准提交 = $BASE"
git worktree add ../wt-s3-26b -b s3/26b-wal-supplement "$BASE"
cd ../wt-s3-26b
```

`BASE` 现取现用，**不要照抄写死的哈希**，记进交付说明。

`tools/s3_26_wal_bench.py` 已在 `main` 上，直接复用，不要重写第二份。

## 1 · 补什么

S3-26 交的报告有两处只做了一半，本单把它补齐。

### 1.1 真实规模对照（缺整块）

报告原文：「可选 `memories.jsonl`（268 条真实数据）本次没有提供，因此没有做『当前规模』的对照」。

现在数据给你了（附件 `memories.jsonl`，268 条，按 MANIFEST 核校验和）。

要做两件事：

1 **导入 268 条真实数据，重跑报告里那三组**（纯读 1/8/16/32 并发、混合 8 读 + 2 写、checkpoint 干扰）
2 **与 5 万条合成库逐项对照**，输出一张双列对比表：同样并发下 P50/P95/P99、locked 次数、WAL 峰值

要回答一句具体的话：**现网规模（268 条）下，32 并发读那档 285.6ms 的劣化还存不存在？** 若不存在，报告的「32 并发线性劣化」结论就要收窄成「仅大规模下成立」。

注意：真实数据没有 `events`，`source_refs` 也需要合成——导入时按 `eval/eval_recall.py` 里的现成写法处理，不要另造一套。

### 1.2 busy_timeout 建议未验证（有建议无证据）

报告建议 `busy_timeout` 5000 → 10000ms，但没跑过 10000 的对照。

要做：

1 用 `--busy-timeout` 参数（没有就加）分别跑 5000 / 10000 / 20000 三档
2 只跑最吃锁的那组：**32 并发读** 与 **2 写 + 10s 长读**，各 60 秒
3 每档记录：locked 次数、错误数、P95、最大锁等待

要回答：提到 10000 之后 locked 是否真的下降？如果下降不明显，直接写「建议不成立，维持 5000」，这也算有效结论——**不要为了迎合原建议而选择性汇报**。

## 2 · 硬性要求

1 **串行跑，不要并行**：这台机器 2 vCPU，压测期间不要跑其它重活，否则延迟数据不可信。每次改配置跑之前先说明当前没有并行任务。
2 **每档至少 3 次**，报中位数与区间，不报单次值
3 **环境必须记账**：SQLite 版本、`PRAGMA` 实际生效值（从连接里读出来，不是照抄配置）、机器规格
4 若某档出现 `database is locked`，记录**发生时刻的 WAL 大小**——这是 S3-26 报告里最有价值的做法，沿用

## 3 · 交付物

· `docs/deliveries/S3-26b-WAL补测说明.md`，含：基准提交、双列对照表、三档 timeout 表、结论（每条一句话）
· 若给工具加了参数：`tools/s3_26_wal_bench.py` 的改动点 + 向后兼容说明（旧命令必须还能跑）
· 原始采样数据：`docs/deliveries/S3-26b-data/` 下放 CSV 或 JSON，别只贴结论

## 4 · 路径纪律

· 只改：`tools/s3_26_wal_bench.py`、`tests/`、`docs/deliveries/`
· 不碰：`src/` 任何文件、`adapters/sqlite_store.py`、迁移脚本

## 5 · 数据

附件：`memories.jsonl`（268 条）、`MANIFEST.md`（校验和）。用完按 MANIFEST 清理，工作树保持干净。

## 6 · 汇报格式

交付后回一句话：分支名 + 实现提交哈希 + `ls-remote` 输出 + 交付说明路径。

推送目标必须是 `lcf-ego/Cyrene-Mind` 本身（HTTPS + token 可用），**不要推 fork 或镜像**。推完自己 `git ls-remote` 核一遍再汇报。
