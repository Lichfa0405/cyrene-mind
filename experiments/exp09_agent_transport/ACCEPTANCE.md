# EXP-09 验收记录

- 记录日期：2026-12-29（UTC）
- 任务书：[`brief/exp-09-agent-transport`](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-09-agent-transport)（提交 `edec1430920cda0f39e73468505309aa605b6dda`）
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`
- 开发分支：`agent/external/dsh/exp-09-agent-transport`（个人后缀；官方分支当时未被占用）
- 交付目录：`experiments/exp09_agent_transport/`（仅新增本目录）
- 状态口径：本地合成数据、离线替身 **实测通过**（契约 + 场景矩阵 25 项）；真实 Agent-Link / 真实 CLI
  **未验证（待宿主核验）**

## 1. 环境

- Python 3.12.14，Linux（x86_64，glibc 2.36）
- 仅标准库；无第三方依赖；不联网
- HTTP 替身只绑定 `127.0.0.1` 系统分配的临时端口
- 子进程替身只运行模块内常量脚本（`_CHILD_SCRIPT`），工作目录在系统临时目录

## 2. 完整命令与预期/实际

### 2.1 一条命令复验

```sh
python -X utf8 -m experiments.exp09_agent_transport.verify
```

- 预期：退出码 0，全部测试通过。
- 实际：`Ran 25 tests`，`OK`，`summary: total=25 failures=0 errors=0 skipped=0`。

### 2.2 对比矩阵

```sh
python -X utf8 -m experiments.exp09_agent_transport.cli
```

- 预期：8 个场景 × 2 个替身全部「通过」，写出 `samples/comparison_matrix.md` 与
  `samples/comparison_results.json`，退出码 0。
- 实际：16 个场景结果全部通过；退出码 0。

| 场景 | HTTP 替身 | 子进程替身 |
| --- | --- | --- |
| startup | 通过（submit ~0.03 ms，立即 succeeded） | 通过（submit ~0.8 ms，收尾 ~20 ms） |
| output | 通过（`stub-ok`，exit 0） | 通过（`child-ok`，exit 0） |
| progress | 通过（RUNNING 可观察） | 通过（RUNNING 可观察） |
| lost_contact | 通过（UNKNOWN，known=false，取消未确认） | 通过（同左） |
| timeout | 通过（截止已过 submit 拒收） | 通过（同左） |
| cancel | 通过（RUNNING → CANCELLED） | 通过（终止子进程 → CANCELLED） |
| duplicate_submit | 通过（第二次 duplicate=true） | 通过（同左） |
| late_result | 通过（迟到结果可回收） | 通过（同左） |

### 2.3 单元测试

```sh
python -X utf8 -m unittest experiments.exp09_agent_transport.test_transport -v
```

- 覆盖：协议校验（字段缺失、空白 id、naive/非 UTC 截止时间）、两个替身的契约（submit/status/
  idempotency/未知 job/截止拒收/失联不重派/取消运行中任务）、HTTP 路由（submit/status 往返、
  404、坏 JSON 400）、HTTP 迟到结果、子进程输出回收与失败退出码、场景矩阵全通过、矩阵结构稳定。

## 3. 失败样本（反向用例）

- 截止时间已过：`submit` 返回 `accepted=false, reason=deadline_already_passed`（测试断言，不抛异常）。
- 未知 job：`status("missing-job")` 抛 `TransportError`。
- 坏 JSON 请求：HTTP 400 `{"error": "invalid json"}`。
- 失联 `hang`：状态 `unknown`、`known=false`，取消后仍 `unknown`（`cancel_requested_unconfirmed`）。
- 子进程 `fail`：状态 `failed`，退出码 1。

## 4. 未验证项与限制

1. 未取得 Agent-Link 源码；「Agent-Link 式」仅是本地 HTTP 替身形态，不是真实实现结论。
2. 未调用任何真实 CLI（CodeBuddy / Antigravity）与真实凭据；get-it-for-free 的 `cli-lane.js`/
   `cli-vendors.js` 只做了**只读源码对照**（见 `comparison.md` §3）。
3. 单机测量；未覆盖真实网络、跨机、时钟偏差、运行中强制超时（替身只在 submit 校验截止时间）。
4. 未做吞吐/并发压测；未验证真实 Agent-Link 是否支持 `project_scope`/`attempt_id`/幂等键/cancel 语义。
5. 安全边界：替身无鉴权（仅回环监听）；真实 HTTP 执行器需加鉴权与来源绑定。
6. 不宣称生产可用；真实接入需宿主核验（`comparison.md` §5 列出 7 项）。

## 5. 建议接入点（仅提案，本单未改）

- Cyrene 主控：以本协议作为统一执行器端口；`JobState.UNKNOWN` / `known=false` 映射到「取消未确认 /
  结果未知」策略，结果未知时不自动重派。
- Agent-Link 与 CLI：各实现一个 `ExecutorTransport` 适配器；CLI 侧复用 `CliAgentAdapter` 的隔离
  工作目录、超时与回执字段，并参考 get-it-for-free 的分层看门狗与 `CLI_*` 失败码分类。
- 回归：`samples/comparison_results.json` 可作为矩阵基准（耗时字段需容忍波动）。

## 6. 远端干净检出记录

- 远端分支：`Lichfa0405/cyrene-mind` · `agent/external/dsh/exp-09-agent-transport`，提交 `bd2eccc84006a850914e077e45fd3894e94e7559`（本记录追加后 SHA 以远端分支最新提交为准）。
- 干净检出（`git clone --depth=1 --no-checkout --branch ...` → `git checkout`，全新临时目录），在仓库根执行：
  - `python3 -X utf8 -m experiments.exp09_agent_transport.verify` → 退出码 0，`Ran 25 tests`，`OK`，`summary: total=25 failures=0 errors=0 skipped=0`；
  - 环境：Python 3.12.14，Linux。
- 变更范围核对：`git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD` 仅 `experiments/exp09_agent_transport/`；`git diff --check` 无输出。

## 7. Fix01 独立复查整改（`agent/external/dsh/exp-09-agent-transport`）

### 7.1 整改清单（对应复查第 1–8 条）

1. **幂等与身份绑定**：`TaskEnvelope.identity`（job_id/attempt_id/project_scope/payload/deadline）
   与幂等键绑定；同键异身份拒绝（`TransportError`）；同一 `job_id` 不得被新键覆盖历史
   （含 `UNKNOWN`）；新 attempt 合法条件为「前次终态或 `UNKNOWN` + `attempt_no` 递增 + 新幂等键
   + 同项目」。
2. **终态不可变**：`InMemoryJobTable.transition_to_final` 拒绝改写已到终态的记录；
   迟到结果在取消/失败/超时后均不改写状态；补测子进程已退出但尚未 poll 时的取消竞争。
3. **真实运行时截止**：`status/result` 时检查运行中是否越过 deadline → `TIMED_OUT`；
   子进程 transport 执行 `terminate → wait → kill → wait` 回收并清理临时目录
   （`reaped_count` 可观测）；区分「提交前已过期」「运行超时」「失联 unknown」「未知结果」。
4. **安全输出文件名**：`_safe_output_name` 用 `secrets.token_hex` 独立生成，`job_id` 不进路径；
   `_check_inside` 拒绝逃出隔离临时目录的路径。
5. **真实 loopback HTTP**：新增 `HttpClientTransport`，submit/status/cancel/result 四操作走真实
   HTTP；对比矩阵的 HTTP 侧用它；耗时区分 `ready_ms` / `submit_ms` / `end_to_end_ms`。
6. **禁止固定布尔值**：`lost_contact`/`duplicate_submit` 改用真实 `exec_count`、
   ACK 记录与状态变化验证；去掉 `dispatch_retry_allowed: False` 常量。
7. **扩展对比场景**：从 8 个扩到 13 个（新增 `identity_conflict`、`late_after_cancel`、
   `late_after_fail`、`late_after_timeout`、`overwrite_unknown`），`comparison.md` 同步修正，
   保留「真实 Agent-Link / 真实 CLI 尚未核验」声明。
8. **全量通过**：`verify` 与 `cli` 场景矩阵、Ruff 全部通过；新增反例在修复前失败证据见 7.3。

### 7.2 复验结果（本机 Python 3.12.14，Linux）

- `python -X utf8 -m experiments.exp09_agent_transport.verify` → `Ran 49 tests`，`OK`；
- `python -X utf8 -m experiments.exp09_agent_transport.cli --no-files` → 26 个场景（13×2）全部通过，退出码 0；
- `python -m ruff check experiments/` → `All checks passed!`。

### 7.3 修复前失败证据

用 Fix01 前的 `protocol.py`/`transports.py`/`compare.py`（`git show HEAD:...`）跑 Fix01 新增的
`test_transport.py`：`Ran 49 tests`，`FAILED (failures=8, errors=11)`，包括
`test_idempotency_same_key_different_job_rejected`、`test_idempotency_same_key_different_payload_rejected`、
`test_same_job_id_new_key_cannot_overwrite_unknown`、`test_runtime_deadline_marks_timed_out`
（以及 `exec_count`/`reaped_count`/HTTP client 等新接口相关用例）；修复后全部通过。

### 7.4 未验证项（不变）

- 真实 Agent-Link 与真实 CLI 的协议/实现仍未核验；本实验只读 get-it-for-free 源码，未调用其 CLI/凭据。
- 单机合成数据、本地替身；不宣称生产可用。

## 8. Fix02 整改记录（对应独立复查 P0/P1 与对比真实性）

### 8.1 改动

1. **P0 后续尝试幂等索引**：`InMemoryJobTable.submit_record` 创建第 2、3 次 attempt 时同步登记
   `_by_idempotency` 与 `_by_attempt[(job_id, attempt_id)]`；同 job + 同 attempt 用新键 → 拒绝；
   原样重放返回 duplicate 且不增加 `exec_count`；跨项目/跨任务复用键拒绝；旧键仍解析到原始 attempt；
   UNKNOWN 不触发自动重派（反复 status/result 后 `exec_count` 不变）。
2. **P1 取消竞争**：子进程已退出但尚未 poll 时 cancel，先 `_settle_ended_child` 结算真实结果：
   退出码 0 → `SUCCEEDED`，非 0 → `FAILED`，保留 `exit_code` 与输出；不再用
   `{CANCELLED, SUCCEEDED}` 宽松断言。
3. **P1 超时与迟到结果**：`InMemoryJobTable.settle_deadline` 作为所有结果结算入口的前置检查；
   超时后未轮询直接收到结果仍为 `TIMED_OUT`；迟到注入绑定 `job_id + attempt_id`；旧尝试结果
   不改写新尝试；所有终态（含 UNKNOWN）不可改写。
4. **对比场景真实性**：子进程侧新增 `inject_late_result(job_id, attempt_id)` 可验证模拟注入
   （明确标注为模拟机制，不是重复查询状态）；新增场景 `late_injection_attempt_binding`、
   `child_cancel_after_exit`、`child_timeout_effective`；`child_timeout_s` 经参数校验并真实生效
   （`_check_child_timeout` → `TIMED_OUT` + 回收）。
5. **回归证据**：见 8.3。

### 8.2 复验结果（本机 Python 3.12.14，Linux）

- `python -X utf8 -m experiments.exp09_agent_transport.verify` → `Ran 66 tests`，`OK`，
  `summary: total=66 failures=0 errors=0 skipped=0`；
- `python -X utf8 -m experiments.exp09_agent_transport.cli --format json` → 32 个场景（16×2）
  全部通过，退出码 0；`samples/comparison_matrix.md` 与 `comparison_results.json` 已更新；
- `python -m ruff check experiments/` → `All checks passed!`

### 8.3 修复前失败证据（Fix01 代码 `d299e38` 跑 Fix02 测试）

将 Fix02 的 `test_transport.py` 放到 Fix01 代码（`git worktree add ... d299e38`）运行：
`Ran 66 tests`，`FAILED (failures=5, errors=5)`，共 10 项新增反例失败：

- FAIL（宽松断言被严格断言取代）：`test_cancel_race_child_exited_before_poll_strict`、
  `test_cancel_race_child_exited_nonzero_is_failed`、`test_child_timeout_s_is_effective`、
  `test_child_timeout_s_validation`、`test_timeout_then_late_injection_still_timed_out`；
- ERROR（缺少 Fix02 新增接口/绑定）：`test_late_injection_binds_job_and_attempt`、
  `test_second_and_third_attempt_replay_duplicate_no_reexec`（Http/Child 各一）、
  `test_timeout_without_poll_then_late_is_still_timed_out`、`test_late_injection_binds_attempt`。

### 8.4 未验证项（不变）

- 真实 Agent-Link 与真实 CLI 的协议/实现仍未核验；本实验只读 get-it-for-free 源码，未调用其 CLI/凭据。
- 迟到注入为可验证的模拟机制，不代表真实执行器的迟到行为；单机合成数据，不宣称生产可用。

## 9. Fix03 整改记录（EXP-09-Fix03，基线 `f883d72`）

### 9.1 整改清单

1. **Fix03-1 HTTP `complete_late` attempt 守卫**：`attempt_id` 缺失/空白/错误编号忽略
   （不改状态与结果）；正确编号成功。
2. **Fix03-2 运行时限 vs 轮询延迟**：子进程 watchdog 记录真实完成时刻（`finished_at`）；
   `child_timeout_s` 只按 `finish - start` 判定；已退出子进程按真实退出码结算；
   覆盖退出 0、退出 1、仍在运行三种情况 × status/result/cancel。
3. **Fix03-3 `inject_late_result` 前置时限检查**：超过 `child_timeout_s` → 判 `TIMED_OUT`、
   拒绝注入（`reason="child_timeout"`）并回收；迟到结果不得改写。
4. 场景扩展 16→19（×2=38）；测试 66→75；更新 README/comparison 与本记录。

### 9.2 复验结果（本机 Python 3.12.14，Linux）

- `python -X utf8 -m experiments.exp09_agent_transport.verify` → `Ran 75 tests`，`OK`
  （`summary: total=75 failures=0 errors=0 skipped=0`）；
- `python -X utf8 -m experiments.exp09_agent_transport.cli --no-files` → 19×2=38 场景
  全部通过，退出码 0；
- `python -m ruff check experiments/` → `All checks passed!`。

### 9.3 修复前失败证据（Fix02 代码 `f883d72` 跑 Fix03 新测试）

新增 `Fix03HttpLateAttemptGuardTests`、`Fix03ChildTimingTests`、`Fix03InjectTimeoutTests`
（9 项）在 Fix02 上运行：`Ran 9 tests`，`FAILED (failures=5)`，失败点为：

- `test_complete_late_rejects_missing_attempt`：缺省 attempt 被应用 → `SUCCEEDED`（应为 `RUNNING`）；
- `test_late_poll_after_quick_exit_is_success`：`timed_out`（detail `child_timeout_s exceeded`）应为 `succeeded`；
- `test_late_poll_after_quick_fail_is_failed`：`timed_out` 应为 `failed`；
- `test_late_poll_cancel_after_quick_exit_is_result_not_cancel`：`timed_out` 应为 `succeeded`；
- `test_inject_after_child_timeout_is_rejected_and_reaped`：`applied=true` 应为 `false`。

### 9.4 三类证据分列

- **真实 HTTP**：`late_injection_requires_attempt`（HTTP 侧）用 `complete_late` 在真实
  loopback HTTP 客户端链路里验证缺省/空白/错误/正确四种编号；`_run_timeout` 等
  既有场景仍走 `HttpClientTransport` 四操作真实请求。
- **模拟注入**：`inject_checks_child_timeout`、`late_result`、`late_after_*`、
  `late_injection_attempt_binding` 使用 `complete_late`/`inject_late_result` 的可验证
  模拟机制（非真实执行器迟到行为）。
- **固定子进程**：`poll_delay_not_child_timeout`、`child_cancel_after_exit`、
  `child_timeout_effective` 用模块内常量脚本 + 真实 `Popen` 验证时限、退出码与回收。

### 9.5 未验证项（不变）

- 真实 Agent-Link 与真实 CLI 均未核验；迟到注入为模拟机制；单机合成数据，不宣称生产可用。

### Fix03 补充复验 · 子进程结果优先级与回收

在 b7581a0 的 75 项用例通过后，额外构造两类边界。新测试在原实现上出现 3 次断言失败（含两个退出码子用例）。

- 固定脚本退出后，首次轮询前注入相反的模拟结果。退出码 0 与 1 均须保留真实结果，拒绝模拟覆盖。
- 子进程时限与任务截止时间同时越过时，拒绝注入并只回收一次。断言进程、目录、输出路径和在途记录均已移除。测试使用受控时钟和合成任务。

修复后 Python 3.12.16 下 verify 通过 77 项，CLI --no-files 通过 38 个场景，实验目录 Ruff 通过。上述注入是替身内部的测试操作，未连接真实执行器。后台线程记录的是观察到退出的时刻，不能用作硬实时计时保证。
