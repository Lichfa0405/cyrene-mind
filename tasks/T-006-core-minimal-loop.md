# T-006 — Core Minimal Loop

类型：核心用例实现  
依赖：T-005 Accepted  
允许修改：`src/cyrene_mind/application/`、`tests/`  
禁止：修改领域公共 DTO、Adapter、生产数据库

## 目标
用 Fake Repository 跑通：
1. append event + save derived memory；
2. recall returns evidence-bearing hits；
3. get profile returns versioned snapshot。

## 验收
- 可重复执行；
- 幂等键有效；
- 失败显式返回；
- pytest 全通过；
- 不调用真实模型、不访问网络。
