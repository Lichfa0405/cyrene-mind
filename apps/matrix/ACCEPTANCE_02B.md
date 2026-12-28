# Matrix-02B 实机验收报告

- 时间：2026-12-28T20:48:11+08:00
- 分支：`agent/cyrene/matrix-02b`；提交：`0ae627a`（基于 `48bf1e2`）
- 服务：`127.0.0.1:18766`，PID `1874521`；令牌文件 `/root/matrix-02b-20261228/runtime/matrix.token`，权限 `0o600`（0600）
- 健康接口：HTTP 200，`ok=True`，`degraded=False`，数据源 `{"memory": "ok", "core": "ok", "thinker": "ok", "projects": "ok"}`

## 认证与隔离
- 无认证 `/matrix/api/overview` → HTTP 401
- 错误令牌 → HTTP 401
- 非允许 Host → HTTP 403
- `/matrix.js` 可读取且不包含访问令牌；API 响应不包含 `content`、令牌或正文。
- 重复刷新 3 次前后，`cyrene_memory.db`、`core.db`、`thinker.db` 的 SHA-256 完全一致，无数据库写入。
- 后端连接使用 `mode=ro` 与 `PRAGMA query_only=ON`。

## 真实统计一致性（API 与独立只读 SQL 校验）
- 事件流：15649
- L0 / L1 / L2：76 / 53 / 311，层合计：440
- 关系状态：1
- 原始日志：68
- 自动事实：2189
- 授权主体关联向量：4659
- 任务：active 23 / paused 8 / done 251，总计 282
- 反思批次：177，状态 {"committed": 177}，模式 `thinker_review`
- 归档批次：129
- Core 记忆：268；Core 事件：4925（精确匹配授权主体；非授权主体 4 条事件未计入）
- 确认承诺：0
- 德谬歌档案：0（任务 0，尝试 0）
- 项目试点：1 个项目，2 个状态版本
- 独立 SQL 比对结果：PASS（{"events": 15649, "l0": 76, "l1": 53, "l2": 311, "tasks_active": 23, "tasks_paused": 8, "tasks_done": 251, "reflection": 177, "archives": 129, "core_memories": 268, "core_events": 4925}）

## 生产影响
- Memory standalone 端口 127.0.0.1:8765：up
- AstrBot `run` 进程：up
- 未修改生产配置，未启用 R2.4 新入口，未改 `thinker_review`，未注册自启，未修改防火墙或反代。
- 停止 Matrix 仅影响 PID 1874521 自身。

## 访问方式与限制
- 本机试看：http://127.0.0.1:18766/ ，令牌见 `/root/matrix-02b-20261228/runtime/matrix.token`（0600），在页面认证弹层粘贴。
- 远程试看建议 SSH 端口转发：`ssh -L 18766:127.0.0.1:18766 <host>`；推荐反代子域 `cyrene-mind.ego093.cn` 后续由运维加 TLS/访问控制，并保留独立 Bearer 认证。
- 环境浏览器探测：['google-chrome', 'wkhtmltoimage']；因此真实浏览器页面布局、移动端与脱敏截图尚未完成，需人工目测。
- 静态验收记录与实时数据分离；接口失败不会回退合成数据。
- Draft PR：`{"created": true, "url": "https://github.com/Lichfa0405/cyrene-mind/pull/28", "number": 28, "base": "agent/gpt/matrix-01", "draft": true}`
