# Matrix-02B 实机验收报告（当前结论）

- 时间：2026-12-28（CST）；分支 `agent/cyrene/matrix-02b`
- 代码提交：`426d93e`（最新功能修复）；文档结论随本报告提交
- 服务：监听 `0.0.0.0:18766`，PID `1881251`；令牌文件 `/root/matrix-02b-20261228/runtime/matrix.token`，权限 0600，固定复用不轮换
- 健康接口：HTTP 200，`ok=True`，`degraded=False`，数据源 `{"memory": "ok", "core": "ok", "thinker": "ok", "projects": "ok"}`

## 当前可用入口
- 局域网已验收：`http://192.168.31.79/`（Caddy 80）与 `http://192.168.31.79:18766/`（Matrix 直连）；实测登录页 200、登录 303 设置 Cookie、应用 200、概览 API 200。
- 域名：`cyrene-mind.ego093.cn` 的 Caddy site 已配置并 reload，但目前没有 DNS 解析（`getent` 无结果）；待 DNS 刷新后再验证。Caddy 原配置已备份为 `/etc/caddy/Caddyfile.bak-matrix02b-*`。
- 未修改防火墙或正式自启。

## 认证与安全结论
- 未登录 `GET /` 只返回独立不透明登录页；`/matrix.js`、`/snapshot.js` 与 `/matrix/api/*` 均返回 401，不再泄露前端应用或第一页数据。
- 登录成功后使用服务端随机会话 Cookie：`HttpOnly; SameSite=Strict`，30 天有效；退出登录立即撤销。固定令牌由 `MATRIX_ACCESS_TOKEN` 或已有 0600 令牌文件提供，重启不轮换。
- 浏览器兼容修复：
  - 修复 `Referrer-Policy: no-referrer` 导致 `Origin: null` 登录被误判的问题；
  - 登录 POST 先读取请求体，避免残留 `token=...` 被当作下一个请求方法而报 501；
  - 放行 `Origin: null` 且无 `Sec-Fetch-Site` 的局域网 HTTP 浏览器请求，仍拒绝明确跨站请求；被拒请求会记录脱敏诊断。
- 前端 JS 不含令牌；API 响应不含正文、密钥、令牌或路径；使用 `mode=ro` + `PRAGMA query_only=ON`；重复刷新后数据库哈希一致，无写入。

## 验收时实时统计（随生产增长变化）
- 事件流：15683；L0/L1/L2：76/53/311（合计 440）；关系状态 1
- 原始日志：78；自动事实：2199；授权主体关联向量：4669
- 任务：active 24 / paused 8 / done 251（总 283）
- 反思批次：177（模式 `thinker_review`）；归档批次：129
- Core 记忆：268 / 事件：4925（精确匹配授权主体；非授权主体事件不计入）
- 确认承诺：0；德谬歌档案：0（任务 0，尝试 0）

## 生产影响与交付
- Memory standalone 8765 与 AstrBot 进程保持运行；未改生产配置、未启用 R2.4、未改 thinker_review。
- 测试：后端 unittest 4/4 通过；前端 smoke 通过；实机局域网 Cookie 登录/API 验收通过。
- 截图与边界：`screenshots/matrix02b_home.png`、`screenshots/matrix02b_memory.png`、`screenshots/matrix02b_login.png`；桌面 1440px 已验证，移动端布局待人工目测。
- Draft PR：https://github.com/Lichfa0405/cyrene-mind/pull/28 （base `agent/gpt/matrix-01`，draft，未合并）
