# 派发单 · S3-05 离线巩固与 L1 升降

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`996869f`
> 你的分支：`s3/05-consolidation-and-promotion`　worktree：`../wt-s3-05`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-05 -b s3/05-consolidation-and-promotion 996869f
cd ../wt-s3-05
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 时段约定

你是 deepseek flash。工作日 **9:00–12:00、14:00–18:00 是高峰**，积分消耗高。
重活（全量矩阵、反复变异、长时间跑批）排在 **12:00–14:00、18:00 之后与周末**。
白天高峰期写代码、跑单个测试没问题，但别在高峰窗口反复重跑整套。

## 1 · 背景

现在记忆只进不出：L1 工作记忆 108 条、L2 事件 220 条、`auto_facts` 1056 条，全靠召回时打分自然筛。
后果有两个：重要的旧事实会因为「不够新」被永久压住；而不重要的新内容会一直堆积。

R2 调研里 MemOS 的 `DreamAction`（create/update/merge/archive + rationale）和 Letta 的 sleep-time 游标
都指向同一件事：**巩固要作为一个可重放、可审计的批次动作**，而不是写库时的顺手清理。

## 2 · 你要做什么

新建 `src/cyrene_mind/application/consolidation.py`，**纯函数式规划器，不写库、不改 Ports**。

1 `ConsolidationPolicy`
　· `l1_capacity`（默认 20）、`promote_threshold`（默认 0.75）、`archive_ratio`（默认 0.2）、
　`decay_half_life`（默认 7 天）、`min_keep_per_kind`（默认 1）
2 `plan(state: ConsolidationState) -> ConsolidationPlan`
　· 输入：当前 L1 条目、L2 条目、`as_of` 时间
　· 输出三类动作，每类都带 `rationale`（一句话说明为什么）：
　　`promote`：L1 → L2（达阈值且非短期任务态）
　　`archive`：L2 → 归档（低于衰减后阈值，且同 kind 已有更新版本）
　　`keep`：明确保留（含被 `min_keep_per_kind` 兜住的）
　· **硬约束**：同 `kind` 至少保留 `min_keep_per_kind` 条，任何情况下不硬删
3 衰减：`score = base_score * 0.5 ** (age_days / decay_half_life)`，`base_score` 取 importance；
　时间戳一律从入参取，**不得读系统时钟**
4 可重放：同一 `state` + 同一 `as_of` 调用两次，结果必须逐字节一致
5 统计：各类动作数、总条数前后、被兜底保留数、平均衰减分

## 3 · 允许改的路径

- `src/cyrene_mind/application/consolidation.py`（新建）
- `tests/test_consolidation.py`（新建）
- `docs/deliveries/S3-05-交付说明.md`

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`、`application/service.py`
- `application/{extraction,dedup,recall,budget}.py`（前序产物）
- `adapters/**`、`tests/conftest.py`、其他既有测试
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

必须覆盖：达标者被提升、低于阈值者被归档、同 kind 只留一条时兜底生效（不能删空）、
衰减公式在 0 / 1 / 7 天三个点的数值正确、两次调用结果完全相同、
`as_of` 前移导致分数变化、空 L1 与空 L2 各自不抛异常、每个动作都有非空 rationale。

## 6 · 交付

必须真推：`git push -u origin s3/05-consolidation-and-promotion`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
