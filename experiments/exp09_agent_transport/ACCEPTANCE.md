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
