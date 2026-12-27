# EXP-07 · 记忆质量离线评测集

Cyrene Mind 外围独立任务 · 第二版 · 主仓交付 · 可单独交付

请直接完成本单并提交可复核的成果。当前分支仅发布任务书，**禁止基于本分支开发或将此分支合入主线**。

## 目标

交付独立中文合成测试集与评分器。输入问题、授权证据、预期判断和实际答复，输出逐题判定及需人工复核项。

## 实现要求

不少于 40 题，覆盖共同经历、用户纠正、改变决定、执行结果、证据不足、跨项目干扰。每题有正确与看似正确的错误答复。固定证据 ID、关键主张、禁止主张及问题范围。

## 验收

专测前文答对后文建议违背决定、只有要求没有结果、引用正确但结论相反、同源重复引用、答非所问。分开计检索命中、证据支持和建议合规。规则不确定时交人工，给出评分器已知误判。

## 工作区

交付仓库 [Cyrene Mind](https://github.com/Lichfa0405/cyrene-mind)。已按旧版开工时，只移植实验目录，保留作者和来源，勿将 Memory 的提交历史并入 Mind。

- [源码基线](https://github.com/Lichfa0405/cyrene-mind/tree/e053e330fcfae5580cab304b16649bc54560533d) 固定为 `e053e330fcfae5580cab304b16649bc54560533d`。开工先读 PROJECT_INDEX.md、PROJECT_STATUS.md 和 AGENT_RULES.md。
- [Memory 兼容实现](https://github.com/Lichfa0405/cyrene-memory/tree/dc021bad95d6f5da1ff6a46ba5923aaebf1feaf1) 中的 thinker/reflection_review.py、thinker/response.py 仅用于对照。禁止向 Memory 交付本单成果。
- 以下命令在干净目录执行，external 可以换成执行者代号。如分支已有人领取，请使用个人后缀并告知委托人，不覆盖他人成果。

```sh
git clone https://github.com/Lichfa0405/cyrene-mind.git cyrene-memory-eval
cd cyrene-memory-eval
git switch -c agent/external/exp-07-memory-eval e053e330fcfae5580cab304b16649bc54560533d
mkdir -p experiments/exp07_memory_eval
```

allowed_paths 仅限 `experiments/exp07_memory_eval/`，只在其内新增文件。protected_paths 为其余全部目录。独立运行，不依赖其他外围任务的开发分支。不修改根配置、共享依赖、主面板、正式数据库或 CI。仅使用自建合成数据和本地替身，禁止访问真实聊天、凭据、生产服务或付费模型。除公开资料查阅和交付所需 Git 操作外，离线完成。不调用外部 Agent，不安装常驻服务。

## 交付清单

1. 目录内 README 说明输入输出、最小运行命令、边界与移除办法。交付可运行原型、合成样例及可重复的正反例，优先使用标准库。提供一条命令或明确步骤复验。
2. 附验收记录，列环境、完整命令、预期与实际、失败样本、未验证项和建议接入点。区分实测、模拟与估算。不得用模拟结果宣称生产可用。
3. 提交前执行 `git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD` 和 `git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD`，核对变更范围。具备仓库权限时推送独立开发分支并向 `Lichfa0405/cyrene-mind` 的 `main` 开 Draft PR，标题以 [EXP-07] 开头，附本单链接。没有写权限时交付基于固定提交的补丁或仅含本目录的压缩包。
4. 回复委托人时给出提交 SHA、PR 或补丁、复验方法、实测结果与限制。禁止自行合并、部署、发 Release 或改动任务书分支。
