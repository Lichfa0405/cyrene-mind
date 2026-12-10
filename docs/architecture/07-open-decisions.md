# Open Decisions

以下问题需要 Owner 拍板。Agent 可以给建议与证据，不得自行决定。

| ID | 决策 | 影响 | 建议决策前材料 |
|---|---|---|---|
| ADR-CAND-001 | 第二宿主先接 DSH 还是 Copilot | Adapter 验证顺序 | 两边协议/部署/网络能力对比 |
| ADR-CAND-002 | Core 进程内还是独立进程 | 生命周期与部署 | 先同进程，第二消费者出现后再评估 |
| ADR-CAND-003 | 对话原文真相源 | 历史追溯与导入 | AstrBot history 与 event_stream 完整性审计 |
| ADR-CAND-004 | cyrene_memory 与 livingmemory 数据关系 | 数据迁移风险 | 表结构、记录量、重复率、字段映射 |
| ADR-CAND-005 | 后台认知预算 | 长期成本 | 现有 Token Observer 采样与预算模拟 |
| ADR-CAND-006 | 人格字段可变边界 | 身份连续性 | Identity/Profile schema 评审 |
| ADR-CAND-007 | 原始聊天 JSONL schema | 历史导入 | 100 条脱敏样本剖析 |

每个决策采用 ADR：Context / Options / Decision / Consequences / Rollback。
