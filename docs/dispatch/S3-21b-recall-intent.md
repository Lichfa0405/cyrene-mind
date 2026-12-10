# 派发单 · S3-21b 召回意图通道（时序切片救火）

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`7d5e9a0`
> 你的分支：`s3/21b-recall-intent`　worktree：`../wt-s3-21b`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-21b -b s3/21b-recall-intent 7d5e9a0
cd ../wt-s3-21b
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 1 · 现成的证据，先看清楚

S3-21 的评测报告（`eval/results/results.md`）里有一行触目惊心的数字：

```
时序   legacy    recall@5 = 1.000
时序   pipeline  recall@5 = 0.000
时序   no_rank   recall@5 = 1.000
```

`no_rank` 只关掉了排序，预算照样裁到 240 字符，它就能拿到 1.000。
所以这不是预算问题，是**三路打分本身把一个整切片打到零分**。

原因很直白：`application/recall.py` 的打分里有 freshness 通道（越新越靠前），
却没有意图通道。用户问「我最早说的是什么时候」，打分器仍然把最新那条顶上来，
而正确答案是早期版本，于是 20 题全灭。

## 2 · 你要做什么

### 2.1 意图分类（`application/recall.py` 内新增，纯函数、确定性）

```
QueryIntent  =  EARLIEST | LATEST | NEUTRAL
```

判据只许用正则，不许调模型、不许引依赖：

· `EARLIEST`：`最早 / 第一次 / 初次 / 之前 / 原来 / 当初 / 一开始 / 曾经的 / 起初`
· `LATEST`：`最新 / 现在 / 目前 / 最近 / 如今 / 当前 / 改成了 / 变成`
· 两者都命中 → `NEUTRAL`（不猜，宁可不偏）
· 都不命中 → `NEUTRAL`

### 2.2 权重调制（不许改打分公式的结构）

· 现有三路权重：关键词、时间（freshness）、重要度 —— 结构不动，公式不动
· 意图只做**权重重分配**：
　· `EARLIEST`：freshness 权重降到基线的一个小比例，把省下的权重按原比例分给另两路
　· `LATEST`：freshness 权重上调（同样从另两路按比例取）
　· `NEUTRAL`：**权重与当前实现逐字段一致**
· 重分配后权重和必须仍为 1.0（浮点用 `math.isclose` 断言）
· 调制参数放进一个 `IntentWeights` 数据类，数值集中，不许散落在函数体里

### 2.3 次要修（P2，同一份里做完）

`_query_terms()` 的中文 bigram 会跨词边界：`我养什么宠物` 切出 `我养`，
对不上正文 `我现在养猫` 里的 `在养`，本应命中的记录掉到第 4 名，
更新切片 MRR 卡在 0.925。

修法（不引分词库）：

· 保留 bigram，额外加入**单字命中**通道，单字权重显著低于 bigram
· 单字只对「非停用字」计分（的/了/是/我/你/他 这类不参与）
· 单字通道必须可关：`RecallWeights(char_weight=0.0)` 时行为与改前一致

## 3 · 允许改的路径

- `src/cyrene_mind/application/recall.py`
- `tests/test_recall_intent.py`（新建）
- `tests/test_recall.py`（只许加断言，不许删弱）
- `docs/deliveries/S3-21b-交付说明.md`

## 4 · 禁止改的路径

- `eval/**` —— **尺子不许动**。验收数字必须来自未修改的评测 harness
- `application/{extraction,dedup,budget,consolidation,profile_version,service,pipeline}.py`
- `domain/models.py`、`application/ports.py`、`adapters/**`
- 其他测试文件、`main` 分支

> 如果评测题目本身有问题（比如某题期望值与语义不符），**报出来，不许改题库**。
> 改题库让指标变好看，是这个项目最不该发生的事。

## 5 · 验收（数字必须来自 `eval/` 原样）

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
python -m eval.runner --baselines all
```

硬指标：

1 **时序切片**：`pipeline` 的 recall@5 从 0.000 提到 **≥ 0.85**
2 **不许回退**：单跳 / 多跳 / 更新的 recall@5 与 MRR **不低于**当前报告值
3 **`legacy` 基线不变**：legacy 关掉了排序，本次改动不得影响它（逐字段一致）
4 **错误记忆率不上升**：`pipeline` 的 `false_memory_rate` 不得高于当前 0.000
5 **NEUTRAL 等价**：无意图词的查询，打分结果与 `7d5e9a0` **逐条一致**（同一题库，同一顺序）

必须有的测试：

· 三个意图各自的分类边界（含「最早」与「最新」同时出现 → NEUTRAL）
· `EARLIEST` 下早期记录的分数高于晚期（构造两条同内容不同时间的记录）
· 权重和恒为 1.0（三种意图各一例）
· `NEUTRAL` 与基线逐条一致
· `char_weight=0.0` 时与改前一致
· 单字通道不会把停用字算进分

变异测试（三项，全红才算过）：

· 把 `EARLIEST` 的 freshness 权重方向反了 → 必须红
· 把 `NEUTRAL` 的权重改成 `EARLIEST` 的 → 必须红
· 单字权重设成与 bigram 相同 → 必须红（说明单字确实被降权了）

## 6 · 交付

必须真推：`git push -u origin s3/21b-recall-intent`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交，并写清：
改动前后五个切片的对照表（逐项）、你选的调制参数及理由、以及你认为还没解决的部分。

最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
