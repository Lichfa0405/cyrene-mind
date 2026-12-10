# S3-31 · AstrBot 私聊旁路试用准备（Trae · 合成回放）

> Issue：[#14 Stage 3 首版 · AstrBot 私聊旁路试用准备](https://github.com/Lichfa0405/Cyrene-Mind/issues/14)
> 基准：`bd039210147b35dd4a3273a59690321dff086b2a`
> 分支：`s3/astrbot-private-shadow-pilot`
> 范围：合成消息 + 临时 SQLite；未接宿主、未写生产库、未启用生产开关。

## 0 · 结论摘要

- 复用现有 `AstrBotShadowAdapter`、`MemoryApplicationService` 与真实 SQLite
  `Runtime`，没有另起适配层。
- 11 组合成回放全部通过：同一 actor 首次新会话、不同账号、同 actor 跨命名空间、
  同会话键不同 actor、未知 actor、缺命名空间、无私聊解析器、非私聊输入、开关关闭、
  Core 故障、旁路零写入。
- 私聊主体按可信宿主命名空间（`host_namespace`）+ actor 解析，不能用会话 ID 兜底；
  新会话沿用同一 actor 已配置的主体。未知 actor、缺命名空间、无私聊解析器或非私聊
  都在调用 Core 之前跳过。
- 关闭开关或 Core 故障时旧候选与旧回包路径不受影响。
- Shadow 只调用 `recall`，不写 event、不写 memory、不改写输入消息或旧候选。
- 差异日志只保留哈希标识与计数；不出现消息正文、记忆正文或原始会话/主体 ID。
- **生产主体键仍未拍板**。本交付只提供显式、夹具级的 `(namespace, actor)` 映射，
  等实机取证后再接线。

## 1 · 变更范围

| 类型 | 路径 | 说明 |
|---|---|---|
| 修改 | `src/cyrene_mind/adapters/astrbot_shadow.py` | 新增可选 `subject_map`（namespace → actor → subject）/ `subject_resolver` / `private_only`；私聊模式要求 `host_namespace`；新增跳过计数；日志改为 `to_log_dict()` 哈希标识 + 计数 |
| 新增 | `eval/astrbot_private_pilot.py` | 可复跑合成回放 CLI；使用真实 SQLite Runtime；输出机器可读 JSON |
| 新增 | `tests/test_astrbot_private_pilot.py` | 17 条验收测试，覆盖身份关系、旁路门禁、故障隔离、零写入与日志脱敏 |
| 修改 | `docs/adapters_astrbot.md` | 补充私聊试用的 namespace/actor 解析、门禁、日志口径与复跑命令 |
| 新增 | `docs/deliveries/S3-31-data/replay.json` | 本次回放的机器可读结果 |
| 新增 | 本文件 | 交付说明与逐项证据 |

未修改 PR #13 的文件，未复制其场景，未改动 `main`、生产库或运行中的插件。

## 2 · 合成关系与预期

映射键是 **宿主命名空间（平台/连接实例）+ actor**，不是会话 ID。会话 ID 只用于
溯源；同一 actor 首次出现的新会话会沿用已配置主体。夹具只使用合成会话与合成记忆。

| 回放用例 | 输入关系 | 预期 |
|---|---|---|
| `same_subject_two_sessions` | 同一 actor 只配置一个身份，第二个会话首次出现 | 新会话沿用同一主体并召回同一条记忆 |
| `different_accounts_isolated` | 两个不同账号 | 各召各的，互不串库 |
| `same_actor_cross_namespace_isolated` | 相同 actor、不同平台/连接实例 | 两个命名空间映射到不同主体，召回互相隔离 |
| `same_session_different_actor_isolated` | 相同会话键、不同 actor | 按 actor 映射到不同主体，不沿用原映射 |
| `unknown_actor_skipped` | 命名空间已知但 actor 不在表 | 跳过，不调用 Core |
| `missing_namespace_skipped` | 私聊消息缺 `host_namespace` | 跳过，不调用 Core |
| `no_resolver_skipped` | 私聊模式既无映射也无解析器 | 跳过，不调用 Core，不回退 session |
| `non_private_skipped` | `GroupMessage` | 跳过，不调用 Core |
| `shadow_disabled` | 适配器默认关闭 | 不调用 Core，旧候选不变 |
| `core_failure_legacy_intact` | Core `recall` 抛 `StorageError` | 返回 `None`，旧候选不变，失败计数 `recall=1` |
| `shadow_writes_nothing` | 以上全部执行后 | events / memories 行数不变，合成事件未落库 |

旧模式保持兼容：不传 `subject_map` / `subject_resolver` 且 `private_only=False` 时，
`session_id` 仍是主体。进入私聊模式后不会猜主体、不会合并主体、不会迁移旧记录。

## 3 · 复跑命令

```bash
# 机器可读回放（临时 SQLite，退出码 0 表示全绿）
PYTHONPATH=src python3 -m eval.astrbot_private_pilot \
  --out docs/deliveries/S3-31-data/replay.json

# 只跑本单测试
python3 -m pytest -q tests/test_astrbot_private_pilot.py

# 既有三绿
python3 -m ruff check .
python3 -m mypy src eval
python3 -m pytest -q
```

本次实测：

```text
$ PYTHONPATH=src python3 -m eval.astrbot_private_pilot
{"all_passed": true, "case_count": 11, "events_written": 0, "failed_cases": [], "memories_written": 0, ...}

$ python3 -m ruff check .
All checks passed!

$ python3 -m mypy src eval
Success: no issues found in 35 source files

$ python3 -m pytest -q
602 collected / all passed
```

## 4 · 机器可读结果

`docs/deliveries/S3-31-data/replay.json` 的顶层形状：

```json
{
  "schema": "astrbot-private-pilot/v1",
  "all_passed": true,
  "memories_before": 4,
  "memories_after": 4,
  "events_before": 4,
  "events_after": 4,
  "cases": [
    {"case": "same_subject_two_sessions", "passed": true, "checks": [...]},
    {"case": "different_accounts_isolated", "passed": true, "checks": [...]},
    {"case": "same_actor_cross_namespace_isolated", "passed": true, "checks": [...]},
    {"case": "same_session_different_actor_isolated", "passed": true, "checks": [...]},
    {"case": "unknown_actor_skipped", "passed": true, "checks": [...]},
    {"case": "missing_namespace_skipped", "passed": true, "checks": [...]},
    {"case": "no_resolver_skipped", "passed": true, "checks": [...]},
    {"case": "non_private_skipped", "passed": true, "checks": [...]},
    {"case": "shadow_disabled", "passed": true, "checks": [...]},
    {"case": "core_failure_legacy_intact", "passed": true, "checks": [...]},
    {"case": "shadow_writes_nothing", "passed": true, "checks": [...]}
  ],
  "log_samples": [...]
}
```

报告只包含用例名、检查项布尔值、计数与哈希后的标识；测试会断言合成正文、会话 ID
与主体 ID 都不出现在序列化结果里。

## 5 · 日志样例

差异日志（`event=shadow_diff`）：

```json
{"common_count": 0, "dropped_missing_source_refs": 0, "event": "shadow_diff", "event_ref": "sha256:656b4a4b5703137d", "legacy_count": 1, "only_legacy_count": 1, "only_shadow_count": 1, "order_equal": false, "query_chars": 11, "shadow_count": 1, "subject_ref": "sha256:bc2ce38e6a0c5811"}
```

跳过日志（`event=shadow_skip`）：

```json
{"event": "shadow_skip", "reason": "unknown_actor", "reason_count": 1, "total_count": 1}
```

`ShadowDiff.to_dict()` 仍保留完整字段，供内存检查与既有测试使用；生产日志改用
`to_log_dict()`，避免正文与原始 ID 出库。

## 6 · 边界与遗留

- **生产主体键未定**：本单只验证显式可信 `(namespace, actor)` 映射下的隔离与旁路
  行为。真实平台字段、私聊/群聊分类口径与旧记录只能按会话读取的范围，等昔涟的只读
  取证回填后再接线。
- **未启用生产开关**：不启 Shadow、不重载插件、不写生产库；本单产物是离线回放与测试。
- **不做主体合并/迁移**：`subject_map` / `subject_resolver` 只影响本次 shadow 查询
  主体，不改写事件、记忆或画像。
- **只覆盖私聊**：`private_only=True` 时群聊在转换后、召回前被跳过；非私聊不进入试用路径。
- **不按 session 兜底**：私聊模式缺 `host_namespace`、未知 actor 或没有映射/解析器时
  一律跳过 Core，不会退回按会话 ID 查询。
- **日志脱敏范围**：差异与跳过日志只含哈希标识与计数；失败日志只保留阶段、异常类型、
  异常文本长度与计数，不写异常原文。`to_dict()` 的完整字段不得直接写入生产日志。
