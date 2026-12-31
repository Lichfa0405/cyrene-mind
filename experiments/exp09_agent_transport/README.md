# EXP-09 · Agent-Link 与 CLI 调度对比（合成原型）

任务书：[`brief/exp-09-agent-transport`](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-09-agent-transport)
任务书固定基线：`e053e330fcfae5580cab304b16649bc54560533d`
开发分支：`agent/external/dsh/exp-09-agent-transport`（官方分支 `agent/external/exp-09-agent-transport` 交付时未被占用；如已被占用，按任务书规则改用个人后缀）
变更范围：仅本目录 `experiments/exp09_agent_transport/`。主仓源码、根配置、共享依赖、CI、任务书分支均未改动。

> **作用域声明**：本实验是**离线合成原型**。任务信封、执行器、行为（ok/fail/slow/hang/late/flaky）
> 全部由本目录自建；只使用 Python 标准库；不联网（HTTP 替身只绑定 `127.0.0.1` 临时端口）；
> 子进程只在系统临时目录运行模块内**常量脚本**，不接受任意命令；不访问用户工作目录、真实聊天、
> 凭据、生产服务或付费模型。**未取得 Agent-Link 源码**，因此下文「Agent-Link 式」仅指本地 HTTP
> 替身的传输形态，不是对真实 Agent-Link 实现的结论。

## 1. 目标

1. 定义统一 `submit / status / cancel / result` 协议（任务信封含 `job_id`、`attempt_id`、
   `idempotency_key`、`deadline`、`project_scope`）。
2. 用**本地 HTTP 替身**（Agent-Link 式）与**固定无害子进程替身**（CLI 式）模拟两类执行器，
   仅经「矩阵 ↔ 执行器」协议通信。
3. 对同一批合成任务比较：启动耗时、输出回收、进度、失联、超时、取消、重复提交、迟到结果。
4. 给出选型依据、维护成本、适用场景与仍需宿主核验的问题；并把 DSH 插件
   `dsh-get-it-for-free` v3.8.2 的 CLI 通道（`src/cli-lane.js` / `src/cli-vendors.js`）作为
   **宿主已有实践**做只读对照。

## 2. 最小运行命令

在仓库根目录执行（仅需 Python 3.10+ 标准库，无第三方依赖）：

```sh
# 一条命令复验：全部契约测试 + 场景矩阵测试（退出码 0 表示全过）
python -X utf8 -m experiments.exp09_agent_transport.verify

# 跑对比矩阵（默认 table；同时写 samples/comparison_matrix.md 与 samples/comparison_results.json）
python -X utf8 -m experiments.exp09_agent_transport.cli

# 仅 JSON（调度器/看板可读）
python -X utf8 -m experiments.exp09_agent_transport.cli --format json --no-files

# 明确不写文件
python -X utf8 -m experiments.exp09_agent_transport.cli --no-files --format both
```

退出码：`0` 表示全部场景通过；`1` 表示有场景未通过；命令行参数错误由 argparse 返回 `2`。
对比矩阵中的耗时字段是**本机替身实测**，不代表真实执行器性能。

## 3. 目录结构

| 文件 | 作用 |
| --- | --- |
| `__init__.py` | 包标记 |
| `protocol.py` | 统一协议：`TaskEnvelope`、`Ack`、`JobStatus`、`JobResult`、`JobState` 状态机、`InMemoryJobTable`（幂等去重、终态不可回退、结果未知 `known=false`） |
| `transports.py` | 两个执行器替身：`LocalHttpStubTransport`（本地回环 HTTP JSON）、`FixedChildProcessTransport`（固定常量脚本子进程） |
| `compare.py` | 场景对比运行器（启动/输出/进度/失联/超时/取消/重复提交/迟到结果）与矩阵渲染 |
| `cli.py` | 命令行入口：跑矩阵并写 `samples/` |
| `verify.py` | 一条命令验收入口 |
| `test_transport.py` | 75 项验收测试（`unittest`，仅标准库）：协议校验、两个替身的契约、HTTP 真实请求、子进程回收、场景矩阵 |
| `comparison.md` | 选型依据 + 维护成本 / 适用场景 / 宿主核验问题 + get-it-for-free CLI 通道只读对照 |
| `samples/comparison_matrix.md` | 最近一次运行的对比矩阵（Markdown） |
| `samples/comparison_results.json` | 最近一次运行的对比结果（JSON，逐场景 observed 字段） |
| `README.md` | 本文件 |
| `ACCEPTANCE.md` | 验收记录：环境、完整命令、预期与实际、失败样本、未验证项、接入建议 |

## 4. 协议摘要

```
TaskEnvelope  { job_id, attempt_id, idempotency_key, deadline, project_scope, payload }
submit(task)  → Ack       { accepted, duplicate, state, reason }
status(job)   → JobStatus { state, progress, detail, updated_at }
cancel(job)   → JobStatus
result(job)   → JobResult { known, state, output, error, exit_code }
```

- 状态机：`accepted → running → {succeeded | failed | cancelled | timed_out | unknown}`，终态不可回退。
- 幂等：同 `idempotency_key` + **同身份**（job_id/attempt_id/项目/载荷/截止时间）
  再次 submit 返回 `duplicate=true` 并复用同一条记录；**同键但身份不同一律拒绝**。
- 同一 `job_id` 不得被新幂等键覆盖已有历史（含 `UNKNOWN`）；只有前一次尝试已到
  终态/`UNKNOWN`、且 `attempt_no` 递增、使用新幂等键时，才允许显式新 attempt。
- 失联：状态 `unknown`、`result.known=false`；**结果未知时禁止自动重派**（用执行计数
  `exec_count` 与提交记录验证，不是写死的布尔值）。
- 截止时间：提交前已过 → 拒收（`deadline_already_passed`）；运行中越过 → `TIMED_OUT`
  （子进程 transport 会回收子进程并清理临时目录）。
- 终态不可变：`succeeded/failed/cancelled/timed_out` 与 `unknown` 不会被迟到结果改写。

## 5. 对比矩阵（本机实测，模拟执行器）

| 场景 | HTTP 替身（真实 loopback HTTP） | 子进程替身 |
| --- | --- | --- |
| 启动耗时 | 区分 `ready_ms` / `submit_ms` / `end_to_end_ms` | 同左（含子进程创建开销） |
| 输出回收 | `stub-ok`，exit=0 | `child-ok`，exit=0 |
| 进度 | 状态级 RUNNING | 状态级 spawned/RUNNING |
| 失联 | `unknown`，`known=false`，取消未确认 | 同左 |
| 超时 | 提交前过期拒收；运行中越过 → TIMED_OUT | 同左，并回收子进程 |
| 取消 | RUNNING → CANCELLED | 终止/回收子进程 → CANCELLED |
| 重复提交 | 同键同身份 `duplicate=true`；同键异身份拒绝 | 同左 |
| 迟到结果 | 先 RUNNING，后 `complete_late` 到达 | 先 RUNNING，后进程退出到达 |
| 终态不可变 | 取消/失败/超时后迟到结果不改写 | 同左 |

完整逐字段结果见 `samples/comparison_results.json`。

## 6. 选型依据（详见 `comparison.md` §4）

- **HTTP 替身（Agent-Link 式）**：维护成本低、协议统一、可跨机；需要执行器端实现与鉴权/来源绑定。
- **子进程替身（CLI 式）**：可复用本机已装 CLI 的登录态与工具链；需处理 CLI 版本、参数漂移、stdio
  解析与分层看门狗。
- **建议**：Cyrene 主控统一用本协议；Agent-Link 与 CLI 都作为执行器实现该协议。CLI 侧复用
  `CliAgentAdapter` 的隔离工作目录/超时/回执语义，并加入本协议要求的幂等与「失联不重派」。

## 7. get-it-for-free CLI 通道只读对照（宿主已有实践）

`dsh-get-it-for-free` v3.8.2（本机 `~/.dsh/profiles/web/node_modules/dsh-get-it-for-free`）的
`src/cli-lane.js` / `src/cli-vendors.js` 把官方编码 CLI 驯化成「纯推理端点」，是可参考的成熟
「CLI 执行器」样本（本实验**仅只读源码**，未调用其 CLI/凭据）：

- 厂商表：`codebuddy`（bin `codebuddy`/`cbc`，`requiresToken`）与 `antigravity`（bin `agy`，登录态在
  `~/.gemini/antigravity-cli`）。
- 参数驯化：`--print --output-format stream-json --include-partial-messages --json-schema
  <answerSchema> --tools StructuredOutput --strict-mcp-config --mcp-config '{"mcpServers":{}}'
  --max-turns N --no-session-persistence --system-prompt ...`——禁用原生工具、只留结构化输出。
- 看门狗：timeout 900 s、idle 300 s、firstByte 180 s、handshake 120 s。
- 失败码：`CLI_NO_FIRST_BYTE`、`CLI_HANDSHAKE_STALL`、`CLI_STREAM_STALL`、`CLI_AUTH`、
  `CLI_CONTEXT_TOO_LONG`、`CLI_UPSTREAM`、`CLI_MAX_TURNS`、`CLI_TOOL_ABUSE`、
  `CLI_MODEL_UNAVAILABLE`、`CLI_FORBIDDEN`、`CLI_RATE_LIMIT`、`CLI_NETWORK`、`CLI_UNKNOWN`。
- 多账号：`model@account` 后缀轮询、账号冷却 600 s、failover 集合。
- 上游状态识别：先识别 `Verification Required`、`RESOURCE_EXHAUSTED` 等再报错，不把上游状态当正文。

与 Cyrene `CliAgentAdapter` 的映射：`execute → receipt` 对应本协议 `submit/status/result`；
`cancel()` 如实返回未确认，与本实验 `lost_contact` 场景一致。

## 8. Fix02 补充（P0/P1）

- 后续尝试（第 2、3 次）创建时同步登记幂等键与完整身份；重放 duplicate、不增加执行次数。
- 子进程已退出但尚未 poll 时 cancel：先结算真实结果（0 → SUCCEEDED，非 0 → FAILED）。
- 所有结果结算入口先检查截止时间；超时后未轮询收到结果仍是 TIMED_OUT。
- 迟到注入绑定 job_id + attempt_id（`inject_late_result` 为可验证模拟机制）。
- `child_timeout_s` 真实生效（运行超过该秒数 → TIMED_OUT 并回收子进程）。
- 新增场景 `late_injection_attempt_binding`、`child_cancel_after_exit`、`child_timeout_effective`；
  场景矩阵 16×2=32。

## 9. 边界与未做事项

- 未取得 Agent-Link 源码；「Agent-Link 式」只是本地 HTTP 替身的传输形态，不是对真实实现的结论。
- 只使用合成任务与固定无害脚本；未接入真实 Agent、真实聊天/凭据/生产服务/付费模型。
- 时间为单机测量；未覆盖真实网络、跨机、时钟偏差；运行中截止超时由替身在 `status/result`
  时检查（真实环境的看门狗仍需宿主实现）。
- 只比较启动/回收/进度/失联/超时/取消/重复提交/迟到结果；未做吞吐与并发压测。
- 不宣称生产可用；真实接入结论、错误码映射与安全边界需宿主核验（`comparison.md` §5）。

## 10. 移除办法

- 删除整个目录 `experiments/exp09_agent_transport/` 即可；无共享依赖、无根配置改动、无数据库/外部状态。
- 若已提交：`git revert <commit>` 或在独立分支丢弃该提交；不影响 `src/`、`tests/`、CI 或其他实验。

## 11. 建议接入点（仅提案，本单未改）

- Cyrene 主控：以本协议作为统一执行器端口；`JobState.UNKNOWN` 与 `known=false` 映射到既有
  「取消未确认 / 结果未知」策略，调度器在此状态下不自动重派。
- Agent-Link 与 CLI：各写一个 `ExecutorTransport` 适配器；CLI 侧复用 `CliAgentAdapter` 并加
  get-it-for-free 风格的分层看门狗与失败码分类。
- 测试夹具：`samples/comparison_results.json` 可作为回归基准（耗时字段需容忍波动）。

## 10. Fix03 补充（专项复查 1–3）

1. **HTTP 替身 `complete_late` 的 attempt 守卫**：`attempt_id` 缺失、空白、错误编号
   一律忽略（状态与结果不变，计入 `late_ignored_count`）；正确编号仍生效（正例保留）。
   旧调用方（测试/对比）改为显式传 `attempt_id`。
2. **运行时限与轮询延迟分离**：子进程替身用后台 watchdog 记录子进程真实完成时刻
   （`finished_at`，`Popen.wait()` 的完成时间）；`child_timeout_s` 只按
   `finish - start` 判定。子进程已退出时走真实结果（0 → SUCCEEDED，非 0 → FAILED，
   保留退出码）；仍在运行且超过时限才是 TIMED_OUT。覆盖 status / result / cancel 三条路径。
3. **`inject_late_result` 先执行子进程时限检查**：子进程已超过 `child_timeout_s` 时
   判 `TIMED_OUT`、拒绝注入（`reason="child_timeout"`）并回收进程；迟到结果不得改写。
4. **场景扩展**：新增 `late_injection_requires_attempt`、`poll_delay_not_child_timeout`、
   `inject_checks_child_timeout`；场景矩阵 19×2=38。测试 66 → 75 项。
5. **测试 75 项**、`cli --no-files` 19/19 场景×2 替身通过、Ruff 通过；原有 66 项与 32 场景
   断言强度保留（见 `ACCEPTANCE.md` §9）。
