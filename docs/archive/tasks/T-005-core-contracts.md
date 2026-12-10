# T-005 — Core Contracts

类型：公共接口实现  
负责人：Contract Owner 指定的一名 Agent  
依赖：T-001 至 T-004 的初步报告  
允许修改：`src/cyrene_mind/domain/`、`src/cyrene_mind/application/ports.py`、相关测试  
禁止：修改 Adapter、数据库 Schema、生产插件

## 目标
冻结第一版 DTO 与 Ports：Subject、SourceRef、Event、MemoryRecord、ProfileSnapshot、RecallQuery/Hit、MemoryRepository、EventRepository、PolicyEngine。

## 验收
- 无宿主 SDK；
- 时间 UTC；
- 记忆召回包含证据；
- 写入具备幂等语义；
- 契约测试覆盖成功、冲突、无结果、无效输入；
- Owner 审核 ADR 后才可标记 Accepted。
