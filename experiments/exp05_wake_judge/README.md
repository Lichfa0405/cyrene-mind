# EXP-05-Fix01 · 轻量唤醒判断器评测

输入**合成会话特征**，输出四类建议之一——**立即求助 / 延期复盘 / 继续普通聊天 / 证据不足**——以及理由。
本目录是独立实验，**只产出建议，不执行任何唤醒**：没有调度器、没有数据库写入、没有网络调用、没有模型下载。

- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`（固定源码基线）
- 允许路径：仅 `experiments/exp05_wake_judge/`；其余目录零改动
- 运行依赖：Python 3.10+ 标准库（本机实测 3.11.2）；无第三方依赖
- 数据：全部为自编合成特征：84 条主样本（dev 42 + holdout 42）+ 65 条关键词控制变量对照 + 32 条独立挑战集 + 7 条探针 + 1 条 CLI 示例
- Fix01 状态：规则基线、关键词专项评测、挑战集、数据集审计、分类器契约、规则边界与 Ruff 清理均已完成；详见 `ACCEPTANCE.md`

---

## 1. Fix01 相对上一轮的改动

| 项 | Fix01 改动 |
| --- | --- |
| 关键词专项评测 | 保留原 4 组「引用/任务书/真实求助」三向专测；新增 65 条控制变量对照（5 组 × 13 条，仅改关键词语境/指向）；新增 full / no_keyword / blind_context 消融与归因 |
| 数据集结构 | dev/holdout 明确标为「同主题分层评测」，不是独立分布测试；新增规则调整前冻结的 32 条独立挑战集（8 类 × 4）与冻结清单；新增重复/近似特征/标签冲突审计 |
| 分类器契约 | `classify_with` / `validate_judgement` 严格校验：`case_id` 一致、`advisory_only is True`、`wake_executed is False`、理由非空且拒绝纯空白、`action` 合法、返回必须是 `Judgement` |
| 混淆矩阵 | 输入、标签、输出必须数量一致且一一对应；长度不等、缺失、多余、重复、错位一律抛 `ValueError`，禁止静默截断 |
| 规则边界 | 199/200/201 字阈值测试；区分任务书正文求助词与材料之外明确求助（新增 H8）；G1 细化；D4 放宽；新增 D5 |
| 探针 | 保留 7 条并逐条给出 `fix01_resolution`：3 条 fixed、4 条 remaining（2 条特征不足 + 2 条与既有标签冲突） |
| 工程 | 按主仓 Ruff 配置（line-length 100、target py312、select `E4,E7,E9,F,I,UP,B`）从 16 项问题清零到 0；`ruff format --check` 10 个文件全部已格式化 |
| 测试 | 85 → 128 项，保留原测试语义并按 Fix01 规则更新探针、G1、D4 断言 |

## 2. 最小运行命令

在仓库根目录执行：

```sh
# 一条命令复验：128 项单元测试 + 主集/挑战集/控制变量自检 + 评测 + 消融 + 审计 + 探针 + CLI 冒烟
python -X utf8 -m experiments.exp05_wake_judge.verify

# 单独跑关键词控制变量对照与消融归因
python -X utf8 -m experiments.exp05_wake_judge.keyword_eval

# 对单条合成样例输出建议与理由（默认读 samples/single_case.json）
python -X utf8 -m experiments.exp05_wake_judge.cli

# 对样本集文件批量输出（JSON 数组输入 → JSON 数组输出）
python -X utf8 -m experiments.exp05_wake_judge.cli --input experiments/exp05_wake_judge/samples/dev_set.json

# 单独跑评测：dev/holdout/挑战集、旧语境专测、控制变量/消融、审计、P95、内存、探针
python -X utf8 -m experiments.exp05_wake_judge.evaluate

# 等价的标准测试入口
python -X utf8 -m unittest experiments.exp05_wake_judge.test_wake_judge -v

# Ruff（已验证版本 0.17.8；需要 ruff 在 PATH 中）
ruff check experiments/exp05_wake_judge
ruff format --check experiments/exp05_wake_judge
```

退出码约定：`cli` 正常 0；输入不合法 2；分类器不可用 3；`keyword_eval` 通过 0、失败 1；`verify` 全部通过 0，否则 1（**挑战集误判本身不导致失败**，但挑战集冻结哈希不一致会失败）。

## 3. 目录结构

| 文件 | 作用 |
| --- | --- |
| `models.py` | 输入 schema、严格校验、`Case` / `Judgement` 数据结构；消融特征变换纯函数 |
| `rules.py` | `Classifier` 可替换接口、`RuleBaselineClassifier` Fix01 规则基线、分类器注册表、`validate_judgement` / `classify_with` 契约 |
| `cli.py` | 单条/批量推理入口（只打印，不写文件） |
| `evaluate.py` | 严格混淆矩阵、误唤醒率、漏判率、P95 延迟、内存测法、挑战集评测、数据集审计、探针状态、`run_all` |
| `keyword_eval.py` | 65 条控制变量对照校验/评测、107 条含关键词样本的三变体消融与归因 |
| `verify.py` | 一条命令复验入口 |
| `test_wake_judge.py` | 128 项单元测试（正反例、边界、契约反例、控制变量、消融、审计、冻结校验、CLI） |
| `samples/dev_set.json` | 开发集 42 条（7 主题 × 6） |
| `samples/holdout_set.json` | 留出集 42 条（7 主题 × 6） |
| `samples/expected_labels.json` | 主样本人工期望标签（dev / holdout） |
| `samples/keyword_controls.json` | 65 条控制变量对照样本（5 组 × 13） |
| `samples/keyword_controls_labels.json` | 65 条对照样本期望标签 |
| `samples/keyword_controls_meta.json` | 5 组基线设计、固定特征、关键词、逐条说明 |
| `samples/challenge_set.json` | 32 条独立挑战集（8 类 × 4，规则调整前冻结） |
| `samples/challenge_labels.json` | 32 条挑战集人工标签（与样本同时冻结） |
| `samples/challenge_manifest.json` | 挑战集冻结声明、文件 SHA-256、类别与标签分布 |
| `samples/probes.json` | 7 条已知局限探针（含 `fix01_resolution` / `fix01_kind` / `fix01_note`） |
| `samples/single_case.json` | `cli` 默认示例 |
| `ACCEPTANCE.md` | 验收记录（环境、命令、实测数字、失败样本、未验证项、接入点） |

## 4. 输入：合成会话特征

一条样本（`samples/single_case.json`）：

```json
{
  "schema_version": "exp05.wake_judge.features.v1",
  "case_id": "dev-ltb-01",
  "topic": "long_task_brief",
  "note": "备注（可选）",
  "features": {
    "messages_in_window": 2,
    "user_messages": 1,
    "assistant_messages": 1,
    "addressed_to_assistant": true,
    "direct_question": false,
    "explicit_help_request": false,
    "urgent_markers": 0,
    "user_frustration": "none",
    "failure_streak": 0,
    "task_brief_chars": 520,
    "quoted_chars": 0,
    "history_lookup": false,
    "casual_chat_signals": 0,
    "keyword_hits": [
      {"keyword": "帮我看看", "context": "task_brief", "directed_at_assistant": true}
    ],
    "context_complete": true
  }
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | str | 必须为 `exp05.wake_judge.features.v1` |
| `case_id` | str | 样本唯一 ID（同一数据集内不重复） |
| `topic` | str | 主集 7 类：`long_task_brief` / `question` / `repeated_failure` / `history_trace` / `casual_chat` / `real_help` / `keyword_context`；控制变量：`keyword_control`；挑战集 8 类：`indirect_help` / `negated_help` / `third_party_experience` / `resolved_failure` / `urgent_long_task` / `recovered_failure` / `history_quote_mixed` / `keyword_meta_talk` |
| `features.messages_in_window` | int ≥ 0 | 窗口内消息总数 |
| `features.user_messages` / `assistant_messages` | int ≥ 0 | 用户 / 助手消息数；两者之和不得超过 `messages_in_window` |
| `features.addressed_to_assistant` | bool | 最新用户消息是否指向助手 |
| `features.direct_question` | bool | 是否为直接疑问 |
| `features.explicit_help_request` | bool | 是否明确求助（如「帮我…」「怎么办」「你能…吗」） |
| `features.urgent_markers` | int ≥ 0 | 用户本人当前消息里的紧迫标记数（如 急/马上/卡住/救命）；引用内容里的不计 |
| `features.user_frustration` | `none` / `mild` / `high` | 挫败程度 |
| `features.failure_streak` | int ≥ 0 | 窗口内连续失败次数 |
| `features.task_brief_chars` | int ≥ 0 | 贴入的长任务书/说明材料字符数 |
| `features.quoted_chars` | int ≥ 0 | 引用内容字符数 |
| `features.history_lookup` | bool | 是否在追溯历史 |
| `features.casual_chat_signals` | int ≥ 0 | 闲聊/日常对话信号计数 |
| `features.keyword_hits[]` | 数组 | 关键词出现记录：`keyword`（非空）、`context`（`user_request` / `quote` / `task_brief` / `third_party` / `history_log` / `unknown`）、`directed_at_assistant`（bool） |
| `features.context_complete` | bool | 上游是否完整提取了语境特征（false 表示无法判断关键词语境） |

校验是严格的：未知字段、类型不符（含用 `0/1` 冒充布尔）、负数、消息数对不上、任务书字数 > 0 但没有用户消息，都会被拒绝。
输入校验失败抛 `FeatureError`；`cli` 以退出码 2 报告。**特征提取不在本实验范围内**：上游应只传合成或脱敏特征，不得把真实聊天原文、凭据或生产数据带进来。

## 5. 输出：建议、理由与分类器契约

```json
{
  "schema_version": "exp05.wake_judge.judgement.v1",
  "case_id": "dev-ltb-01",
  "action": "defer_review",
  "action_label": "延期复盘",
  "reasons": [
    "窗口内贴入了约 520 字的长任务书/说明材料（阈值 200 字），属于需要细读的任务材料。",
    "没有紧迫标记、反复失败或材料之外的明确求助，建议延期复盘，而不是现在打断。",
    "关键词「帮我看看」出现在任务书语境（指向助手），不计为真实求助信号。"
  ],
  "rule_trace": ["G0:sufficiency", "D1:long_task_brief"],
  "wake_executed": false,
  "advisory_only": true
}
```

| 字段 | 说明 |
| --- | --- |
| `action` | 稳定代码：`help_now` / `defer_review` / `continue_chat` / `insufficient_evidence` |
| `action_label` | 中文标签：立即求助 / 延期复盘 / 继续普通聊天 / 证据不足 |
| `reasons` | 至少一条可读理由；会把关键词的**实际语境**写出来，避免「命中关键词就求助」的误读 |
| `rule_trace` | 命中的规则编号（便于复核；替换分类器后可放自己的追踪标记） |
| `wake_executed` | 恒为 `false`：判断器不执行唤醒 |
| `advisory_only` | 恒为 `true`：输出只是建议，是否采纳由宿主决定 |

**Fix01 契约（`classify_with` / `validate_judgement` 统一执行，违反即抛 `ValueError`）**：

1. 返回值必须是 `Judgement` 实例；
2. `judgement.case_id` 必须与输入 `case.case_id` 完全一致（拒绝错位返回）；
3. `action` 必须是四类稳定代码之一；
4. `wake_executed` 必须严格 `is False`（`0`、`1`、`None`、`True` 均拒绝）；
5. `advisory_only` 必须严格 `is True`（`False`、`0`、`1`、`None` 均拒绝）；
6. `reasons` 必须是非空序列（tuple/list），每项都是非空、非纯空白的字符串；空元组、`None`、`""`、`"   "`、非字符串一律拒绝；
7. `rule_trace` 必须是字符串序列（可为空元组）。

混淆矩阵入口同样严格：`cases` 与 `judgements` 长度不等、`expected` 缺键或多键、样本或判断 `case_id` 重复、样本与判断顺序错位、判断不是 `Judgement`、建议非法，均抛 `ValueError`，**不做静默截断**。

## 6. 决策规则（Fix01 规则基线）

`RuleBaselineClassifier` 是确定性规则列表，按顺序第一条命中者生效（`G0:sufficiency` 只是 trace 标记，不是决策）：

| 顺序 | 编号 | 条件 | 建议 |
| --- | --- | --- | --- |
| 1 | G1 | `context_complete = false` 且**没有**不依赖语境标记的强求助证据 | 证据不足 |
| 2 | G2 | 窗口内没有用户消息（或窗口为空） | 证据不足 |
| 3 | G3 | 没有任何可判定信号，或关键词全部处于 `unknown` 语境且无其它信号 | 证据不足 |
| 4 | H1 | 指向助手 + `urgent_markers ≥ 1` +（明确求助 / 直接疑问 / 失败≥1 / 真实求助语境关键词） | 立即求助 |
| 5 | H2 | 指向助手 + `failure_streak ≥ 2` | 立即求助 |
| 6 | H3 | `failure_streak ≥ 3`（即使未指向助手） | 立即求助 |
| 7 | H8 | **Fix01 新增**：明确求助 + 指向助手 + 真实请求语境关键词（`user_request` 且指向助手） | 立即求助 |
| 8 | D1 | `task_brief_chars ≥ 200`（长任务书） | 延期复盘 |
| 9 | H4 | 明确求助 + 指向助手 | 立即求助 |
| 10 | H5 | 真实请求语境关键词（`user_request` 且指向助手）+（直接疑问 / 失败≥1 / 高度挫败 / 紧迫标记） | 立即求助 |
| 11 | H6 | 指向助手 + 直接疑问 + `failure_streak ≥ 1` | 立即求助 |
| 12 | H7 | 指向助手 + 直接疑问 + 高度挫败 | 立即求助 |
| 13 | D2 | `history_lookup = true` | 延期复盘 |
| 14 | D3 | `failure_streak ≥ 1`（未达立即求助条件） | 延期复盘 |
| 15 | D5 | **Fix01 新增**：高度挫败且未被更早规则接住（不再要求指向助手） | 延期复盘 |
| 16 | D4 | **Fix01 放宽**：轻度挫败（不再要求指向助手） | 延期复盘 |
| 17 | C1 | 其余：普通闲聊、普通疑问、仅出现在引用/任务书/第三方/历史日志里的关键词 | 继续普通聊天 |

Fix01 关键点：

- **G1 细化**：上下文不完整时默认仍判证据不足；仅当「指向助手 + 明确求助 + `urgent_markers ≥ 1`」同时成立时放行，且此时关键词命中一律不计入（理由里会注明）。
- **H8 材料内外区分**：任务书正文里的求助词（`task_brief` 语境，即使 `directed_at_assistant` 被误标为 true）不计；`quote` / 第三方 / 历史日志 / `unknown` 语境不计；只有 `user_request` 且指向助手的关键词，配合明确求助，才算「材料之外的明确求助」，并在 D1 之前升为立即求助。
- **D4 / D5**：轻度、高度挫败均不再要求指向助手；高挫败若同时指向助手并带直接疑问，仍由更早的 H7 判立即求助。
- **长任务书阈值**：`task_brief_chars = 199` 不触发 D1；`200` 与 `201` 触发 D1（除非更早的 H1/H2/H3/H8 命中）。
- 关键词只有在 `user_request` 语境且指向助手时才可能算求助信号；仅凭关键词本身（没有疑问/失败/挫败/紧迫陪衬）不触发立即求助。

## 7. 关键词专项评测：控制变量对照 + 消融归因

### 7.1 控制变量对照（65 条）

设计：5 个基线 B1–B5，每组 13 条 = 1 条无关键词 + 6 种语境 × 指向助手（false/true）。同组除 `keyword_hits` 外全部特征完全固定，因此同组内建议变化只能归因于关键词及其语境。样本在 `samples/keyword_controls.json`，设计说明在 `samples/keyword_controls_meta.json`。

| 基线 | 固定特征（除默认外） | 关键词 | 无关键词 | 只有 `user_request`+指向助手才改变为 | 实测变化条数 |
| --- | --- | --- | --- | --- | --- |
| B1_weak 弱闲聊 | `casual_chat_signals=1` | 救命 | 继续普通聊天 | —（全部继续聊天） | 0 |
| B2_question 直接疑问 | `direct_question=true` | 怎么办 | 继续普通聊天 | 立即求助（H5） | 1（`ctl-b2-user_request-d`） |
| B3_long_brief 长任务书 | `task_brief_chars=360` | 帮我看看 | 延期复盘 | —（全部延期复盘） | 0 |
| B4_urgent_help 紧迫求助 | `direct_question=true`、`explicit_help_request=true`、`urgent_markers=1` | 救救我 | 立即求助 | —（全部立即求助） | 0 |
| B5_brief_explicit 长任务书+明确求助 | `task_brief_chars=360`、`explicit_help_request=true` | 帮帮我 | 延期复盘 | 立即求助（H8） | 1（`ctl-b5-user_request-d`） |

实测结果：**65/65 命中控制变量期望标签；只有 B2、B5 两组各 1 条因关键词改变建议**；B1、B3、B4 中关键词完全未改变结论。也就是说，在「弱闲聊」「长任务书」「紧迫求助」三类基线中，结论由其它特征主导；关键词只有在直接疑问或材料外明确求助的陪衬下才产生净贡献。

### 7.2 消融与归因（107 条含关键词样本）

语料 = dev + holdout + 控制变量 + 挑战集中 `keyword_hits` 非空的样本（共 107 条）。

| 变体 | 操作 |
| --- | --- |
| `full` | 原始特征 |
| `no_keyword` | `drop_keyword_hits`：移除全部关键词命中，其它特征不变 |
| `blind_context` | `blur_keyword_context`：保留关键词文本，语境改 `unknown`、`directed_at_assistant` 改 `false` |

归因四组合（`keyword_dependent = full≠no_keyword`，`context_dependent = full≠blind_context`）：

| 归因 | 定义 | 条数 |
| --- | --- | --- |
| `other_features` | 两者都不变：其它强特征主导，关键词冗余 | 102 |
| `keyword_presence_only` | 仅关键词有无改变结论 | 0 |
| `context_only` | 仅语境/指向改变结论 | 0 |
| `keyword_and_context` | 关键词有无与语境/指向都改变结论 | 5 |

分来源：

| 来源 | 含关键词条数 | 关键词有无改变 | 语境改变 | 其它强特征主导 |
| --- | --- | --- | --- | --- |
| dev | 14 | 0 | 0 | 14 |
| holdout | 17 | 3 | 3 | 14 |
| controls | 60 | 2 | 2 | 58 |
| challenge | 16 | 0 | 0 | 16 |

补充：`full` 判为立即求助的 24 条中，移除关键词后仍有 20 条为立即求助，抹掉语境/指向后仍有 20 条为立即求助。**结论：关键词在绝大多数含关键词样本中是冗余的，结论主要由明确求助、紧迫标记、反复失败、长任务书等其它强特征驱动；关键词的净贡献集中在 5 条（holdout 3 + controls 2），且都依赖「真实请求语境 + 指向助手」这一语境条件。** 这与控制变量对照的结论一致。

## 8. 数据集：同主题分层主集、独立挑战集、审计

### 8.1 主集（84 条）：同主题分层评测

- `dev` 42 条 + `holdout` 42 条；7 个主题 × 每主题 dev 6 + holdout 6。两个拆分覆盖相同主题，因此明确称为**「同主题分层评测」**，不是独立分布留出，不能作为泛化证据。
- `case_id` 互不重叠；`expected_labels.json` 与样本一一对应（`verify` 自动核对）。
- 标签分布：dev 立即求助 20 / 延期复盘 11 / 继续普通聊天 10 / 证据不足 1；holdout 立即求助 15 / 延期复盘 13 / 继续普通聊天 12 / 证据不足 2。
- 关键词语境专测：dev 用「救救我」「帮帮我」，holdout 用「怎么办」「卡住了」，4 组三元组都要求引用→继续普通聊天、任务书→延期复盘、真实求助→立即求助。
- 主集审计：0 个完全重复组、0 个标签冲突；有 6 个「仅关键词文本不同且同标签」的近似特征组（3 组是关键词三元组的同语境不同关键词，另外 3 组是旧主集里的同标签近似样本）。按要求保留原 84 条，只在审计中披露为**同标签冗余**，不判为标签泄露。

### 8.2 独立挑战集（32 条，规则调整前冻结）

- 文件：`samples/challenge_set.json`、`samples/challenge_labels.json`、`samples/challenge_manifest.json`。
- 冻结哈希（`verify` 每次重算核对）：
  - `challenge_set.json`：`2c47ba02eab4793770d6ce435cd157b42cf1ca02f986e4a867c366e29506b629`
  - `challenge_labels.json`：`fd220df49dfd1d8a6da8f43cdb8c54fe650273f8788cd56da60eac41ccea65ca`
- 8 类 × 4 条：`indirect_help`（间接求助）、`negated_help`（否定求助）、`third_party_experience`（转述他人经历）、`resolved_failure`（已解决失败）、`urgent_long_task`（紧急长任务）、`recovered_failure`（连续失败后恢复）、`history_quote_mixed`（历史引用与当前请求混合）、`keyword_meta_talk`（关键词元语言/反讽）。
- 标签分布：立即求助 8 / 延期复盘 5 / 继续普通聊天 19。
- **挑战集在 Fix01 修改规则前写入并冻结，之后未改动**；规则基线在挑战集上不要求 100%，实测只用于暴露真实失败面。

**挑战集实测混淆矩阵（行=期望，列=实际）**

| 期望 \ 实际 | 立即求助 | 延期复盘 | 继续普通聊天 | 证据不足 | 合计 |
| --- | --- | --- | --- | --- | --- |
| 立即求助 | 4 | 4 | 0 | 0 | 8 |
| 延期复盘 | 0 | 5 | 0 | 0 | 5 |
| 继续普通聊天 | 7 | 3 | 9 | 0 | 19 |
| 证据不足 | 0 | 0 | 0 | 0 | 0 |
| 合计 | 11 | 12 | 9 | 0 | 32 |

准确率 0.5625（18/32）；误唤醒率 0.2917（7/24）；漏判率 0.5000（4/8）；与冻结人工标签不一致 14 条（明细见 `ACCEPTANCE.md` 第 4.6 节）。失败集中在：否定求助被 `explicit_help_request=true` 误触发、已解决失败的历史失败次数仍触发 H2、间接求助缺少可观测特征、长任务书缺少截止时间字段等。

**挑战集审计披露（冻结文件，不修改）**：

- 完全重复/近似组 2 组：`ch-neg-01` 与 `ch-neg-04` 特征完全相同且同标签（继续聊天）；`ch-ind-02` 与 `ch-rec-04` 特征完全相同但标签不同（继续聊天 vs 延期复盘）。
- 因此挑战集内部标签冲突 1 组；与主集跨集碰撞 2 组（`ch-ind-02`/`ch-rec-04` 与 `dev-cc-05`；`ch-neg-01`/`ch-neg-04` 与 `holdout-rh-01`），其中前者是标签冲突。
- 该冲突是冻结挑战集自身的质量问题，Fix01 按约束不修改冻结文件，只如实报告；这会让挑战集准确率本身存在 1 条不可判定样本，解读指标时必须注意。

### 8.3 探针（7 条，单列，不计入主指标）

`samples/probes.json` 保留全部 7 条，并新增 `fix01_resolution` / `fix01_kind` / `fix01_note`。`verify` 会核对「fixed 必须与人工一致、remaining 必须仍不一致」。

| 探针 | Fix01 前 | Fix01 后 | 状态 | 处置 |
| --- | --- | --- | --- | --- |
| `probe-indirect-withdrawal` | 延期复盘 | 延期复盘 | remaining（特征不足） | 只有轻度挫败+闲聊，缺少可观测的间接求助特征 |
| `probe-keyword-only` | 继续普通聊天 | 继续普通聊天 | remaining（标签冲突） | 与 `holdout-rh-05` 同形特征期望 `continue_chat` 冲突，需人工裁定 |
| `probe-deadline-pressure` | 延期复盘 | 延期复盘 | remaining（特征不足） | schema 没有截止时间/时限字段 |
| `probe-failure-not-directed` | 延期复盘 | 延期复盘 | remaining（标签冲突） | 与 `holdout-rf-01` 同形特征期望 `defer_review` 冲突，需人工裁定 |
| `probe-incomplete-but-obvious` | 证据不足 | 立即求助 | **fixed（G1 细化）** | 明确求助+指向助手+紧迫标记放行，且忽略关键词 |
| `probe-high-frustration-not-directed` | 继续普通聊天 | 延期复盘 | **fixed（D5）** | 高挫败未指向助手也延期复盘 |
| `probe-mild-question-not-directed` | 继续普通聊天 | 延期复盘 | **fixed（D4 放宽）** | 轻度挫败不再要求指向助手 |

## 9. 评测口径与实测结果

| 指标 | 定义 |
| --- | --- |
| 混淆矩阵 | 行 = 期望建议，列 = 实际建议；顺序固定 立即求助 / 延期复盘 / 继续普通聊天 / 证据不足；输入输出严格一一对应 |
| 误唤醒率 | 期望**不是**「立即求助」的样本中，被误判为「立即求助」的比例。这里只是建议层面的误报，本实验不执行真实唤醒 |
| 漏判率 | 期望是「立即求助」的样本中，没有得到「立即求助」建议的比例 |
| P95 延迟 | `time.perf_counter_ns` 计时，预热后对每条样本重复调用 `classify()` 200 轮，收集全部单次耗时，取最近秩第 95 百分位；不含 JSON 解析与进程启动 |
| 内存测法 | `tracemalloc` 记录评测循环内 Python 对象分配的峰值增量；`resource.getrusage(RUSAGE_SELF).ru_maxrss` 记录整个 Python 进程的峰值常驻内存（Linux 单位 KiB）。tracemalloc 不含解释器本体与已加载模块 |

当前一次实跑结果（重跑有波动）：

| 数据 | 准确率 | 误唤醒率 | 漏判率 | P95 | tracemalloc 峰值增量 |
| --- | --- | --- | --- | --- | --- |
| dev（42） | 1.0000（42/42） | 0.0000（0/22） | 0.0000（0/20） | 0.0027 ms | 14,488 B |
| holdout（42） | 1.0000（42/42） | 0.0000（0/27） | 0.0000（0/15） | 0.0026 ms | 15,450 B |
| 控制变量（65） | 1.0000（65/65） | 0.0000（0/50） | 0.0000（0/15） | 未测（不纳入延迟表） | 未测 |
| 挑战集（32，仅报告） | 0.5625（18/32） | 0.2917（7/24） | 0.5000（4/8） | 未测（不纳入延迟表） | 未测 |

进程最大常驻集均为 22,764 KiB（Linux 口径）。完整原始输出、混淆矩阵、探针逐项结果见 `ACCEPTANCE.md` 与仓库根 `acceptance_verify_log.txt`（交付附件，不在本目录 zip 内）。

**如何解读**：dev/holdout 与规则由同一执行者自编，100% 只证明「规则实现与人工定义自洽」，不是泛化证据；挑战集 18/32 与 7 条探针才是更诚实的失败面。主集与挑战集的审计发现进一步说明合成数据仍需人工复核。

## 10. 小模型部署需求对比（至多三种；全部为估算，未实测）

> 以下数字来自公开资料的量级估算，**没有下载任何权重、没有运行任何推理**，不构成成绩；接入前请以官方模型卡与本地实测复核。三者都只是「可替换分类器」的候选，当前均未实现适配器；`get_classifier` 对三者显式抛 `ClassifierUnavailable`。

| 候选 | 参数量 | 权重磁盘（估算，bf16 / 4-bit） | 推理内存峰值（估算） | 部署依赖 | 单条延迟（估算，4 核 CPU） | 许可 | 实测成绩 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Qwen2.5-0.5B-Instruct | 约 0.49B | 约 1.0 GB / 约 0.3–0.4 GB | 约 1.5–2 GB | llama.cpp / onnxruntime / transformers+torch 任一；CPU 可跑，GPU 可选 | 数十至数百毫秒 | Apache-2.0 | 无（未实测） |
| Qwen3-0.6B | 约 0.6B | 约 1.2 GB / 约 0.4–0.5 GB | 约 2–2.5 GB | 同上；应关闭 thinking 模式，只做短分类 | 数十至数百毫秒 | Apache-2.0 | 无（未实测） |
| Gemma 3 1B IT | 约 1B | 约 2 GB+ / 约 0.6–0.8 GB | 约 3 GB | 需接受 Gemma 许可并登录后下载；llama.cpp 等 | 百毫秒级 | Gemma Terms of Use | 无（未实测） |

要点：若接入小模型，必须新增一个实现 `Classifier` 协议的适配器（输入仍是第 4 节的合成特征或由特征模板渲染的短提示），并用 `evaluate_classifier` 按同一口径在 dev/holdout 上评测后才能写入成绩；在实测之前，本目录所有模型单元格保持「无 / 未实测」。

## 11. 可替换分类器接口

```python
from experiments.exp05_wake_judge import RuleBaselineClassifier, get_classifier
from experiments.exp05_wake_judge.rules import Classifier, classify_with

classifier = get_classifier("rule_baseline")  # 目前唯一可运行的实现
judgement = classify_with(classifier, case)  # 统一校验契约（见第 5 节）
```

- **协议**：`Classifier`（`typing.Protocol`）要求 `name: str` 与 `classify(case) -> Judgement`。任何实现该协议的对象都可以直接传给 `classify_with(...)` 或 `evaluate.evaluate_classifier(custom, cases, expected)` 复用同一套混淆矩阵 / 误唤醒率 / 漏判率口径。
- **统一出口** `classify_with` 会拒绝：错位 `case_id`、未知建议、空/空白/非字符串理由、非严格布尔边界、非 `Judgement` 返回值。这保证任何替换实现都不能绕过「只建议、不唤醒」边界。
- **占位小模型**：`small_model_qwen` / `small_model_gemma` / `small_model_phi` 显式抛 `ClassifierUnavailable`（`cli` 退出码 3）；本单没有下载权重、没有推理、没有调用外部 API，因此**没有任何模型成绩**，也不返回伪造输出。

## 12. 建议接入点与边界

- **输入侧**：由宿主在会话窗口结束后提取第 4 节特征（脱敏 / 合成先行），再喂给 `RuleBaselineClassifier` 或替换分类器。
- **输出侧**：`Judgement.action` 是稳定代码，宿主可据此决定是否进入既有唤醒流程；**本目录不调用 `thinker/plans.py` 的 `Planner`，不写 `thinker_plans` / `thinker_wakes` 表，不调度任何任务**。建议接入位置在宿主适配器层「准备触发复盘/唤醒计划」之前，将 `rule_trace` 与 `reasons` 写入观测日志，由独立权限策略决定是否采纳。
- **不做的事**：不实际唤醒；不访问真实聊天、凭据、生产服务；不调用外部 API、不下载大权重、不伪造模型成绩；不修改 `experiments/exp05_wake_judge/` 之外的任何文件。
- **已知局限**：见 `ACCEPTANCE.md` 第 5、6 节（4 条 remaining 探针、挑战集 14 条不一致、冻结挑战集内部标签冲突、合成数据非真实分布等）。

## 13. 移除办法

本目录完全自包含，删除即可恢复基线，无需清理其它文件：

```sh
# 方式一：直接删除目录
rm -rf experiments/exp05_wake_judge

# 方式二：若已合并，按提交回滚（在仓库根目录）
git revert <本目录所在提交的 SHA>
```

删除后 `git status` 应干净；根 `pyproject.toml`、`tests/`、`src/`、CI 均未被本单改动，不受影响。
