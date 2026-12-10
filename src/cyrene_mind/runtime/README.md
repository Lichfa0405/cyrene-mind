# Runtime

第一版只提供进程内服务装配和配置边界。暂不引入 LangGraph/CrewAI 等框架作为强依赖。

未来可插拔：
- Context assembly
- Model routing
- Background scheduler
- Event bus
- Agent Gateway

后台任务默认关闭，预算、并发、超时、重试与审计未完成前不得启用 LLM 循环。
