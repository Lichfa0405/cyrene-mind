# Matrix HTTPS 部署方案（待验证后切换）

目标：以 Caddy 作为统一 HTTPS 入口，Matrix 后端收回本机监听，Cookie 显式强制 `Secure`，同时保留会话失效、注销和令牌轮换能力。切换前不改变现有可用入口，不自行开放公网或修改防火墙。

## 目标拓扑

```text
浏览器 --HTTPS--> Caddy（TLS 终止） --HTTP--> Matrix 127.0.0.1:<PORT>
```

- Caddy 负责证书与 HTTPS 入口；域名使用示例 `matrix.example.invalid`。
- Matrix 仅监听 `127.0.0.1:<PORT>`，不再对局域网或公网直接监听。
- 只接受 Caddy 转发的、Host 在 `MATRIX_ALLOWED_HOSTS` 白名单内的请求；不根据 `X-Forwarded-Proto` 推断安全性。

## 参考配置（占位符）

```caddy
https://matrix.example.invalid {
    reverse_proxy 127.0.0.1:8766
    encode gzip
}
```

Matrix 启动示例：

```sh
MATRIX_COOKIE_SECURE=1 \
MATRIX_ALLOWED_HOSTS=127.0.0.1:8766,localhost:8766,matrix.example.invalid \
MATRIX_PILOT_OWNER_NAMESPACE=<authorized-namespace> \
python3 apps/matrix/backend/server.py \
  --host 127.0.0.1 --port 8766 \
  --db-dir /srv/cyrene-matrix/data \
  --prod-config /srv/cyrene-matrix/config/cyrene.prod.json \
  --deploy-commit-file /srv/cyrene-matrix/runtime/DEPLOYED_COMMIT.txt
```

## 切换步骤（验证后执行）

1. 在宿主本地备份现有 Caddy 配置；保留当前入口不变。
2. 先以 `127.0.0.1:<PORT>` 启动新 Matrix 实例（显式 `MATRIX_COOKIE_SECURE=1`），确认本机健康接口可用。
3. 在 Caddy 添加 HTTPS site 并校验配置、reload；DNS 证书准备完成后再对外使用。
4. 通过 HTTPS 入口验证：未登录只返回登录页；登录 Cookie 含 `HttpOnly; SameSite=Strict; Secure`；退出当前会话、退出全部会话、令牌轮换均生效；跨站 Origin 被拒绝。
5. 验证通过后再移除旧的局域网直连入口，并确认不再有 `0.0.0.0:<PORT>` 监听。
6. 若验证失败，回滚 Caddy 配置并恢复旧入口，不修改防火墙规则。

## 令牌轮换与会话失效

- 原子替换 `MATRIX_TOKEN_FILE` 内容（长度至少 16 个字符）；Matrix 在下一次请求时发现令牌变化，自动切换新令牌并清空全部内存会话。
- 删除令牌文件、文件不可读或内容无效（长度不足 16）不会撤销已有会话或内存令牌；运维不可将其当作紧急撤销手段。
- 紧急撤销哨兵：在 `MATRIX_REVOKE_FILE`（默认 `<token-file>.revoke`）创建文件即可；存在期间立即清空全部会话并阻断 Cookie、Bearer 与登录，移除后恢复但旧会话不复活。紧急撤销后应同时轮换令牌。
- 用户主动退出使用 `POST /matrix/auth/logout`；需要撤销所有设备会话时使用已认证的 `POST /matrix/auth/logout-all`。
- 使用 `MATRIX_ACCESS_TOKEN` 时令牌来自环境，修改后需重启 Matrix；环境变量优先于令牌文件。

## 02C 正文启用前额外检查

默认仅运行既有聚合模式。正文开关 `MATRIX_MEMORY_BODY_ENABLED=1`
必须另行获批，且服务要求 `MATRIX_COOKIE_SECURE=1` 加字面 IPv4
loopback 监听。配置 Secure Cookie 本身并不证明链路已加密。先核实
HTTPS 终止、反代至本机、Host 白名单、正确主体和撤权路径；确认不存在
公开 HTTP 或 LAN 直连正文接口。代理和诊断记录不得捕获正文、查询、
认证头或 Cookie，不能缓存专用正文接口。在隔离合成实例完成验证后再
决定是否接入真实数据。合成演示、接口及权限边界见
[Matrix-02C 记忆中心](docs/MATRIX-02C.md)。

## 不做的事

- 不从 `X-Forwarded-Proto`、`Forwarded` 或其他未确认代理头推断 `Secure`。
- 不在公开仓库写入真实域名、IP、目录、令牌路径或证书私钥。
- 不修改生产数据库；不重启 AstrBot；不自行合并 PR。
