# EXP-12 验收记录 · 服务健康与故障监测

- 任务书：<https://github.com/Lichfa0405/cyrene-mind/blob/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md>
- 源码基线：`e053e330fcfae5580cab304b16649bc54560533d`
- 交付分支：`agent/external/exp-12-health`
- 交付目录：`experiments/exp12_health/`（仅新增文件）
- 提交 SHA：即本分支 `agent/external/exp-12-health` 的 HEAD（`git rev-parse HEAD`；准确值见交付回执，本记录随该提交一同提交）
- 结论：**离线原型通过，待验收**。不宣称生产可用。

## 1. 结论摘要

| 交付项 | 状态 |
|---|---|
| 读取心跳 / 队列 / 桥接探针 JSONL | 完成（实测） |
| 七类故障区分（不可达 / 库忙 / 停派 / 模型超时 / 队列堆积 / 状态过期 / 探针自身错误）+ 会话异常 | 完成（实测） |
| 聊天与桥接分别计算 P50/P95、样本数、失败率 | 完成（实测） |
| 连续异常合并、恢复后关闭告警 | 完成（实测） |
| 一次恢复通知预览（不发送） | 完成（实测） |
| 无有效样本显示 unknown，禁止 -1 参与统计 | 完成（实测） |
| 禁止探测真实主机 / 自动重启 / 主动发消息 | 代码中无任何网络、进程或投递调用（代码审阅） |
| 合成样例 + 可重复正反例 + 一条命令复验 | 完成（实测：17/17） |
| 推送远端并开 Draft PR | **见第 7 节（远端交付受阻）** |

## 2. 环境

| 项 | 值 |
|---|---|
| Python | 3.12.14 |
| 平台 | Linux-7.0.0-48-generic-x86_64-with-glibc2.36 |
| 依赖 | 仅标准库（json / dataclasses / datetime / argparse / unittest / math / pathlib） |
| 网络 | 未使用（除 git clone 交付所需操作） |
| 数据 | 全部为 `samples/build_samples.py` 生成的合成数据 |

## 3. 完整命令与实测结果

```sh
cd <repo>
python3 experiments/exp12_health/samples/build_samples.py     # 重建样例（确定性）
python3 -m experiments.exp12_health.verify                    # 一条命令复验
python3 -m unittest experiments.exp12_health.test_health -v    # 只跑测试
python3 -m experiments.exp12_health.cli \
  --input experiments/exp12_health/samples/scenarios/sustained_failure/input.jsonl \
  --now 2026-12-30T00:02:30Z --text
```

`verify` 实测输出（逐字）：

```
EXP-12 health monitor acceptance (synthetic local data, offline, read-only, no delivery)
python=3.12.14 platform=Linux-7.0.0-48-generic-x86_64-with-glibc2.36
scenario            overall     chat n  fail    p50    p95  inc  open  preview  quaran
--------------------------------------------------------------------------------------
all_failed          critical         6   1.0    unk    unk    1     1       no       0
error_session       recovered        9  0.3333  110.0  130.0    1     0      yes       0
http_empty_state    unknown          0  None      unk    unk    0     0       no       0
invalid_latency     healthy          5   0.0  200.0  300.0    0     0       no       0
late_samples        healthy          4   0.0  110.0  130.0    0     0       no       1
probe_self_error    healthy          4   0.0  100.0  100.0    1     0      yes       0
stale_heartbeat     critical         5   0.0  100.0  100.0    1     1       no       0
sustained_failure   critical        13  0.8462  100.0  100.0    1     1       no       0
taxonomy_queue      recovered        4   0.5  100.0  110.0    1     0      yes       0
transient_jitter    recovered       10   0.2  104.0  130.0    1     0      yes       0
summary: total=17 failures=0 errors=0 skipped=0
```

单场景文本输出（`sustained_failure`）：

```
EXP-12 健康摘要 · 评估时刻 2026-12-30T00:02:30Z
总体状态: critical
  桥接(bridge): 样本 0 · 有效结论 0 · 失败率 unknown · P50 unknown ms · P95 unknown ms
  聊天(chat): 样本 13 · 有效结论 13 · 失败率 0.8462 · P50 100.0 ms · P95 100.0 ms
队列: 深度 latest=None max=None 状态=unknown
心跳: fresh (age=30.0)
异常原因计数: {'service_unreachable': 11}
隔离样本: 0 {}
异常事件: 共 1 · 未恢复 1 · 已恢复 0
  INC-1 [open] 2026-12-30T00:00:20Z → 2026-12-30T00:02:00Z (100.0s) ['service_unreachable']
恢复通知预览: 无（没有已恢复事件）
```

## 4. 验收点逐项对照（预期 / 实际）

| 验收点 | 预期 | 实际（实测） | 判定 |
|---|---|---|---|
| HTTP 空状态 | 探针 HTTP 200 但空正文 → 无结论，指标 unknown | `empty_response_samples=5`、`conclusive=0`、`failure_rate=null`、`p50/p95="unknown"`、`overall=unknown` | 通过 |
| 错误会话 | 归类 `session_error` 并形成事件，恢复后关闭 | 3 条异常 → 1 个事件，`closed_at=2026-12-30T00:01:00Z`，失败率 0.3333 | 通过 |
| 全失败 | 失败率 1.0，分位数 unknown，无恢复预览 | 同上，`overall=critical`，事件 open | 通过 |
| 过期心跳 | 末次心跳早于评估时刻 → `state_stale` | `heartbeat.state=stale`，补一个 `state_stale` 异常点，事件 open | 通过 |
| 迟到样本 | 回退超过容忍度的记录被隔离，不污染统计 | 1 条进 `quarantined.late`，其余 4 条正常统计 | 通过 |
| 短暂抖动 | 合并间隔内的多次异常合并为 1 个事件 | 2 个异常点 → `INC-1`，`event_count=2`，`closed_at` 正确 | 通过 |
| 持续故障 | 无健康样本 → 事件保持 open，不结案 | `open=1`、`closed_at=null`、`recovery_preview=null` | 通过 |
| 无有效样本 → unknown | 不输出数字，不使用 -1 | 空输入、全空响应两种情形均输出 `"unknown"` | 通过 |
| -1 不参与统计 | 负值延迟被排除 | `invalid_latency_samples=2`，`latency_sample_count=3`，P50=200、P95=300 | 通过 |
| 七类故障区分 | 各自独立桶 | `db_busy=2`、`queue_backlog=1`、`dispatch_paused=1`、`model_timeout=2`、`service_unreachable=11`、`state_stale=1`、`probe_self_error=5` 分别在样例中命中 | 通过 |
| 探针自身错误不污染服务判定 | 不计失败率、不触发服务告警 | `conclusive=0`、`overall=healthy`（`reasons` 仍保留提示） | 通过 |
| 不探测真实主机 / 不重启 / 不发消息 | 代码无网络、子进程、投递调用 | 全文只有 json/datetime/argparse/unittest 等标准库调用；`recovery_preview` 恒 `dry_run=true`、`delivered=false` | 通过（代码审阅） |
| 只用自建合成数据 | 仓库内可复现生成 | `samples/build_samples.py` 生成 10 个场景，无外部数据 | 通过 |

## 5. 失败样本（反例，均已固化为测试）

| 反例 | 断言 | 结果 |
|---|---|---|
| 探针 HTTP 200 空正文 | 不得算成功也不得算失败 | 通过 |
| 输入中含坏 JSON 行、非法 `ts`、未知 `kind` | 进隔离区且不崩溃 | 通过（3 条 malformed） |
| 乱序到达的早时间戳样本 | 不得回写历史统计 | 通过（1 条 late） |
| `latency_ms = -1` 哨兵 | 不得进入 P50/P95 | 通过 |
| 失败样本带极大延迟（9999） | 不得进入分位数 | 通过（只用 50） |
| 空输入 | 全部 unknown，不抛异常 | 通过 |
| 持续故障无健康样本 | 不得误判为已恢复 | 通过 |

## 6. 实测 / 模拟 / 估算 区分

| 类型 | 内容 |
|---|---|
| **实测** | 第 3、4、5 节的所有数值与断言，均由本机 Python 3.12.14 实际运行得到（17/17 通过）。 |
| **模拟** | 输入数据全部是合成记录（`samples/`），**不是**来自任何真实服务、真实队列或真实探针。 |
| **估算** | 无。默认阈值（90s 过期、60s 迟到容忍、50 队列深度、120s 合并、2 次确认）是按合成场景设定的**初始取值**，未经真实数据标定。 |

## 7. 远端交付状态

- 已按任务书要求从固定提交 `e053e330fcfae5580cab304b16649bc54560533d` 建立独立分支 `agent/external/exp-12-health`。
- 本环境**没有 GitHub 写凭据**（无 token、无 SSH key、无 `gh` CLI；`git credential fill` 返回 `could not read Username for 'https://github.com'`），`git push` 无法完成 → 标记为 **「远端交付受阻」**。
- 交付方式改为：本地提交 + 基于固定提交的补丁（`exp12_health.patch`）+ 仅含本目录的压缩包（`exp12_health.tar.gz`），由有写权限者执行：

```sh
git clone https://github.com/Lichfa0405/cyrene-mind.git cyrene-health
cd cyrene-health
git switch -c agent/external/exp-12-health e053e330fcfae5580cab304b16649bc54560533d
git apply exp12_health.patch      # 或 tar -xzf exp12_health.tar.gz -C .
git add experiments/exp12_health && git commit -m "feat(exp12): 服务健康与故障监测离线原型"
git push -u origin agent/external/exp-12-health
```

推送后按任务书要求向 `main` 开 Draft PR（标题以 `[EXP-12]` 开头，附任务书链接）。

## 8. 建议接入点

1. **数据来源**：`runtime` 侧现有的心跳/队列/探针采样点，把采样结果按本文件第 2 节的 schema 追加写 JSONL；不要为此新增常驻服务。
2. **告警出口**：`recovery_preview` 的文本结构可交给现有通知适配器，但必须由人工授权后接入，且要先实现投递前的 dry-run 对照。
3. **阈值标定**：`HealthConfig` 全部字段可覆盖，建议用真实数据回放后确定 `stale_after_s` / `backlog_threshold` / `merge_gap_s`。
4. **与面板对接**：`channels` / `incidents.timeline` 结构可直接喂给德谬歌面板（EXP-08）的只读视图。

## 9. 修改文件清单 / 回滚

新增文件全部位于 `experiments/exp12_health/`（见 `README.md` 第 10 节），**未修改任何既有文件**。
回滚：`rm -rf experiments/exp12_health`。不涉及数据库、配置、依赖或 CI。

## 10. 未验证项与限制

- 未对真实服务、真实队列深度、真实模型超时做任何回放；阈值均为初始设定。
- 只解析本原型定义的 JSONL schema，与现有运行日志的字段映射尚未核对（需要一次真实日志样本）。
- P50/P95 用最近秩法，样本量很小时（n<20）分位数分辨率有限。
- 事件合并是「相邻异常间隔」启发式，不具备根因归并能力。
- 未实现通知投递、告警抑制与多通道分发。
- 待验收：需由复核方按任务书复跑第 3 节命令并核对结果。
