这样一说，我觉得你的思路比单纯购买 Codex 或 Claude 订阅更适合当前情况。**你要搭建的其实不是一个“AI 编程助手”，而是一支由多个 AI Agent 组成的分布式开发团队。**

而且你的约束很明确：

1. **网络优先**：不能把整个开发流程押在访问不稳定、需要特殊网络条件的服务上。

2. **成本第二**：优先消耗 Copilot、WorkBuddy、Trae 等已有免费额度，再用 DeepSeek Flash 承担大批量任务。

3. **代码集中管理**：本地仓库是唯一可信的项目源，所有参考仓库、现有代码、文档都纳入统一清单。

4. **并行开发**：不同 Agent 负责不同模块，而不是多个 Agent 同时修改同一批文件。

5. **可替换性**：某个平台额度耗尽、服务不可用，就把任务转给其他 Agent，不影响整个项目。

我建议把这个项目组织成一个小型的 **Cyrene AI Development Team**。先不急着部署复杂的 Agent 自动调度平台，先把仓库、任务协议、代码隔离和模型接入做好。

## **一、先调整我的推荐：不再把 Codex 或 Claude 当主力**

你已经有一套很有价值的资源池：

- **Copilot**：已有额度，适合代码理解、局部修改、代码审查。

- **WorkBuddy**：已有免费额度，适合独立承担开发任务。

- **Trae**：已有免费额度，可以作为另一条独立开发通道。

- **DeepSeek Flash**：你最稳定、最熟悉、已经有大量使用经验的 API 主力。

- **Codex / Claude**：保留为可选的高难度专家，不作为日常开发的必要依赖。

我尤其不建议为了统一管理这些工具，就强行把它们全部接入一个 Agent 框架。各个平台的登录体系、模型额度和网络环境不同，统一接入反而可能增加维护成本。

DeepSeek 官方 API 支持 OpenAI 和 Anthropic 两种格式，能够接入不少现有开发工具；当前官方文档列出的 Flash 和 Pro 也都支持工具调用。

DeepSeek API Docs+1

**因此，我建议采用：一个统一项目仓库、一个统一任务管理系统、多个独立 Agent 客户端。**

## **二、你的本地仓库应该怎么组织？**

我建议不要简单地把所有代码复制到一个巨大的 Python 项目目录里，而是建立一个 Cyrene 开发工作区。

例如：

```
Cyrene-Workspace/
│
├── 00_PROJECT_CONTROL/
│   ├── PROJECT_INDEX.md
│   ├── PROJECT_STATUS.md
│   ├── ARCHITECTURE.md
│   ├── ROADMAP.md
│   ├── AGENT_RULES.md
│   └── DECISIONS.md
│
├── 01_REQUIREMENTS/
│   ├── original_requirements/
│   ├── architecture_design/
│   └── reviews/
│
├── 02_FIRST_PARTY/
│   ├── cyrene-memory/
│   ├── cyrene-mind/
│   ├── agent-link/
│   └── other-projects/
│
├── 03_UPSTREAM/
│   ├── langgraph/
│   ├── mem0/
│   ├── letta/
│   ├── graphiti/
│   └── other-repositories/
│
├── 04_SHARED/
│   ├── schemas/
│   ├── protocols/
│   ├── interfaces/
│   └── test-data/
│
├── 05_TASKS/
│   ├── backlog/
│   ├── ready/
│   ├── assigned/
│   ├── review/
│   └── completed/
│
├── 06_AGENT_REPORTS/
│   ├── copilot/
│   ├── workbuddy/
│   ├── trae/
│   └── deepseek/
│
└── 07_RELEASES/
```

这里有一个重要区别：

- `02_FIRST_PARTY`：你自己开发的代码，作为正式工程资产管理。

- `03_UPSTREAM`：别人开发的开源仓库，作为只读参考或固定版本依赖。

- `04_SHARED`：所有 Agent 都需要遵守的接口和数据契约。

第三方仓库建议优先使用 Git Submodule、独立 Clone 或固定 Commit 的镜像，不要直接把所有项目复制粘贴进自己的代码目录。要记录许可证、原始仓库地址、版本和修改情况。

这样未来某个 Agent 提出要借鉴 Mem0 的某个模块时，我们可以准确追溯到它的原始实现，而不会把别人的代码和 Cyrene 自己的实现混在一起。

## **三、项目清单：这是整个方案最重要的部分**

你说的“列一个项目清单”，我建议不要只做一个项目名称列表，而是做一个可以供 Agent 直接读取的**项目资产注册表**。

例如：

| 项目            | 类型  | 当前状态   | 优先级 | 处理策略       |
| ------------- | --- | ------ | --- | ---------- |
| Cyrene Memory | 自研  | 第五层重构中 | P0  | 先审计，保留已有成果 |
| Agent-Link    | 自研  | 已有基础实现 | P0  | 评估接口和执行能力  |
| LangGraph     | 开源  | 待评估    | P1  | 研究状态持久化    |
| Mem0          | 开源  | 待评估    | P1  | 研究记忆提取     |
| Letta         | 开源  | 待评估    | P1  | 研究记忆分层与巩固  |
| Graphiti      | 开源  | 待评估    | P2  | 研究时序关系记忆   |

每个项目再配一份标准元数据：

```
project_id: cyrene-memory
name: Cyrene Memory
type: first_party
repository: ./02_FIRST_PARTY/cyrene-memory

status: active
priority: P0

description: >
  Cyrene 的长期记忆系统。

capabilities:
  - episodic_memory
  - semantic_memory
  - memory_retrieval
  - memory_consolidation

dependencies: []

upstream: null

agent_policy:
  allow_read: true
  allow_write: true
  allowed_paths:
    - src/
    - tests/
  protected_paths:
    - migrations/
    - production_config/

tests:
  command: pytest
```

第三方项目则额外记录：

- 原始 Git 地址。

- License。

- 当前固定 Commit。

- 值得借鉴的功能。

- 不建议直接引入的部分。

- 是否允许修改、是否需要 Fork。

### **我建议额外建立一个 PROJECT_INDEX.md**

它是所有 Agent 的项目入口。

每次 Agent 开始任务时，先读取：

1. 项目总目标。

2. 当前架构。

3. 相关项目的职责。

4. 当前进度。

5. 自己负责的任务。

6. 不能修改的边界。

**不要让每个 Agent 每次都阅读所有仓库。** 只提供与任务相关的代码和文档，否则你会把免费额度和 DeepSeek Token 浪费在重复理解项目上。

## **四、多 Agent 怎么分配？**

我建议先启动 4～5 个 Agent，而不是一开始就开十几个。

## **Cyrene AI 开发团队**

**总负责人：你 + ChatGPT**

架构决策、任务拆分、跨模块协调、方案评审、最终验收

**Agent A**

Copilot

架构与代码审计

梳理现有项目、接口、技术债、依赖关系

**Agent B**

WorkBuddy

独立模块开发

按任务书开发隔离模块、补充测试

**Agent C**

Trae

研究与实现

开源项目调研、接口适配、独立实现

**Agent D**

DeepSeek Flash

高频执行

批量编码、数据迁移、测试、文档

**Agent E：独立质量审查**

使用剩余免费额度的模型轮换

审查其他 Agent 的代码，不负责同一模块的实现。优先找逻辑错误、接口不兼容、测试缺失和安全问题。

这几个 Agent 不需要全部同时工作。

比如：

- 第一阶段：Copilot 审计、Trae 调研、DeepSeek 整理数据。

- 第二阶段：WorkBuddy 和 DeepSeek 并行开发两个独立模块。

- 第三阶段：Copilot 审查，另一个模型复核。

- 第四阶段：你批准集成。

这样可以让免费额度分散到整个开发周期，而不是一两天就全部消耗完。

## **五、用什么方式管理多个 Agent？**

这里我反而建议引入一个工具：OpenCode。

[OpenCode 官网](https://opencode.ai/?utm_source=chatgpt.com) · [GitHub 仓库](https://github.com/anomalyco/opencode?utm_source=chatgpt.com)

但它不需要取代 Copilot、WorkBuddy 和 Trae。

它可以作为你的 DeepSeek 终端开发入口：

- 配置 DeepSeek API。

- 使用不同 Agent 配置。

- 为不同任务创建独立会话。

- 通过 Git Worktree 隔离工作区。

- 读取 `AGENTS.md` 和项目级配置。

- 支持独立的只读探索 Agent 和代码修改 Agent。

官方文档已经提供了 Subagent、权限控制、独立 Worktree 和引用其他仓库的配置方式。

OpenCode+1

**但注意：OpenCode 不能自动统一调度所有 GUI 产品的免费额度。** Copilot、WorkBuddy、Trae 仍然作为独立执行端，通过统一任务文件交接工作。

## **六、最关键的机制：统一任务协议**

所有 Agent 都必须按照同一种格式领取任务和交付成果。

例如：

**TASK-001：记忆检索模块优化**

示例任务

负责 Agent：WorkBuddy

**目标**

优化长期记忆检索模块，降低无关记忆召回率。

**允许修改**

- `memory/retrieval/`

- `tests/memory/retrieval/`

**禁止修改**

- 数据库 Schema

- Identity Core

- 公共接口定义

**交付要求**

- 完整代码。

- 单元测试。

- 修改文件清单。

- 性能对比。

- 未解决的问题。

- Git Commit。

**验收条件**

- 原有测试通过。

- 新测试通过。

- 不破坏现有数据格式。

- 不引入未经批准的新依赖。

  复制任务模板

每个 Agent 必须有自己的 Git 分支或 Worktree。

例如：

```
main
│
├── agent/copilot-audit
├── agent/workbuddy-memory
├── agent/trae-gateway
└── agent/deepseek-tests
```

绝对不要让多个 Agent 同时在同一个工作目录里修改代码。

即使它们各自能力很强，也可能互相覆盖修改、改变公共接口，甚至把尚未完成的代码当成正式实现。

## **七、网络问题应该怎么处理？**

我建议你建立一个简单的服务可用性表，而不是默认所有平台都能正常访问。

| 服务           | 网络策略         | 备用方式                 |
| ------------ | ------------ | -------------------- |
| DeepSeek API | 直接调用你现有的 API | 其他 API Provider      |
| Copilot      | 使用现有登录方式     | DeepSeek             |
| WorkBuddy    | 使用现有客户端      | Copilot / DeepSeek   |
| Trae         | 使用现有客户端      | WorkBuddy / DeepSeek |
| Codex        | 非必要时不依赖      | Copilot / DeepSeek   |
| Claude       | 非必要时不依赖      | Copilot / DeepSeek   |

这里有个现实问题：服务能登录，不代表 Agent 的所有功能都可用。模型调用、代码索引、终端执行、远程任务和 Git 推送可能经过不同的服务链路。

所以每个平台正式纳入团队之前，先做一次 10 分钟的接入测试：

- 能否正常登录？

- 能否打开本地项目？

- 能否读取多个文件？

- 能否完成一次跨文件修改？

- 能否执行本地测试？

- 能否使用独立分支？

- 能否稳定提交代码？

通过之后才分配正式任务。

还有，云端 Agent 通常会把所需代码内容发送给对应服务处理。你可以把仓库保留在本地，但仍然要检查各平台的数据处理政策；API 密钥、生产配置、个人聊天原始数据不要无差别开放给所有 Agent。

## **八、成本方面，我建议这样控制**

你目前最有价值的资源是 DeepSeek Flash 的低成本 API，以及各个产品已经拥有的免费额度。

DeepSeek 官方当前价格表：Flash 非高峰时段每百万 Token 缓存命中输入 \$0.003、未命中输入 \$0.15、输出 \$0.60；高峰价格翻倍。

DeepSeek API Docs

Copilot Free 官方列出每月 2000 次代码补全，同时聊天和 Agent 使用有额度限制；WorkBuddy 的官方免费方案页面列出 100 基础积分，但还有促销额度，促销政策可能变化。

GitHub+1

因此我会采用这个分配策略：

| 工作量类型       | 优先消耗             |
| ----------- | ---------------- |
| 高频代码补全      | Copilot          |
| 独立模块实现      | WorkBuddy / Trae |
| 大量代码阅读与普通修改 | DeepSeek Flash   |
| 批量测试和文档     | DeepSeek Flash   |
| 复杂架构判断      | 高质量模型的免费额度或按需付费  |
| 重要代码审查      | 独立模型，不让原作者自审     |

Trae 的具体免费额度我暂时不写死，因为不同版本、地区和活动可能不同，应该以你客户端实际显示为准。

## **九、我建议的实际实施顺序**

不要现在就让五个 Agent 开始写 Cyrene Mind。

先完成三个准备阶段：

1. **阶段 1：资产归档**

  收集你现有的全部自研代码、第三方仓库、任务书、设计文档、评审记录。

  输出：项目清单、仓库索引、许可证清单、当前状态。

2. **阶段 2：项目审计**

  让多个 Agent 独立分析不同仓库，整理模块能力、接口、依赖、技术债和可复用实现。

  输出：统一架构现状报告、项目差距清单。

3. **阶段 3：任务拆分与并行**

  确认模块边界和公共接口，再把任务分配给不同 Agent。

  输出：任务看板、分支、验收标准、集成计划。

## **我的最终判断**

你的方案完全可以实现，而且不需要先花钱购买 Codex 或 Claude 的高级订阅。

我更倾向于把它做成：

**本地 Git 仓库 + 项目资产注册表 + 统一任务协议 + 多个独立 AI 客户端 + Git Worktree + 自动化测试。**

这比一开始构建一个复杂的多 Agent 调度系统更容易落地，也更符合你当前的网络和成本条件。

**下一步，我建议先做一件具体的事：** 你把准备纳入 Cyrene 的仓库目录、现有项目列表和文档集中到工作区，我们先生成第一版 `PROJECT_INDEX.md`、`PROJECT_STATUS.md` 和 `AGENT_RULES.md`。之后这三份文件就是所有 Agent 的共同工作依据。
