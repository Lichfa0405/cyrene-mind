# 派发单 · S3-03 混合召回与 source_refs 出口

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`c64da90`
> 你的分支：`s3/03-hybrid-recall-and-source-gate`　worktree：`../wt-s3-03`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-03 -b s3/03-hybrid-recall-and-source-gate c64da90
cd ../wt-s3-03
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 时段约定（重要）

你用的是 deepseek flash。工作日 **9:00–12:00 与 14:00–18:00 是高峰**，积分消耗高。
重活（全量测试矩阵、长时间跑批、反复大改）请排在 **12:00–14:00、18:00 之后与周末**。

白天高峰期如果只是写代码和跑单个测试，照常推进没问题；但别在高峰时段反复重跑整套与全量变异。

## 1 · 背景

现在 Core 的召回是「仓库给什么就是什么」：顺序、打分都在 Adapter 里决定，Core 不参与排序，
也没有出口检查。结果是两条隐患：

· 排序不可解释，召回质量没法在 Core 内改进
· 没有 `source_refs` 的记录也会被塞进上下文，事后无法追「这句话从哪来」

宿主实测（`docs/migration/05_宿主实测数据_20261204.md`）也显示，旧插件的召回是靠向量命中数决定的，
L1 召回命中 8/113 就是它的现状。

## 2 · 你要做什么

新建 `src/cyrene_mind/application/recall.py`，**不改 Ports**。

1 `HybridRanker`
　· 输入：查询串、候选 `MemoryRecord` 序列、（可选）`vector_scores: Mapping[str, float]`
　· 三路打分各自归一到 0–1，再按固定权重融合：
　　关键词命中（查询词出现在内容里的比例）、时间新鲜度（越新越高，按可配置半衰期）、
　　向量相似度（若未提供该路，权重按比例分摊给另两路，不得出现空路）
　· 输出 `RankedRecall(items, stats)`，`items` 每项含：record、总分、三路分解分、命中词
　· 排序确定性：分数降序 → 时间降序 → record_id 升序，三级兜底保证稳定
2 `source_refs` 出口门
　· `RecallGate.apply(items)`：`source_refs` 为空的记录**不得进入下游注入**
　· 被拦的条目不能静默丢弃，要进 `stats.dropped_no_refs` 并保留其 record_id 供审计
　· 门的位置固定在「排序之后、返回之前」
3 统计：候选数、返回数、无来源被拦数、三路平均贡献

## 3 · 允许改的路径

- `src/cyrene_mind/application/recall.py`（新建）
- `tests/test_recall.py`（新建）
- `docs/deliveries/S3-03-交付说明.md`

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`、`application/service.py`
- `application/extraction.py`、`application/dedup.py`（前序任务产物）
- `adapters/**`、`tests/conftest.py`、其他既有测试
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

必须覆盖：同分时按时间与 record_id 稳定排序、关键词与新鲜度确实影响结果、
不提供向量分时权重正确分摊、`source_refs` 为空的记录被拦下并计数、
全空候选、全被拦下（返回空但不抛异常）、同一输入重复调用结果完全一致。

## 6 · 交付

必须真推：`git push -u origin s3/03-hybrid-recall-and-source-gate`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
