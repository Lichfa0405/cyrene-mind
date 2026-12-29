# Cyrene Matrix

B03 新增[任务管理](docs/MATRIX-B03.md)。默认关闭，只有专门配置的管理实例才能创建工单和人工验收。

B02 新增[Agent 调度](docs/MATRIX-B02.md)，查看当前授权项目的执行器、领取进度、回执及待审核任务。默认未配置，只读。

R3-01 新增[反思中心](docs/MATRIX-R3-01.md)，按审核状态与风险查看候选分布和最近批次。仅展示元数据。

03D 新增[项目与任务](docs/MATRIX-03D.md)，分别展示授权项目版本覆盖情况和个人任务状态。任务搜索与详情沿用记忆中心的正文授权，默认关闭。

03C 新增[思考任务](docs/MATRIX-03C.md)，可按状态筛选调度记录，展开查看各次执行与档案状态。使用当前 Matrix 登录凭据，仅显示已配置主体的运行元数据。

03B 在登录后页面右上角提供主题设置。支持跟随系统、浅色、深色、六种预设与自定义颜色。偏好仅在当前浏览器同源保存，不跨设备同步，暂不支持导出。拖动取色器可实时预览，确认颜色后保存。恢复默认会回到跟随系统和昔涟配色。变更即时生效，无需刷新。可从仓库根目录运行 `node apps/matrix/tests/theme_smoke.cjs` 验证。

独立矩阵宿主，默认只读：Python 标准库 HTTP 服务同源提供前端页面与 `/matrix/api/*` 聚合接口。它不依赖 AstrBot 页面、不复用生产 bridge token、不将令牌写入前端。02C 新增时间轴、分类浏览、检索、详情和来源追溯的记忆中心，正文入口默认关闭。浏览器优先使用有界游标续读，旧页号接口仅作兼容；不修改生产数据库或索引。只读面板不提供任务执行、编辑、删除、正文批量导出或写回。

03A 新增[独立聊天与离线演示](docs/MATRIX-03A.md)，默认关闭。单独授权后，发送消息可能触发 Memory 宿主调用模型、保存记忆及执行工具。请先在隔离环境试用。

启用正文必须使用显式授权配置、Secure Cookie 和本机监听，通过可信 HTTPS 入口访问；合成演示、完整接口、隐私边界与回滚见 [Matrix-02C 记忆中心](docs/MATRIX-02C.md)。

> 公开仓库只包含示例地址、占位路径和合成数据。真实部署地址、目录、令牌路径、进程信息和验收记录仅保存在宿主本地。

## 认证模型

- 未登录时访问 `/` 只返回独立登录页；`/matrix.js`、`/snapshot.js` 等应用资源和 `/matrix/api/*` 全部拒绝（401），不会下发前端应用或任何数据。
- 登录成功后由服务端签发随机会话 Cookie：`HttpOnly`、`SameSite=Strict`、默认 30 天；HTTPS 部署需显式设置 `MATRIX_COOKIE_SECURE=1` 才会附加 `Secure`。服务端不信任 `X-Forwarded-Proto` 等未经确认的代理请求头。
- 访问令牌优先读取 `MATRIX_ACCESS_TOKEN`；否则复用 `MATRIX_TOKEN_FILE` 中已有的令牌（建议权限 0600），仅在文件缺失时生成一次。
- 支持退出当前会话（`POST /matrix/auth/logout`）、注销全部会话（`POST /matrix/auth/logout-all`，需已认证）。令牌文件支持轮换：原子替换为有效令牌文件后，下一个请求会重新读取新令牌并撤销全部现有会话；使用环境变量令牌时需重启生效。
- 明确边界：删除令牌文件、令牌文件不可读或内容无效（长度不足 16）不会自动撤销已有会话或内存令牌。紧急情况下使用 `MATRIX_REVOKE_FILE` 指定撤销哨兵文件（默认 `<token-file>.revoke`）：文件存在时立即撤销全部会话并禁止 Cookie/Bearer/登录；移除哨兵后恢复，但旧会话不会复活。
- API 同时接受 `Authorization: Bearer <token>` 供脚本调用。默认仅允许 `127.0.0.1:<port>` 与 `localhost:<port>` 作为 Host；额外域名/地址必须通过 `MATRIX_ALLOWED_HOSTS` 显式配置。

## 启动 / 停止（示例）

```sh
cd /srv/cyrene-matrix/app
MATRIX_TOKEN_FILE=/srv/cyrene-matrix/runtime/matrix.token \
MATRIX_ALLOWED_HOSTS=127.0.0.1:8766,localhost:8766,matrix.example.invalid \
MATRIX_PILOT_OWNER_NAMESPACE=<authorized-namespace> \
MATRIX_BUILD_COMMIT=$(git rev-parse --short HEAD) \
python3 apps/matrix/backend/server.py \
  --host 127.0.0.1 --port 8766 \
  --db-dir /srv/cyrene-matrix/data \
  --prod-config /srv/cyrene-matrix/config/cyrene.prod.json \
  --deploy-commit-file /srv/cyrene-matrix/runtime/DEPLOYED_COMMIT.txt
```

停止使用 `Ctrl+C` 或向进程发送 `SIGTERM`；只影响 Matrix 自身。HTTPS 方案见 [HTTPS_DEPLOYMENT.md](HTTPS_DEPLOYMENT.md)。

## 接口

| 接口 | 内容 |
| --- | --- |
| `GET /matrix/api/overview` | 总览：记忆资产、任务、反思与归档、Core、承诺、德谬歌档案、项目试点、运行状态 |
| `GET /matrix/api/memory` | L0/L1/L2、关系状态、事件流、原始日志、自动事实、授权向量数量与最近更新时间 |
| `GET /matrix/api/tasks/summary` | 任务 active/paused/done 分布与可选项目试点统计 |
| `GET /matrix/api/reflection/summary` | 反思批次、运行模式、归档批次 |
| `GET /matrix/api/runtime` | Matrix、Memory 独立宿主、AstrBot 进程探测及数据源可读性 |
| `GET /matrix/api/health` | 只读连接与数据源健康状态；关键数据源失败返回 503 |

上表旧接口仅返回固定聚合字段；不接受 SQL、路径，也不将查询参数作为指令执行。新正文接口与旧聚合接口分开，默认关闭，采用固定 POST 只读检索/详情合约（[接口说明](docs/MATRIX-02C.md#http-合约)）。使用 `mode=ro`、`PRAGMA query_only=ON` 的独立连接。

### 主体口径

- Memory：`owner_user_id` 按 TEXT 类型及 BINARY 精确匹配；Core 与 Memory 宿主共用同一规则 `subject = settings.get("subject_id", "local")`：缺失键使用 `"local"`，不回落 `owner_user_id`；空字符串、`null`、非字符串视为无效映射，Core 返回 unavailable，不猜测其他主体；多主体并存时只统计解析出的单一 subject。
- 向量没有独立主体列，仅统计能通过 event/L0/L1/L2 来源记录关联到授权主体的行；正文接口不返回向量/元数据；`layers_total = l0 + l1 + l2`，不叠加事件流/日志/自动事实。旧自动事实最近时间字段改为安全的 first_seen 最大值（旧库缺字段时为未知），不会使用可跨主体污染的 last_seen；正文事实则使用经证实的来源事件时间。
- 项目试点库：只有显式配置 `pilot_owner_namespace`（或环境变量 `MATRIX_PILOT_OWNER_NAMESPACE`）、且库结构能按 `owner_namespace` + `owner_account` 与 `writer_binding_id` 逐条核实归属时才返回统计；否则 `projects: null`、`state_versions: null`，不展示全局计数。
- 模块状态统一为 `ok` / `not_configured` / `unavailable`：未配置可选模块（如未配置 `pilot_owner_namespace` 的项目试点库）返回 `not_configured`，不触发全局降级；已配置但故障返回 `unavailable`，在 `health.degraded` 与 `overview.degraded` 中一致触发降级；模块正常但无业务记录时状态仍为 `ok`，数量为 0。

## 前端数据状态

- 实时数据来自只读聚合接口，支持右上角手动刷新与 60 秒自动刷新。
- `snapshot.js` 是明确标注的合成占位验收记录，不是真实评测数据，与实时区域严格区分。
- 旧聚合接口失败时保留上次成功数据并标记“数据过期”，无数据时显示“数据异常/未登录”；不回退到合成占位数据。记忆正文不进入此聚合缓存；正文端点拒绝/撤权后清除相应视图，不能依赖此旧聚合过期逻辑。

## 检查

```sh
python3 -m unittest discover -s apps/matrix/tests -p 'test_*.py'
cd apps/matrix && node tests/smoke.cjs
```

后端测试验证 Core subject 解析边界（显式/缺失/空/null/非字符串/owner≠subject/多主体）、主体隔离、项目试点归属缺失/跨主体隔离、health/overview 状态一致性、只读无写入、服务端登录页/Cookie/退出与注销全部、令牌轮换、令牌文件删除/不可读/无效不撤销、紧急撤销哨兵、HTTPS Cookie 显式配置、Host/Origin 拒绝、降级和无正文；前端 smoke 使用合成夹具验证实时视图、静态验收分区、异常过期状态、筛选/搜索/弹窗/旧聚合导出。02C 正文验收见专用文档。

## 回滚

停止 Matrix 进程即可；也可在移除正文启用配置后重启候选，恢复原聚合模式。撤销分支或 Draft PR 不影响生产数据库与服务。反代/入口变更的回滚步骤以宿主运维记录为准；本仓库不记录真实地址。
