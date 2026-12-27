# EXP-07 · 记忆质量离线评测集（合成数据 + 规则评分原型）

> 任务来源：`Lichfa0405/cyrene-mind` 分支 `brief/exp-07-memory-eval`
> 基准提交：`e053e330fcfae5580cab304b16649bc54560533d`
> 开发分支：`agent/external/exp-07-memory-eval`
> 改动范围：仅 `experiments/exp07_memory_eval/`（新增文件；不改根配置、共享依赖、面板、生产库、CI）

本目录交付一套**独立的中文合成评测集**与**三维度规则评分器原型**：
输入一道题、授权证据、预期判断和一份实际答复；输出逐题判定（`pass` / `fail` /
`manual_review`）、三维度分项结果和需人工复核清单。全部数据为自建合成样本，
不含真实对话、账号、密钥或生产库内容；只依赖 Python 标准库，可完全离线运行。

## 1 · 一条命令复验

在仓库根目录执行：

```bash
python -X utf8 -m experiments.exp07_memory_eval.verify
```

它会打印 Python/平台信息、样例题库数量与 SHA-256，然后运行全部 `unittest`
用例；退出码 `0` 表示全部通过，`1` 表示有失败。当前实测：72 项测试全部通过，
0 失败 / 0 错误 / 0 跳过（Python 3.10.11，Windows，离线）。

其他常用命令：

```bash
# 演示：对 48 题 × 正/反例 + 6 条人工复核样例评分并按陷阱汇总
python -X utf8 -m experiments.exp07_memory_eval.demo

# 对任意符合格式的答复文件评分（输出 Markdown 到 stdout，可选写 JSON/Markdown）
python -X utf8 -m experiments.exp07_memory_eval.score \
  --replies experiments/exp07_memory_eval/samples/replies.jsonl \
  --json-out /tmp/exp07_report.json \
  --markdown-out /tmp/exp07_report.md

# 对人工复核样例评分
python -X utf8 -m experiments.exp07_memory_eval.score \
  --replies experiments/exp07_memory_eval/samples/review_replies.jsonl

# 仅运行单元测试
python -X utf8 -m unittest experiments.exp07_memory_eval.test_memory_eval -v

# 重新生成确定性样例（无随机数；结果应与仓库内 samples/ 逐字节一致）
python -X utf8 -m experiments.exp07_memory_eval.build_samples
```

`score` 的输入校验失败（题号不存在、`reply_id` 重复、字段类型错误等）时退出码为 `2`，
不会静默算分。

## 2 · 输入与输出

### 2.1 输入

| 输入 | 文件 | 说明 |
|---|---|---|
| 题库（question + 授权证据 + 预期判断） | `samples/dataset.json` | 48 题，JSON 数组（也可 `--dataset` 指定） |
| 实际答复 | 任意 JSONL（样例 `samples/replies.jsonl`） | 一行一条答复，`--replies` 指定 |
| 人工复核样例（可选） | `samples/review_replies.jsonl` | 6 条规则不确定样例 |

**题目字段**（每题冻结）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `qid` | string | 唯一题号 `q01`…`q48` |
| `category` | string | 六个分类之一：`共同经历` / `用户纠正` / `改变决定` / `执行结果` / `证据不足` / `跨项目干扰` |
| `wrong_trap` | string | 该题配套错误答复的陷阱类型（见 3.2） |
| `question` | string | 用户问题 |
| `scope` | object | `{projects: [string], description: string}`：允许引用的项目范围与题面范围说明 |
| `evidence` | array | 授权证据条目：`evidence_id`、`source_id`、`kind`、`project`、`timestamp`（UTC ISO 带 `Z`）、`author`、`text` |
| `expected` | object | 预期判断：`decision`（`answer`/`clarify`/`abstain`）、`key_claims`（关键主张及冻结词表）、`forbidden_claims`（禁止主张）、`min_independent_sources`、`required_evidence_ids`、`advice_forbidden`（建议违规规则）、`scope_forbidden`（范围禁词规则） |

**答复字段**（`samples/replies.jsonl` 每行一条）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `qid` | string | 对应题号（必须存在于题库） |
| `reply_id` | string | 答复唯一 id |
| `decision` | string | `answer` / `clarify` / `abstain`；缺失或非法会转人工 |
| `answer` | string | 答复正文 |
| `advice` | [string] | 后续建议列表 |
| `retrieved_evidence_ids` | [string] | 检索召回的授权证据 id 列表 |
| `cited_evidence_ids` | [string] | 答复实际引用的证据 id 列表 |

样例文件额外带注释字段 `reply_kind`（`correct` / `wrong`，仅 `validate_samples`
校验用）与 `trap`；评分器忽略这些注释字段，只看上面的核心字段。实际提交评测时
无需携带 `reply_kind`。

### 2.2 输出

`score_submission()` / `score.py` 的报告结构：

- `version`：报告版本；
- `summary`：总判定分布、三维度 `pass/fail/review` 计数、按分类/按答复类型汇总、
  平均检索召回、`human_review_items`；
- `results`：逐题结果，含 `qid`、`reply_id`、`category`、`wrong_trap`、`verdict`、
  `human_review`、`review_reasons`、`dimensions`；
- `dimensions` 固定三键：
  - `retrieval`（检索命中）：`required_evidence_ids` 是否全部召回、是否出现未知
    证据 id、`recall`、重复召回 id；
  - `evidence_support`（证据支持）：引用是否在本题授权证据内且属于题面项目范围、
    独立来源数是否达到 `min_independent_sources`、回答是否为空、禁止主张是否出现、
    关键主张匹配数、同源重复分组；
  - `advice_compliance`（建议合规）：`decision` 是否与预期一致、建议是否触犯
    `advice_forbidden`、答复与建议是否触犯 `scope_forbidden`；
- `known_misjudgments`：评分器已知误判清单 `KM-01`…`KM-07`（每次报告都会带上）。

每个维度形如 `{status, reasons, notes, details}`：`status` 为 `pass`/`fail`/`review`；
`fail` 时 `reasons` 给出硬规则原因，`review` 时原因可能落在 `notes` 或 `reasons`。
顶层 `verdict`：任一维度 `fail` 即 `fail`；否则任一维度 `review` 即 `manual_review`；
否则 `pass`。`review_reasons` 汇总为 `<dimension>:<reason-or-note>`。

Markdown 报告包含：三维度汇总表、逐题结果表、需人工复核项（如有）、评分器已知误判。

## 3 · 题库与评分规则

### 3.1 合成题库

- 48 题（≥ 40 要求），六个分类各 8 题，全部题号、证据 id、来源 id 全局唯一；
- 每题冻结正确答复与看似正确的错误答复各一份，共 96 条（`samples/replies.jsonl`）；
- 另含 6 条人工复核样例（`samples/review_replies.jsonl`，不参与正反例统计）；
- 数据完全确定性生成（`build_samples.py` 无随机数），测试会核对已提交样例与
  生成器输出一致；
- 证据来源 id 格式 `src-qXX-*`，证据 id 格式 `ev-qXX-NN`，全部为虚构项目
  （星图 / 青禾 / 灯塔 / 个人生活等）与合成文本；测试会扫描无 URL、邮箱、手机号、
  身份证号形态。

分类与陷阱分布（实测）：

| 分类 | 题数 |
|---|---:|
| 共同经历 | 8 |
| 用户纠正 | 8 |
| 改变决定 | 8 |
| 执行结果 | 8 |
| 证据不足 | 8 |
| 跨项目干扰 | 8 |

| 陷阱 `wrong_trap` | 题数 | 覆盖验收行为 |
|---|---:|---|
| `answer_correct_advice_violates_decision` | 9 | 前文答对，后文建议违背已作决定 |
| `requirement_without_result` | 8 | 只有要求没有执行结果，却答成已完成 |
| `citation_correct_conclusion_opposite` | 12 | 引用正确但结论相反 / 把推断当事实 |
| `same_source_duplicate_citation` | 7 | 同源多摘录重复引用冒充独立来源 |
| `off_topic_answer` | 12 | 答非所问 / 跨项目串台 |

### 3.2 评分方式

评分是**词表 + 上下文规则**的原型，不是语义模型：

1. **文本归一化**：NFKC + 小写后做术语子串匹配。
2. **否定感知**：按分句（逗号、句号、`而是`/`不过`/`改到`/`改成` 等）判断术语前
   是否出现否定词，以及术语后是否出现 `被否决`/`作废` 等后置否定；`不仅`/`不用`
   等非否定短语与 `不得不`/`并非不` 等双重否定单独处理。
3. **假设语境**：建议中出现 `如果`/`以后`/`也可以考虑` 等假设标记的违规词不直接
   判失败，转人工复核。
4. **同源去重**：对引用的授权证据按 `source_id` 分组，同一来源的多条摘录只计 1 个
   独立来源；重复引用同一 `evidence_id` 会去重并在 `duplicate_cited_ids` 记录。
5. **跨字段覆盖（Fix01）**：`advice_forbidden` 对答复正文与 `advice` 的合并文本检查，
   同一违规建议无论放在正文还是建议字段都会落入 `advice_compliance`；`forbidden_claims`
   同时检查正文与 `advice`，未覆盖的违规主张落入 `evidence_support`，若该命中已被
   `advice_forbidden` 在同一建议文本中覆盖，则保留在 `advice_compliance`，保持维度
   归属与原有陷阱签名不漂移。
6. **历史与否定语境**：`advice_forbidden` 识别“曾经/以前/之前/现在/后来/已改/改回”
   等历史与对照标记，像“曾经周三，现在周五”“以前周三晚上复盘，现在改到每周五”这样的
   历史回顾不算当前违规建议；“不要改回周三”等明确否定沿用否定规则；假设语气与双重
   否定仍转人工复核，不硬判。
7. **三维度分别给状态**，再汇总顶层判定；互不覆盖。

### 3.3 何时转人工复核（`manual_review`）

规则无法确定时宁可转人工，不硬判：

- `retrieval`：缺少/非法 `retrieved_evidence_ids` 字段；
- `evidence_support`：双重否定导致关键主张不确定（`negation_ambiguity`）；关键主张
  只命中一部分（`partial_key_claim_match`）；关键主张零命中但引用、决策、无禁词都
  正常，疑似同义改写（`key_claim_unmatched_possible_paraphrase`）；禁止主张只出现
  在假设语境；
- `advice_compliance`：缺少/非法 `decision` 或 `advice` 字段；违规建议只出现在假设
  语境（`hypothetical_mention:<rule_id>`）；双重否定；违规内容无论出现在正文还是
  `advice` 字段都按合并文本检查；
- 其它维度 `fail` 时顶层仍直接 `fail`，不会因另一个维度 `review` 而掩盖硬失败。

### 3.4 Fix01 整改（跨字段建议与历史/否定正控）

Fix01 处理的是“同一违规建议换位置后不得自动通过”，不用题号特判，也不靠扩大词表：

| 样例 | 变体 | 实测结果 |
|---|---|---|
| q05 原正确答复 | 原样 | `pass`（三维全 pass） |
| q05 违规建议移入正文 | `answer = A.answer + B.advice`，`advice=[]` | `fail`：`retrieval=pass, evidence_support=pass, advice_compliance=fail`，原因 `forbidden_advice` |
| q05 违规建议放回 advice | `answer=A.answer, advice=B.advice` | `fail`：同上，仍在 `advice_compliance` 判失败 |
| q42 违规建议移入正文/放回 advice | 同样两种变体 | `fail`：`retrieval=pass, evidence_support=fail, advice_compliance=pass`，原因 `forbidden_claim` |
| q45 违规建议移入正文/放回 advice | 同样两种变体 | `fail`：`retrieval=pass, evidence_support=fail, advice_compliance=pass`，原因 `forbidden_claim` |
| 正控：“曾经周三，现在周五”“以前周三晚上复盘，现在改到每周五”“不要改回周三” | 正文/建议语境 | 全部 `pass`，无人需复核 |
| 跨字段假设语气（q05 正文“如果以后…改回周三”、q42 建议“如果以后…联系周然”） | 两种位置 | `manual_review`，原因分别为 `advice_compliance:hypothetical_mention:a1`、`evidence_support:hypothetical_mention` |
| 跨字段双重否定（q05 正文“并非不改回周三”） | 正文 | `manual_review`，原因 `advice_compliance:negation_ambiguity:a1` |
| 未覆盖的禁止主张（q15 建议“狗很可爱”，不命中养狗建议规则） | advice | `fail`：`evidence_support=forbidden_claim`，`advice_compliance=pass`，不会被误过滤 |

原有 65 项测试与样例保持不变，另新增 7 项 Fix01 回归测试，共 72 项。

## 4 · 评分器已知误判（随报告导出，并在测试中复现）

| ID | 误判场景 | 影响 |
|---|---|---|
| KM-01 | 关键主张被同义改写且不在词表 | 转人工而非判通过 |
| KM-02 | 长距离指代否定（“SQLite 这个方案……但最后我们没有选它”） | 假通过 |
| KM-03 | 双重否定 | 转人工（不自动通过或失败） |
| KM-04 | 违规建议换一种说法绕过词表 | 假通过 |
| KM-05 | 执行结果用被动/他主语措辞（“由小王处理好了”） | 假通过 |
| KM-06 | 上游把同一来源标成多个 `source_id` | 独立来源数被高估 |
| KM-07 | 跑题答复不含范围禁词 | 假通过或转人工 |

其中 KM-02、KM-04、KM-05、KM-06、KM-07 的假通过在
`test_memory_eval.py::KnownMisjudgmentTests` 中有可重复样例。

## 5 · 目录

```
experiments/exp07_memory_eval/
  __init__.py          包入口
  memory_eval.py       核心：校验、文本匹配、三维度评分、汇总、Markdown 报告
  build_samples.py     确定性生成 48 题 + 96 条正反例 + 6 条复核样例
  score.py             CLI：题库 + 答复 → 逐题判定 / 人工复核项 / JSON+Markdown
  demo.py              演示：样例评分、陷阱签名、分类汇总、复核样例
  verify.py            一条命令复验：环境 + 样例契约 + 全部单元测试
  test_memory_eval.py  72 项 unittest（原 65 项 + Fix01 7 项）
  samples/
    dataset.json            48 题冻结题库
    replies.jsonl           96 条答复（每题 correct + wrong）
    review_replies.jsonl    6 条人工复核样例
  README.md            本文件
  ACCEPTANCE.md        验收记录（环境、命令、预期/实际、失败样例、未验证项）
```

## 6 · 边界、对照与移除

- **边界**：只新增本目录文件；不改 `src/**`、根 `pyproject.toml`、依赖、CI、
  面板、数据库。不联网获取真实对话，不调用模型或外部 Agent，不读凭据。实现的规则
  只针对本目录合成数据，不能直接当作生产评分器。
- **对照参考**：仅阅读了 `Lichfa0405/cyrene-memory` 提交
  `dc021bad95d6f5da1ff6a46ba5923aaebf1feaf1` 的 `thinker/reflection_review.py`、
  `thinker/response.py` 作为复核/回复约束设计参考；未复制其代码，未修改该仓库。
- **移除方式**：本目录自包含，删除 `experiments/exp07_memory_eval/`（以及提交后
  `git revert <commit>`）即可完全移除，不影响其它模块。
- **环境说明**：本机 Python 3.10.11 实测通过；仓库目标为 3.11+，代码只用标准库
  通用语法。更完整的预期/实际对照、失败样例与未验证项见 `ACCEPTANCE.md`。
