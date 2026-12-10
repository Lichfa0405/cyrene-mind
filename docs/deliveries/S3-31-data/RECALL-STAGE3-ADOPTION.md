# Stage 3 排序候选：纯关键词 1.00 / 0.00 / 0.00

## 采纳范围

- 新增 `eval/stage3_profile.py`：`STAGE3_RECALL_WEIGHTS = RecallWeights(1.00, 0.00, 0.00)` 与 `stage3_pipeline_config(base)`
- 仅作为 **Stage 3 旁路与离线评测的候选配置**；`PipelineConfig` 的 `recall_weights` 默认仍为 `None`，`DEFAULT_WEIGHTS`（0.45 / 0.25 / 0.30）与 `FusionWeights` 均未改动
- 拒答规则另案并行，本 PR 不含阈值、不含门控改动

## 调用约定（本轮修订）

`stage3_pipeline_config(base)` **必须显式传入已开启精排的 base**：

- `PipelineConfig()` 出厂是 `enable_ranking=False`，直接当底会绕过精排、走仓库顺序旧路径，权重不生效
- 因此：不传 base → `TypeError`；传 `None` → `ValueError`；传 `enable_ranking=False` 的 base → `ValueError`
- 传参不会被就地修改，返回的是 `dataclasses.replace` 出来的副本

## 依据（Core Issue #3）

| 轮次 | 题量 | 默认 recall@10 / MRR | 1/0/0 recall@10 / MRR |
| --- | --- | --- | --- |
| 第一轮（10 正 5 负） | 15 | 0.20 / 0.20 | 0.90 / 0.725 |
| 盲测第二轮（12 正 6 负，配置先冻结） | 18 | 0.833 / 0.473 | 1.000 / 0.958 |

盲测明细：12 条正例里 **11 条进第 1、1 条第 2**。三轮确定性一致，`k=5 / 10 / 20` 下结论稳定。

## 有效权重实测

通过真实 `MemoryApplicationService.recall()` 读出 `stats.effective_weights`，不是只看配置对象：

- 常规查询：`keyword 1.000 / freshness 0.000 / vector 0.000`
- 「最早」（earliest）意图：仍为 `1.000 / 0.000 / 0.000`，新鲜度没有因为意图重排被重新拉回来
- 「最新」（latest）意图：同上
- 「旧值纠正」这类中性查询（neutral）：同上

这条很关键——候选一旦被意图重排覆盖，纯关键词就白设了，所以三类意图都做了回归。

## 已知边界（不要当成已解决）

1. 负例误召不因权重下降，严格口径仍 5/5 与 6/6 非空
2. 「词面重叠但缺事实」的负例分数（0.378、0.464）高于多数正例，**单阈值切不开**，需命中密度/证据条数一类结构性判据
3. 分数整体下移（平均 top1 0.438 → 0.339），沿用旧阈值会失效
4. 中文改写类查询在纯关键词下仍可能落榜，属语义通道范围

## 回滚

生产路径不读本模块；停用 Stage 3 侧传入的 `stage3_pipeline_config(base)` 即可回退。

## 验证

```bash
PYTHONPATH=src python -m pytest tests/test_stage3_profile.py -q
```

10 条测试：候选权重生效、默认配置未变、缺 base / 传 None / 未开精排三种拒绝、除 `recall_weights` 外字段一致、不就地修改入参、真实召回下有效权重为 1/0/0 且命中期望记忆、三类时间意图不恢复新鲜度权重。
