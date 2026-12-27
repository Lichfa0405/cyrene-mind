# Cyrene Mind · 并行实验任务池

统一交付仓库为 [Cyrene Mind](https://github.com/Lichfa0405/cyrene-mind)。Memory 保留兼容实现，旧单停止接新任务。

**远端交付规则**　只做指定任务，推送到 Mind 独立开发分支，核对远端与本地完整 SHA，从干净检出复验，创建或更新 Draft PR 并核对链接和 head SHA。只在本地完成、仅打开表单或没有远端可核验版本时，明确标注未完成及原因。不得自行合并或部署。

第一批共 12 单。复制表中任一固定任务单或纯文本链接交给执行者即可。各单独立，允许并行。下方记录交付和复核进度，未列出的任务请先核对认领情况。

**EXP-01 已通过离线原型验收，待集成。** [Draft PR #14](https://github.com/Lichfa0405/cyrene-mind/pull/14) · [验收版本 3e1dca6](https://github.com/Lichfa0405/cyrene-mind/commit/3e1dca6609157a9548ae9652c9b878f0d05686f5) · 36 项自测及 25 组独立检查通过。尚未接入真实模型或生产环境。

**EXP-02 已通过离线原型验收，待集成。** [Draft PR #15](https://github.com/Lichfa0405/cyrene-mind/pull/15) · [验收版本 c38290d](https://github.com/Lichfa0405/cyrene-mind/commit/c38290de6f0d947ca8a1f0d3ef26c83c8f5b6db3) · 70 项测试及独立反例通过。

**EXP-07 已通过离线原型验收，待集成。** [Draft PR #16](https://github.com/Lichfa0405/cyrene-mind/pull/16) · [验收版本 b7c0326](https://github.com/Lichfa0405/cyrene-mind/commit/b7c03260b8dbcaaf71e71d2fcd0484fc9ff21b11) · 72 项测试通过，21 组正文与建议栏换位判定一致。

| 编号 | 任务分支 | 固定版本 | 供文本客户端读取 | 适合方向 |
|---|---|---|---|---|
| EXP-01 | [模型选择与故障降级](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-01-model-router) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/e562ba58015b7714116dcd3094d4f86d7f973f7f/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/e562ba58015b7714116dcd3094d4f86d7f973f7f/README.md) | 后端 |
| EXP-02 | [模型用量与费用核算](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-02-usage-ledger) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/334046adfb8b76b8cff62b2d6408ff0ad9d511e7/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/334046adfb8b76b8cff62b2d6408ff0ad9d511e7/README.md) | 数据核算 |
| EXP-03 | [多 Agent 能力与额度目录](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-03-agent-catalog) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/21e57c341cb5b1daedf0713fdaf525127edc0a3e/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/21e57c341cb5b1daedf0713fdaf525127edc0a3e/README.md) | 调度 |
| EXP-04 | [独立备份与恢复演练](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-04-restore-drill) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/4e886789a704fd15ca46155a7f59cabc3e5f91a7/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/4e886789a704fd15ca46155a7f59cabc3e5f91a7/README.md) | 可靠性 |
| EXP-05 | [轻量唤醒判断器评测](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-05-wake-judge) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/2785d3f6941ad6726acbc71b1f24b4ea8cb389e0/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/2785d3f6941ad6726acbc71b1f24b4ea8cb389e0/README.md) | 模型评测 |
| EXP-06 | [跨来源记忆关联与混合检索](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-06-memory-search) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/b1ad303b6117a844042663a7499cc92c6bb4e3e6/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/b1ad303b6117a844042663a7499cc92c6bb4e3e6/README.md) | 检索 |
| EXP-07 | [记忆质量离线评测集](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-07-memory-eval) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/1376feb6b38f9ec4b458046aaf63e5e1378bd699/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/1376feb6b38f9ec4b458046aaf63e5e1378bd699/README.md) | 评测设计 |
| EXP-08 | [德谬歌管理面板交互原型](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-08-dashboard) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/d0c378f8b16c2603c868a8d7989b805594940e83/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/d0c378f8b16c2603c868a8d7989b805594940e83/README.md) | 前端设计 |
| EXP-09 | [Agent-Link 与 CLI 调度对比](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-09-agent-transport) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/edec1430920cda0f39e73468505309aa605b6dda/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/edec1430920cda0f39e73468505309aa605b6dda/README.md) | 系统集成 |
| EXP-10 | [开源记忆组件复用调查](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-10-reuse-audit) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/4f2eccfa7aa32d6da11a4f857ebdcd7a8cfec40e/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/4f2eccfa7aa32d6da11a4f857ebdcd7a8cfec40e/README.md) | 开源调研 |
| EXP-11 | [夜间反思与循环抑制模拟器](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-11-night-sim) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/76775f42899cb6482dbb76d019b7053830dd7c96/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/76775f42899cb6482dbb76d019b7053830dd7c96/README.md) | 仿真 |
| EXP-12 | [服务健康与故障监测](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-12-health) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md) | 可观测性 |

## 交接约定

建议先做 EXP-02、07、12，为后续评估成本、记忆质量和运行可靠性建立可比较的数据。EXP-08 是独立交互样稿，暂不替换主界面。

从各单指定的[源码提交](https://github.com/Lichfa0405/cyrene-mind/tree/e053e330fcfae5580cab304b16649bc54560533d)开发分支。请勿从 brief 分支开发、提合并请求或向其提交成果。交付时给出提交、复验方法、原始结果和未验证项，由维护者决定是否接入。所有实验只用合成数据，不包含生产授权。
