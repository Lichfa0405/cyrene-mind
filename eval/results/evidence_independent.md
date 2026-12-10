# 结构性证据离线对照（SER-1）

suite：independent　引擎：core_sqlite　k=10　候选池=128　记忆 28 条 / 题目 15 条

规则：SER-1: dedupe candidates by normalised content; a candidate is sufficient evidence when coverage >= coverage_threshold, or when it matches an ASCII term and coverage >= coverage_floor; return baseline top-k if any single candidate is sufficient, otherwise return empty.

## 总体对照

| 组 | 正例命中 | 正例 recall@k | 正例零结果率 | 负例错误率 | 负例零结果率 | 丢失基线正例命中 | 修复负例 |
|---|---|---|---|---|---|---|---|
| baseline | 8/9 | 0.889 | 0.0% | 100.0% | 0.0% | 0 | 0 |
| zero_keyword_empty | 8/9 | 0.889 | 11.1% | 66.7% | 33.3% | 0 | 2 |
| structural_rule | 8/9 | 0.889 | 11.1% | 0.0% | 100.0% | 0 | 6 |

## 评审条件

- 相比零关键词判空减少负例误召：是（零关键词 66.7% → 结构性 0.0%）
- 保住基线原有正例证据命中：是（8/8）
- 结论：通过

## 夹具分布

| 夹具 | 题数（正/负） | 基线正例命中 | 零关键词误召 | 结构性正例命中 | 结构性判空 | 结构性误召 |
|---|---|---|---|---|---|---|
| duplicate_inflation | 2（1/1） | 1 | 1 | 1 | 1 | 0 |
| empty_query_terms | 1（0/1） | 0 | 0 | 0 | 1 | 0 |
| lexical_overlap_no_evidence | 1（0/1） | 0 | 1 | 0 | 1 | 0 |
| proper_noun_short | 1（1/0） | 1 | 0 | 1 | 0 | 0 |
| shared_common_words_negative | 2（0/2） | 0 | 2 | 0 | 2 | 0 |
| single_sufficient | 5（5/0） | 5 | 0 | 5 | 0 | 0 |
| single_sufficient_specific | 1（1/0） | 1 | 0 | 1 | 0 | 0 |
| synonym_paraphrase | 1（1/0） | 0 | 0 | 0 | 1 | 0 |
| zero_keyword_negative | 1（0/1） | 0 | 0 | 0 | 1 | 0 |

## 逐题结果

| qid | 夹具 | 期望证据 | 关键词证据条数 | 最大覆盖 | 基线 | 零关键词 | 结构性 | 判定 |
|---|---|---|---|---|---|---|---|---|
| i01 | single_sufficient | m01 | 2 | 1.000 | 命中 | 命中 | 命中 | single_record_coverage |
| i02 | proper_noun_short | m02 | 2 | 1.000 | 命中 | 命中 | 命中 | single_record_coverage |
| i03 | duplicate_inflation | m03a | 1 | 1.000 | 命中 | 命中 | 命中 | single_record_coverage |
| i04 | single_sufficient | m11 | 2 | 0.625 | 命中 | 命中 | 命中 | single_record_coverage |
| i05 | single_sufficient | m06 | 3 | 0.778 | 命中 | 命中 | 命中 | single_record_coverage |
| i06 | single_sufficient | m12 | 1 | 0.800 | 命中 | 命中 | 命中 | single_record_coverage |
| i07 | single_sufficient_specific | m01 | 2 | 0.462 | 命中 | 命中 | 命中 | specific_term |
| i08 | single_sufficient | m07 | 1 | 1.000 | 命中 | 命中 | 命中 | single_record_coverage |
| i09 | synonym_paraphrase | m30 | 0 | 0.000 | 未命中 | 判空 | 判空 | no_keyword_hits |
| n01 | zero_keyword_negative | — | 0 | 0.000 | 误召 | 已判空 | 已判空 | no_keyword_hits |
| n02 | lexical_overlap_no_evidence | — | 8 | 0.438 | 误召 | 误召 | 已判空 | insufficient_evidence |
| n03 | shared_common_words_negative | — | 6 | 0.417 | 误召 | 误召 | 已判空 | insufficient_evidence |
| n04 | duplicate_inflation | — | 7 | 0.462 | 误召 | 误召 | 已判空 | insufficient_evidence |
| n05 | empty_query_terms | — | 0 | 0.000 | 误召 | 已判空 | 已判空 | empty_query_terms |
| n06 | shared_common_words_negative | — | 7 | 0.417 | 误召 | 误召 | 已判空 | insufficient_evidence |

## 证据位置诊断

充分证据按「门控前候选 / 门控后 / 最终返回」三处统计；门控前来自 `result.ranked.items`，最终返回来自 `RecallResult`。

| qid | 充分证据（前/后/终） | 门控前与最终交集 | 状态 | 期望证据覆盖 | 期望证据分类 | 缺失原因 |
|---|---|---|---|---|---|---|
| i01 | 2/2/2 | m01, m02 | preserved | m01=1.000 | m01:retained_sufficient | — |
| i02 | 2/2/2 | m02, m30 | preserved | m02=1.000 | m02:retained_sufficient | — |
| i03 | 4/4/4 | m03a, m03b, m03c, m03d | preserved | m03a=1.000 | m03a:retained_sufficient | — |
| i04 | 1/1/1 | m11 | preserved | m11=0.625 | m11:retained_sufficient | — |
| i05 | 1/1/1 | m06 | preserved | m06=0.778 | m06:retained_sufficient | — |
| i06 | 1/1/1 | m12 | preserved | m12=0.800 | m12:retained_sufficient | — |
| i07 | 2/2/2 | m01, m02 | preserved | m01=0.462 | m01:retained_sufficient | — |
| i08 | 1/1/1 | m07 | preserved | m07=1.000 | m07:retained_sufficient | — |
| i09 | 0/0/0 | — | no_sufficient_evidence | m30=0.000 | m30:final_selection_dropped | m30:dropped_in_final_selection |
| n01 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n02 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n03 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n04 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n05 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
| n06 | 0/0/0 | — | no_sufficient_evidence | — | — | — |
