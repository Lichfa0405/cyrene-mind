# Migration Strategy — Strangler Pattern

## 原则

保留现有 Cyrene Memory 作为当前可运行系统。新 Core 先包住接口，不先替换内部实现。

## 阶段

### M0：资产审计
固定各仓库 Commit、License、Schema、运行版本和数据路径。完成只读盘点。

### M1：建立兼容 Facade
给现有记忆插件增加/抽出薄 Facade，使新 Application 可调用 `recall`、`record`、`profile`。Facade 不改变现有排序和数据库语义。

### M2：Shadow Mode
同一测试请求同时运行旧实现与新 Facade，比较召回结果、延迟、错误和来源证据，不把新结果返回给生产用户。

### M3：单项切换
只有通过固定基准题、数据一致性和回滚演练后，逐项切换。每项都保留 feature flag。

### M4：第二宿主
接入 DSH 或其他宿主，验证只需新增 Adapter，不改 Core。

### M5：服务化评估
出现第二消费者、跨进程共享或独立生命周期需求时，才增加本地 HTTP/服务。不得为了“架构完整”提前拆服务。

## 禁止事项

- 不在未备份情况下直接改生产库。
- 不把旧数据库和 livingmemory 数据库直接合并。
- 不把历史快照当作最新代码。
- 不做一次性大爆炸迁移。
