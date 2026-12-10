# 两处复核修复 + 基线复跑（#32）

## 一 · 候选分数错配

`_field_candidates()` 原实现先 `scored.append(overlap)`，之后才过日期与时段限定，最后 `zip(candidates, scored)`。分数来自「未过限定的候选」，下标与 `candidates` 不再一一对应，等于拿 A 的分去卡 B。

修法：改成单趟收集 `(overlap, rank, hit)`，日期/时段限定不过就不入列，`best` 只在存活候选里取，再按 `>= 0.9 * best` 截断。

回归：`test_date_filter_drops_top_score_and_keeps_lower_one` —— 高分候选因日期不符被淘汰后，剩下的正确候选仍能入选（`evidence_ids == ("quiet",)`）。

## 二 · 时间角色绕过

`SlotKind.TIME` 分支原来只判「有 event_time 或任意时间文本」，直接跳过 `query.role`。于是问「几点结束」时，只要记录里有开始时间就算有值。

修法：新增 `_has_time_for_role()`。
- `end`：要求 `metadata.time_end`，或正文出现「结束 / 散会 / 收尾 / 至 / 到 + 时刻」
- `start`：要求 `metadata.time_start` / `event_time`，或正文时间文本 / 「开始」
- 其他角色：退回 `_has_time_value`

回归：`test_end_role_does_not_borrow_start_time` —— 只有开始时间时问「几点结束」判 insufficient；`test_start_role_still_answers` 保证问开始仍然能答。

## 三 · 基线复跑（100 题，k=5）

| baseline | recall@5 | MRR | false_memory_rate | 平均注入字符 |
|---|---|---|---|---|
| legacy | 1.000 | 0.915 | 0.115 | 325.4 |
| pipeline | 1.000 | 0.991 | 0.000 | 201.6 |
| no_gate | 1.000 | 0.984 | 0.081 | 213.9 |
| no_rank | 1.000 | 0.931 | 0.000 | 202.5 |

- pipeline 仍是 recall 1.000 / MRR 0.991 / 假记忆率 0，两处修复没有把基线拖下来
- 全仓 pytest 全绿（新增 3 条回归，共 49 条）

## 四 · 未做

地点匹配、澄清正例、留出集扩充按你的顺序排在这两处之后，这一轮没动。去重仍暂缓。
