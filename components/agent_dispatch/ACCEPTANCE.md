# R3-B00 验收说明

- 基线：`242760b3c55b0f5cc76c83d72044308eaddfb97b`（Lichfa0405/cyrene-mind）
- 范围：仅 `components/agent_dispatch/` 及交付文档；未改 A 的调度表/个人任务表/Matrix 前端/生产库/凭据。
- 原则：新能力默认关闭；不连接真实执行器/生产服务；不宣称未验证能力；失败不放宽断言。

## 一、阶段完成情况

1. 第一阶段最小闭环：通过。见 `demo.py` 与 `CHECKPOINT.md`，`PYTHONPATH=components python3 -m agent_dispatch.demo` exit 0。
2. 第二阶段可靠性：通过。见 `CHECKPOINT.md` 与 `tests/test_reliability.py`、`test_adapters.py`。
3. 第三阶段交付：CLI（`cli.py`/`__main__.py`）、本文档、`README.md`、Matrix 查询契约（`export-contract`）、Checkpoint03 与最终 zip。

## 二、测试与退出码

- `pytest -q -o addopts= components/agent_dispatch/tests`：**98 passed，exit 0**
  - `test_planner.py` 21；`test_registry.py` 19；`test_service_flow.py` 7；`test_reliability.py` 30；`test_adapters.py` 14；`test_cli_demo.py` 7
- `ruff check components/agent_dispatch`：**All checks passed，exit 0**
- `PYTHONPATH=components python3 -m agent_dispatch.demo`：**exit 0**，`STAGE-1 MINIMAL LOOP: PASS`
- 初交时 demiurge 回归因 75 秒超时中断。Fix01 已单独补跑完成。

## 三、第二阶段可靠性验收点

- 多 worker 并发抢占：4 线程 6 任务仅 6 次新执行、任务各 1 attempt。
- 共享额度池：共享池不重复分配、完成后释放 slot、耗尽排队、恢复后重评估、过期重置需复核。
- 重启与幂等重放：派发意图后崩溃/ACK 丢失 → 重启 recover 只转 UNKNOWN；verify 用原 job/幂等键不新增执行。
- 身份绑定：attempt 1–3 全字段绑定；缺 attempt_id/executor_id/requirement_version 及 8 类错配拒绝并审计。
- UNKNOWN 禁止自动重派：仅 `verify_unknown` 或人工确认 `retry_unknown`；旧 attempt `abandoned`，新 attempt 递增。
- 超时≠已停止：超时转 UNKNOWN，审计 `external_stopped_assumed=false`，不自动取消或杀进程，保留共享池占用。
- 取消竞态：派发中取消、已完成 job 与取消竞争、未确认保持 `cancelling`、`confirm_cancel` 后级联依赖 `needs_user/dependency_failed`。
- 执行时间与轮询时间分离：attempt 记录 `execution_ms` 与 `poll_count/submitted_at/finished_at`。
- 迟到结果：必须指定 attempt_id；终态迟到记 `late_result_terminal`，取消后迟到拒绝，不覆盖终态。
- 跨任务/跨项目/跨主体：冲突结果拒绝，主体隔离。
- 追加要求与版本：旧版本结果记 stale 证据并返工；新 attempt 使用新版本。
- 过期计划历史重放：同 key 同结构可重放，不受当前 deadline/授权变化影响。
- 外部执行者失联：`status_error/result_lost` 转 UNKNOWN。
- 回执持久化与恢复：job_id/idempotency_key 持久化，重启后 verify 只查原回执或原 job。

## 四、Matrix 稳定查询契约

- `CONTRACT_VERSION = "agent_dispatch.matrix.v1"`；`summary` 顶层字段：
  `contract_version, generated_at, subject_id, project_id, counts, completed, current, queue, pending_approvals, rework, blocked, failures, todo, executors, quota_pools, plans, adapter_stats`
- `counts`：`total, completed, queued, running, awaiting_acceptance, cancelling, awaiting_review, rework, blocked, failed, needs_user_decision`。
- `pending_approvals/todo` 每项含 `task_id,title,status,block_reason,needs_user_decision,next_step`；`current` 含 `attempt_id,attempt_no,executor_id,job_id,attempt_status`。
- 示例与空模板：`PYTHONPATH=components python3 -m agent_dispatch --db <db> export-contract`。只输出字段形状（ID 为 null、列表为空、计数为 0），不含真实数据、路径或密钥。
- 脱敏：输出只带合成/业务 ID 与状态，不包含凭据、token、主机路径或原始聊天文本；测试 `test_cli_summary_output_has_no_secrets_or_host_paths`、`test_cli_demo_one_shot_json_and_redaction`、`test_cli_export_contract_is_stable_and_data_free` 覆盖。

## 五、未接通与未验证（明确声明）

- 真实 AstrBot / dsh / Codex / Agent-Link：**未接通**。接通需要各系统提供受控的提交/状态/结果/取消接口、回调鉴权与服务端幂等键、真实授权项目清单、额度上报来源、超时/失联语义及取消确认机制；当前只有合成、回环 HTTP stub（仅 127.0.0.1）、内置固定脚本、人工交接四种本地适配器。
- 真实执行器的并发、进程组取消、长时间失联、凭据轮换与生产 SQLite 行为未验证。

## 六、回退方案

- 组件默认关闭且独立存放；不修改任何表结构或现有入口即可停用。
- 回退时删除/不部署 `components/agent_dispatch/`，删除组件自己的 SQLite 文件即可；不影响 A 的调度表、个人任务表与 Matrix 前端。
- 适配器配置均显式 opt-in，移除 `--adapters` / 不注册适配器即不产生任何外部调用。

## Fix01 独立复验

在 `2f2fe07` 上复跑初交的 98 项测试及演示。独立补跑
`components/demiurge/tests` 675 passed（86.75 秒），
`python -m experiments.exp03_agent_catalog.verify` 90 项通过。
这些套件没有调用真实外部执行器。

在调度组件整改前复现以下 11 个失败反例。

- 未接收或已接收但丢回执时，更换空缓存执行器后执行 verify，原实现两种情形均启动一次新执行。
- 错误 job、字符串确认、运行中确认均可误报取消成功。
- 一种错误状态绑定和三种冲突结果字段可触发错误结算。
- 丢回执后取消无法找回原 job。外部任务超时仍在运行时，第二个执行器能够占用同一个共享池名额。

修复后另覆盖回环 HTTP 查询、五种不支持或不匹配的核验结果、派发期间取消与回执丢失同时发生。
组件共 116 项通过，Ruff 与离线演示通过。核验现在只查回执，取消需严格布尔确认和对应 job 的取消终态。
UNKNOWN 暂留容量直至确认终态或人工明确放弃旧尝试。尚未验证生产执行器的持久回执与实际额度来源。

```sh
export PYTHONPATH="$PWD/src:$PWD/components"
python -m pytest -q -o addopts= components/agent_dispatch/tests
ruff check components/agent_dispatch
python -m agent_dispatch.demo
python -m pytest -q -o addopts= components/demiurge/tests
python -m experiments.exp03_agent_catalog.verify
```
