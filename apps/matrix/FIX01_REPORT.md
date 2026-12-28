# Matrix-02B-Fix01 整改报告（脱敏）

> 公开版只保留结论、占位符和合成示例。真实网络信息、历史暴露明细与真实验收报告保存在宿主本地。

## 1. 公开仓库脱敏

已处理当前工作树中的真实地址、域名、服务器目录、令牌路径、进程信息和真实统计/评测数据：

- README：改为示例路径 `/srv/cyrene-matrix/...`、示例域名 `matrix.example.invalid`、示例端口与显式 Host 白名单说明；移除真实局域网地址、部署域名和运维目录。
- ACCEPTANCE_02B.md：改为脱敏模板与合成统计（事件流 120、L0/L1/L2 4/3/8 等），不再包含真实 PID、生产路径、真实入口地址或生产统计。
- snapshot.js：原静态评测记录替换为明确标注的“示例验收记录（合成数据）”。
- tests/smoke.cjs：实时夹具与断言改用合成计数、合成时间、`127.0.0.1:18080` 等示例端点。
- backend/server.py：默认数据库/配置/部署文件路径改为相对占位默认值，移除真实部署域名和真实目录；真实部署参数由启动环境显式提供。
- Matrix 相关公开文件与 `eval/golden_set.json` 中的实际局域网地址已替换并通过扫描；未修改生产数据库，未重启 AstrBot。

历史提交未重写；已单独检查历史暴露范围，明细保存在宿主本地。若需彻底清除 Git 历史中的旧值，需后续单独授权后重写并同步清理远端缓存。

## 2. 网络与认证

### 当前暴露状态（过渡期）

- IPv4：Matrix 过渡期仍监听 `0.0.0.0:<PORT>` 以保留既有局域网入口；Caddy 监听 80/443。
- IPv6：Matrix 后端仅 IPv4，不监听 IPv6；Caddy 80/443 为宿主统一入口。
- 局域网：现有入口保留，不在公开仓库记录真实地址。
- 反向代理：现有 HTTP 反代保留；HTTPS 尚未切换，DNS/证书按运维记录处理。
- 未修改防火墙，未自行开放公网。

### 代码整改

- 移除对 `X-Forwarded-Proto` 的信任：`Secure` 仅由显式 `MATRIX_COOKIE_SECURE=1` 控制。
- 保留 `HttpOnly`、`SameSite=Strict` 会话 Cookie；HTTPS 部署时强制 `Secure`。
- 支持退出当前会话（`POST /matrix/auth/logout`）、退出全部会话（`POST /matrix/auth/logout-all`）。
- 支持令牌轮换：令牌文件原子替换后，下一次请求自动切换新令牌并撤销全部内存会话。
- 默认仅允许本机 Host；额外 Host 必须通过 `MATRIX_ALLOWED_HOSTS` 显式配置。
- HTTPS 部署方案见 `HTTPS_DEPLOYMENT.md`；先保留旧入口，验证 HTTPS 后再切换。

## 3. 主体隔离

- `pilot_projects_qq_canary.db` 的 `projects` 与 `state_versions` 不再做全表 `COUNT(*)`。
- 仅当显式提供 `pilot_owner_namespace`（或 `MATRIX_PILOT_OWNER_NAMESPACE`）且库结构可按 `owner_namespace` + `owner_account`、项目键与 `writer_binding_id` 核实归属时才统计。
- 缺少 namespace、缺少归属列、缺少绑定表或来源不可用时返回 `available: false`，`projects` / `state_versions` 为 `null`，不展示全局数字。
- 新增测试覆盖：跨 namespace、跨 account、跨主体 writer binding、缺少 namespace 授权、缺少 owner 配置时拒绝构造聚合器。
- Core 映射复核（已由 Fix02 修正）：与 Memory 宿主统一为 `settings.get("subject_id", "local")`，缺失默认 `local`，不再回落 `owner_user_id`；无效映射返回 unavailable。

## 4. 测试结果（本地执行）

- 后端 unittest：Fix01 时 9/9 通过；Fix02 后 10/10 通过。
- 前端 smoke：通过（合成夹具；实时视图、静态验收分区、筛选、搜索、弹窗、导出、过期错误态）。

## 5. 剩余风险

- 历史提交仍保留旧的地址/路径/统计/评测数据；未授权不重写历史。
- 过渡期 Matrix 仍监听 `0.0.0.0:<PORT>`，HTTPS 切换完成前局域网 HTTP Cookie 不能强制 `Secure`。
- 当前生产配置未提供 `pilot_owner_namespace`，项目试点统计会按设计返回 unavailable；需运维确认授权映射后再启用。
- 令牌轮换依赖原子替换令牌文件；直接截断写入可能短暂出现无效内容（服务会忽略无效内容并保留旧令牌）。
- 会话存储于内存，进程重启会令全部会话失效；如需跨重启会话持久化需另行设计。
- 真实 HTTPS 证书、DNS、Caddy 切换与移动端人工目测仍待宿主侧完成；未执行合并。
- 仓库既有 base 中的 docs/tools 与旧 eval 产物含通用开发路径和历史评测样本；本次仅清理 Matrix 交付文件并替换 `eval/golden_set.json` 命中的实际局域网地址，如需全仓清理需另行确认范围。
