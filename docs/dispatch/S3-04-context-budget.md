# 派发单 · S3-04 字符预算裁剪

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`c64da90`
> 你的分支：`s3/04-context-budget`　worktree：`../wt-s3-04`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-04 -b s3/04-context-budget c64da90
cd ../wt-s3-04
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 时段约定（重要）

你用的是 deepseek flash。工作日 **9:00–12:00 与 14:00–18:00 是高峰**，积分消耗高。
重活（全量测试矩阵、长时间跑批、反复大改）请排在 **12:00–14:00、18:00 之后与周末**。

白天高峰期如果只是写代码和跑单个测试，照常推进没问题；但别在高峰时段反复重跑整套与全量变异。

## 1 · 背景

旧插件的注入是「凑满 3500 字符」：实测 `注入块 2246/3500 字符，剩余预算 1270`，
超了就整段砍。问题是砍得太粗——路径、端口、错误码这些关键 token 会被砍掉，而冗长的空话留着。

Cyrene 要的是**确定性预算**：先保命（必须留的信息），再按优先级填，最后才是压缩。

## 2 · 你要做什么

新建 `src/cyrene_mind/application/budget.py`，纯函数，不碰任何 IO。

1 `Block`：`section`（段名）、`text`、`priority`（0–100，越大越重要）、`pinned: bool`
2 `fit(blocks, max_chars) -> Trimmed`
　· 硬约束：输出总长 **绝不超过** `max_chars`；超了就继续裁，不许凑
　· `pinned` 的块先保，但仍受总量约束（都保不下时按 priority 排，并把被牺牲的记进报告）
　· 其余块按 priority 降序放入；放不下时对该块做**段内裁剪**
　· 段内裁剪顺序：先删整段中的低价值句（无数字、无实体、纯语气），再截尾句，永不截断半个 token
3 必须保留的 token（在裁剪中不得切断）
　· 形如 `/a/b`、`C:\x` 的路径；`127.0.0.1:6185` 这类地址端口；`4.30.2`、`0.461` 这类版本与小数；
　`CVE-2021-44228`、`S2-05b`、`e4f64a0` 这类编号与短哈希
4 报告 `Trimmed`：`text`、`used_chars`、`total_chars_before`、`dropped_blocks`、`trimmed_blocks`、
　`preserved_tokens`（实际保住的 token 列表）
5 幂等：`fit(fit(x).text 拆回块)` 的结果不劣于一次裁剪（至少不比它更短）

## 3 · 允许改的路径

- `src/cyrene_mind/application/budget.py`（新建）
- `tests/test_budget.py`（新建）
- `docs/deliveries/S3-04-交付说明.md`

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`、`application/service.py`
- `application/extraction.py`、`application/dedup.py`、`application/recall.py`（前序/并行任务产物）
- `adapters/**`、`tests/conftest.py`、其他既有测试
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

必须覆盖：正常预算下全放进去、预算不足时按 priority 裁、pinned 优先、
路径/端口/版本/哈希在裁剪后**完整保留**（逐类断言）、`max_chars` 极小时不抛异常且不超长、
空输入返回空文本、报告里的 `used_chars` 与 `len(text)` 一致。

## 6 · 交付

必须真推：`git push -u origin s3/04-context-budget`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
