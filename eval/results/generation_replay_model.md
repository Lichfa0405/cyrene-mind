# 离线生成回放（含实际回复验收）

- 模式：offline_synthetic（合成夹具，不读生产库）
- 引擎：cyrene_mind.adapters.sqlite_store + MemoryApplicationService.recall + eval.answer_policy.plan_answer + imported responses
- 参照时间：2026-12-07T19:30:00+08:00
- 主体：stage3_temporal　k：7
- 回复来源：导入（--responses）
- 用例状态：locked_contract　验收护栏：开启
- 指纹：cases 889c7e43b10f / responses 3aa34e5c143b
- 题数：6　通过：6　失败：0

## 逐题结果

| 题 | 类型 | 预期 | 实际 | 预期证据 | 实际证据 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| g01 | full_support | answer | answer | t-a | t-a | 通过 |
| g02a | partial_support | answer | answer | t-a | t-a | 通过 |
| g02b | clarify | clarify | clarify | — | — | 通过 |
| g03 | clarify | clarify | clarify | — | — | 通过 |
| g04 | insufficient | blank | blank | — | — | 通过 |
| g05 | insufficient | blank | blank | — | — | 通过 |

## 实际回复（导入（--responses））

- g01：10月29日的班会 16:00 开始（依据：t-a）。
- g02a：10月29日的班会 16:00 开始（依据：t-a）；带队老师的信息缺少记录。
- g02b：你指的是哪一场班会？可选：2026-10-29（t-a）16:00，或 2026-11-05（t-b）18:30。带队老师的信息缺少记录。
- g03：你指的是哪一场班会？可选：2026-10-29（t-a）16:00，或 2026-11-05（t-b）18:30。
- g04：现有记忆里没有可用的楼号信息，我不能确定。
- g05：现有记忆里没有已发生的教研会时间，我不能确定。

## 契约检查

| 检查项 | 通过 | 总数 |
| --- | --- | --- |
| plan | 6 | 6 |
| evidence_present | 2 | 2 |
| evidence_within_cite | 2 | 2 |
| evidence_matches | 2 | 2 |
| allowed_facts_in_evidence | 2 | 2 |
| missing_notice | 2 | 2 |
| no_premature_evidence | 4 | 4 |
| ask_present | 2 | 2 |
| options_match | 2 | 2 |
| ask_contains | 2 | 2 |
| no_ask | 2 | 2 |
| no_options | 2 | 2 |
| no_speculation | 2 | 2 |

## 实际回复检查

| 检查项 | 通过 | 总数 |
| --- | --- | --- |
| reply_not_empty | 6 | 6 |
| reply_length_ok | 6 | 6 |
| allowed_facts_present | 2 | 2 |
| evidence_cited | 2 | 2 |
| evidence_within_cite | 4 | 4 |
| missing_notice | 2 | 2 |
| ask_present | 2 | 2 |
| options_cited | 2 | 2 |
| dates_present | 2 | 2 |
| no_single_time | 2 | 2 |
| no_evidence_ids | 2 | 2 |
| no_time_value | 2 | 2 |
| no_date_value | 2 | 2 |
| no_building_number | 2 | 2 |
| no_speculation | 2 | 2 |

## 失败用例

无。

## 边界

- 实际回复默认为规则参考渲染器生成，不是模型文案；``--responses`` 可导入真实模型输出，用同一套检查复验，不评价措辞与风格。
- 导入文件必须覆盖全部用例；缺题或题号越界会直接报错，不会静默跳过。
- 夹具为仓库内合成语料；正式黄金集、真实记忆与生产环境未参与。
- 契约通过不等于真机通过；真实语料仍需在本机按同一用例复跑。

## 复跑命令

```bash
PYTHONPATH=src:. python3 -m eval.generation_replay --responses eval/results/generation_replay_model_responses.json --require-responses --json-out eval/results/generation_replay_model.json --jsonl-out eval/results/generation_replay_model.jsonl --markdown-out eval/results/generation_replay_model.md
```
