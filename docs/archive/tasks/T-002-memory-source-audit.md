# T-002 — Memory Source Audit

类型：只读源码审计  
建议负责人：Copilot 或 WorkBuddy  
允许修改：仅 `reports/memory-audit/`  
禁止：修改 `cyrene-memory/`、生产数据库、运行插件

## 目标
以本地当前子模块 HEAD 为准，核实：
- 当前文件树、Commit、版本；
- 与 `docs/archive/08_外审包_v2/cyrene-memory` 快照的差异；
- 当前数据库 Schema 与代码迁移是否一致；
- recall / record / profile 的真实入口；
- 可作为 Legacy Adapter 的最小调用边界。

## 验收
输出代码地图、差异清单、调用链、风险点和最小兼容接口建议。所有结论附文件路径/函数名/行号。
