# T-003 — LivingMemory Read-only Audit

类型：只读数据库结构审计  
建议负责人：WorkBuddy  
允许修改：仅 `reports/livingmemory-audit/`  
禁止：任何 INSERT/UPDATE/DELETE/DDL；不得导出敏感原文

## 目标
分析 livingmemory.db 的表、索引、记录数量、关系结构、FTS 能力、profile history 与现有 cyrene_memory 的重叠。

## 输出
1. Schema 清单；
2. 记录数量与索引；
3. 字段语义映射候选；
4. 与现有库的重复/互补关系；
5. 合并、择一、只读兼容三种方案的成本和风险。

未知字段语义标记为待确认，不按表名推断业务含义。
