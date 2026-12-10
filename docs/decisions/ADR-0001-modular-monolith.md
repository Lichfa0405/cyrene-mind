# ADR-0001: First Release as a Modular Monolith

状态：Proposed baseline  
日期：2026-12-01

## Context
当前主要消费者是 AstrBot；现有记忆系统已经运行。独立服务会增加进程、端口、备份、升级和故障恢复复杂度。

## Decision
第一阶段采用纯 Python Core + Ports/Adapters，在现有宿主进程内运行。业务模块分层，存储访问通过接口隔离。

## Consequences
- 可以先验证核心边界与迁移路径。
- 将来拆进程时替换 Adapter，不应重写领域逻辑。
- 不提前引入 HTTP、Redis、PostgreSQL、图数据库或强制 Agent 编排框架。

## Revisit When
第二个独立消费者出现、必须跨进程共享状态，或宿主生命周期限制确实阻碍运行。
