# 派发单 · S3-27 召回黄金集

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准：**以你 clone 到的 `origin/main` 为准**
> 你的分支：`s3/27-golden-set`　worktree：`../wt-s3-27`

## 0 · 取代码

```
git clone https://lcf-ego:GITEE_TOKEN_PROVIDED_SEPARATELY@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
BASE=$(git rev-parse origin/main)
echo "基准提交 = $BASE"
git worktree add ../wt-s3-27 -b s3/27-golden-set "$BASE"
cd ../wt-s3-27
ls eval/          # 若这目录不存在，见 2.3 的处理方式
```

`BASE` 现取现用，**不要照抄写死的哈希**。把这个值记进交付说明第一节。

## 1 · 为什么卡在这一步

改召回一直靠肉眼看几条样例下结论，没有量化基线。

今天有了一条当场证据：同一条真实 query（关于「派单交给 agent」），两条路径各取前三条——

· 老路径（插件 `recall.py`）：周五把三单挂给 agent / 工作区挂 openlist / 搁置 dsh 计划 —— 全切题
· Core（`service.recall`）：不升测试版 / 流水灯烧录 / L0 被反思器污染 —— 全跑偏

根因后来查到了（中文按空白切词 → 全 0 分 → 按 id 字典序），但**「改好之后好到什么程度」仍然说不出口**，因为手里没有基线。

本单就是补这个基线。往后任何召回改动，跑一遍这台秤就知道有没有变好。

## 2 · 你要做什么

### 2.1 造 40 条 case → `eval/golden_set.json`

四类各 10 条：

1 **专名与常量** —— 路径、端口、容器名、库文件名、IP
2 **画像与偏好** —— 作息、输出格式、称呼、禁忌、外派倾向
3 **事件回忆** —— 用**当时的说法**问，不要用总结后的说法
4 **负例** —— 库里确实没有的东西（例如「我的驾照号码」），期望召回为空或明显无关

每条：

```json
{"id":"g01","category":"proper_noun","query":"…",
 "expected_memory_ids":["…"],"expected_keywords":["…"],
 "why":"…","source_ref":"events:m-abc123"}
```

硬性要求：

1 **query 必须来自真实对话**，去 `events_sample.jsonl` 翻原话改写。不许写「请列出所有关于 X 的记忆」这类评测腔
2 每条给 `why`；`expected_memory_ids` 与 `expected_keywords` 至少一个，宁可给关键词也不许瞎填 id
3 **四类必须齐**。从 40 降到 30 也不许灌水凑数
4 **负例要真负**：先在 `memories.jsonl` 里搜一遍确认没有，再写进来

### 2.2 评分脚本 `eval/eval_recall.py`

```
python eval/eval_recall.py --memories uploads/memories.jsonl --cases eval/golden_set.json --k 10 --out /tmp/report.json
```

· 输出 recall@k、MRR、按四类分列、负例错误召回率
· 打印表格 + 写 JSON（JSON 要含每条命中情况，掉分时能看出掉在哪）
· 纯标准库；只读输入文件

**关于「跑哪个召回器」**：你的沙箱里没有 `core.db`，跑不了真实的 `service.recall`。
所以脚本按这个顺序选：

1 如果仓库里有可导入的 `cyrene_mind.adapters.sqlite_store`，用它建内存 SQLite 库灌 `memories.jsonl`，跑真实召回
2 否则退回一个**明确标注的基线实现**：中文二元组 + 关键词覆盖打分（与本单附录一致），并在输出里打印 `engine=baseline_bigram`

**两种都要在报告里写明用的是哪个**，不许含糊。基线分数不是最终结论，是「换回真库后可对照的锚点」。

### 2.3 如果 `eval/` 目录不存在

上一轮有 agent 报告该目录已存在（`eval/schema.py`、`metrics.py`、`runner.py`）。若你的 `BASE` 里没有，**就新建 `eval/golden_set.json` 与 `eval/eval_recall.py`**，并在交付说明写明「基准提交里无 eval harness，本单新建」。不要为了凑目录去改别人的文件。

### 2.4 数据从哪来（重要：不在你的机器上）

**沙箱里没有 `core.db`。** 派单人另发两个附件：

| 文件 | 条数 | 字段 |
| --- | --- | --- |
| `memories.jsonl` | 268 | `id, kind, content, importance, created_at`（`kind` 分 `episodic` 223 / `semantic` 45） |
| `events_sample.jsonl` | 600 | `id, kind, content, occurred_at, source_system` |

必须知道的两件事：

1 这是**脱敏样本**，不是原库。别去找 `core.db`，别猜路径
2 events 只有 600 条，原库 4929 条——写进报告「偏差」一节

**没收到附件时**：交脚本、schema 与 5 条示范 case，其余 35 条标「待数据」。不算返工。

### 2.5 说明

`docs/deliveries/S3-27-黄金集说明.md`：四类分布、走的是哪个引擎（真库 or 基线）、基线三个数、最没把握的 case、样本偏差。

## 3 · 允许改的路径

- `eval/golden_set.json`（新建或补齐）
- `eval/eval_recall.py`（新建）
- `docs/deliveries/S3-27-黄金集说明.md`（新建）

## 4 · 禁止改的路径

- `src/cyrene_mind/**`（只造秤，不改被称的东西）
- `tests/**`、`tools/**`、`main` 分支、任何 `.db`

> 发现召回 bug 时写进说明的「疑点」一节，不要顺手去修实现。

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs        # 原有测试不能红
ruff check .
mypy src
```

外加跑分：

```
python eval/eval_recall.py --memories uploads/memories.jsonl --cases eval/golden_set.json --k 10 --out /tmp/report.json
python -c "import json;d=json.load(open('/tmp/report.json'));print(d['meta'],d['overall'])"
```

预期：40 条全部有结果；`overall` 含 recall@10、MRR、负例错误率；报告数字与本条命令一致。

## 6 · 交付

**推送目标只有一个**：`git@gitee.com:lcf-ego/Cyrene-Mind.git`。
推到沙箱仓库、镜像、fork 都算没推——派发方会在**这个**仓库上 `git ls-remote` 核对。

```
git push origin HEAD:s3/27-golden-set
git ls-remote origin refs/heads/s3/27-golden-set
```

推不上去就 `git bundle create s327.bundle "$BASE"..HEAD` 传回文件。

交付说明单独一次 `docs(deliveries)` 提交，写清：基准提交、四类分布、引擎选择、基线三个数、样本偏差。

最后一条消息只报四行：分支、实现提交哈希、ls-remote 输出、交付说明路径。
