# EXP-03 · 多 Agent 能力与额度目录

Cyrene Mind 外围独立任务 · 第二版 · 主仓交付 · 可单独交付

请直接完成本单并提交可复核的成果。当前分支仅发布任务书，**禁止基于本分支开发或将此分支合入主线**。

## 交付必须在 GitHub 远端可验

只做本单。交付到 `Lichfa0405/cyrene-mind` 的 `agent/external/exp-03-agent-catalog`，已占用时按下文规则使用个人后缀。不得只保存在本地。先确认 origin 指向交付仓库，再在开发分支执行以下命令。

```sh
branch=$(git branch --show-current)
git push -u origin "HEAD:refs/heads/$branch"
git rev-parse HEAD
git ls-remote --exit-code origin "refs/heads/$branch"
```

核对两个完整 SHA 一致，从远端干净检出该 SHA 重跑验收，确认样例、测试和文档均已跟踪。创建或更新指向 main 的 Draft PR，回读 PR 编号与 head SHA。交付时附仓库、分支、完整 SHA、PR 链接、复跑命令、结果及限制。只有本地提交或表单待提交时不得报已完成。若权限受限，明确报告停在哪一步，保留补丁供接手，不得转做别的任务。

## 目标

读取合成执行器注册清单与任务需求，给出候选排序和每个被淘汰者的原因。只产出建议，不派单。

## 实现要求

区分聚合平台、具体模型和工具能力。按项目许可、数据等级、所需能力、健康状态、剩余并发和截止时间硬过滤，再按额度到期、成本和历史成功率排序。人工加急不得越过授权。

## 验收

测试同一模型跨平台、图像能力不足、余额未知、积分临期、免费低能力、全部占满、状态过期及撤权。证明相同输入结果稳定。提供选择表和一条可供未来调度器读取的 JSON。

## 工作区

交付仓库 [Cyrene Mind](https://github.com/Lichfa0405/cyrene-mind)。已按旧版开工时，只移植实验目录，保留作者和来源，勿将 Memory 的提交历史并入 Mind。

- [源码基线](https://github.com/Lichfa0405/cyrene-mind/tree/e053e330fcfae5580cab304b16649bc54560533d) 固定为 `e053e330fcfae5580cab304b16649bc54560533d`。开工先读 PROJECT_INDEX.md、PROJECT_STATUS.md 和 AGENT_RULES.md。
- [Memory 兼容实现](https://github.com/Lichfa0405/cyrene-memory/tree/dc021bad95d6f5da1ff6a46ba5923aaebf1feaf1) 中的 thinker/jobs.py、thinker/job_store.py 仅用于对照。禁止向 Memory 交付本单成果。
- 以下命令在干净目录执行，external 可以换成执行者代号。如分支已有人领取，请使用个人后缀并告知委托人，不覆盖他人成果。

```sh
git clone https://github.com/Lichfa0405/cyrene-mind.git cyrene-agent-catalog
cd cyrene-agent-catalog
git switch -c agent/external/exp-03-agent-catalog e053e330fcfae5580cab304b16649bc54560533d
mkdir -p experiments/exp03_agent_catalog
```

allowed_paths 仅限 `experiments/exp03_agent_catalog/`，只在其内新增文件。protected_paths 为其余全部目录。独立运行，不依赖其他外围任务的开发分支。不修改根配置、共享依赖、主面板、正式数据库或 CI。仅使用自建合成数据和本地替身，禁止访问真实聊天、凭据、生产服务或付费模型。除公开资料查阅和交付所需 Git 操作外，离线完成。不调用外部 Agent，不安装常驻服务。

## 交付清单

1. 目录内 README 说明输入输出、最小运行命令、边界与移除办法。交付可运行原型、合成样例及可重复的正反例，优先使用标准库。提供一条命令或明确步骤复验。
2. 附验收记录，列环境、完整命令、预期与实际、失败样本、未验证项和建议接入点。区分实测、模拟与估算。不得用模拟结果宣称生产可用。
3. 提交前执行 `git diff --check e053e330fcfae5580cab304b16649bc54560533d HEAD` 和 `git diff --name-only e053e330fcfae5580cab304b16649bc54560533d HEAD`，核对变更范围。完成交付须推送独立开发分支并向 `Lichfa0405/cyrene-mind` 的 `main` 开 Draft PR，标题以 [EXP-03] 开头，附本单链接。没有写权限时标记为「远端交付受阻」，提供基于固定提交的补丁或仅含本目录的压缩包。
4. 回复委托人时给出提交 SHA、PR 链接或受阻说明及补丁、复验方法、实测结果与限制。禁止自行合并、部署、发 Release 或改动任务书分支。
