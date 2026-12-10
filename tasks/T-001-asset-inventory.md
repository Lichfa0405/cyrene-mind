# T-001 — Asset Inventory

类型：只读审计  
建议负责人：Copilot  
允许修改：仅 `reports/asset-inventory/`  
禁止：修改源码、数据库、子模块、生产环境

## 目标
建立完整资产登记表：自研仓库、第三方仓库、数据库、原始对话、配置、技能包、测试集。

## 每项资产输出
- 名称 / 类型 / 本地路径；
- Git remote / branch / commit；
- License / 来源；
- 运行状态与消费者；
- 依赖关系；
- 是否包含敏感数据；
- 建议：保留、复用、只读参考、归档或待决策。

## 验收
- 不臆造缺失信息，未知写 TBD；
- 不读取或输出密钥与原始隐私内容；
- 生成 `asset_inventory.csv` 与 `asset_inventory.md`；
- 标明当前子模块与历史快照差异。
