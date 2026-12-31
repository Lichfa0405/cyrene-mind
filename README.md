# Cyrene Mind · 并行实验任务池

更新于 2026-12-31 · [主仓](https://github.com/Lichfa0405/cyrene-mind) · [交付目录](https://github.com/Lichfa0405/cyrene-mind/blob/main/experiments/README.md) · [开放的 PR](https://github.com/Lichfa0405/cyrene-mind/pulls) · [协作规则](https://github.com/Lichfa0405/cyrene-mind/blob/main/AGENT_RULES.md)

**准备接单**　建议先核对 EXP-12（健康监测）和 EXP-04（备份恢复）的认领情况。EXP-05、06、10 也未查到对应实验 PR。「待核认领」表示公开仓暂未见对应开发分支或 PR，接单前仍需与维护者确认是否有人线下执行。

**请勿重复派发**　EXP-01、02、03、07、09 已有成果。EXP-08、11 与现有 Matrix、反思工作有交叉，先看[主线进度](#主线进度)，再确定独立实验范围。

## 首批 12 份实验任务书

| 编号 | 任务分支 | 当前状态 | 固定版本 | 供文本客户端读取 | 适合方向 |
|---|---|---|---|---|---|
| EXP-01 | [模型选择与故障降级](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-01-model-router) | 离线验收通过 · Draft [#14](https://github.com/Lichfa0405/cyrene-mind/pull/14) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/e562ba58015b7714116dcd3094d4f86d7f973f7f/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/e562ba58015b7714116dcd3094d4f86d7f973f7f/README.md) | 后端 |
| EXP-02 | [模型用量与费用核算](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-02-usage-ledger) | 离线验收通过 · Draft [#15](https://github.com/Lichfa0405/cyrene-mind/pull/15) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/334046adfb8b76b8cff62b2d6408ff0ad9d511e7/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/334046adfb8b76b8cff62b2d6408ff0ad9d511e7/README.md) | 数据核算 |
| EXP-03 | [多 Agent 能力与额度目录](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-03-agent-catalog) | 基础版 [#26](https://github.com/Lichfa0405/cyrene-mind/pull/26) 已合并 · 增量 Draft [#36](https://github.com/Lichfa0405/cyrene-mind/pull/36) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/21e57c341cb5b1daedf0713fdaf525127edc0a3e/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/21e57c341cb5b1daedf0713fdaf525127edc0a3e/README.md) | 调度 |
| EXP-04 | [独立备份与恢复演练](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-04-restore-drill) | 待核认领 | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/4e886789a704fd15ca46155a7f59cabc3e5f91a7/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/4e886789a704fd15ca46155a7f59cabc3e5f91a7/README.md) | 可靠性 |
| EXP-05 | [轻量唤醒判断器评测](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-05-wake-judge) | 待核认领 | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/2785d3f6941ad6726acbc71b1f24b4ea8cb389e0/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/2785d3f6941ad6726acbc71b1f24b4ea8cb389e0/README.md) | 模型评测 |
| EXP-06 | [跨来源记忆关联与混合检索](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-06-memory-search) | 待核认领 | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/b1ad303b6117a844042663a7499cc92c6bb4e3e6/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/b1ad303b6117a844042663a7499cc92c6bb4e3e6/README.md) | 检索 |
| EXP-07 | [记忆质量离线评测集](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-07-memory-eval) | 离线验收通过 · Draft [#16](https://github.com/Lichfa0405/cyrene-mind/pull/16) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/1376feb6b38f9ec4b458046aaf63e5e1378bd699/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/1376feb6b38f9ec4b458046aaf63e5e1378bd699/README.md) | 评测设计 |
| EXP-08 | [德谬歌管理面板交互原型](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-08-dashboard) | 先协调范围 | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/d0c378f8b16c2603c868a8d7989b805594940e83/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/d0c378f8b16c2603c868a8d7989b805594940e83/README.md) | 前端设计 |
| EXP-09 | [Agent-Link 与 CLI 调度对比](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-09-agent-transport) | Draft [#37](https://github.com/Lichfa0405/cyrene-mind/pull/37) · 待复核 | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/edec1430920cda0f39e73468505309aa605b6dda/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/edec1430920cda0f39e73468505309aa605b6dda/README.md) | 系统集成 |
| EXP-10 | [开源记忆组件复用调查](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-10-reuse-audit) | 待核认领 | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/4f2eccfa7aa32d6da11a4f857ebdcd7a8cfec40e/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/4f2eccfa7aa32d6da11a4f857ebdcd7a8cfec40e/README.md) | 开源调研 |
| EXP-11 | [夜间反思与循环抑制模拟器](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-11-night-sim) | 先协调范围 | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/76775f42899cb6482dbb76d019b7053830dd7c96/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/76775f42899cb6482dbb76d019b7053830dd7c96/README.md) | 仿真 |
| EXP-12 | [服务健康与故障监测](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-12-health) | 待核认领 | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md) | 可观测性 |

## 交付与复核记录

**EXP-01 已通过离线原型验收，待集成。** [Draft PR #14](https://github.com/Lichfa0405/cyrene-mind/pull/14) · [验收版本 3e1dca6](https://github.com/Lichfa0405/cyrene-mind/commit/3e1dca6609157a9548ae9652c9b878f0d05686f5) · 36 项自测及 25 组独立检查通过。尚未接入真实模型或生产环境。

**EXP-02 已通过离线原型验收，待集成。** [Draft PR #15](https://github.com/Lichfa0405/cyrene-mind/pull/15) · [验收版本 c38290d](https://github.com/Lichfa0405/cyrene-mind/commit/c38290de6f0d947ca8a1f0d3ef26c83c8f5b6db3) · 70 项测试及独立反例通过。

**EXP-07 已通过离线原型验收，待集成。** [Draft PR #16](https://github.com/Lichfa0405/cyrene-mind/pull/16) · [验收版本 b7c0326](https://github.com/Lichfa0405/cyrene-mind/commit/b7c03260b8dbcaaf71e71d2fcd0484fc9ff21b11) · 72 项测试通过，21 组正文与建议栏换位判定一致。

**EXP-03 基础版已合入 main。** [#26](https://github.com/Lichfa0405/cyrene-mind/pull/26) 交付了执行器能力目录与候选排序。[增量 #36](https://github.com/Lichfa0405/cyrene-mind/pull/36) 补充淘汰原因提示与执行器汇总，截至本次同步，提交 [86a2bdb](https://github.com/Lichfa0405/cyrene-mind/commit/86a2bdb1d438f43f5cbcd7802be1c78c7fca4c5b) 仍待合并。后续工作请接续已有实现。

**EXP-09 等待复核。** [#37](https://github.com/Lichfa0405/cyrene-mind/pull/37) 最新提交 [bc1ddb6](https://github.com/Lichfa0405/cyrene-mind/commit/bc1ddb691e8807b91fdc04d743ed8b3480b7b60c) 补充子进程退出与并发超时回收修正。实验使用本地 HTTP 和固定子进程替身，真实 dsh 桥接另见 [#44](https://github.com/Lichfa0405/cyrene-mind/pull/44)。

## 主线进度

以下为协作进度，供认领前排重。主线工作不占用 EXP 编号。合并、隔离验收和生产启用分别记录。

| 方向 | 进度 | 交接要点 |
|---|---|---|
| Agent 调度与执行 | [#38](https://github.com/Lichfa0405/cyrene-mind/pull/38)、[#40](https://github.com/Lichfa0405/cyrene-mind/pull/40)、[#42](https://github.com/Lichfa0405/cyrene-mind/pull/42)、[#44](https://github.com/Lichfa0405/cyrene-mind/pull/44) 已合并 | 已有调度、领取回执、工单管理及 dsh 单次评审桥接。 |
| Matrix | [#39](https://github.com/Lichfa0405/cyrene-mind/pull/39)、[#41](https://github.com/Lichfa0405/cyrene-mind/pull/41)、[#43](https://github.com/Lichfa0405/cyrene-mind/pull/43) 已合并 | 已有反思看板、调度页和工单界面。EXP-08 只做独立交互验证，EXP-11 只做离线模拟。 |
| R3.1-01 后台派发 | Fix04 已通过组件复验与 HOST-14 隔离联测，待入仓 | 已验证前端退出后交付、人工退回后再交付。自动派发尚未在生产开启。 |
| HOST-15 常驻准备 | 验收进行中 | 等待 30 分钟无人值守、重启和 5 轮自动清理的最终结果。多项目开放前需收窄任务状态刷新的范围。 |
| R3.1-03A 网页调度管理 | FreeCode 已认领，开发中 | 基于 [542ab8b](https://github.com/Lichfa0405/cyrene-mind/commit/542ab8b6e89b0ea1db6e175077294f55bd8ac2c2) 与 Fix04，完善材料预览、授权、暂停、撤销和人工审核。无需另派。 |

## 交接约定

统一交付仓库为 [Cyrene Mind](https://github.com/Lichfa0405/cyrene-mind)。Memory 保留兼容实现，旧单停止接新任务。

**远端交付规则**　只做指定任务，推送到 Mind 独立开发分支，核对远端与本地完整 SHA，从干净检出复验，创建或更新 Draft PR 并核对链接和 head SHA。只在本地完成、仅打开表单或没有远端可核验版本时，明确标注未完成及原因。不得自行合并或部署。

从各单指定的[源码提交](https://github.com/Lichfa0405/cyrene-mind/tree/e053e330fcfae5580cab304b16649bc54560533d)开发分支。请勿从 brief 分支开发、提合并请求或向其提交成果。交付时给出提交、复验方法、原始结果和未验证项，由维护者决定是否接入。所有实验只用合成数据，不包含生产授权。

变更记录 · 2026-12-31 同步实验 PR 与 R3.1 分工，保留首批任务书及固定链接。
