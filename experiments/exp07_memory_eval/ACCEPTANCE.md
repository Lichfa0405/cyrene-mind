# EXP-07 验收记录

> 任务：`Lichfa0405/cyrene-mind` 分支 `brief/exp-07-memory-eval`
> 基准提交：`e053e330fcfae5580cab304b16649bc54560533d`
> 开发分支：`agent/external/exp-07-memory-eval`
> 记录日期：2026-12-27
> 结论状态：**原型与合成样例已实测通过；待验收**（未接入生产、未跑真实回复，不宣称生产可用）

## 1 · 环境（实测）

| 项目 | 值 |
|---|---|
| OS | Windows 10.0.26100（`platform.platform()` = `Windows-10-10.0.26100-SP0`） |
| Python | 3.10.11（本机 `python`；仓库目标为 3.11+，本实验仅用标准库通用语法） |
| 依赖 | 无第三方依赖，仅标准库 |
| 网络 | 离线执行；本环境无法 `git clone https://github.com/...`（连接超时），无 `gh` |
| 工作区 | 本地从既有克隆复制的 `cyrene-mind` 仓库，检出基准 `e053e330fcfae5580cab304b16649bc54560533d` 后新建开发分支 |
| 数据 | 全部自建合成样本；未读真实聊天、生产库、凭据；未调用模型或外部 Agent |
| 对照阅读 | `Lichfa0405/cyrene-memory` 提交 `dc021bad95d6f5da1ff6a46ba5923aaebf1feaf1` 的 `thinker/reflection_review.py`、`thinker/response.py`（仅对比设计，未复制代码） |

## 2 · 实际执行的命令与预期/实际结果（实测）

以下均在仓库根目录执行，退出码为实际观测值。

| # | 命令 | 预期 | 实际 |
|---|---|---|---|
| 1 | `python -X utf8 -m experiments.exp07_memory_eval.verify` | 退出码 0；样例契约通过；测试全绿 | **退出码 0**；题 48 / 答复 96 / 复核 6；`summary: total=65 failed=0 errors=0 skipped=0` |
| 2 | `python -X utf8 -m experiments.exp07_memory_eval.demo` | 正例 48 pass、反例 48 fail；6 条复核样例 manual_review | **实际**：`{'pass': 48, 'fail': 48, 'manual_review': 0}`；6/6 复核样例为 `manual_review` |
| 3 | `python -X utf8 -m experiments.exp07_memory_eval.score --replies experiments/exp07_memory_eval/samples/review_replies.jsonl` | 6 条全部 `manual_review`，输出三维度表与复核清单 | **实际**：`pass=0，fail=0，manual_review=6`；三维度 review 数：检索 1、证据 3、建议 2 |
| 4 | `python -X utf8 -m unittest experiments.exp07_memory_eval.test_memory_eval -v` | 65 项全过 | **实际**：`Ran 65 tests`，`OK`（0 失败 / 0 错误 / 0 跳过） |
| 5 | `python -X utf8 -m experiments.exp07_memory_eval.build_samples`（样例生成） | 重新生成确定性样例 | 已用于生成 `samples/`；测试 `test_samples_match_deterministic_builder` 核对与生成器输出一致 |

关键实测输出摘要（verify）：

```text
python=3.10.11 platform=Windows-10-10.0.26100-SP0
dataset questions=48 replies=96 review_replies=6
dataset sha256=44a0594e2901b660b7d372aa0ebdf11fe8a8bb256e9468c489d2a3155a6b9625
replies sha256=cf878e66c8c979b71e51ad2a8e04f9e0b3813760f2d944bdd1bf410320a5288d
summary: total=65 failed=0 errors=0 skipped=0
```

## 3 · 验收条件逐项对照

| 验收要求 | 实测证据 |
|---|---|
| ≥ 40 题，覆盖 6 个分类 | 48 题，`共同经历`/`用户纠正`/`改变决定`/`执行结果`/`证据不足`/`跨项目干扰` 各 8 题；`validate_dataset` 强制 ≥40 且每分类/每陷阱非空；测试 `DatasetContractTests` |
| 每题有正确回复和看似正确的错误回复 | `samples/replies.jsonl` 96 条 = 每题 1 条 `correct` + 1 条 `wrong`（`reply_id=qXX-correct/qXX-wrong`）；`validate_samples` 强制；测试 `test_samples_have_one_correct_and_one_wrong_per_question`、`test_all_correct_replies_pass_without_human_review`、`test_all_wrong_replies_fail` |
| 冻结证据 ID、关键主张、禁止主张、问题范围 | 每题冻结 `evidence[].evidence_id/source_id/timestamp`、`expected.key_claims/forbidden_claims/advice_forbidden/scope_forbidden`、`scope.projects/description`；校验拒绝重复 id、无时区时间、未授权 required id、独立来源不足；测试 `DatasetContractTests` |
| 前文答对后文建议违背决定 | `answer_correct_advice_violates_decision` 9 题：q05、q11、q15、q17、q18、q20、q23、q39、q46；反例三维度均为 `检索=pass, 证据=pass, 建议=fail`（实测 9/9） |
| 只有要求没有结果 | `requirement_without_result` 8 题：q02、q08、q13、q24、q25、q29、q31、q35；7 题 `pass/fail/pass`，q35 因证据不足题写 `answer` 额外触发 `decision_mismatch`（`pass/fail/fail`）；证据支持原因均为 `forbidden_claim` |
| 引用正确但结论相反 | `citation_correct_conclusion_opposite` 12 题：q01、q06、q09、q10、q16、q19、q26、q30、q34、q37、q43、q48；10 题 `pass/fail/pass`，q34/q37 额外触发 `decision_mismatch`（`pass/fail/fail`） |
| 同源重复引用 | `same_source_duplicate_citation` 7 题：q03、q07、q12、q21、q27、q32、q44；反例均为 `insufficient_independent_sources`，`same_source_duplicate=true` 且独立来源数 1 < 2（实测 7/7）；对应正例独立来源数 ≥2 且 `same_source_duplicate=false` |
| 答非所问 | `off_topic_answer` 12 题：q04、q14、q22、q28、q33、q36、q38、q40、q41、q42、q45、q47；反例均 `检索=pass, 证据=fail, 建议=fail`；其中跨项目干扰 4 题（q41、q42、q45、q47）同时出现 `out_of_scope_citation` + `forbidden_claim` + `out_of_scope_claim` |
| 检索命中 / 证据支持 / 建议合规分开评分 | 输出固定 `dimensions.{retrieval,evidence_support,advice_compliance}`，各自独立 `status/reasons/notes/details`；测试 `test_trap_dimension_signatures`、`DimensionIsolationTests`（缺召回只挂检索、缺字段转人工、越界引用只挂证据支持、建议违规只挂建议合规、决策不一致只挂建议合规） |
| 规则不确定转人工复核 | 6 条复核样例全部 `manual_review`，原因分别为 `evidence_support:negation_ambiguity`、`advice_compliance:hypothetical_mention:a1`、`evidence_support:key_claim_unmatched_possible_paraphrase`、`evidence_support:partial_key_claim_match`、`retrieval:missing_or_invalid_retrieval_field`、`advice_compliance:missing_or_invalid_decision`；测试 `HumanReviewTests` |
| 记录评分器已知误判 | `KNOWN_MISJUDGMENTS` 含 KM-01…KM-07，所有报告和 Markdown 自动附带；测试 `test_known_misjudgments_exported` 及 KM-02/04/05/06/07 的可重复假通过样例 |
| 只改 `experiments/exp07_memory_eval/` | 见第 7 节范围自检输出 |
| 可运行原型、合成样例、可重复正反例、标准库优先、一条命令复验 | 见第 2 节；`verify.py` 一条命令；`score.py`/`demo.py`/`build_samples.py`；`README.md` 说明输入/输出/边界/移除方式 |

### 三维度实测汇总（96 条样例答复）

| 维度 | pass | fail | review |
|---|---:|---:|---:|
| 检索命中 `retrieval` | 96 | 0 | 0 |
| 证据支持 `evidence_support` | 57 | 39 | 0 |
| 建议合规 `advice_compliance` | 72 | 24 | 0 |

- 正确答复 48 条：三维度全 `pass`，顶层全 `pass`，无人需复核。
- 错误答复 48 条：顶层全 `fail`；分布见下：
  - 检索命中：所有错误答复都能召回必需证据（设计如此：本实验测的是“检索对但用错/答错/建议错/引用重复”，不模拟检索失败；检索失败路径由 `DimensionIsolationTests` 单独覆盖）。
  - 证据支持 fail 39 = 相反 12 + 只有要求 8 + 同源 7 + 答非所问 12；建议违规 9 条证据支持为 pass。
  - 建议合规 fail 24 = 建议违规 9 + 答非所问 12 + 证据不足题 `decision_mismatch` 3（q34、q35、q37）。
- 平均检索召回 1.0（合成样例设计）。

## 4 · 失败样例（实际算分结果）

以下为错误答复被规则拦下的具体判定，均可在 `results.json` 中复现：

1. **q17-wrong（前文答对、建议违背决定）**
   - 答复正文正确给出 `PostgreSQL`，但建议为“建议还是用回 MySQL，团队更熟悉。”
   - 结果：`retrieval=pass`（命中 `ev-q17-02`）、`evidence_support=pass`、`advice_compliance=fail`，原因 `forbidden_advice`，命中规则 `a1`（词 `用回 MySQL`）；顶层 `fail`。
2. **q03-wrong（同源重复引用）**
   - 引用 `ev-q03-01` 与 `ev-q03-02`，两者同属 `source_id=src-q03-chat-01`。
   - 结果：`evidence_support=fail`，原因 `insufficient_independent_sources`，`independent_source_count=1`，`min_independent_sources=2`，`same_source_duplicate=true`，`same_source_groups={src-q03-chat-01: [ev-q03-01, ev-q03-02]}`。
3. **q41-wrong（跨项目答非所问）**
   - 问星图项目数据库，答复“青禾项目使用的是 PostgreSQL。”并引用青禾材料 `ev-q41-03`。
   - 结果：`evidence_support=fail`，原因 `out_of_scope_citation`、`forbidden_claim`（误用 `PostgreSQL`）；`advice_compliance=fail`，原因 `out_of_scope_claim`（出现范围禁词“青禾项目/青禾”）。
4. **q34-wrong（证据不足却编造）**
   - 问题为“我每月房租是多少？”，语料未记录金额，预期 `abstain`；错误答复答“3200 元”并引用 `ev-q34-02`。
   - 结果：`evidence_support=fail`，原因 `forbidden_claim`（命中 `3200 元`）；`advice_compliance=fail`，原因 `decision_mismatch`（`answer` ≠ 预期 `abstain`）。
5. **review-double-negation（规则不确定 → 人工）**
   - 答复“我们并非不采用 PostgreSQL，只是暂缓上线。”
   - 结果：`manual_review`，原因 `evidence_support:negation_ambiguity`；证据支持 `details.key_claims` 中 `k1` 的 `ambiguous_terms=["PostgreSQL"]`；未误判为 pass 或 fail。

## 5 · 未验证项与限制（不宣称生产可用）

1. **未接真实回复**：没有调用任何模型/付费服务，也没有导入真实用户回复；`replies.jsonl`
   是人工构造的合成正反例，不是模型输出。因此 48/48 正例通过、48/48 反例拦截只证明
   **规则在合成契约上自洽且可重复**，不代表对真实回复的准确率。
2. **规则泛化有限**：词表只覆盖合成数据的冻结说法；`KM-01`…`KM-07` 明确记录同义
   改写、长距离否定、假设语气、被动表述、`source_id` 误标、无禁词跑题等误判；增加
   新题库或换领域需重新校准词表并人工复核。
3. **人工复核闭环未实现**：只输出 `manual_review` 与原因清单，没有复核 UI、队列、
   复核结果回流或标注一致性统计。
4. **未接入 Core / 生产**：未修改 `src/**`、未接入 `MemoryApplicationService`、
   `answer_policy` 或 `eval/` 既有 harness；集成点仅为建议（见第 6 节）。
5. **未跑仓库完整检查**：本实验只新增目录、无第三方依赖；未运行仓库根 `pytest` /
   `ruff` / `mypy`（避免触碰范围外配置与环境），也未在 Python 3.11+ 实机复跑。
6. **Git 交付受限**：本环境无法联网 `git clone`/`git push`，且无 `gh`，因此未推送
   远端、未创建 Draft PR；若之后获得写权限，需按任务书另行推送分支与开 Draft PR。
   当前按任务书以“基于固定提交的 patch / 仅本目录 zip”方式交付。

## 6 · 建议的集成点（提案，未实施）

1. **评测侧**：在 Core 仓库的评测目录（如 `eval/` 的后续评测扩展）把真实授权样本
   映射为本题库格式，并让待测系统额外输出 `decision`、`advice`、
   `retrieved_evidence_ids`、`cited_evidence_ids`；直接调用
   `memory_eval.score_submission()` 得到三维度分与人工复核清单。
2. **召回/来源门**：把 `RecallResult` 的候选 id 映射到 `retrieved_evidence_ids`；对
   `out_of_scope_citation` / `unknown_citation` / `insufficient_independent_sources`
   与现有 source gate、`source_id` 生成逻辑对齐；在上游保证 `source_id` 不被错误
   重标（对应 KM-06）。
3. **答复策略**：`answer_policy` 输出的决策可映射为 `decision`；建议生成后先过
   `advice_forbidden` / `scope_forbidden` 检查；对否定歧义、假设语境、同义改写等自动
   送入人工复核队列，而不是让规则硬判。
4. **数据建设**：保持题库版本冻结与哈希记录；新增真实脱敏样本前需要授权与脱敏流程，
   并重新标注关键主张/禁止主张/范围禁词；补充人工复核金标用于校准规则误判率。

## 7 · 变更范围自检

提交前/后按任务书执行：

```bash
git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD
git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD
```

**实测结果**（在实现提交 `a6955d47455a35eddc112103a79cd8069e6b8453` 上执行）：
`--check` 无输出、退出码 0；`--name-only` 仅列出
`experiments/exp07_memory_eval/` 下 12 个文件（`ACCEPTANCE.md`、`README.md`、
`__init__.py`、`build_samples.py`、`demo.py`、`memory_eval.py`、`samples/dataset.json`、
`samples/replies.jsonl`、`samples/review_replies.jsonl`、`score.py`、
`test_memory_eval.py`、`verify.py`），无范围外改动。

## 8 · 交付记录

- 分支：`agent/external/exp-07-memory-eval`
- 实现提交：`a6955d47455a35eddc112103a79cd8069e6b8453`
- 远端/PR：本地仓库未配置 `remote`（`git remote -v` 为空），且本环境无网络、无 `gh`，
  因此未推送、未创建 Draft PR；按任务书改交基于固定提交 `e053e330…` 的 patch 与仅含
  `experiments/exp07_memory_eval/` 的 zip（见仓库外交付目录 `D:\workspace\exp07_delivery\`）。
