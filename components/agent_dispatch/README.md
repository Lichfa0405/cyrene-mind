# R3-B00 · B01 · B03 · B04 统一 Agent 调度与结果回收（独立组件）

本组件位于 `components/agent_dispatch/`，默认关闭、独立 SQLite 存储，默认不连接真实执行器、不读写 A 的调度表/个人任务表/Matrix 前端，也不使用生产库或凭据。

B04 新增[dsh 单次文本评审桥接与验收](B04.md)。包含原生 CLI 转换器与脱敏回放，实际宿主启动器待联调。未安装时拒绝领取。

B03 新增[人工工单管理接口](B03.md)，仅供显式授权的可信宿主调用。

B01 新增[跨进程领取、结果回收与单次 Codex 文本试点](B01.md)。原有演示仍使用合成执行者。

## 快速开始

```bash
# 最小闭环演示（合成执行者，退出码 0 为通过）
PYTHONPATH=components python3 -m agent_dispatch.demo
PYTHONPATH=components python3 -m agent_dispatch --db ./demo.db demo | python3 -m json.tool

# CLI（全部成功输出 JSON，退出码 0；业务/参数错误输出 JSON 到 stderr，退出码 2）
PYTHONPATH=components python3 -m agent_dispatch --help
PYTHONPATH=components python3 -m agent_dispatch --db ./dispatch.db init
PYTHONPATH=components python3 -m agent_dispatch --db ./dispatch.db --subject s1 register-pool \
  --spec '{"pool_id":"pool-1","remaining_percent":60,"reserve_percent":10,"slot_percent":10}'
PYTHONPATH=components python3 -m agent_dispatch --db ./dispatch.db --subject s1 summary
PYTHONPATH=components python3 -m agent_dispatch --db ./dispatch.db export-contract
```

CLI 子命令：`init demo register-executor register-pool report-quota submit-plan dispatch poll status summary task cancel confirm-cancel pause resume add-requirement set-priority assign review verify-unknown retry-unknown export-contract`。全局选项 `--db/--subject/--project/--actor` 可放在子命令前后。`dispatch/poll` 通过 `--adapters adapters.json` 显式启用本地适配器，映射 `executor_id -> {kind, ...}`，`kind` 支持 `synthetic`、`loopback_http`、`fixed_script`、`manual_handoff`；不提供时不会连接任何执行器。

## 适配器（仅本地/合成）

- `SyntheticAdapter`：按 behaviours 序列模拟成功/失败/慢任务/丢回执，仅内存与合成数据。
- `LoopbackHttpAdapter` + `LoopbackExecutorServer`：只允许 `http://127.0.0.1:<port>`，可跨 CLI 进程 `dispatch` 后 `poll`。
- `FixedScriptAdapter`：仅允许内置脚本 `ok/fail/slow/bad_output`，子进程独立进程组，取消确认后回收进程组与临时目录；超时只标记 UNKNOWN，不杀进程、不自动重派。
- `ManualHandoffAdapter`：未导入接单回执前保持 `awaiting_acceptance`，不算运行中、不产生执行；导入接单后才会运行。

## 测试

```bash
python -m pytest -q -o addopts= components/agent_dispatch/tests
ruff check components/agent_dispatch
```

当前结果：98 passed（exit 0），ruff All checks passed（exit 0）。测试文件：`test_planner.py`、`test_registry.py`、`test_service_flow.py`、`test_reliability.py`、`test_adapters.py`、`test_cli_demo.py`。

## 关键不变式

- 外部执行以 job 为唯一对象，每个 job 绑定 `attempt_id/executor_id/task_id/job_id/requirement_version/idempotency_key`；结果必须带全部身份字段，迟到/错绑/已取消/终态结果均拒绝或记为 stale，不静默改写终态。
- UNKNOWN 不自动重派。只能 `verify-unknown`（用原 job 或原幂等键核实，绝不新执行）或人工 `retry-unknown`（`--confirm --ack-risk --reason`），旧 attempt 置 `abandoned`，分配新 attempt_no（1–3）。
- 超时 != 已停止：超时转 UNKNOWN 并审计 `external_stopped_assumed=false`，不自动取消，保留并发位和共享池额度；只有显式取消并获外部确认（或 `confirm-cancel`）才变 `cancelled`。
- 共享额度池 `usable = remaining - reserve - active_slot_allocations`，一次尝试占一个 slot，终态释放；额度耗尽排队，额度恢复后重新评估；过期重置时间给出 `quota_reset_recheck_required`，不自动满额。
- 重启恢复 `recover(startup=True)` 只把未确认派发意图转 UNKNOWN，不重派；`dispatch_once/poll_once` 幂等可重放。
- 计划幂等重放按结构摘要比较，过期 deadline 的历史计划仍可重放；同 key 不同内容返回 ConflictError。
- 追加要求提升 `requirement_version`；旧版本结果持久化为 stale 证据并返工，不丢失。
- 证据等级：`review_passed` > `verifiable_artifacts`（artifact 带 sha256 且规则全过）> `executor_self_report`。

## 已知限制

- CLI 每次调用是独立进程，`synthetic`/`fixed_script`/`manual_handoff` 的内存 job 状态不跨进程；跨进程演示请用 `demo` 或 `loopback_http`。
- 未接真实 AstrBot/dsh/Codex/Agent-Link；未使用 #36/#37 未合并代码。
- 独立回归记录见 ACCEPTANCE.md 的 Fix01 小节。

## 回执丢失时的处理

已知 job 时按原 job 核验。缺少 job 时只调用可选的
`lookup_receipt(executor_id, idempotency_key, attempt_id)`。回环替身使用
`POST /v1/receipt` 查询，绝不调用提交入口。回执须匹配执行器、幂等键和尝试编号。
查无记录、适配器重启丢失缓存或不支持查询时，保持待人工核实。核验操作的
`verified` 只说明是否找到绑定并进行了核查，最终状态以 task 为准。

UNKNOWN 可能仍在外部执行。确认终态前保留并发位与共享池占用。若原执行器永久失联，
需人工核对后选择是否承担重复执行风险并显式重派。原尝试被标记 abandoned 后释放本地占用，
这不能证明外部进程已经结束。取消时若缺 job，先查询绑定，再向对应 job 请求取消。
