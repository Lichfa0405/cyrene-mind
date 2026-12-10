# Runtime Lifecycle

## 1. 第一版生命周期

1. Host Adapter 收到消息/事件。
2. Adapter 做主体映射和字段翻译。
3. Application 创建统一 Request Context。
4. Decision Layer 执行必要的召回与上下文装配。
5. Model Provider 只返回候选文本/结构化结果。
6. Policy Engine 校验拟议写入或动作。
7. Repository 保存被批准的事件/记忆。
8. Observer 记录延迟、Token、召回证据和错误。

## 2. 快速路径与完整路径

- 快速路径：普通聊天、轻量召回、只读身份状态。
- 完整路径：复杂问题、多跳检索、规划、反思、人格变更提案。
- 不要求每条消息运行完整认知循环。

## 3. 后台任务

默认关闭所有后台 LLM 任务，直到预算与调度实现完成。未来任务必须具备：
- 每日调用次数与 Token 上限；
- 并发上限；
- 超时、重试上限、熔断；
- 可暂停、可关闭；
- 任务审计和结果来源；
- 不得无休止循环或自动扩大预算。

## 4. 不采用框架锁定

第一版不把 LangGraph/CrewAI 等作为 Core 的必要依赖。若后续引入编排框架，只能放在 Runtime Adapter 层，领域模型与 Ports 不得依赖它。
