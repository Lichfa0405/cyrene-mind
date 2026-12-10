# 派发单 · S3-06 ProfileSnapshot 版本并发检测

> 自包含派发单。仓库：Cyrene-Mind（私有）　基准 Commit：`996869f`
> 你的分支：`s3/06-profile-version-conflict`　worktree：`../wt-s3-06`

## 0 · 取代码

```
git clone https://lcf-ego:<GITEE_TOKEN>@gitee.com/lcf-ego/Cyrene-Mind.git
cd Cyrene-Mind
git worktree add ../wt-s3-06 -b s3/06-profile-version-conflict 996869f
cd ../wt-s3-06
```

`<GITEE_TOKEN>` 由派单人单独提供，不进提交、日志或文件。

## 时段约定

你是 deepseek flash。工作日 **9:00–12:00、14:00–18:00 是高峰**，积分消耗高。
重活（全量矩阵、反复变异、长时间跑批）排在 **12:00–14:00、18:00 之后与周末**。
白天高峰期写代码、跑单个测试没问题，但别在高峰窗口反复重跑整套。

## 1 · 背景

`ProfileSnapshot` 目前是「读出来、改字段、写回去」，没有任何版本校验。
两个并发写者（比如对话线程与离线巩固）同时改 `attributes`，后写的会静默覆盖前一个。

R2 里的对应观察：Letta 的 block 用 `chars_current/chars_limit` 做校验，Cognee 用 `uuid5` 稳定 id +
`FactConflict` 状态机。我们不引依赖，只借「显式版本 + 冲突可见」这两点。

## 2 · 你要做什么

新建 `src/cyrene_mind/application/profile_version.py`，**不改 Ports、不改 DTO 定义**。

1 `VersionedAttributes`
　· 把 `attributes` 包成 `{key: (value, version:int, updated_at:datetime)}`
　· `stamp(key, value, now)`：同 key 写入时 `version + 1`
2 `detect_conflict(current: VersionedAttributes, expected_versions: Mapping[str, int]) -> ConflictReport`
　· `expected_versions` 是调用方「我以为的版本」；与实际不符即为冲突
　· 冲突要分清两种：`stale_write`（实际版本更高）与 `unknown_key`（预期里有、实际没有）
　· 返回 `ConflictReport(conflicts=..., safe_keys=...)`，**不抛异常**，由调用方决定怎么处理
3 `merge(current, incoming, now) -> VersionedAttributes`
　· 逐 key 合并：版本高的胜；版本相同取 `updated_at` 更晚者；完全相同时保留原值（幂等）
　· **绝不整表覆盖**：没被提到的 key 必须原样保留
4 审计串：`describe(report)` 返回人类可读的一行摘要，供日志用

## 3 · 允许改的路径

- `src/cyrene_mind/application/profile_version.py`（新建）
- `tests/test_profile_version.py`（新建）
- `docs/deliveries/S3-06-交付说明.md`

## 4 · 禁止改的路径

- `errors.py`、`domain/models.py`、`application/ports.py`、`application/service.py`
- `application/{extraction,dedup,recall,budget,consolidation}.py`
- `adapters/**`、`tests/conftest.py`、其他既有测试
- `main` 分支

## 5 · 验收

```
pip install -e ".[dev]"
pytest -q -rs          # 0 skipped
ruff check .
mypy src
```

必须覆盖：版本落后被判 `stale_write`、预期 key 不存在判 `unknown_key`、全部一致时无冲突、
合并后未提及的 key 原样保留、同版本同时间幂等、同版本不同时间取更晚、`stamp` 连续写入版本递增、
`describe` 对有冲突与无冲突两种情况都有输出。

## 6 · 交付

必须真推：`git push -u origin s3/06-profile-version-conflict`，附 `git ls-remote` 输出。
交付说明单独一次 `docs(deliveries)` 提交，哈希指向实现提交。
最后一条消息只报四行：分支、实现提交哈希、ls-remote 结果、交付说明路径。
