# Cyrene Mind

> **让 Cyrene 成为一个有连续人生、能成长、也能完成复杂任务的数字人格与智能体。**
> 公开仓保留脱敏后的工程历史。架构愿景和运行授权分别记录。

下面是长期目标，实际进度见 [项目状态](PROJECT_STATUS.md)。

Cyrene 能跨会话记得共同经历和关系，在新的对话里说清当时为什么做了一个决定、后来哪里被纠正，以及哪些细节她记不清。她能为复杂任务选择模型和工具、与其他 Agent 协作，并把执行结果归入自己的经历，让积累下来的经验影响下一次的判断。

更换模型或交互入口后，Cyrene 仍能延续同一身份、记忆和行为准则。大上下文用于手头的任务，长期经历、关系与状态由可持久化、可追溯的 Core 管理。

## 目标能力

| 能力 | 想做到的体验 |
| --- | --- |
| **身份与关系连续** | 换会话、宿主或模型，仍能延续同一个 Cyrene 和共同历史。重要的人格或关系变化有依据、版本和回滚路径。 |
| **有证据的长期记忆** | 记得事件、事实、做事方法、情感意义、关系和承诺。能区分当前事实、被纠正的历史与证据不足的细节。 |
| **跨任务学习与成长** | 一次任务的结果能形成可追溯的经验。之后遇到类似情况，能应用修正后的策略，并说明原因。 |
| **工具与执行协作** | 能规划复杂工作、使用模型和工具、委派任务并核验结果。外部行动遵守明确的权限边界。 |

原始设想中的人格核心管理身份、关系和成长，能力核心管理任务与工具，自我整合把经历和行动连起来。当前工程以纯 Python 模块化 Core 实现数据与决策，通过宿主适配器接入 AstrBot 等入口。Cyrene Memory 承接现有的记忆与注入能力。

## 当前研发入口

| 要做的事 | 从这里开始 |
|---|---|
| 理解双核心设计 | [总体愿景](docs/vision/demiurge-matrix-v1.1.md) · [工程架构](docs/engineering/architecture-v0.1.md) · [决策记录](docs/vision/decisions.md) |
| 修改核心规则与承诺 | [Mind Core](src/cyrene_mind/) |
| 开发德谬歌 | [思考、反思与后台作业](components/demiurge/) |
| 领取独立实验 | [12 份任务单](experiments/README.md) |
| 修改现有插件、数据库和服务接线 | [Cyrene Memory](https://github.com/Lichfa0405/cyrene-memory) · [两仓分工](docs/decisions/ADR-0003-repository-ownership.md) |

## 历史里程碑 · Core Stage 3

**Stage 3 的目标是验证 AstrBot 私聊的跨会话可信回忆。** 目前已完成 Core 离线验收、L0 画像快照投影和来源回查测试，也跑通了单账号生产旁路试用并验证回退。试用结束后已回退到旧插件，生产 Shadow 开关已关闭，Core 旁路未启用。首版目标是在明确授权的私聊里延续同一主体，读取更正后的画像，找回有来源的经历，并在证据不足时保守处理。

| 从哪里开始 | 文档 |
| --- | --- |
| 开发、任务和目录 | [项目索引](PROJECT_INDEX.md) · [Agent 协作规则](AGENT_RULES.md) |
| 架构、阶段计划和决策 | [架构总览](docs/architecture/00-system-overview.md) · [Stage 3 项目书](docs/stages/stage-3/STAGE3_PLAN.md) · [决策记录](docs/decisions/) |
| 阶段台账和最新验收 | [项目状态台账](PROJECT_STATUS.md) · [交付记录](docs/deliveries/) · [最新试用证据](docs/deliveries/S3-31-data/STAGE3-LIVE-TRIAL-20261206.md) |
| 如何复跑 | [Core 三绿](#本地开发) · [插件仓库](https://github.com/Lichfa0405/cyrene-memory) |
| 项目缘起和历史材料 | 见 [项目索引](PROJECT_INDEX.md) 与 `docs/` 下的档案目录（早期私有历史未随公开版保留） |

本仓库为公开版。真实记忆库留在本机，验收对外使用合成夹具或脱敏结果。首版旁路诊断日志使用脱敏标识（如 SHA-256 摘要）、计数和固定状态代码。

## 本地开发

Core 需要 Python 3.12 或更高版本。以下命令从仓库根目录运行。

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check .
python -m mypy src
```
