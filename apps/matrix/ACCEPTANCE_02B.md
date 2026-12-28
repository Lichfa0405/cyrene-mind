# Matrix-02B 验收摘要（脱敏模板）

> 本文件只保留脱敏结构、占位符与合成统计。真实验收报告保存在宿主本地，不进入公开仓库。

- 时间：`<DATE>`
- 分支：`agent/cyrene/matrix-02b`
- 服务监听：`127.0.0.1:<PORT>`（HTTPS 过渡完成后）；过渡期间按宿主运维记录保留现有入口
- 令牌文件：`<TOKEN_FILE>`（权限 0600，固定复用）
- 进程信息：`<PID>`（仅宿主本地可见）

## 认证与安全结论
- 未登录 `GET /` 只返回独立登录页；静态应用资源与 `/matrix/api/*` 均返回 401。
- 登录成功后设置 `HttpOnly; SameSite=Strict` 会话 Cookie，30 天有效；支持退出当前会话、退出全部会话、有效令牌轮换与紧急撤销哨兵（存在即撤销全部会话并阻断认证）。删除/不可读/无效令牌文件不会自动撤销既有会话，已在文档与测试中明确。
- HTTPS 下通过显式配置 `MATRIX_COOKIE_SECURE=1` 强制 `Secure`；不信任未经确认的代理请求头。
- 前端 JS 不含令牌；API 响应不含正文、密钥、令牌或路径；数据库使用只读连接，重复刷新无写入。
- 模块状态统一为 ok / not_configured / unavailable：未配置的可选模块不触发全局降级，已配置故障才触发降级，无业务记录时状态仍为 ok 且数量为 0；health 与 overview 状态一致；Core 与 Memory 宿主同规则：`subject = settings.get("subject_id", "local")`，缺失键默认 `local`，不回落 owner；空/null/非字符串时 Core 返回 unavailable。

## 合成统计示例（非生产数据）
- 事件流：120；L0 / L1 / L2：4 / 3 / 8（合计 15）；关系状态 1
- 原始日志：10；自动事实：20；授权主体关联向量：30
- 任务：active 2 / paused 1 / done 5（总 8）
- 反思批次：6（模式 `example_review`）；归档批次：3
- Core 记忆：7 / 事件：11（仅授权主体）
- 确认承诺：0；德谬歌档案：0
- 项目试点：`available: false`（未提供授权 namespace 时返回 `projects: null` / `state_versions: null`）

## 入口与部署状态
- 过渡期现有入口保留，待 HTTPS 方案验证完成后再切换；不在公开仓库记录真实地址、域名或服务器目录。
- HTTPS 部署方案：见 `HTTPS_DEPLOYMENT.md`（Caddy 统一入口、Matrix 收回本机监听、显式 Secure Cookie、令牌轮换）。
- 未修改生产数据库、未重启 AstrBot、未自行开放公网或修改防火墙。

## 检查结果
- 后端 unittest：11 项通过（本地执行）。
- 前端 smoke：通过（使用合成夹具）。
- 真实局域网/HTTPS 联调结果与截图保存在宿主本地验收记录中。

## Draft PR
- 分支 `agent/cyrene/matrix-02b`，Draft PR #28（未合并）。
