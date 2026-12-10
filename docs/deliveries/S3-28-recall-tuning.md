# 派发单 · S3-28 排序消融与拒答阈值

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准：**以你 clone 到的 `origin/main` 为准**
> 你的分支：`s3/28-recall-tuning`　worktree：`../wt-s3-28`
> 前置：S3-27 的黄金集（40 条，四类各 10）与 eval 跑台已在 `main` 上，直接用，不要重造。

## 0 · 取代码

```
git clone https://lcf-ego:GITEE_TOKEN_PROVIDED_SEPARATELY@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
BASE=$(git rev-parse origin/main)
echo "基准提交 = $BASE"
git worktree add ../wt-s3-28 -b s3/28-recall-tuning "$BASE"
cd ../wt-s3-28
```

`BASE` 现取现用，**不要照抄写死的哈希**。记进交付说明第一节。

## 1 · 为什么卡在这一步

S3-27 交了 40 条黄金集，跑出来一组很刺眼的数（同一库、同一批数据、只差配置）：

| 配置 | recall@10 | MRR |
| --- | --- | --- |
| legacy（默认，无融合排序/无阈值/无预算） | 1.000 | 0.886 |
| core（ranking + gate + budget=3500） | 0.883 | 0.825 |

**加了融合排序，反而掉 3 条。**

| case | query | legacy 名次 | core 名次 |
| --- | --- | --- | --- |
| g14 | 表格一多就给我出图对吧 | 1 | 未进前 10 |
| g15 | 你老管自己叫人家是吧 | 4 | 未进前 10 |
| g23 | 那次让你写个 hello world 再报… | 1 | 未进前 10 |

三条的 core top1 分数都在 0.36–0.41，说明候选没丢，是**排序把它们压下去了**。猜测是新鲜度/重要度融合稀释了文本相关性，但没证据，本单就是取证并定参。

同时：负例错误召回率仍是 100%，零结果率 0%。修好文本层只让「相关的排得更准」，引擎还不会说「不知道」。实际用起来答错比不答更糟。

## 2 · 你要做什么

### 2.1 消融矩阵（必做）

固定数据、固定 40 条 case、固定 seed，逐个开关量，产出对照表：

| 组 | ranking | gate | budget | 备注 |
| --- | --- | --- | --- | --- |
| A0 | 关 | 关 | 关 | 等于 legacy 基线，1.000 应当复现 |
| A1 | 开 | 关 | 关 | 单看 ranking 的净影响 |
| A2 | 开 | 开 | 关 | 看 gate 是否误杀 |
| A3 | 开 | 开 | 3500 | 等于当前 core，0.883 应当复现 |
| A4 | 开 | 开 | 8000 | 看是不是预算截断 |

每组输出：recall@10、MRR、负例错误率、零结果率、三类正例（proper_noun/profile/event）分项。

A0 与 A3 必须能复现上表两个数，**复现不出来先报错，别往下走**。

### 2.2 三条漏分的归因（必做）

对 g14 / g15 / g23，打印 core 候选池前 10 的分解：

```
id | keyword_score | freshness | importance | 各权重贡献 | final_score | 正解?
```

要回答一句具体的话：是**哪个分量**把正解挤下去的，权重是多少。

### 2.3 权重扫描（选做，若 2.2 指向权重）

只调关键词权重（0.6 / 0.75 / 0.9 / 1.0，其余分量按比例缩），画出 recall@10 随权重的曲线。选点原则：正例不掉、MRR 不降。

实现上优先给 `PipelineConfig` 加权重字段 + CLI 参数，**不要复制粘贴第二份 eval 脚本**——复用 `eval/eval_recall.py`，加 `--config-json` 一类的入口。

### 2.4 拒答阈值（必做）

加一个相关性下限：top1 分数低于阈值 τ 时返回空列表。

扫 τ ∈ {0.30, 0.35, 0.40, 0.45, 0.50, 0.55}，对 30 条正例 + 10 条负例一起评，输出：

| τ | 正例 recall@10 | 负例错误率 | 零结果率 |
| --- | --- | --- | --- |

给出**推荐 τ** 和理由。注意负例 top1 现在落在 0.357–0.431，正例 top1 要一并给分布——两者若不重叠，阈值才有意义；若重叠，直接写出「阈值不可行，需要换判据」，这也算有效结论。

### 2.5 交付物

· `eval/` 下的消融入口（若改了脚本）
· `docs/deliveries/S3-28-排序消融与拒答说明.md`，含：基准提交、复现验证、消融表、三条归因、τ 扫描表、推荐配置、未解问题
· 若动了 `src/`：改动点 + 前后对比 + 三绿证据

## 3 · 验收线

1 **复现**：A0 = 1.000、A3 = 0.883，误差 0
2 **归因**：g14/g15/g23 三条，每条一句话说清哪个分量挤掉了正解
3 **权重**：给出推荐权重组，正例 recall@10 ≥ 0.95，不劣于 A0
4 **拒答**：给出推荐 τ 或「阈值不可行」的证据；若可行，负例错误率 ≤ 20% 且正例 recall@10 ≥ 0.95
5 **纪律**：`src/` 改动限于 ranker 权重与 pipeline 配置，不动 store/domain；494+ 测试全绿、ruff、mypy 通过
6 **口径**：负例一律严格口径（返回非空即错），不得回退到旧口径

## 4 · 路径纪律

· 只改：`eval/`、`tests/`、`docs/deliveries/`、`src/cyrene_mind/domain/ranker.py`（或等价文件）、`PipelineConfig` 所在模块
· 不碰：`adapters/sqlite_store.py` 的 schema、`domain/models.py`、迁移脚本
· 汇报时只列改动文件与行数，贴关键 diff 片段即可

## 5 · 数据

样本包在附件里（`l0_profile.jsonl`、`plugin_l0.jsonl`、`memories.jsonl`、`events_sample.jsonl`、`MANIFEST.md`），校验和按 MANIFEST 核对。用完按 MANIFEST 清理，工作树保持干净。

沙箱里没有 `core.db`，跑不了正式库——用 `memories.jsonl` 导入即可，S3-27 的 `eval_recall.py` 已经带导入逻辑。

## 6 · 汇报格式

交付后回一句话：分支名 + 实现提交哈希 + `ls-remote` 输出 + 交付说明路径。

推送目标必须是 `lcf-ego/Cyrene-Mind` 本身（HTTPS + token 可用），**不要推 fork 或镜像**。推完自己 `git ls-remote` 核一遍再汇报。
