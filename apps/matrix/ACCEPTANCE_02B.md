# Matrix-02B 实机验收报告

- 时间：2026-12-28（CST）；分支 `agent/cyrene/matrix-02b`；提交 `6c20c73`（代码提交 `0ae627a` 基础上的文档更新）
- 服务：`127.0.0.1:18766`，PID `1877536`；令牌文件 `/root/matrix-02b-20261228/runtime/matrix.token`，权限 0600，重启复用不轮换
- 健康接口：HTTP 200，`ok=True`，`degraded=False`

## 认证加固（本次修复）
- 无认证 `GET /` → HTTP 200，仅返回独立不透明登录页；页面不含 `matrix.js`、`snapshot.js` 或“昔涟的真实运行现场”等应用内容。
- 无认证 `GET /matrix.js` → 401；`GET /snapshot.js` → 401；`GET /matrix/api/overview` → 401。
- 错误令牌登录 → 401；正确令牌登录 → 303 并设置 `HttpOnly; SameSite=Strict` 会话 Cookie（30 天）。
- 带 Cookie 访问 `/`、`/matrix.js`、`/matrix/api/overview` → 200；退出登录后旧 Cookie 访问 API → 401（服务端会话已撤销）。
- 前端 JS 不含令牌；API 响应不含正文、令牌、密钥或路径。
- 固定令牌说明：`MATRIX_ACCESS_TOKEN` 可覆盖；否则复用令牌文件已有值，重启不改变。

## 真实统计一致性（验收时实时读取）
- 事件流：15663（实时增长中）
- L0 / L1 / L2：76 / 53 / 311，层合计：440；关系状态 1
- 原始日志：70；自动事实：2193；授权主体关联向量：4661
- 任务：active 24 / paused 8 / done 251，总计 283
- 反思批次：177，模式 `thinker_review`，状态 {"committed": 177}；归档批次：129
- Core 记忆：268 / 事件：4925（精确匹配授权主体，非授权主体事件未计入）
- 确认承诺：0；德谬歌档案：0（任务 0，尝试 0）
- 独立只读 SQL 比对通过；重复刷新 3 次前后数据库 SHA-256 一致，确认无写入。

## 生产影响
- Memory standalone 8765 与 AstrBot 进程保持 up；未修改生产配置、未启用 R2.4、未改 thinker_review。
- Caddy 已添加 `cyrene-mind.ego093.cn` 与局域网 IP `192.168.31.79` 的 80 端口反代并 reload，原配置已备份；Matrix 改为监听 `0.0.0.0:18766`，局域网 `http://192.168.31.79/`、`http://192.168.31.79:18766/` 均已实测返回登录页并可完成 Cookie 登录/API 访问。未修改防火墙或自启；域名仍需补 DNS AAAA 记录。

## 页面截图与限制
- 已生成 `screenshots/matrix02b_home.png`、`screenshots/matrix02b_memory.png`（实时数据，桌面 1440px）及 `screenshots/matrix02b_login.png`（不透明登录页）。
- 移动端真实布局仍待人工目测；环境未配置自动化浏览器移动视口测试。

## Draft PR
- https://github.com/Lichfa0405/cyrene-mind/pull/28 （base `agent/gpt/matrix-01`，draft，未合并）
