# 派发单 · S3-20 七个应用层模块接入 Service 与存储

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`c38fb27`
> 你的分支：`s3/20-wire-pipeline`　worktree：`../wt-s3-20`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-20 -b s3/20-wire-pipeline c38fb27
cd ../wt-s3-20
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 时段约定

你是 deepseek flash。工作日 **9:00–12:00、14:00–18:00 是高峰**；重活排 **12:00–14:00、18:00 之后与周末**。
这一份是 Stage 3 最关键的一步，建议在低谷时段一口气做完，别在高峰反复跑全量变异。

---

## 1 · 为什么这一份最重要

Stage 3 前面六个任务一共产出了七个纯逻辑模块，全部验收通过、全部有变异测试护着：

```
application/extraction.py     规则优先的记忆抽取
application/dedup.py          内容哈希预去重
application/recall.py         三路打分 + source_refs 出口门
application/budget.py         确定性字符预算
application/consolidation.py  离线巩固规划
application/profile_version.py 属性级版本并发
application/service.py        现有用例层（还是「直进直出」）
```

问题是：**它们没有一个人被调用过。** 现在的 `service.record()` 直接把记录塞给 Repository，
`recall()` 直接把 Repository 的返回丢回去。上面七个模块跑不在任何真实路径上。

这一步要做的，就是让它们真正串起来。做完之后，评测才有东西可测。

## 2 · 你要做什么

在 `service.py` 里接两条管线，**不改 Ports 签名、不改 DTO**。

### 2.1 写入管线：`record()`

```
EventEnvelope
  → MemoryExtractor.extract()      得到候选 MemoryRecord（0..N）
  → DedupPlanner.plan()            同一批内去重，得到 keep / drop / conflicts
  → Repository 写入 keep
  → 返回 RecordOutcome(candidates, kept, dropped, conflicts, write_failures)
```

硬性要求：

1 **抽取失败不能阻断原始事件**：抽取器抛异常时，记一条 `extraction_error`，
   并退化为「把整条事件作为一个候选」写入（原文可追溯比「什么都不记」好）
2 **去重只在同一批内做**，不跨批比较（跨批靠 Repository 的 idempotency_key）
3 **冲突不吞**：`conflicts` 必须原样返回给调用方，不能只写日志
4 **写入部分失败要如实报告**：先写入成功的保留，失败的进 `write_failures`，不要整体回滚（跨存储无事务，见 ADR-0002）
5 **`source_refs` 为空时不写入**，按 S3-03 的出口门逻辑处理，并计入统计

### 2.2 召回管线：`recall()`

```
query
  → Repository.recall()            拿候选（可以是宽召回）
  → HybridRanker.rank()            三路打分融合
  → RecallGate.apply()             source_refs 出口门
  → fit(blocks, max_chars)         字符预算裁剪
  → RecallResult(ranked, gated, trimmed, stats)
```

硬性要求：

1 **顺序不可变**：排序 → 出口门 → 预算。不许先裁剪再排序
2 **`vector_scores` 可选**：Repository 提供就传，不提供就传 None，让权重自动分摊
3 **被预算裁掉的条目要留痕**：`Trimmed.dropped_blocks` 原样返回，不许静默丢
4 **空路径稳定**：无候选、全被门拦下、预算为 0，三种情况都返回空结构而不抛异常

### 2.3 一致性要求

1 两条管线都必须**可关**：`PipelineConfig(enable_extraction=True, enable_dedup=True, enable_ranking=True, enable_gate=True, enable_budget=True)`，
   每个开关关掉时退化成旧行为。这是给回滚留的路
2 全部开关关闭时，`record()` 与 `recall()` 的行为必须与 `c38fb27~1` 的旧实现**逐字段一致**（写测试证明）
3 时间一律从注入的 `Clock` 取，不调 `datetime.now()`
4 不新增任何第三方依赖

## 3 · 允许改的路径

- `src/cyrene_mind/application/service.py`（改成管线编排）
- `src/cyrene_mind/application/pipeline.py`（新建，放 PipelineConfig 与编排辅助）
- `tests/test_pipeline.py`（新建，管线集成测试）
- `tests/test_service.py`（改动以适配，旧断言不得删弱，只能加强）
- `docs/deliveries/S3-20-交付说明.md`

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`（契约不变）
- `application/{extraction,dedup,recall,budget,consolidation,profile_version}.py`（六个模块不得修改）
- `adapters/**`、`tests/conftest.py`、其他既有测试
- `main` 分支

> 如果你发现某个模块的接口不足以完成接线，**停下来提案**，不要顺手改它。
> 那说明它的契约有缺口，属于另一个任务。

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

必须覆盖：

· 一条「我叫###，学 CS」的事件 → 抽取 1 条 → 写入 1 条 → `RecordOutcome.kept` 有 1 条
· 两条内容相同仅空白不同的事件 → 只写 1 条，`dropped` 有 1 条
· 抽取器抛异常 → 事件仍被写入，`extraction_error` 非空
· 候选无 `source_refs` → 不写入，统计里有记录
· 三个同分候选 → 排序结果按时间与 id 稳定
· 无 `source_refs` 的候选在召回时被门拦下并计数
· 预算 10 字符时输出不超长且路径类 token 不被切断
· 全部开关关闭 → 与旧行为一致
· `recall` 先排序后裁剪（构造一个「裁剪后顺序被打乱」的反例来证明顺序正确）

## 6 · 交付

必须真推：`git push -u origin s3/20-wire-pipeline`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交，并写清：
每处接线的位置（文件:行号）、开关关闭时的退化行为、以及你认为还没接上的部分。

最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
