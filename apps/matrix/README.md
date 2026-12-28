# Cyrene Matrix 02B

独立的只读矩阵宿主：Python 标准库 HTTP 服务同源提供前端页面与 `/matrix/api/*` 聚合接口。它不依赖 AstrBot 页面、不复用生产 bridge token、不将令牌写入前端，也不提供正文、记忆明细、任务执行、编辑、删除或写回。

## 认证模型（2026-12-28 加固）

- 未登录时访问 `/` 只返回独立登录页；`/matrix.js`、`/snapshot.js` 等应用资源和 `/matrix/api/*` 全部拒绝（401），不会下发前端应用或任何生产数据。遮挡页是不透明独立文档，不是半透明层。
- 登录成功后由服务端签发随机会话 Cookie：`HttpOnly`、`SameSite=Strict`、30 天有效；浏览器前端不接触令牌。退出登录会立即撤销服务端会话。
- 访问令牌固定：优先读取 `MATRIX_ACCESS_TOKEN`；否则复用 `MATRIX_TOKEN_FILE` 中已有的令牌（0600），仅在文件缺失时生成一次，重启不轮换。
- API 同时接受 `Authorization: Bearer <token>` 供脚本调用。默认允许 Host：`127.0.0.1:<port>`、`localhost:<port>`、`cyrene-mind.ego093.cn`（及 80/443）。

## 启动 / 停止

```sh
cd /root/matrix-02a-20261228/mind
MATRIX_TOKEN_FILE=/root/matrix-02b-20261228/runtime/matrix.token \
MATRIX_ALLOWED_HOSTS=127.0.0.1:18766,localhost:18766,192.168.31.79:18766,192.168.31.79,cyrene-mind.ego093.cn \
MATRIX_BUILD_COMMIT=$(git rev-parse --short HEAD) \
python3 apps/matrix/backend/server.py \
  --host 0.0.0.0 --port 18766 \
  --db-dir /root/cyrene-prod/data \
  --prod-config /root/cyrene-prod/app/cyrene.prod.json \
  --deploy-commit-file /root/cyrene-prod/app/DEPLOYED_COMMIT.txt
```

停止使用 `Ctrl+C` 或向进程发送 `SIGTERM`；只影响 Matrix 自身。未注册正式自启，未修改防火墙。当前试看 PID 记录在 `/root/matrix-02b-20261228/runtime/matrix.pid`。

## 接口

| 接口 | 内容 |
| --- | --- |
| `GET /matrix/api/overview` | 总览：记忆资产、任务、反思与归档、Core、承诺、德谬歌档案、运行状态 |
| `GET /matrix/api/memory` | L0/L1/L2、关系状态、事件流、原始日志、自动事实、授权向量数量与最近更新时间 |
| `GET /matrix/api/tasks/summary` | 任务 active/paused/done 分布与可选项目试点统计 |
| `GET /matrix/api/reflection/summary` | 反思批次、`thinker_review` 模式、归档批次 |
| `GET /matrix/api/runtime` | Matrix、Memory 独立宿主、AstrBot 进程探测及数据源可读性 |
| `GET /matrix/api/health` | 只读连接与数据源健康状态；关键数据源失败返回 503 |

所有接口只返回固定聚合字段；不接受 SQL、路径或查询参数。使用 `mode=ro`、`PRAGMA query_only=ON` 的独立连接。主体口径：`owner_user_id` 精确匹配；Core 使用 `subject_id`，缺省为 `owner_user_id`，非授权主体事件不计入；向量仅统计能通过记录关联到授权主体的行；`layers_total = l0 + l1 + l2`，不叠加事件流/日志/自动事实。

## 前端数据状态

- 实时数据来自只读聚合接口，支持右上角手动刷新与 60 秒自动刷新。
- 验收记录来自 `snapshot.js`（R2.5-03A 静态记录），与实时区域严格区分；生产模式禁用合成数据回退。
- 接口失败时保留上次成功数据并标记“数据过期”，无数据时显示“数据异常/未登录”；不回退到示例数值。

## 局域网 / 反代子域（已配置）

Matrix 已监听 `0.0.0.0:18766`（仅 IPv4），并允许 Host `192.168.31.79` / `192.168.31.79:18766` 与 `cyrene-mind.ego093.cn`。局域网可直接访问 `http://192.168.31.79/`（Caddy 80）或 `http://192.168.31.79:18766/`。

Caddy 已添加 `cyrene-mind.ego093.cn`（80 端口）和 `192.168.31.79`（80 端口）两个反代 site，配置已校验并 reload，原 Caddyfile 备份为 `/etc/caddy/Caddyfile.bak-matrix02b-*`。`cyrene-mind.ego093.cn` 目前仍缺少 DNS 记录；添加 `cyrene-mind` 的 AAAA 记录（与 `astrbot.ego093.cn` 相同）后域名即可解析。已写入的配置段为：

```caddy
http://cyrene-mind.ego093.cn {
    reverse_proxy 127.0.0.1:18766
    encode gzip
    log {
        output file /var/log/caddy/cyrene-mind-access.log
        format console
    }
}
```

本次仅修改 Caddy 配置并 reload；未修改防火墙或自启。DNS 记录需在域名解析服务商处补上。当前结论：局域网 IP 入口已验收可用；`cyrene-mind.ego093.cn` 等 DNS 刷新后再验证。

## 检查

```sh
python3 -m unittest discover -s apps/matrix/tests -p 'test_*.py'
cd apps/matrix && node tests/smoke.cjs
```

后端测试验证主体隔离、无写入、服务端登录页/Cookie/退出、Host 拒绝、降级和无正文；前端 smoke 验证实时视图、静态验收分区、异常过期状态、筛选/搜索/弹窗/导出。已用 Google Chrome headless 截取实时首页/记忆页，并截取不透明登录页；移动端布局仍待人工目测。

## 回滚

停止 Matrix 进程即可；撤销分支或 Draft PR 不影响生产数据库与服务。若要回滚网络入口，移除 `/etc/caddy/Caddyfile` 中 Matrix-02B 新增的 `cyrene-mind.ego093.cn` 与 `192.168.31.79` 两个 site 并 reload Caddy；原配置备份为 `/etc/caddy/Caddyfile.bak-matrix02b-*`。
