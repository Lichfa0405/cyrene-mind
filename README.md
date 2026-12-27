# Cyrene Mind · 并行实验任务池

统一交付仓库为 [Cyrene Mind](https://github.com/Lichfa0405/cyrene-mind)。Memory 保留兼容实现，旧单停止接新任务。

第一批共 12 单。复制表中任一固定任务单或纯文本链接交给执行者即可。各单独立，允许并行。下方记录交付和复核进度，未列出的任务请先核对认领情况。

**EXP-01 已通过离线原型验收，待集成。** [Draft PR #14](https://github.com/Lichfa0405/cyrene-mind/pull/14) · [验收版本 3e1dca6](https://github.com/Lichfa0405/cyrene-mind/commit/3e1dca6609157a9548ae9652c9b878f0d05686f5) · 36 项自测及 25 组独立检查通过。尚未接入真实模型或生产环境。

**EXP-02 待整改。** [Draft PR #15](https://github.com/Lichfa0405/cyrene-mind/pull/15) · [审计版本 f8f646b](https://github.com/Lichfa0405/cyrene-mind/commit/f8f646b55317df4d4bad08d4dd8289c79359d54e) · 待复验冲突识别、金额精度和异常行隔离。

**EXP-07 已报完成，待核对交付版本。** 暂不重复派单。

| 编号 | 任务分支 | 固定版本 | 供文本客户端读取 | 适合方向 |
|---|---|---|---|---|
| EXP-01 | [模型选择与故障降级](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-01-model-router) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/e562ba58015b7714116dcd3094d4f86d7f973f7f/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/e562ba58015b7714116dcd3094d4f86d7f973f7f/README.md) | 后端 |
| EXP-02 | [模型用量与费用核算](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-02-usage-ledger) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/334046adfb8b76b8cff62b2d6408ff0ad9d511e7/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/334046adfb8b76b8cff62b2d6408ff0ad9d511e7/README.md) | 数据核算 |
| EXP-03 | [多 Agent 能力与额度目录](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-03-agent-catalog) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/b9c88e918b3db3274c9ee3ec0218e7f9e621d56a/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/b9c88e918b3db3274c9ee3ec0218e7f9e621d56a/README.md) | 调度 |
| EXP-04 | [独立备份与恢复演练](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-04-restore-drill) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/316d47d78c87d75dfe467b28812b67319765aeb2/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/316d47d78c87d75dfe467b28812b67319765aeb2/README.md) | 可靠性 |
| EXP-05 | [轻量唤醒判断器评测](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-05-wake-judge) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/82dc6010b169a6084fdab361bfcbf0e8c6ed26cc/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/82dc6010b169a6084fdab361bfcbf0e8c6ed26cc/README.md) | 模型评测 |
| EXP-06 | [跨来源记忆关联与混合检索](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-06-memory-search) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/3c1477d2685f66f699c030c72737c9e6526b0e52/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/3c1477d2685f66f699c030c72737c9e6526b0e52/README.md) | 检索 |
| EXP-07 | [记忆质量离线评测集](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-07-memory-eval) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/1376feb6b38f9ec4b458046aaf63e5e1378bd699/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/1376feb6b38f9ec4b458046aaf63e5e1378bd699/README.md) | 评测设计 |
| EXP-08 | [德谬歌管理面板交互原型](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-08-dashboard) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/d14554b4f6eb60a910e632fcb540a51aa36e910b/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/d14554b4f6eb60a910e632fcb540a51aa36e910b/README.md) | 前端设计 |
| EXP-09 | [Agent-Link 与 CLI 调度对比](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-09-agent-transport) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/6f2bab9510f7787b076e84cae44ae1fb9e6da9d1/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/6f2bab9510f7787b076e84cae44ae1fb9e6da9d1/README.md) | 系统集成 |
| EXP-10 | [开源记忆组件复用调查](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-10-reuse-audit) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/a1cc31132630f473125057d733cf38fea09169cc/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/a1cc31132630f473125057d733cf38fea09169cc/README.md) | 开源调研 |
| EXP-11 | [夜间反思与循环抑制模拟器](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-11-night-sim) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/f9766b2ba7362160c7310f732d56433a384bc0ab/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/f9766b2ba7362160c7310f732d56433a384bc0ab/README.md) | 仿真 |
| EXP-12 | [服务健康与故障监测](https://github.com/Lichfa0405/cyrene-mind/tree/brief/exp-12-health) | [固定任务单](https://github.com/Lichfa0405/cyrene-mind/blob/242203a8a3719563853bff183a01bf7581c4aaa1/README.md) | [纯文本](https://raw.githubusercontent.com/Lichfa0405/cyrene-mind/242203a8a3719563853bff183a01bf7581c4aaa1/README.md) | 可观测性 |

## 交接约定

建议先做 EXP-02、07、12，为后续评估成本、记忆质量和运行可靠性建立可比较的数据。EXP-08 是独立交互样稿，暂不替换主界面。

从各单指定的[源码提交](https://github.com/Lichfa0405/cyrene-mind/tree/e053e330fcfae5580cab304b16649bc54560533d)开发分支。请勿从 brief 分支开发、提合并请求或向其提交成果。交付时给出提交、复验方法、原始结果和未验证项，由维护者决定是否接入。所有实验只用合成数据，不包含生产授权。
