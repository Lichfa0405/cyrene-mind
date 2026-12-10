# 结构性证据离线对照（SER-1）

suite：calibration　引擎：core_sqlite　k=10　候选池=128　记忆 22 条 / 题目 15 条

规则：SER-1: dedupe candidates by normalised content; a candidate is sufficient evidence when coverage >= coverage_threshold, or when it matches an ASCII term and coverage >= coverage_floor; return baseline top-k if any single candidate is sufficient, otherwise return empty.

## 总体对照

| 组 | 正例命中 | 正例 recall@k | 正例零结果率 | 负例错误率 | 负例零结果率 | 丢失基线正例命中 | 修复负例 |
|---|---|---|---|---|---|---|---|
| baseline | 10/10 | 1.000 | 0.0% | 100.0% | 0.0% | 0 | 0 |
| zero_keyword_empty | 10/10 | 1.000 | 0.0% | 100.0% | 0.0% | 0 | 0 |
| structural_rule | 1/10 | 0.100 | 90.0% | 0.0% | 100.0% | 9 | 5 |

## 评审条件

- 相比零关键词判空减少负例误召：是（零关键词 100.0% → 结构性 0.0%）
- 保住基线原有正例证据命中：否（1/10）
- 结论：未通过
- 失败用例：c01, c02, c03, c04, c05, c06, c07, c08, c10

## 夹具分布

| 夹具 | 题数（正/负） | 基线正例命中 | 零关键词误召 | 结构性正例命中 | 结构性判空 | 结构性误召 |
|---|---|---|---|---|---|---|
| chinese_partial_coverage_positive | 8（8/0） | 8 | 0 | 0 | 8 | 0 |
| chinese_similar_coverage_negative | 5（0/5） | 0 | 5 | 0 | 5 | 0 |
| chinese_single_sufficient | 1（1/0） | 1 | 0 | 1 | 0 | 0 |
| chinese_synonym_paraphrase | 1（1/0） | 1 | 0 | 0 | 1 | 0 |

## 逐题结果

| qid | 夹具 | 期望证据 | 关键词证据条数 | 最大覆盖 | 基线 | 零关键词 | 结构性 | 判定 |
|---|---|---|---|---|---|---|---|---|
| c01 | chinese_partial_coverage_positive | c01 | 8 | 0.417 | 命中 | 命中 | 判空 | insufficient_evidence |
| c02 | chinese_partial_coverage_positive | c02 | 2 | 0.400 | 命中 | 命中 | 判空 | insufficient_evidence |
| c03 | chinese_partial_coverage_positive | c01 | 7 | 0.333 | 命中 | 命中 | 判空 | insufficient_evidence |
| c04 | chinese_partial_coverage_positive | c03 | 5 | 0.400 | 命中 | 命中 | 判空 | insufficient_evidence |
| c05 | chinese_partial_coverage_positive | c04 | 7 | 0.333 | 命中 | 命中 | 判空 | insufficient_evidence |
| c06 | chinese_partial_coverage_positive | c08 | 7 | 0.429 | 命中 | 命中 | 判空 | insufficient_evidence |
| c07 | chinese_partial_coverage_positive | c19 | 6 | 0.400 | 命中 | 命中 | 判空 | insufficient_evidence |
| c08 | chinese_partial_coverage_positive | c06 | 3 | 0.333 | 命中 | 命中 | 判空 | insufficient_evidence |
| c09 | chinese_single_sufficient | c01 | 6 | 0.833 | 命中 | 命中 | 命中 | single_record_coverage |
| c10 | chinese_synonym_paraphrase | c01 | 8 | 0.100 | 命中 | 命中 | 判空 | insufficient_evidence |
| n01 | chinese_similar_coverage_negative | — | 5 | 0.333 | 误召 | 误召 | 已判空 | insufficient_evidence |
| n02 | chinese_similar_coverage_negative | — | 7 | 0.308 | 误召 | 误召 | 已判空 | insufficient_evidence |
| n03 | chinese_similar_coverage_negative | — | 8 | 0.308 | 误召 | 误召 | 已判空 | insufficient_evidence |
| n04 | chinese_similar_coverage_negative | — | 4 | 0.300 | 误召 | 误召 | 已判空 | insufficient_evidence |
| n05 | chinese_similar_coverage_negative | — | 7 | 0.308 | 误召 | 误召 | 已判空 | insufficient_evidence |

## 证据位置诊断

充分证据按「门控前候选 / 门控后 / 最终返回」三处统计；门控前来自 `result.ranked.items`，最终返回来自 `RecallResult`。

| qid | 充分证据（前/后/终） | 门控前与最终交集 | 状态 | 期望证据覆盖 | 期望证据分类 | 缺失原因 |
|---|---|---|---|---|---|---|
| c01 | 0/0/0 | — | no_sufficient_evidence | c01=0.417 | c01:retained_insufficient | c01:coverage_below_threshold |
| c02 | 0/0/0 | — | no_sufficient_evidence | c02=0.400 | c02:retained_insufficient | c02:coverage_below_threshold |
| c03 | 0/0/0 | — | no_sufficient_evidence | c01=0.333 | c01:retained_insufficient | c01:coverage_below_threshold |
| c04 | 0/0/0 | — | no_sufficient_evidence | c03=0.400 | c03:retained_insufficient | c03:coverage_below_threshold |
| c05 | 0/0/0 | — | no_sufficient_evidence | c04=0.333 | c04:retained_insufficient | c04:coverage_below_threshold |
| c06 | 0/0/0 | — | no_sufficient_evidence | c08=0.429 | c08:retained_insufficient | c08:coverage_below_threshold |
| c07 | 0/0/0 | — | no_sufficient_evidence | c19=0.400 | c19:retained_insufficient | c19:coverage_below_threshold |
| c08 | 0/0/0 | — | no_sufficient_evidence | c06=0.333 | c06:retained_insufficient | c06:coverage_below_threshold |
| c09 | 2/2/2 | c01, c11 | preserved | c01=0.833 | c01:retained_sufficient | — |
| c10 | 0/0/0 | — | no_sufficient_evidence | c01=0.100 | c01:retained_insufficient | c01:coverage_below_threshold |
| n01 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n02 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n03 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n04 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n05 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
