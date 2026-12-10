# T-007 — AstrBot Thin Adapter

类型：宿主适配  
依赖：T-005、T-006 Accepted  
允许修改：`src/cyrene_mind/adapters/astrbot/` 与适配器测试  
禁止：修改旧插件核心逻辑、生产人设、数据库 Schema、req.contexts

## 目标
把 AstrBot 输入转换成 Core 标准对象，并将 Core 结果翻译回宿主接口。先 shadow mode，不改变用户实际收到的回复。

## 验收
- Core 不 import AstrBot；
- Adapter 不包含召回排序/人格判断；
- 保留旧插件回退路径；
- 日志可关联 request_id；
- 不修改原始消息历史。
