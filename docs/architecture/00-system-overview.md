# Cyrene Mind — System Overview

当前开发入口见[双仓职责](../decisions/ADR-0003-repository-ownership.md)与[工程架构](../engineering/architecture-v0.1.md)。

状态：Draft for implementation baseline  
目标：建立可替换模型、宿主与执行 Agent 的长期身份/记忆/认知内核。

## 1. 非目标

- 第一阶段不是通用 Agent 平台。
- 第一阶段不重写现有 Cyrene Memory。
- 第一阶段不要求七个概念层分别部署。
- 第一阶段不引入微服务、图数据库或第二套向量库。
- 第一阶段不允许模型自行取得外部执行权限。

## 2. 实现视图：三层

### Data Layer
持有身份资料、人格状态、记忆、事件、关系、目标及其来源证据。原始事件只追加，派生状态可版本化。

### Decision Layer
负责读取请求、召回候选、上下文装配、写入提案、状态转换、后台任务调度。模型只是可替换的推理 Provider。

### Integration Layer
负责宿主事件转换、用户/会话身份映射、模型和 Agent Provider 连接。不得承载身份或记忆业务规则。

## 3. 领域视图：七个概念域

Identity & Self、Cognition、Memory、Emotion & Motivation、Runtime、Capability Gateway、Interaction。它们是职责词汇，不代表第一版要拆七个服务。

## 4. 关键流程

输入事件 → 标准化 → 识别主体与来源 → 召回相关记忆 → 形成上下文包 → 调用模型 Provider → 解析候选结果 → 策略校验 → 记录观察/提案 → 反思与巩固。

简单聊天可以走短路径；复杂任务才启动完整推理。第一阶段先实现可测的记忆与身份读取闭环。

## 5. 部署演进

阶段一：Core 作为纯 Python 包，嵌入现有 AstrBot 插件进程。  
阶段二：增加第二 Host Adapter，验证宿主无关性。  
阶段三：只有在多消费者、跨进程共享或独立生命周期确有需要时，才增加本地 HTTP 服务。

## 6. 关键质量属性

可追溯、可恢复、可测试、低调用成本、可替换、最小权限、数据可迁移。
