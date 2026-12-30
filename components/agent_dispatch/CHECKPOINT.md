# R3-B00 进度说明 (最终交付)

- 仓库: Lichfa0405/cyrene-mind
- 基线 SHA: 242760b3c55b0f5cc76c83d72044308eaddfb97b
- 状态: 离线验收完成，等待集成评审。
- 范围: 仅 components/agent_dispatch/ (未改 A 的调度表/Matrix 前端/生产库)
- 本检查点未连接任何真实执行器或生产服务; 新增能力默认关闭。

## 第一阶段 (已完成)
- 10 个核心模块: errors/models/planner/store/registry/service/adapters/http_stub/script_adapter/builtin_scripts
- demo.py 最小闭环: 注册两个合成执行者 -> 提交两并行+一依赖汇总计划 -> 按能力/授权/额度选择 ->
  派发并持久化回执 -> 回收结果 -> 自动规则退回返工 -> 人工复核退回 -> 返工通过 -> 汇总完成 ->
  重启恢复记录/证据/attempt 历史完整; 无重复外部执行。
- 命令: `PYTHONPATH=components python3 -m agent_dispatch.demo` (exit 0)

## 第二阶段 (Checkpoint 03 完成)
service.py / planner.py 可靠性修复:
- 超时只转 UNKNOWN (`execution_timeout_result_unknown`), 不自动 cancel, 不假设外部已停止, 不自动重派;
  审计记录 timed_out/external_state/timeout_seconds/executed_seconds/poll_count/external_stopped_assumed=false。
- `unknown` 纳入取消跟踪 (`CANCEL_TRACKED_ATTEMPT_STATUSES`): cancel/confirm_cancel/级联取消都会向外请求取消。
- 取消竞态: 派发意图提交后、回执落库前收到取消, 收到 ACK 后立即请求外部取消, 结果如实返回 cancelled/cancelling。
- rework/queued 时重置 `ready_since=now`, 避免立即重复派发。
- 计划幂等重放按结构摘要比较, 不受当前时间 deadline 与授权变化影响 (过期计划可历史重放); 不可规范化则冲突。
- 证据分级 `evidence_level` (review_passed / verifiable_artifacts / executor_self_report)。
- 过期版本结果持久化为 stale 证据 (stale_reason/attempt_requirement_version/current_requirement_version), 不丢弃。
- 汇总 counts 区分 running / awaiting_acceptance / cancelling, 待人工接单不算运行中。

新增测试 (91 项, 全部通过):
- test_planner.py 21: DAG/环/自依赖/未知依赖/父任务环/跨项目/跨主体/未授权/未知字段/截止时间/重复提交与冲突/过期计划重放/回压/SyntheticPlanner
- test_registry.py 19: 硬过滤原因码/offline/online_unknown/stale/未来心跳/并发满/适配器缺失/未知执行者/额度 unknown/zero/reserve_only/重置需复核/共享池不重复分配/slot 释放/排序/优先级老化/队列顺序/配额范围/pinned executor
- test_service_flow.py 7: B4 端到端、缺证返工、人工复核退回与通过、额度耗尽恢复、重启与幂等重放、追加要求 stale、UNKNOWN 人工重试、外部报告额外字段剥离、三次失败 `rework_exhausted`
- test_reliability.py 30: 多 worker 并发抢占、并发轮询唯一结果、8 类身份不匹配拒绝、缺 attempt_id/executor_id/requirement_version、跨主体/跨任务/跨项目隔离、attempt 1–3 全身份绑定与唯一/范围约束、派发意图后崩溃恢复不重复执行、ACK 丢失、status_error/result_lost -> unknown、超时 != 已停止、取消未确认保持 cancelling、confirm_cancel、级联取消 dependency_failed、未派发取消、提交竞态、已完成子进程与取消竞争、终态迟到结果、取消后迟到结果、result_id 重放/冲突、适配器幂等 submit
- test_adapters.py 14: 回环 HTTP stub 全流程/幂等/故障/非回环拒绝/取消确认与未确认; 固定脚本白名单/ok/fail/slow 取消回收进程组与临时目录/超时只标 UNKNOWN 保留真实进程/bad_output; 人工交接未确认不算运行/接单/拒单/接单前撤回/外部确认前保持 cancelling

最近一次运行:
- `python -m pytest -q -o addopts= components/agent_dispatch/tests` -> 91 passed, exit 0 (连续 3 次)
- `ruff check components/agent_dispatch` -> All checks passed, exit 0
- `PYTHONPATH=components python3 -m agent_dispatch.demo` -> STAGE-1 MINIMAL LOOP: PASS, exit 0

## 第三阶段 (已完成)
- CLI (cli.py/__main__.py)、README.md、ACCEPTANCE.md、Matrix 查询契约 (`export-contract`)。
- test_cli_demo.py 7 项：帮助、初始化/注册/额度/计划/状态/汇总/任务、退出码 2 JSON 错误、回环 HTTP 跨进程 dispatch+poll、demo 一次性 JSON、契约模板、脱敏。
- 最终: 98 passed, exit 0; ruff All checks passed, exit 0; demo PASS, exit 0。

## 集成补验

Fix01 已补跑 demiurge 675 项和 EXP-03 基线 90 项，调度组件扩至 116 项，均通过。详细记录见 ACCEPTANCE.md。

## 尚未完成
- 真实 AstrBot / dsh / Codex / Agent-Link 执行器未接通 (按要求禁止), 只有合成/回环/内置脚本/人工交接适配器。
