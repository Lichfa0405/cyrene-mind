# EXP-12 验收记录 · 服务健康与故障监测

- 任务书：<https://github.com/Lichfa0405/cyrene-mind/blob/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md>
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`
- 交付分支：`agent/external/exp-12-health`
- 交付目录：`experiments/exp12_health/`（仅新增文件）
- 首次交付提交（Fix00）：`6086a3286cf6e2ebeb48a0f0369b398133c8d969`（PR #45）
- 当前修订：**EXP-12-Fix03**（整改记录见第 11、12、13 节）
- 结论：**离线原型通过，待验收**。不宣称生产可用。

## 1. 结论摘要

| 交付项 | 状态 |
|---|---|
| 读取心跳 / 队列 / 桥接探针 JSONL | 完成（实测） |
| 八类故障区分（不可达 / 库忙 / 停派 / 模型超时 / 队列堆积 / 状态过期 / 探针自身错误 / 会话异常） | 完成（实测） |
| 聊天与桥接分别计算 P50/P95、样本数、失败率 | 完成（实测） |
| 连续异常合并、恢复后关闭告警 | 完成（Fix01 重写为按对象独立恢复） |
| 恢复通知预览（不发送） | 完成（实测） |
| 无有效样本显示 unknown，禁止 -1 参与统计 | 完成（实测） |
| 禁止探测真实主机 / 自动重启 / 主动发消息 | 代码中无任何网络、进程或投递调用（代码审阅） |
| 合成样例 36 个 + 63 项可重复正反例 + 一条命令复验 | 完成（实测：63/63） |
| Ruff 检查 | 0 项（`python -m ruff check experiments/exp12_health`） |
| 推送远端并开 Draft PR | 见第 7 节 |

## 2. 环境

| 项 | 值 |
|---|---|
| Python | 3.12.14 |
| 平台 | Linux-7.0.0-48-generic-x86_64-with-glibc2.36 |
| 依赖 | 仅标准库（json / dataclasses / datetime / argparse / unittest / math / pathlib） |
| 网络 | 未使用（除 git 交付所需操作） |
| 数据 | 全部为 `samples/build_samples.py` 生成的合成数据 |

## 3. 完整命令与实测结果

```sh
cd <repo>
python3 experiments/exp12_health/samples/build_samples.py     # 重建样例（确定性）
python3 -m experiments.exp12_health.verify                    # 一条命令复验
python3 -m unittest experiments.exp12_health.test_health -v    # 只跑测试
python3 -m ruff check experiments/exp12_health                # 静态检查
python3 -m experiments.exp12_health.cli \
  --input experiments/exp12_health/samples/scenarios/sustained_failure/input.jsonl \
  --now 2026-12-30T00:02:30Z --text
```

`verify` 实测输出（Fix03，逐字）：

```
scenario                    overall     chat n    fail    p50    p95  inc  open  prev  supp  quaran
---------------------------------------------------------------------------------------------------
all_failed                  critical         6     1.0    unk    unk    1     1     0     0       0
conflicting_ok_error        critical         2     0.5  100.0  100.0    1     1     0     0       2
consecutive_health          recovered        3  0.3333  100.0  100.0    1     0     1     0       0
error_session               recovered        9  0.3333  110.0  130.0    1     0     1     0       0
fault_alternation           recovered        5     0.4  100.0  100.0    2     0     2     0       0
grace_boundary              recovered        4    0.25  100.0  100.0    1     0     1     0       0
grace_expired               critical         4    0.25  100.0  100.0    2     2     0     0       0
http_empty_state            unknown          0    None    unk    unk    0     0     0     0       0
http_status_matrix          critical         0    None    unk    unk    2     2     0     0       0
independence_cross_object   critical         6     0.0  100.0  100.0    1     1     0     0       0
input_validity              critical         2     0.0  100.0  100.0    2     2     0     0       3
invalid_as_recovery         critical         1     1.0    unk    unk    1     1     0     0       2
invalid_fields              healthy          2     0.0  100.0  100.0    0     0     0     0       8
invalid_latency             healthy          5     0.0  200.0  300.0    0     0     0     0       0
late_samples                healthy          4     0.0  110.0  130.0    0     0     0     0       1
notify_suppressed           critical         6     0.5  100.0  100.0    2     1     0     1       0
notify_two_objects          recovered        3  0.3333  100.0  100.0    2     0     2     0       0
probe_self_error            healthy          4     0.0  100.0  100.0    1     1     0     0       0
queue_backlog_cleared_pause_remainscritical         3     0.0  100.0  100.0    2     1     0     1       0
queue_backlog_visible       critical         2     0.0  100.0  100.0    1     1     0     0       0
queue_latest_observation    recovered        3     0.0  100.0  100.0    1     0     1     0       0
queue_needs_queue_sample    critical         5     0.0  100.0  100.0    2     2     0     0       0
queue_pause_lifted_backlog_remainscritical         3     0.0  100.0  100.0    2     1     0     1       0
reopen_after_recovery       recovered        6  0.3333  100.0  100.0    2     0     2     0       0
same_ts_order               critical         4    0.25  105.0  110.0    1     1     0     0       0
stale_custom_channel        critical         1     0.0  100.0  100.0    1     1     0     0       0
stale_heartbeat             critical         5     0.0  100.0  100.0    1     1     0     0       0
stale_multi_object          critical         2     0.0  100.0  100.0    1     1     0     0       0
stale_needs_heartbeat       recovered        5     0.0  100.0  100.0    1     0     1     0       0
sustained_failure           critical        13  0.8462  100.0  100.0    2     2     0     0       0
taxonomy_queue              recovered        4     0.5  100.0  110.0    3     0     3     0       0
timeline_sorted             critical         2     0.5  100.0  100.0    2     2     0     0       0
transient_jitter            recovered       10     0.2  104.0  130.0    2     0     2     0       0
ts_overflow                 healthy          2     0.0  100.0  120.0    0     0     0     0       3
watermark_after_validation  critical         2     0.5  100.0  100.0    2     2     0     0       1
watermark_cross_target      critical         3  0.3333  100.0  100.0    2     2     0     0       0
summary: total=63 failures=0 errors=0 skipped=0
```

`ruff`：`All checks passed!`（Fix00 曾 15 项，Fix01 清零；Fix02 只新增 1 项导入顺序问题并已修复）。

## 4. 验收点逐项对照（预期 / 实际）

| 验收点 | 预期 | 实际（实测） | 判定 |
|---|---|---|---|
| HTTP 空状态 | 探针 HTTP 200 空正文 → 无结论，指标 unknown | `empty_response_samples=5`、`conclusive=0`、`p50/p95="unknown"`、`overall=unknown` | 通过 |
| 错误会话 | 归类 `session_error` 并形成事件，恢复后关闭 | 3 条异常 → 1 个事件，`closed_at=2026-12-30T00:01:00Z` | 通过 |
| 全失败 | 失败率 1.0，分位数 unknown，无恢复预览 | 同上，`overall=critical`，事件 open | 通过 |
| 过期心跳 | 末次有效心跳早于评估时刻 → `state_stale` | `heartbeat.state=stale`，事件 open | 通过 |
| 迟到样本 | 回退超过容忍度的记录被隔离 | 1 条 `late`，其余 4 条正常统计 | 通过 |
| 短暂抖动 | 抖动后可恢复 | 2 个独立事件（Fix01 修正判据，见第 11 节） | 通过 |
| 持续故障 | 无健康样本 → 事件保持 open | `open>=1`、`recovery_preview=null` | 通过 |
| 无有效样本 → unknown | 不输出数字，不使用 -1 | 空输入与全空响应均输出 `"unknown"` | 通过 |
| -1 不参与统计 | 负值延迟被排除 | `invalid_latency_samples=2`、P50=200/P95=300 | 通过 |
| 八类故障区分 | 各自独立桶 | `db_busy` / `queue_backlog` / `dispatch_paused` / `model_timeout` / `service_unreachable` / `state_stale` / `probe_self_error` / `session_error` 均在样例中命中 | 通过 |
| 探针自身错误不污染服务判定 | 不计失败率、不触发服务告警 | `conclusive=0`、`overall=healthy` | 通过 |
| 不探测真实主机 / 不重启 / 不发消息 | 代码无网络、子进程、投递调用 | 全文只有标准库调用；预览恒 `dry_run=true`、`delivered=false` | 通过（代码审阅） |
| 只用自建合成数据 | 仓库内可复现生成 | `samples/build_samples.py` 生成 20 个场景 | 通过 |

## 5. 失败样本（反例，均已固化为测试）

| 反例 | 断言 | 结果 |
|---|---|---|
| 探针 HTTP 200 空正文 | 不得算成功也不得算失败 | 通过 |
| 坏 JSON 行、非法 `ts`、未知 `kind` | 进隔离区且不崩溃 | 通过 |
| 乱序到达的早时间戳样本 | 不得回写历史统计 | 通过 |
| `latency_ms = -1` 哨兵 | 不得进入 P50/P95 | 通过 |
| 失败样本带极大延迟（9999） | 不得进入分位数 | 通过 |
| 空输入 | 全部 unknown，不抛异常 | 通过 |
| 持续故障无健康样本 | 不得误判为已恢复 | 通过 |
| 缺 `ok` 的 HTTP 500 / 404 | 不得判为健康 | 通过（Fix01 新增） |
| 缺必要状态字段 | 隔离为 `missing_state` | 通过（Fix01 新增） |
| `NaN` / `1e999` | 拒绝并隔离，输出仍是严格 JSON | 通过（Fix01 新增） |

## 6. 实测 / 模拟 / 估算 区分

| 类型 | 内容 |
|---|---|
| **实测** | 第 3、4、5 节的所有数值与断言，均由本机 Python 3.12.14 实际运行得到（63/63 通过）。 |
| **模拟** | 输入数据全部是合成记录（`samples/`），**不是**来自任何真实服务、真实队列或真实探针。 |
| **估算** | 无。默认阈值（90s 过期、60s 迟到容忍、50 队列深度、60s 确认窗口、2 次确认）是初始取值，未经真实数据标定。 |

## 7. 远端交付情况

### 7.1 Fix00 首次交付：权限受阻（原文保留）

- 已按任务书要求从固定提交 `e053e330fcfae5580cab304b16649bc54560533d` 建立独立分支 `agent/external/exp-12-health`。
- 当时环境**没有 GitHub 写凭据**（无 token、无 SSH key、无 `gh` CLI；`git credential fill` 返回
  `could not read Username for 'https://github.com'`），`git push` 无法完成 → 标记为 **「远端交付受阻」**。
- 交付方式改为：本地提交 + 基于固定提交的补丁（`exp12_health.patch`）+ 仅含本目录的压缩包
  （`exp12_health.tar.gz`），由有写权限者执行：

```sh
git clone https://github.com/Lichfa0405/cyrene-mind.git cyrene-health
cd cyrene-health
git switch -c agent/external/exp-12-health e053e330fcfae5580cab304b16649bc54560533d
git apply exp12_health.patch      # 或 tar -xzf exp12_health.tar.gz -C .
git add experiments/exp12_health && git commit -m "feat(exp12): 服务健康与故障监测离线原型"
git push -u origin agent/external/exp-12-health
```

### 7.2 实际远端交付（Fix01 补充）

- 首次交付已由有写权限一方推送成功：远端 `refs/heads/agent/external/exp-12-health` = `6086a3286cf6e2ebeb48a0f0369b398133c8d969`。
- Draft PR 已建立：**PR #45**（`[EXP-12] 服务健康与故障监测离线原型`，`state=open`，`draft=true`，base=`main`）。
- Fix01 在本环境仍**无法完成推送**：`GIT_TERMINAL_PROMPT=0 git push` 依旧返回
  `fatal: could not read Username for 'https://github.com'`；本容器无任何 GitHub 写凭据。
- 因此 Fix01 以**本地提交 + 基于 `6086a32` 的增量补丁**交付，供有权限者快进推送并更新 PR #45：

```sh
git switch agent/external/exp-12-health          # 起点应为 6086a32
git apply exp12_fix01.patch
git add experiments/exp12_health && git commit -m "fix(exp12): 独立故障恢复与时间线整改（Fix01）"
git push origin agent/external/exp-12-health      # 快进，不 force
```

- 未执行：合并、部署、改 Release、改动任务书分支 `brief/exp-12-health`。

### 7.3 Fix02 远端交付状态

- 本环境仍然**没有 GitHub 写凭据**：`GIT_TERMINAL_PROMPT=0 git push` 返回
  `fatal: could not read Username for 'https://github.com'`，且容器到 github.com 的连接间歇超时。
- 因此 Fix02 同样以「本地提交 + 增量补丁」交付，供有权限者快进推送并更新 PR #45：

```sh
git switch agent/external/exp-12-health          # 起点应为 4af2e1e
git apply exp12_fix02.patch
git add experiments/exp12_health && git commit -m "fix(exp12): 队列状态一致性与异常数据隔离（Fix02）"
git push origin agent/external/exp-12-health      # 快进，不 force、不重写历史
```

- 未执行：合并、部署、改 Release、改动任务书分支。

## 8. 建议接入点

1. **数据来源**：`runtime` 侧现有心跳/队列/探针采样点，按第 2 节 schema 追加写 JSONL；不新增常驻服务。
2. **告警出口**：`recovery_previews[]` 已按事件逐条对应，交给通知适配器前必须先实现 dry-run 对照与人工授权。
3. **阈值标定**：`HealthConfig` 全部字段可覆盖；建议用真实数据回放确定 `stale_after_s` / `backlog_threshold` / `alert_grace_s`。
4. **与面板对接**：`channels` / `incidents.timeline` 结构可喂给德谬歌面板（EXP-08）只读视图。

## 9. 修改文件清单 / 回滚

新增文件全部位于 `experiments/exp12_health/`，**未修改任何既有文件**。
回滚：`rm -rf experiments/exp12_health`。不涉及数据库、配置、依赖或 CI。

## 10. 未验证项与限制

- 未对真实服务、真实队列深度、真实模型超时做任何回放；阈值均为初始设定。
- 只解析本原型定义的 JSONL schema，与现有运行日志的字段映射尚未核对。
- P50/P95 用最近秩法，样本量很小时（n<20）分位数分辨率有限。
- 事件归并是「同条件（对象+通道+原因）」粒度的启发式，不具备根因归并能力；`merge_gap_s` 已降级为展示参数。
- 未实现通知投递、告警抑制策略与多通道分发。
- 待验收：需由复核方按第 3 节命令复跑并核对结果。

## 11. Fix01 整改记录（故障恢复判定与时间线）

### 11.1 整改内容

| # | 问题 | 整改 |
|---|---|---|
| 1 | 恢复判定是全局的：任意通道连续 2 条健康样本即关闭所有事件 | 改为「对象 + 通道 + 故障类型」三元组独立状态机；恢复证据必须同对象、同通道、同类样本 |
| 2 | 心跳过期由 `now` 单点计算，无法体现"被新心跳解除" | 心跳过期进入状态机：在 `最后心跳 + stale_after_s` 处产生 `state_stale` 条件，只能由新的有效心跳解除 |
| 3 | 事件合并只看相邻异常间隔，恢复后再次故障被并入旧事件 | 已确认恢复的条件再次命中 → 建立新事件 |
| 4 | 同时间戳记录顺序不稳定 | 按 `(ts, 输入序号)` 稳定排序；故障前的健康样本不参与恢复计数 |
| 5 | `alert_grace_s` 是死参数（只在旧代码里出现一个空分支） | 落实为恢复确认窗口：超窗清零计数；窗内无观测 → `silent=true` |
| 6 | 缺 `ok` 时默认 `ok=true`，HTTP 500 被判健康 | 缺 `ok` 时按 `http_status` 兜底（2xx 健康 / 4xx 探针自身错误 / 5xx 不可达） |
| 7 | 缺字段记录被当作健康或失败 | 统一隔离为 `missing_state` |
| 8 | `NaN` / `Infinity` 可进入统计并被写出 | 严格 JSON 解析（`parse_constant` 抛错）+ 有限值校验 + `allow_nan=False` 输出 |
| 9 | 恢复通知只给"最新一条"，无法对应具体事件；仍在故障的对象也会出通知 | 逐事件生成 `recovery_previews[]`；对象仍有 open 事件时，其恢复预览进入 `suppressed_previews` |
| 10 | Ruff 15 项问题 | 已修复（`python -m ruff check experiments/exp12_health` → `All checks passed!`） |

### 11.2 旧判据修正说明（原 17 项测试中 3 项）

| 旧判据 | 为何不合理 | 新判据 |
|---|---|---|
| `transient_jitter`：两次异常合并为 **1** 个事件 | 两次异常之间已有 2 个健康样本（=确认恢复），按「恢复后再发建立新事件」必须拆成 2 个 | 2 个独立事件，各自有 `closed_at` 与预览 |
| `taxonomy_queue`：3 种原因合并为 **1** 个多原因事件 | 三种条件的解除证据不同（库忙看心跳、堆积/停派看队列快照），合并后无法独立恢复 | 3 个独立事件，各自成立与恢复 |
| 事件行字段 `reasons: [...]` | 一个事件现在只对应一个原因 | 行内改为 `reason`（标量）+ `target` |

其余 14 项判据保持不变，全部继续通过；另新增 15 项 Fix01 反例测试（共 32 项）。

### 11.3 整改前后对照（同一合成输入，分别跑 Fix00 代码 `6086a32` 与 Fix01）

| 反例场景 | Fix00（`6086a32`）实际输出 | Fix01 实际输出 |
|---|---|---|
| `independence_cross_object`（聊天一直健康、桥接故障） | 桥接事件在 00:00:30 被**聊天心跳**关闭，`overall=recovered` | 桥接事件保持 open，`overall=critical` |
| `queue_needs_queue_sample`（停派/堆积后只有心跳） | 队列事件在 00:00:40 被**普通心跳**关闭，`overall=recovered` | 两个队列事件保持 open，`overall=critical` |
| `stale_needs_heartbeat`（心跳缺失 280s，桥接探针健康） | **完全没有** `state_stale` 事件，`overall=healthy` | 00:01:50 产生 `state_stale`，直到 00:05:10 新心跳才关闭 |
| `reopen_after_recovery`（恢复后再次超时） | 两次故障合并成 1 个事件 | 2 个独立事件（各自 `closed_at`） |
| `grace_expired`（确认间隔 119s > 60s 窗口） | 依旧在 00:03:20 判定恢复 | 计数清零，事件保持 open |
| `input_validity`（缺 `ok` 的 500/404、缺字段、NaN、Infinity） | 500/404 被当**健康**，事件在 00:00:10 关闭，`overall=recovered`，隔离 0 条 | 500→`service_unreachable`、404→`probe_self_error`、缺字段/NaN/Infinity 共 3 条隔离，`overall=critical` |
| `notify_suppressed`（同对象先恢复后再次故障） | 1 个合并事件、无预览 | 已恢复事件预览被抑制（`suppressed_previews` 1 条），无错误通知 |
| `same_ts_order`（同时间戳先健康后故障） | 事件 open（旧码恰好也正确） | 事件 open，且 `recovery_streak=1`（保留为防回归测试） |
| `grace_boundary`（确认间隔恰好 60s） | 00:02:20 关闭 | 00:02:20 关闭（边界内允许恢复） |

对照方法：`git worktree add _old 6086a32` 后把 Fix01 的 `samples/scenarios` 复制进旧代码目录，
分别用两版 `build_report` 对同一 `input.jsonl` + `case.json` 运行（本地实测，非估算）。


## 12. Fix02 整改记录（健康状态一致性与异常数据隔离）

### 12.1 整改内容

| # | 问题 | 整改 |
|---|---|---|
| 1 | `queue_summary` 用「历史上任意一次停派」决定当前停派状态，历史停派永久污染现状 | 当前状态改取**最新一条有效观测**（`queue.latest`）；历史停派只留在事件时间线里 |
| 2 | 队列堆积时 `state` 仍显示 `healthy` | 新增 `queue.backlog` 与 `state=backlog / paused_backlog`，堆积时不可能显示 `healthy` |
| 3 | 「最新观测」与「告警是否已确认恢复」混为一谈 | 拆成 `queue.state` / `dispatch_paused` / `backlog`（最新观测）与 `queue.alerts.*`（`active` / `recovering` / `cleared` / `none`） |
| 4 | 一条同时停派且堆积的快照只建一个事件；停派恢复后不被堆积样本推进 | 一条快照可产多个原因；每个故障类型有自己的恢复证据口径，恢复计数互不清零 |
| 5 | `queue_depth` / `body_size` / `http_status` 未做类型与范围校验；超大整数被 `float()` 转成近似值后仍被接受 | 逐字段校验：`bad_type` / `out_of_range` / `bad_number`，并为浮点转换加溢出保护，全程不抛异常 |
| 6 | 时间水位在字段校验之前推进，被隔离的样本会挤掉后续有效样本 | 水位只在样本通过全部合法性检查后推进 |
| 7 | 时间水位按 channel 维护，同通道不同监测对象互相污染 | 水位改为按（监测对象, 通道）维护 |
| 8 | 心跳过期事件硬编码 `chat` 通道与单对象心跳，最新心跳掩盖其他对象过期 | 心跳按（对象, 通道）分别记录；过期事件使用真实对象与通道；`heartbeat.stale` 列出具名过期项 |
| 9 | 计算产生的过期事件未参与时间线排序 | 时间线按 `(事件发生时刻, 创建序号)` 稳定排序 |

### 12.2 状态字段含义（Fix02 明确）

| 字段 | 含义 |
|---|---|
| `queue.latest` | 最新一条有效队列观测（`ts` / `target` / `channel` / `queue_depth` / `dispatch_paused`） |
| `queue.state` | 由最新观测推导：`healthy` / `backlog` / `paused` / `paused_backlog` / `unknown` |
| `queue.dispatch_paused` / `queue.backlog` | 最新观测的布尔判断（`null` 表示没有观测） |
| `queue.alerts.dispatch_paused.state` | `active`（打开、尚未攒到确认样本）/ `recovering`（部分确认）/ `cleared`（已确认恢复）/ `none`（从未触发） |
| `queue.by_target` | 每个监测对象的同名字段（多队列时互不覆盖） |
| `heartbeat.state` | `fresh` / `stale` / `unknown`；**任一**（对象, 通道）过期即 `stale` |
| `heartbeat.stale` | 过期的 `对象/通道` 列表 |
| `heartbeat.by_target.<target>.<channel>` | 每个对象的每个通道各自的状态、最后心跳与年龄 |
| `incidents.recovery_progress` | 未恢复事件当前的恢复确认计数 `recovery_streak` |

### 12.3 整改前后对照（同一合成输入，Fix01 `4af2e1e` vs Fix02）

| 反例场景 | Fix01（`4af2e1e`）实际输出 | Fix02 实际输出 |
|---|---|---|
| `queue_latest_observation` | `state=paused`、`dispatch_paused=True`（深度已降到 3 仍报停派） | `state=healthy`、`dispatch_paused=False`、`alerts.dispatch_paused=cleared` |
| `queue_backlog_visible` | 深度 95 却报 `state=healthy` | `state=backlog`、`alerts.queue_backlog=active` |
| `queue_pause_lifted_backlog_remains` | 停派解除后 `dispatch_paused` 事件仍 open（被堆积样本清零计数），`state=paused` | 停派事件 00:00:40 关闭，堆积事件继续 open，`state=backlog` |
| `queue_backlog_cleared_pause_remains` | 只建了 1 个事件（停派样本吞掉堆积条件） | 2 个事件：堆积 00:00:40 关闭，停派继续 open，`state=paused` |
| `invalid_fields` | 接受 `queue_depth=99999999999999999999999999`（记成 1.0000000000000000476e26 并判堆积），其余只归到 `missing_state` | 8 条全部隔离：`out_of_range` 4、`bad_type` 3、`bad_number` 1，无事件、不崩溃 |
| `watermark_after_validation` | 被隔离样本推进了水位 → 后续**有效故障被判 `late` 丢弃**（`quarantined.late=1`） | 水位未推进 → 故障样本被正常接受，无 `late` 隔离 |
| `watermark_cross_target` | 同通道另一对象的较晚样本推进水位 → 本对象有效样本被判 `late` | 按（对象, 通道）独立维护水位，3 条全部接受 |
| `stale_multi_object` | 只看最新心跳 → `heartbeat.state=fresh`，掩盖 `service:chat-b` 过期 | `state=stale`，`stale=[service:chat-b/chat]`，各对象分别展示 |
| `stale_custom_channel` | 过期事件写成 `channel=chat`（硬编码） | `target=service:chat`、`channel=chat-ops` |
| `timeline_sorted` | 顺序恰好一致（旧码此处未暴露） | 保持按 `(发生时刻, 序号)` 排序，作为防回归用例 |
| `invalid_as_recovery` | 隔离原因归类粗（`malformed`/`missing_state`） | `bad_type` 1 + `bad_number` 1，事件保持 open，`recovery_streak=0`，无恢复通知 |

对照方法：`git worktree add _old 4af2e1e`，把 Fix02 的 `samples/scenarios` 复制进旧代码目录，
两版 `build_report` 对同一 `input.jsonl` + `case.json` 各跑一次（本地实测，非估算）。

### 12.4 Fix02 新增回归测试（16 项）

`Fix02QueueConsistencyTests`（6）、`Fix02InputValidationTests`（4）、`Fix02WatermarkTests`（2）、
`Fix02HeartbeatTimelineTests`（4）。原 32 项全部保留，其中 `taxonomy_queue` 一项因
「一条快照可同时命中停派与堆积、当前停派取最新观测」而更新断言（已在上表说明）。


## 13. Fix03 整改记录（矛盾输入与恢复判定最终整改）

### 13.1 整改内容

| # | 问题 | 整改 |
|---|---|---|
| 1 | `ok=true` 与非空 `error` 并存时按 `ok` 判健康，可直接构成恢复证据并生成恢复通知 | 该类样本隔离为 `conflicting_state`：不进统计、不作恢复证据、不刷新有效心跳、不产生恢复通知 |
| 2 | 探针 `ok=true` 时跳过 HTTP 判断，503 反而被算作健康；空正文判断也排在 HTTP 之前 | 非 2xx 优先于 `ok` 与空正文；4xx → `probe_self_error`，5xx → `service_unreachable`；200 空正文保持无结论 |
| 3 | 同一对象/通道/观测类型下，另一种故障不会中断「连续健康确认」 | 明确故障中断普通服务故障的恢复计数；作用范围限定同（对象, 通道, 观测类型），停派/堆积仍各自独立 |
| 4 | 时区换算溢出（`9999-12-31T23:59:59-14:00`）直接抛 `OverflowError`，整份报告失败 | `parse_ts` 捕获溢出并判 `malformed`；年份越界判 `out_of_range`；水位/过期判定都加了溢出保护 |
| 5 | 报告 `revision` 仍写着 `Fix01` | 更新为 `Fix03`，与 README/ACCEPTANCE/场景数一致 |

### 13.2 字段判定优先级（Fix03 明确）

| 顺序 | 条件 | 结果 |
|---|---|---|
| 1 | 类型 / 数值范围非法 | 隔离 `bad_type` / `bad_number` / `out_of_range` |
| 2 | 时间戳解析失败、时区换算溢出、年份越界 | 隔离 `malformed` / `out_of_range` |
| 3 | `ok=true` 且 `error` 非空 | 隔离 `conflicting_state` |
| 4 | 探针 HTTP 非 2xx | 判错（4xx → `probe_self_error`，5xx → `service_unreachable`） |
| 5 | 探针 HTTP 2xx 且 `body_size=0` | 无结论 `empty_response` |
| 6 | 其余 | 按 `ok` / `error` / 队列字段判定 |

### 13.3 整改前后对照（同一合成输入，Fix02 `46fe6f9` vs Fix03）

| 反例场景 | Fix02（`46fe6f9`）实际输出 | Fix03 实际输出 |
|---|---|---|
| `conflicting_ok_error` | 4 条样本全部接受，2 条矛盾样本被当健康 → 事件在 00:00:30 **关闭并生成恢复通知**，心跳被刷到 00:00:30 | 2 条隔离为 `conflicting_state`；事件保持 open、`recovery_streak=0`、`recovery_previews=[]`；`last_heartbeat` 仍是 00:00:00 |
| `http_status_matrix` | 4 条被判 `empty_response`、仅 1 条故障；`500` 带 `ok=true` 被当健康 | healthy 1 / failure 2（500、503）/ inconclusive 3（401、403、429）/ empty 1（200 空正文） |
| `fault_alternation` | `model_timeout` 在 00:00:30 就关闭（未被 `db_busy` 中断） | 被中断后推迟到 00:00:40 关闭 |
| `ts_overflow` | **整份报告抛 `OverflowError: date value out of range`** | 3 条隔离（`malformed` 1 + `out_of_range` 2），2 条正常样本照常统计，`overall=healthy` |
| `consecutive_health` | 00:00:20 关闭（行为一致，作为基线保留） | 00:00:20 关闭 |

对照方法：`git worktree add _old 46fe6f9`，把 Fix03 的 `samples/scenarios` 复制进旧代码目录，
两版 `build_report` 对同一 `input.jsonl` + `case.json` 各跑一次（本地实测，非估算）。

### 13.4 Fix03 新增回归测试（15 项）

`Fix03ConflictingInputTests`（4）、`Fix03HttpStatusTests`（4）、`Fix03RecoveryTests`（4）、
`Fix03RobustnessTests`（3）。原有 48 项全部保留不变。

### 13.5 交付状态

- 分支 `agent/external/exp-12-health`，PR #45（Draft）。
- 本环境仍无 GitHub 写凭据（`fatal: could not read Username for 'https://github.com'`），
  Fix03 以本地提交 + 增量补丁 `exp12_fix03.patch` 交付，供有权限者快进推送并更新 PR 描述。
