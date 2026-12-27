# Cyrene Mind — Project Index

[双仓职责](docs/decisions/ADR-0003-repository-ownership.md) · [德谬歌应用层](components/demiurge/) · [并行任务](experiments/) · [总体愿景](docs/vision/demiurge-matrix-v1.1.md)

> 工程入口。所有 AI Agent 开工前必须先读本文件，再读 `PROJECT_STATUS.md` 与 `AGENT_RULES.md`。

## 1. 项目定位

Cyrene Mind 是独立于具体模型、宿主和执行 Agent 的人格与认知内核。模型提供推理能力；宿主负责交互适配；外部 Agent/工具负责执行。身份、记忆、状态、目标和决策规则由 Cyrene 自己管理。

当前采用**模块化单体 + 端口/适配器边界**。先在同一 Python 进程内运行纯 Python Core，不先拆微服务，不先引入 LangGraph 等重型运行时。

## 2. 权威资料顺序

发生冲突时按以下顺序处理，并在报告中指出冲突，不得自行猜测：

1. 用户明确拍板的决策与最新 ADR。
2. 本文件、`PROJECT_STATUS.md`、`AGENT_RULES.md`。
3. `docs/architecture/` 中已标记 Accepted 的架构文件。
4. 带日期的最新立项/验收记录。
5. 旧版 README、旧进度文件、外审建议。
6. Agent 自己的推断（只能作为提案，不能当事实）。

## 3. 现有工程资产

| ID | 资产 | 类型 | 当前处理 |
|---|---|---|---|
| A-001 | `Lichfa0405/cyrene-memory` | 自研记忆插件（独立仓库，原为子模块） | 现有行为与数据的权威实现；先审计，绞杀式迁移，不推倒重写 |
| A-002 | `token_observer/` | 自研观测插件快照 | 保留为独立观测工具；不让它修改模型请求 |
| A-003 | `docs/archive/08_外审包_v2/cyrene-memory/` | 历史源码快照 | 只作对照，不视为当前 HEAD |
| A-004 | AstrBot `data_v4.db` | 宿主数据 | 对话历史、人设、会话等数据源；访问前做脱敏和只读盘点 |
| A-005 | `cyrene_memory.db` | 自研记忆数据库 | 现有记忆数据；迁移前备份，禁止 Agent 直接改生产库 |
| A-006 | `livingmemory.db` | 既有记忆系统数据库 | 先只读分析结构与数据，不预设合并 |
| A-007 | `knowledge_base/kb.db` | 知识库数据 | 资产登记，暂不纳入核心迁移 |
| A-008 | `logs/traces.db` | 执行观测数据 | 用于追溯任务/工具执行，不作为人格事实的唯一来源 |
| A-009 | `SKILL.md` 技能包 | 程序记忆/能力资产 | 保留来源与版本，未来可由 Core 引用 |
| A-010 | 原始聊天 JSON/JSONL | 初始人生档案 | 原文只读保存，解析结果必须可追溯到原始消息 |

> 路径、版本、Commit、许可证、可访问性尚未核实的资产，登记为 `TBD`，不要编造。

## 4. 目标架构（实现时压成三层）

- **数据层**：Identity/Profile、Memory、Event、Relationship、Goal 等主体数据与持久化。
- **决策层**：理解请求、召回、上下文装配、状态更新、后台整理和任务决策。
- **接入层**：AstrBot / DSH / Web 等宿主适配器；模型与外部 Agent 通过统一 Provider/Gateway 接入。

七个概念域（Identity、Cognition、Memory、Emotion/Motivation、Runtime、Capability Gateway、Interaction）保留为领域词汇，不要求第一版全部独立成服务或复杂子系统。

## 5. 当前工程原则

- Core 不 import AstrBot、DSH、Copilot 等宿主/Agent SDK。
- Adapter 只做协议翻译、身份映射、生命周期接入，不承载人格或记忆业务规则。
- 模型可替换；模型输出是候选信息，不是事实或权限。
- 原始经历不可被摘要覆盖；派生记忆必须保留来源证据。
- 时间统一存 UTC；显示时由 Adapter 转换。
- 先保持现有 SQLite 与数据路径；存储实现通过 Port 隔离。
- 先完成可测试的进程内 Core，再评估 HTTP 与第二宿主。
- 任何生产数据迁移都必须先备份、做 dry-run、提供回滚路径。

## 6. 目录导航

- `docs/architecture/`：架构、边界、契约、数据与迁移规范。
- `docs/decisions/`：ADR 决策记录与历史决策原文（效力以日期和原文为准）。
- `docs/research/`：立项调研、外评评估与差距清单（历史材料，不作为现状依据）。
- `docs/deliveries/`：阶段交付、审计与验收记录。
- `docs/dispatch/`：派单与交接包（历史原文，路径以当时为准）。
- `docs/stages/`：各阶段计划与分工（`stage-2/` 已完成，`stage-3/STAGE3_PLAN.md` 为 Stage 3 项目书）。
- `docs/archive/`：过程性历史材料（外审原件、外审包、B 组产出、早期任务包），只作追溯，不视为当前实现。
- `docs/ops/`：运行侧运维笔记与公开前检查清单。
- `src/cyrene_mind/`：纯 Python Core 骨架。
- `docs/archive/tasks/`：前期可分发给 Agent 的任务包（已归档）。
- `tests/`：自动化测试。
- `PROJECT_STATUS.md`：当前阶段、已知事实、阻塞项。
- `AGENT_RULES.md`：所有 Agent 的统一规则。

## 7. 访问与来源标注

- 公开线：GitHub `Lichfa0405/cyrene-mind`、Gitee `lcf-ego/cyrene-mind`（历史已重置，无个人信息）。
- 私有内档（含完整历史）：GitHub `cyrene-mind-private`、Gitea `lichfa/cyrene-mind-private`、Gitee `Cyrene-Mind`。
- 外部 Agent 可读的是 GitHub 与 Gitee 两侧的公开仓库：`cyrene-mind`（Core）与 `cyrene-memory`（插件），均可无凭据克隆（2026-12-10 已复核）。私有内档需授权，未授权时请只引用公开仓。
- 报告结论时必须写明：读了哪个端、哪个提交。读不到就写 `TBD`，不要用 `docs/archive/08_外审包_v2/` 的旧快照冒充当前实现。
- 公开版已不含个人信息；原始历史与含个人信息的数据只留在私有内档（`cyrene-mind-private` 等），**不得**把内档改为公开。

## 8. 研究档案

`00`～`14` 号带编号文档是七天内的立项与研究档案：`00` 起点横评、`01` 现状差距、`02` 任务书、`03` 代码地图、`04` 运行参数、`05` 待决问题、`06` 地基分层、`07` 外审原件、`08` 外审包、`09`～`13` 各轮评估与立项清单、`14` 冲突清理记录。

- 可以按日期引用作为证据与背景。
- 不作为当前进度或现状的依据。
- 已被推翻的结论保留原文不改，由 `docs/research/14_文档冲突清理_20261201.md` 登记谁替代谁。
