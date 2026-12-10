"""Stage 3 排序候选：纯关键词权重（1.00 / 0.00 / 0.00）。

只作为 Stage 3 旁路与离线评测的**候选配置**存在。这里不修改
``PipelineConfig`` 的默认字段，也不改 ``DEFAULT_WEIGHTS``。

调用约定：**必须显式传入已启用精排的 base 配置**。``PipelineConfig()`` 出厂时
``enable_ranking=False``，直接拿它当底会绕过精排、走旧的仓库顺序路径，权重
根本不会生效——所以本模块不接受「不给 base」的用法。

依据（Core Issue #3 两轮离线回放，同一一致性副本）：

* 题集一（10 正 5 负）：默认 recall@10 0.20 → 纯关键词 0.90，MRR 0.20 → 0.725
* 盲测二（12 正 6 负，配置冻结后跑）：默认 0.833 / 0.473 → 纯关键词 1.000 / 0.958
  （12 题里 11 题进第 1，1 题第 2）

已知边界（不在本模块解决）：

* 负例误召不因权重下降；「词面重叠但缺事实」的负例分数仍高于多数正例，
  拒答需要结构性判据，另案处理
* 分数尺度整体下移（平均 top1 0.438 → 0.339），沿用旧阈值会失效
* 中文改写类查询在纯关键词下仍可能落榜，需语义通道，未在本轮范围
"""

from __future__ import annotations

from dataclasses import replace

from cyrene_mind.application.pipeline import PipelineConfig
from cyrene_mind.application.recall import RecallWeights

STAGE3_RECALL_WEIGHTS: RecallWeights = RecallWeights(
    keyword=1.0, freshness=0.0, vector=0.0
)
"""Stage 3 候选权重：只用关键词通道，freshness 与 vector 均置零。"""


def stage3_pipeline_config(base: PipelineConfig) -> PipelineConfig:
    """返回一份 Stage 3 用的配置副本，除 ``recall_weights`` 外与 ``base`` 相同。

    ``base`` 必须显式给出且已打开精排（``enable_ranking=True``）；否则本函数
    抛 ``ValueError``，避免「设了权重却走旧路径」的静默失效。入参不会被就地
    修改。
    """
    if base is None:
        raise ValueError(
            "stage3_pipeline_config() 需要显式传入已启用精排的 base 配置"
        )
    if not base.enable_ranking:
        raise ValueError(
            "stage3_pipeline_config() 的 base 必须开启 enable_ranking，"
            "否则召回走旧路径、候选权重不生效"
        )
    return replace(base, recall_weights=STAGE3_RECALL_WEIGHTS)


__all__ = ["STAGE3_RECALL_WEIGHTS", "stage3_pipeline_config"]
