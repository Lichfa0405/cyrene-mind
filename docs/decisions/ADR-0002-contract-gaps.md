# ADR-0002 · 契约缺口两处裁决（2026-12-03）

状态：已采纳
影响范围：S2-00 / S2-02 / S2-03 / S2-04
冻结契约 v1 正文不动，本文件作为补充口径；两者冲突时以本文件为准，并在 v1.1 正式并入。

## 背景

S2-00 执行时提出两个无法自行决定的点：

1 派发单要求「八条不变量每条都有 `pytest.raises(ValidationError)` 反例」，但第 7 条（召回必须带 `source_refs`）与第 8 条（同 `idempotency_key` 幂等）不是 DTO 层的义务。
2 契约表里 `StorageError.retryable` 写的是「部分」，实现该取什么默认值没有定。

## 裁决一 · 第 7、8 条不变量的归属

这两条**不是** DTO 校验，不应在 `models.py` 伪造异常来满足测试形式。

| 不变量 | 归属 | 承接任务 |
|---|---|---|
| 第 7 条 召回必须带 `source_refs` | Adapter / 召回实现义务 | S2-04 验收「无 source_refs 的命中不得输出」；S2-05 端到端断言 |
| 第 8 条 同 `idempotency_key` 幂等 | Repository + 用例义务 | S2-02 幂等用例；S2-03 组合幂等与重试用例 |

S2-00 的验收标准相应调整为：第 1–6 条各至少一个 `ValidationError` 反例；第 7、8 条以「边界声明测试」形式写在 `test_contracts.py`，注明归属任务，不得伪造 `ValidationError`。

## 裁决二 · `StorageError.retryable` 的默认值

取默认 `True`，允许构造时显式传 `retryable=False` 覆盖。

理由：Stage 2 的 `record` 失败恢复策略是「同 key 重试收敛」，存储层的瞬时失败本身可重试；不可重试的语义由 `ValidationError` / `Conflict` / `PolicyDenied` 承担（这三类默认 `retryable=False`）。

| 错误类 | retryable 默认 |
|---|---|
| `ValidationError` | False |
| `NotFound` | False |
| `Conflict` | False |
| `PolicyDenied` | False |
| `ProviderUnavailable` | True |
| `StorageError` | True（可覆盖） |

## 后续

· 契约 v1.1 正式修订时，把这两条并入正文第 4 节与第 7、8 条不变量的说明。
· `partial` 字段结构仍以 S2-00 落地版本为准（`completed` / `pending` / `idempotency_key`）。
