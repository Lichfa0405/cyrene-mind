# Adapters

具体 Adapter 放在此处。第一批只允许建立契约与 Fake Adapter。

- `astrbot/`：后续承接现有插件生命周期与字段转换；不得复制记忆业务规则。
- `sqlite/`：后续封装现有 SQLite 数据库；先完成只读 schema audit。
- `providers/`：后续封装模型 API；密钥从环境/安全配置读取。
- `fake/`：测试用内存实现。

当前不要在这里直接连接生产数据库或启动网络服务。
