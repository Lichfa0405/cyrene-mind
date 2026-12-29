# EXP-09 · Agent-Link 与 CLI 调度对比（选型依据 + get-it-for-free CLI 通道只读对照）

> 范围：定义统一 submit/status/cancel/result 协议，用本地 HTTP 替身与固定无害子进程模拟
> 两类执行器；对比启动耗时、输出回收、进度、失联、超时、取消、重复提交、迟到结果。
> **模拟执行器结论不等于真实 Agent-Link / 真实 CLI 的生产结论**；后文标出仍需宿主核验的问题。
> 只读对照来源：DSH 插件 `dsh-get-it-for-free` v3.8.2（本机 `~/.dsh/profiles/web/node_modules/`），
> 未调用任何真实 CLI、未读取真实凭据。

## 1. 统一协议（本实验定义，可复用）

```
TaskEnvelope  { job_id, attempt_id, idempotency_key, deadline, project_scope, attempt_no, payload }
submit(task)  → Ack    { accepted, duplicate, state, reason }
status(job)   → JobStatus { state, progress, detail, updated_at }
cancel(job)   → JobStatus
result(job)   → JobResult { known, state, output, error, exit_code }
```

- 状态机：`accepted → running → {succeeded | failed | cancelled | timed_out | unknown}`，终态不可回退。
- **幂等**：同 `idempotency_key` 再次 submit 返回 `duplicate=true` 且复用同一条记录
  ——**前提是身份完全一致**（job_id/attempt_id/project_scope/payload/deadline 相同）；
  同键但身份不同必须拒绝（`TransportError`）。
- **job_id 不可覆盖**：同一 `job_id` 不得被新幂等键覆盖已有 `UNKNOWN` 或其他历史记录。
  合法创建新 attempt 的条件：前一次尝试已到终态/`UNKNOWN`，且 `attempt_no` 递增、
  使用新幂等键、项目范围一致。
- **失联**：状态进入 `unknown`，`result.known=false`；**禁止自动重派**——用真实执行
  计数（`exec_count`）、提交记录与状态变化序列验证，不使用固定布尔值。
- **终态不可变**：`succeeded / failed / cancelled / timed_out / unknown` 一旦到达，
  迟到结果不得改写（取消、失败、超时后均有场景验证）。
- **运行时截止时间**：提交前已过截止→拒收；运行中越过截止→`TIMED_OUT`，
  子进程 transport 会 `terminate/kill` 并回收进程、清理临时目录。
- **运行时限与查询延迟分离（Fix03）**：`child_timeout_s` 按子进程真实完成时刻判定；
  子进程在时限内退出后即使查询来晚也按真实退出码结算（0→SUCCEEDED，非 0→FAILED）。
- **迟到注入必须带正确 attempt（Fix03）**：`complete_late` 的 `attempt_id` 缺失/空白/错误编号
  一律忽略；`inject_late_result` 先执行子进程时限检查，超时则拒绝注入并回收。
- 任务字段含任务书要求的 `job_id`、`attempt_id`、幂等键、截止时间、项目范围。
- 边界：不接受任意命令、不做 shell 拼接、不访问用户工作目录、不访问真实凭据/生产服务；
  HTTP 替身只监听 `127.0.0.1` 临时端口；子进程替身只运行模块内常量脚本，输出文件名为
  独立随机安全名（`job_id` 不参与路径）。

## 2. 两类替身对比矩阵（本机实测，模拟执行器）

用 `python -X utf8 -m experiments.exp09_agent_transport.cli` 复现；数值为 `time.perf_counter`
实测，仅代表本机替身，不代表真实执行器。

HTTP 侧经 `HttpClientTransport` 发**真实 loopback HTTP** 请求，覆盖
submit/status/cancel/result 四操作；耗时区分服务就绪（`ready_ms`）、提交往返
（`submit_ms`）与端到端（`end_to_end_ms`）。

| 场景 | HTTP 替身（Agent-Link 式，真实 loopback HTTP） | 子进程替身（CLI 式） | 模拟结论 |
| --- | --- | --- | --- |
| 启动耗时 | 区分 ready / submit / 端到端；submit 为真实 HTTP 往返 | 同口径；另有进程创建/收尾固定开销 | 两者都低；子进程有进程创建开销 |
| 输出回收 | 读响应取 `stub-ok`，`known=true`，exit=0 | 读临时文件取 `child-ok`，`known=true`，exit=0 | 都能回收；子进程需落盘/轮询 |
| 进度 | 只有状态级（RUNNING），无百分比 | 只有状态级（spawned/RUNNING），无百分比 | 两者都需额外协议才能细粒度进度 |
| 失联 | 状态 `unknown`，`result.known=false` | 同左 | 一致：**未知即不重派**（执行计数验证） |
| 超时 | 提交前过期拒收；运行中越过截止→`TIMED_OUT` | 同左，并回收子进程 | 运行时截止由替身检查；真实看门狗仍需宿主实现 |
| 取消 | RUNNING → CANCELLED | 终止/回收子进程 → CANCELLED | 子进程 `terminate/kill/wait` 更直接；HTTP 需对端配合 |
| 重复提交 | 同键同身份 `duplicate=true` 复用记录；同键异身份拒绝 | 同左 | 去重键需绑定身份，不能只比 key |
| 身份冲突 | 同幂等键但 job_id/载荷不同 → 拒绝 | 同左 | 幂等不能掩盖身份不一致 |
| 覆盖 UNKNOWN | 同 job_id 用新键且不递增 attempt_no → 拒绝 | 同左 | 新 attempt 必须显式且条件明确 |
| 迟到结果 | 先 RUNNING，后 `complete_late` 到达 | 先 RUNNING，后进程退出到达 | 迟到结果可回收；未知期间不得自动重派 |
| 终态不可变 | 取消/失败/超时后的迟到结果不改写状态 | 同左 | 终态是硬约束 |
| 迟到注入绑定 attempt | 注入绑定 `job_id + attempt_id`；旧尝试注入被忽略 | 同左，`inject_late_result` 返回 `applied=false` | 旧尝试结果不得污染新尝试 |
| 子进程退出后取消 | 子进程已退出（exit 0）→ 先结算 `SUCCEEDED`，保留 exit_code/输出 | 同左；退出码非 0 → `FAILED` | 不得用宽松集合掩盖真实结果 |
| 子进程 `child_timeout_s` | 仅子进程替身适用 | 运行超过 `child_timeout_s` → `TIMED_OUT` 并回收进程 | 配置真实生效，不是无效参数 |
| 迟到注入 attempt 守卫（Fix03） | `complete_late` 缺省/空白/错误 attempt 一律忽略；正确编号成功 | 子进程侧 `inject_late_result` 强制要求编号 | 缺失编号不得改写当前尝试 |
| 查询延迟 vs 运行超时（Fix03） | 不适用 | 子进程退出 0/1/运行中 × status/result/cancel：按时退出按真实退出码，真超时才 `TIMED_OUT` | 不能用查询时刻推断超时 |
| 注入前子进程时限（Fix03） | 不适用 | 超过 `child_timeout_s` → 判 `TIMED_OUT`、拒绝注入并回收 | 迟到结果不得改写 |

> **迟到结果的模拟机制**：子进程本身无法被外部“注入”迟到结果，因此子进程替身提供了
> `inject_late_result(job_id, attempt_id)` 这一**可验证的模拟注入**（已标注为模拟，不是
> 真实子进程行为）；HTTP 侧用 `complete_late(job_id, attempt_id=...)`。两者都只对仍处于
> RUNNING 且 attempt 匹配的当前记录生效，终态/UNKNOWN 一律忽略。**不使用重复查询状态
> 冒充迟到注入。**

## 3. get-it-for-free CLI 通道的只读对照（宿主已有实践）

`dsh-get-it-for-free` v3.8.2 的 `src/cli-lane.js` / `src/cli-vendors.js` 把官方编码 CLI
驯化成「纯推理端点」，与本实验的「子进程替身」同类但成熟得多：

| 维度 | get-it-for-free 的做法（只读观察） | 对本实验的启示 |
| --- | --- | --- |
| 调用形态 | `spawn` 本机 CLI（`codebuddy`/`cbc`、`agy`），cwd=系统临时目录 | 子进程替身同理：隔离工作区 |
| 参数驯化 | `--print --output-format stream-json --include-partial-messages --json-schema <answerSchema> --tools StructuredOutput --strict-mcp-config --mcp-config '{"mcpServers":{}}' --max-turns N --no-session-persistence --system-prompt ...` | 「禁用原生工具、只留结构化输出」把 agent 压成端点；对应本实验的固定行为集合 |
| 输出读取 | stdout 重定向到临时文件、120 ms tail；`stream-partial→stream→json` 输出模式阶梯 | 子进程替身用临时文件 + 轮询，可扩展成阶梯 |
| 超时/看门狗 | timeout 900 s、idle 300 s、firstByte 180 s、handshake 120 s | 本实验只做了截止校验；生产需加分层看门狗 |
| 运行时截止 | 每个请求/回合都带截止与看门狗 | 本实验两种 transport 均实现运行时 deadline；子进程额外支持 `child_timeout_s` |
| 失败码 | `CLI_NO_FIRST_BYTE / CLI_HANDSHAKE_STALL / CLI_STREAM_STALL / CLI_AUTH / CLI_CONTEXT_TOO_LONG / CLI_UPSTREAM / CLI_MAX_TURNS / CLI_TOOL_ABUSE / CLI_MODEL_UNAVAILABLE / CLI_FORBIDDEN / CLI_RATE_LIMIT / CLI_NETWORK / CLI_UNKNOWN` | 结果未知/失败要可分类；`CLI_*` 码可直接映射到本协议状态 |
| 多账号 | `model@account` 后缀轮询、账号冷却 600 s、failover 集合 | 调度层要能按账号维度重试（但**结果未知时禁止自动重派**） |
| 上游状态识别 | 反重力把上游状态当正文回传（`Verification Required`、`RESOURCE_EXHAUSTED` 等），先识别再报错 | 不进终态就别猜；失败要显式分类 |
| 登录态 | `agy` 登录态在 `~/.gemini/antigravity-cli`；codebuddy 令牌经 `dsh-credentials` 的 `credentialRef` | 凭据不进任务信封；只经宿主凭据服务取 |

**与 Cyrene `CliAgentAdapter` 的映射**：`CliAgentAdapter.execute → receipt` 对应本协议
`submit/status/result`；`Claude/CodeBuddy` 的参数驯化与看门狗可直接作为「CLI 执行器」
实现细节，无需改协议。差异：Cyrene `CliAgentAdapter.cancel()` 如实返回未确认，
本实验 `lost_contact` 场景同样把取消后状态保持 `unknown`。

## 4. 选型依据

| 维度 | HTTP 替身（Agent-Link 式） | 子进程替身（CLI 式） |
| --- | --- | --- |
| 维护成本 | 低：协议统一、进程内/本地端口即可 | 中：需处理 CLI 版本、参数漂移、stdio 解析、看门狗 |
| 适用场景 | 远程/多机执行器、已有 HTTP 服务的调度后端 | 本机已有官方 CLI、需复用其登录态与工具链 |
| 可观测性 | 状态/进度/结果都走协议字段 | 可读 stdout 流，但要自己解析与限速 |
| 安全边界 | 需限制监听地址与鉴权（本实验只绑 127.0.0.1、无任意命令） | 需固定命令白名单、隔离 cwd、禁止 shell 拼接 |
| 结果未知 | 协议内 `unknown`，禁止重派 | 进程退出码/卡死都可能使状态未知 |
| 依赖宿主 | 需要 Agent-Link 协议与执行器端实现 | 依赖宿主已安装 CLI 与登录态 |

**建议**：Cyrene 主控侧统一用本协议的 `submit/status/cancel/result`；Agent-Link 与 CLI
都作为执行器实现该协议（CLI 侧复用 `CliAgentAdapter` + 深度看门狗）。结果未知时调度器
禁止自动重派，只能告警或等待人工。

## 5. 仍需宿主核验的问题（未验证，不宣称生产可用）

1. 真实 Agent-Link 的消息格式、错误码、能否携带 `project_scope`/`attempt_id` 与幂等键。
2. 真实 Agent-Link 是否支持 `cancel` 语义与失联检测（本实验仅模拟）。
3. 真实 CLI（CodeBuddy / Antigravity 等）的 token 过期、账号冷却、多账号轮询在宿主侧的
   实际接口；本实验只读插件代码，未调用。
4. 宿主侧是否需要把 `cancel` 的「未确认」作为一等状态暴露（Cyrene 已有 `unknown`/取消未确认）。
5. 跨机器/跨进程的时钟与截止时间处理（本实验单机、UTC 合成时间）。
6. 安全边界：真实环境需对 HTTP 执行器加鉴权与来源绑定（本实验替身无鉴权，仅回环）。
7. 本实验只使用合成任务与固定无害脚本；未接入任何真实 Agent、真实工作目录或生产服务。
8. 真实 Agent-Link 与真实 CLI 的协议/实现均**尚未核验**；本文所有对照结论仅来自本地替身与
   get-it-for-free 源码只读，不构成生产结论。
