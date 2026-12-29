# Cyrene Mind · 昔涟

**一个面向长期陪伴与任务协作的认知框架。**

[观看宣传片](#项目宣传片) · [离线体验](#离线体验) · [独立网页](apps/matrix/README.md) · [实验任务池](https://github.com/Lichfa0405/cyrene-mind/tree/brief/index) · [参与开发](#参与开发) · [开发导航](#开发导航) · [总体愿景](docs/vision/demiurge-matrix-v1.1.md) · [Cyrene Memory](https://github.com/Lichfa0405/cyrene-memory)

> “上次我们为什么停下了这个项目？如果今天继续，先做哪一步？”

这两个问题串起了 Cyrene Mind 想解决的事。昔涟需要记得共同经历，能从当时的记录里找出决定的依据，也能分清哪些判断后来被纠正了。重新开始时，她还要知道哪些事已经做完、哪些承诺仍然有效，以及哪些问题需要再问你。

我们希望更换模型、会话或交互入口后，这些经历仍能延续。**Mind 负责理解、检索、推理、规划和复核。** 代码开发、浏览器操作和部署等具体工作由获得授权的外部 Agent 或工具执行。长期目标还包括稳定的人格、关系延续，以及从经历中学习和修正判断的能力。

## 项目宣传片

| 在 B 站观看 | 制作资料 |
| --- | --- |
| 01 · [如果 AI 能记住我们共同经历的一切｜Cyrene Mind 昔涟计划](https://www.bilibili.com/video/BV1FQSFzGEMm/) | [第一支工程](https://github.com/Lichfa0405/cyrene-mind/tree/archive/promo-films/promo/01) |
| 02 · [记得来路，走向远方](https://www.bilibili.com/video/BV1Li2WzfEqh/) | [第二支档案](https://github.com/Lichfa0405/cyrene-mind/tree/archive/promo-films/promo/02) |

## 目前能用什么

| 入口 | 已有能力 | 当前边界 |
| --- | --- | --- |
| [Cyrene Matrix · 独立网页](apps/matrix/README.md) | 登录后查看记忆分布、任务状态、反思与归档统计、模块健康和阶段记录 | 02B 提供只读汇总。评测示例与实时统计分开，网页不提供聊天正文、编辑或任务执行 |
| [Mind Core · 认知内核](src/cyrene_mind/) | 处理记忆召回、画像版本、来源追溯和承诺确认 | Python 包独立于模型与宿主，实际身份映射由宿主提供 |
| [德谬歌 · 思考组件](components/demiurge/README.md) | 在授权范围内取材、追加检索、引用证据，管理后台作业与运行档案 | 支持离线演练。模型调用需由宿主配置，反思候选仍需审核 |
| [Cyrene Memory · 记忆与宿主](https://github.com/Lichfa0405/cyrene-memory) | 持久化记忆、接入 AstrBot、提供独立聊天宿主 | 在配套仓库维护，按其[独立运行说明](https://github.com/Lichfa0405/cyrene-memory/blob/main/STANDALONE.md)配置 |
| [多 Agent 能力目录](experiments/exp03_agent_catalog/README.md) | 用合成场景比较不同执行者，给出候选排序 | 离线实验，不连接真实平台或派发任务 |

**近期主线**　[Matrix 网页原型](https://github.com/Lichfa0405/cyrene-mind/pull/27) 和 [只读后端](https://github.com/Lichfa0405/cyrene-mind/pull/28) 已合并。下一步是记忆时间轴、分类浏览、搜索与来源追溯。思考组件还需要提高多条证据的综合能力，并在缺少依据时明确回答“无法确认”。这些方向尚在推进，最新改动可查 [Pull Requests](https://github.com/Lichfa0405/cyrene-mind/pulls)。

## 离线体验

### 从一条摘要找回原始事件

准备好 Git 和 Python 3.12，在 Linux 终端执行下列命令。已有仓库的读者可以直接在仓库根目录执行最后一行。这个例子只用标准库和临时合成数据，无需 AstrBot、模型密钥或个人记忆库。

```bash
git clone https://github.com/Lichfa0405/cyrene-mind.git
cd cyrene-mind
(cd components/demiurge && python3.12 -B -m memory_port.demo)
```

先看输出中的 `initial_refs` 和 `followback_refs`。第一次读取拿到摘要 `l2:2`，沿着已授权的来源关系回查后，得到原始事件 `event:1`。`parity: true` 表示两种读取实现的结果一致，`database_unchanged: true` 表示演示库内容保持不变。

想继续体验一次完整作业，可以按[独立进程演练](components/demiurge/runtime/README.md)提交问题、启动合成 worker，再查询结果和档案。

### 打开网页或使用独立聊天

- **查看运行状态**　按 [Matrix 启动说明](apps/matrix/README.md)配置本地数据目录、身份映射和登录令牌，启动 Python 服务后通过浏览器访问。页面依赖同源 API，需要后端运行。另见 [HTTPS 部署](apps/matrix/HTTPS_DEPLOYMENT.md) 和 [02B 验收记录](apps/matrix/ACCEPTANCE_02B.md)。
- **与昔涟聊天**　从 [Memory 独立宿主](https://github.com/Lichfa0405/cyrene-memory/blob/main/STANDALONE.md) 开始。它提供聊天会话与长期记忆接入，和 Matrix 只读管理页各有独立入口。

## 参与开发

**[打开任务池与纯文本链接](https://github.com/Lichfa0405/cyrene-mind/tree/brief/index)** · [按交付目录查找](experiments/README.md) · [查看进行中的 PR](https://github.com/Lichfa0405/cyrene-mind/pulls) · [协作规则](AGENT_RULES.md)

下面列出首批 12 份固定版本任务书。想把一单转交给其他 Agent，可从任务池复制对应的纯文本链接。**任务书保留原始要求，认领和交付进度请同时核对分支与 PR。**

| 编号 | 点击查看任务书 | 方向 | 交付或认领提示 |
| --- | --- | --- | --- |
| EXP-01 | [模型选择与故障降级](https://github.com/Lichfa0405/cyrene-mind/blob/e562ba58015b7714116dcd3094d4f86d7f973f7f/README.md) | 后端 | [草案 #14](https://github.com/Lichfa0405/cyrene-mind/pull/14) |
| EXP-02 | [模型用量与费用核算](https://github.com/Lichfa0405/cyrene-mind/blob/334046adfb8b76b8cff62b2d6408ff0ad9d511e7/README.md) | 数据核算 | [草案 #15](https://github.com/Lichfa0405/cyrene-mind/pull/15) |
| EXP-03 | [多 Agent 能力与额度目录](https://github.com/Lichfa0405/cyrene-mind/blob/21e57c341cb5b1daedf0713fdaf525127edc0a3e/README.md) | 调度 | [已合并 #26](https://github.com/Lichfa0405/cyrene-mind/pull/26) · [离线原型](experiments/exp03_agent_catalog/README.md) |
| EXP-04 | [独立备份与恢复演练](https://github.com/Lichfa0405/cyrene-mind/blob/4e886789a704fd15ca46155a7f59cabc3e5f91a7/README.md) | 可靠性 | 请先确认认领情况 |
| EXP-05 | [轻量唤醒判断器评测](https://github.com/Lichfa0405/cyrene-mind/blob/2785d3f6941ad6726acbc71b1f24b4ea8cb389e0/README.md) | 模型评测 | 请先确认认领情况 |
| EXP-06 | [跨来源记忆关联与混合检索](https://github.com/Lichfa0405/cyrene-mind/blob/b1ad303b6117a844042663a7499cc92c6bb4e3e6/README.md) | 检索 | 请先确认认领情况 |
| EXP-07 | [记忆质量离线评测集](https://github.com/Lichfa0405/cyrene-mind/blob/1376feb6b38f9ec4b458046aaf63e5e1378bd699/README.md) | 评测设计 | [草案 #16](https://github.com/Lichfa0405/cyrene-mind/pull/16) |
| EXP-08 | [德谬歌管理面板交互原型](https://github.com/Lichfa0405/cyrene-mind/blob/d0c378f8b16c2603c868a8d7989b805594940e83/README.md) | 前端设计 | 独立交互实验，先对照 [Matrix](apps/matrix/README.md) |
| EXP-09 | [Agent-Link 与 CLI 调度对比](https://github.com/Lichfa0405/cyrene-mind/blob/edec1430920cda0f39e73468505309aa605b6dda/README.md) | 系统集成 | 请先确认认领情况 |
| EXP-10 | [开源记忆组件复用调查](https://github.com/Lichfa0405/cyrene-mind/blob/4f2eccfa7aa32d6da11a4f857ebdcd7a8cfec40e/README.md) | 开源调研 | 请先确认认领情况 |
| EXP-11 | [夜间反思与循环抑制模拟器](https://github.com/Lichfa0405/cyrene-mind/blob/76775f42899cb6482dbb76d019b7053830dd7c96/README.md) | 仿真 | 请先确认认领情况 |
| EXP-12 | [服务健康与故障监测](https://github.com/Lichfa0405/cyrene-mind/blob/71e1a76d84f588c325ff034d3c611a7b3a79ea99/README.md) | 可观测性 | 请先确认认领情况 |

### 从认领到交付

1. 先读[项目索引](PROJECT_INDEX.md)、[阶段台账](PROJECT_STATUS.md)和[协作规则](AGENT_RULES.md)，再核对任务书指定的基线、允许改动的目录与验收条件。
2. 从任务书指定的**源码提交**建立 `agent/<执行者>/<任务编号>` 分支。`brief/*` 只存说明书，不能作为开发基线。
3. 使用合成数据完成实验，推送后从干净检出复验，向 Mind 的 `main` 提交 Draft PR。附上提交号、改动清单、复现命令、结果、未验证项和回滚方式。
4. 公开材料只使用合成或脱敏数据。不要提交聊天原文、真实数据库、密钥、Cookie 或私人部署信息。合并、部署和数据迁移分别确认。

## 开发导航

### 按问题查找源码

| 想了解的问题 | 从这里读代码 |
| --- | --- |
| 新经历怎样进入记忆，旧画像怎样被更正？ | [处理流程](src/cyrene_mind/application/pipeline.py) · [去重](src/cyrene_mind/application/dedup.py) · [画像版本](src/cyrene_mind/application/profile_version.py) |
| 怎样召回相关记录，控制送入模型的上下文？ | [召回](src/cyrene_mind/application/recall.py) · [上下文预算](src/cyrene_mind/application/budget.py) · [承诺](src/cyrene_mind/application/commitment.py) |
| 德谬歌何时追加取材，如何校验引用？ | [记忆端口](components/demiurge/memory_port/README.md) · [检索](components/demiurge/thinker/retrieval.py) · [模型端口](components/demiurge/model_port/README.md) · [输出校验](components/demiurge/thinker/response.py) |
| 后台任务怎样恢复，反思结果由谁采纳？ | [作业调度](components/demiurge/thinker/jobs.py) · [任务存储](components/demiurge/thinker/job_store.py) · [反思复核](components/demiurge/thinker/reflection_review.py) |
| 网页统计从哪里来？ | [服务入口](apps/matrix/backend/server.py) · [聚合查询](apps/matrix/backend/aggregator.py) · [前端](apps/matrix/frontend/) |

跨仓开发先看[两仓分工 ADR-0003](docs/decisions/ADR-0003-repository-ownership.md)。心智规则、思考组件和 Matrix 在 Mind 修改。业务存储、宿主身份映射及 AstrBot 接线在 Memory 修改。宿主采用固定版本组件，更新 Mind 后仍需单独完成[宿主同步与验收](https://github.com/Lichfa0405/cyrene-memory/blob/main/docs/R2.5-00-host-preparation.md)。

### 本地开发与测试

从仓库根目录运行。安装 `cyrene-mind` 只安装 Core，德谬歌和 Matrix 在各自的目录中维护。

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check src tests
python -m mypy src
```

按改动范围补跑组件测试。Matrix 前端检查需要 Node.js。

```bash
python -m pytest -q -o addopts= components/demiurge/tests
(cd apps/matrix && python -m unittest discover -s tests -v)
(cd apps/matrix && node tests/smoke.cjs)
```

### 设计、评测与历史档案

| 主题 | 资料 |
| --- | --- |
| 长期方向 | [德谬歌矩阵愿景 v1.1](docs/vision/demiurge-matrix-v1.1.md) · [设计决策](docs/vision/decisions.md) · [资产与选型](docs/engineering/asset-review-20261226.md) |
| 工程设计 | [工程架构](docs/engineering/architecture-v0.1.md) · [Core 架构总览](docs/architecture/00-system-overview.md) · [架构决策记录](docs/decisions/) |
| 评测与演练 | [记忆评测工具](eval/README.md) · [Token 观测插件](token_observer/README.md) · [换包与恢复演练](drills/) · [自动化测试](tests/) |
| 历史里程碑 | [Stage 3 项目书](docs/stages/stage-3/STAGE3_PLAN.md) · [跨会话回忆旁路试用与回退](docs/deliveries/S3-31-data/STAGE3-LIVE-TRIAL-20261206.md) · [R2 项目书](docs/engineering/r2-project.md) |
| 宣传片制作 | [宣传片档案](https://github.com/Lichfa0405/cyrene-mind/tree/archive/promo-films/promo) · 策划、分镜、审片记录与制作工程 |
| 历史资料 | [交付记录](docs/deliveries/) · [早期派单](docs/dispatch/) · [研究档案](docs/research/) · [归档材料](docs/archive/) |

历史文件中的分支、路径和部署状态以记录当时为准。查找当前任务请回到[实验任务池](https://github.com/Lichfa0405/cyrene-mind/tree/brief/index)。
