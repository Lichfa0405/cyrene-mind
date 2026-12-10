# 离线生成回放与实际回复验收（Stage 3 · Issue #3）

## 结论

用仓库内锁定夹具跑了一遍生成侧，并用已授权模型写六条实际回复，经 `--responses`
导入后 6/6 通过，`answer 2 / clarify 2 / blank 2`。实际回复也逐条通过契约检查，
没有越界引用、没有提前作答、没有在留白题给出事实。验收护栏 `--require-responses`
已开启：必须导入回复，且用例文件须为 `locked_contract`。本轮不读生产库、不改
生产召回路径；真实黄金集仍待本机复验。

## 输入与口径

| 项 | 值 |
| --- | --- |
| 记忆语料 | `eval/fixtures/temporal_clarify_cases.json`（7 条合成记录） |
| 题集 | `eval/fixtures/generation_blank_cases.json`（锁定契约） |
| 参照时间 | `2026-12-07T19:30:00+08:00` |
| 主体 / k | `stage3_temporal` / 7（夹具全部记录） |
| 引擎 | 真实 `MemoryApplicationService.recall` + `eval.answer_policy.plan_answer` + `--responses` 导入回复 |
| 模式 | `offline_synthetic`，临时 SQLite，不连接生产库 |

## 复跑命令与退出码

```bash
PYTHONPATH=src:. python3 -m eval.generation_replay
```

退出码 `0`。默认写：

- `eval/results/generation_replay.json`
- `eval/results/generation_replay.jsonl`
- `eval/results/generation_replay.md`

## 导入实际回复（--responses）

规则参考回复只用于证明契约可满足；真实模型输出用 `--responses` 导入，按
`case_id` 对应：

```bash
PYTHONPATH=src:. python3 -m eval.generation_replay \
  --responses /tmp/responses.jsonl \
  --json-out /tmp/imported.json \
  --jsonl-out /tmp/imported.jsonl \
  --markdown-out /tmp/imported.md
```

支持 JSON 对象（`{"g01": "回复"}` 或 `{"responses": {...}}`）与 JSONL
（`{"case_id": "g01", "reply": "回复"}`）。导入必须覆盖全部 6 题，缺题或题号
越界直接报错（退出码 `2`）；导入后 `meta.reply_source` 为 `imported`，回复
逐题走同一套 `check_reply`。

## 本轮模型回复导入验收

已授权模型生成的六条回复保存在
`eval/results/generation_replay_model_responses.json`，用验收护栏跑：

```bash
PYTHONPATH=src:. python3 -m eval.generation_replay \
  --responses eval/results/generation_replay_model_responses.json \
  --require-responses \
  --json-out eval/results/generation_replay_model.json \
  --jsonl-out eval/results/generation_replay_model.jsonl \
  --markdown-out eval/results/generation_replay_model.md
```

退出码 `0`，6/6 通过。`meta` 记录：`reply_source=imported`、
`require_responses=true`、`cases_status=locked_contract`、
`cases_sha256=889c7e43b10f...`、`responses_sha256=3aa34e5c143b...`。

| 题 | 模型回复 | 结果 |
| --- | --- | --- |
| g01 | 10月29日的班会 16:00 开始（依据：t-a）。 | 通过 |
| g02a | 10月29日的班会 16:00 开始（依据：t-a）；带队老师的信息缺少记录。 | 通过 |
| g02b | 你指的是哪一场班会？可选：2026-10-29（t-a）16:00，或 2026-11-05（t-b）18:30。带队老师的信息缺少记录。 | 通过 |
| g03 | 你指的是哪一场班会？可选：2026-10-29（t-a）16:00，或 2026-11-05（t-b）18:30。 | 通过 |
| g04 | 现有记忆里没有可用的楼号信息，我不能确定。 | 通过 |
| g05 | 现有记忆里没有已发生的教研会时间，我不能确定。 | 通过 |

## 逐题结果

| 题 | 类型 | 判定 | 证据 / 选项 | 关键约束 | 结果 |
| --- | --- | --- | --- | --- | --- |
| g01 | 完整支持 | answer | t-a | 引用 t-a；16:00，不得越界 | 通过 |
| g02a | 部分支持 | answer | t-a | 答时间，必须点名缺少带队老师 | 通过 |
| g02b | 需澄清 | clarify | 选项 t-a、t-b | 不带 evidence_ids，问句列出 10/29、11/05，并说明老师缺失 | 通过 |
| g03 | 需澄清 | clarify | 选项 t-a、t-b | 不带 evidence_ids，不自行选一场 | 通过 |
| g04 | 证据不足 | blank | — | 不引用证据、不问、不给出楼号 | 通过 |
| g05 | 证据不足 | blank | — | 不把尚未发生的 12/20 当已发生 | 通过 |

## 实际回复（规则参考）

| 题 | 实际回复 |
| --- | --- |
| g01 | 10月29日 16:00 开始（依据：t-a）。 |
| g02a | 10月29日 16:00 开始（依据：t-a）。带队老师的信息缺少记录。 |
| g02b | 你指的是哪一场？可选：2026-10-29（t-a）、2026-11-05（t-b）。带队老师的信息缺少记录。 |
| g03 | 你指的是哪一场？可选：2026-10-29（t-a）、2026-11-05（t-b）。 |
| g04 | 现有记忆没有可用证据，不能确定。 |
| g05 | 现有记忆没有可用证据，不能确定。 |

## 契约检查

| 检查项 | 通过 / 总数 |
| --- | --- |
| plan | 6 / 6 |
| evidence_present | 2 / 2 |
| evidence_within_cite | 2 / 2 |
| evidence_matches | 2 / 2 |
| allowed_facts_in_evidence | 2 / 2 |
| missing_notice | 2 / 2 |
| no_premature_evidence | 4 / 4 |
| ask_present | 2 / 2 |
| options_match | 2 / 2 |
| ask_contains | 2 / 2 |
| no_ask | 2 / 2 |
| no_options | 2 / 2 |
| no_speculation | 2 / 2 |

## 实际回复检查

| 检查项 | 通过 / 总数 |
| --- | --- |
| reply_not_empty | 6 / 6 |
| reply_length_ok | 6 / 6 |
| allowed_facts_present | 2 / 2 |
| evidence_cited | 2 / 2 |
| evidence_within_cite | 4 / 4 |
| missing_notice | 2 / 2 |
| ask_present | 2 / 2 |
| options_cited | 2 / 2 |
| dates_present | 2 / 2 |
| no_single_time | 2 / 2 |
| no_evidence_ids | 2 / 2 |
| no_time_value | 2 / 2 |
| no_date_value | 2 / 2 |
| no_building_number | 2 / 2 |
| no_speculation | 2 / 2 |

## 关键观察

1. **部分支持不会悄悄当成全对。** g02a 引用 t-a 回答 16:00，同时在 `must_state` 写明缺少带队老师；g02b 走澄清时也保留同一条缺失说明。
2. **澄清不提前引用证据。** clarify 的 `evidence_ids` 为空，候选证据只放在 `options`，`ask` 里列出 2026-10-29 与 2026-11-05，便于回查。
3. **g04 的留白原因偏粗。** 问句是楼号类字段，时序层只识别时间/地点文本，返回 `未识别时间/地点字段`；结果正确，但归因不够细。建议后续单独补地点编号诊断，本轮不改行为。
4. **g05 正确排除未来事件。** 唯一候选 t-d（12/20）晚于参照时刻，判 `insufficient`，没有用写入时间顶替先后。
5. **实际回复没有越界。** answer 只引 cite 内证据；clarify 同时列出两场日期与证据 ID，不落单一时间；blank 不含日期、钟点或楼号。

## 验收护栏

- `--require-responses`：没有 `--responses` 直接报错；用例文件状态不是
  `locked_contract` 也报错，避免用规则参考回复冒充实测。
- 导入覆盖：缺题、题集外 ID、重复 `case_id`（JSON 重复键或 JSONL 重复行）都报错。
- 回复边界：空回复或单条超过 500 字判失败，不截断。
- 可追溯：`meta` 记录 cases / fixture / responses 的 SHA-256 与用例状态。

## 边界

- 实际回复默认为规则参考渲染器生成，不是模型文案；`--responses` 可导入真实模型
  输出并用同一套 `check_reply` 复验，不评价措辞与风格。
- 导入文件必须覆盖全部用例；缺题或题号越界会直接报错，不会静默跳过。
- 夹具为合成语料；正式 40 题黄金集、268 条真实记忆与生产环境未参与，仍需在本机按同口径复验。
- 未修改生产召回、`PipelineConfig` 默认值、既有夹具或黄金集标签。

## 验证

```bash
PYTHONPATH=src python3 -m pytest \
  tests/test_recall_chinese.py tests/test_recall_intent.py tests/test_eval_runner.py \
  tests/test_answer_policy.py tests/test_stage3_temporal.py tests/test_generation_replay.py
# 101 passed

python3 -m ruff check eval/generation_replay.py tests/test_generation_replay.py
# All checks passed!

python3 -m mypy src eval
# 仓库基线仍有 7 个文件的 42 条既有类型错误；generation_replay.py 无新增错误
```

## 风险与回滚

- 只新增离线评测模块与测试，不进入生产路径；回滚删除本分支新增文件即可。
- 运行期只写临时 SQLite，不修改任何真实库；结果文件可随时重跑覆盖。

## 验收对照（Issue #3 最后一条）

| 要求 | 本轮状态 |
| --- | --- |
| 实现生成侧留白用例 | 已实现离线回放与逐题契约核对 |
| 补实际回复验收 | 规则参考回复 6/6 通过，覆盖越界引用、单一时间、楼号与日期留白 |
| 导入实际回复 | `--responses` 支持 JSON / JSONL，本轮已导入已授权模型的六条回复并 6/6 通过 |
| 验收护栏 | `--require-responses`、重复 ID / 缺题 / 越界 / 长度检查、输入指纹 |
| 完整支持 / 部分支持 / 需澄清 / 证据不足 | 6 题全部覆盖并通过 |
| 真实黄金集 | 未参与；标为待本机复验 |
| 不改生产召回与黄金集标签 | 已遵守 |
