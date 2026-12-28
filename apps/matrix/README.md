# Cyrene Matrix 02B

独立的只读矩阵宿主：由 Python 标准库 HTTP 服务同源提供前端页面与 `/matrix/api/*` 聚合接口。它不依赖 AstrBot 页面，不复用生产 bridge token，不将密钥写入前端，也不提供正文、记忆明细、任务执行、编辑、删除或写回。

## 启动 / 停止

```sh
cd /root/matrix-02a-20261228/mind
MATRIX_TOKEN_FILE=/root/matrix-02b-20261228/runtime/matrix.token \
MATRIX_BUILD_COMMIT=$(git rev-parse --short HEAD) \
python3 apps/matrix/backend/server.py \
  --host 127.0.0.1 --port 18766 \
  --db-dir /root/cyrene-prod/data \
  --prod-config /root/cyrene-prod/app/cyrene.prod.json \
  --deploy-commit-file /root/cyrene-prod/app/DEPLOYED_COMMIT.txt
```

首次启动会在 `MATRIX_TOKEN_FILE` 生成 32 字节随机令牌（权限 0600），终端只打印监听地址与令牌文件路径，不打印令牌。停止服务使用 `Ctrl+C` 或向进程发送 `SIGTERM`；不会操作生产服务。推荐由运维在独立的临时进程或受控会话中运行，不注册正式自启服务。

## 认证与访问

- 除静态页面资源外，所有 `/matrix/api/*` 请求必须携带 `Authorization: Bearer <token>`；缺失或错误返回 401，Host/Origin 不在白名单返回 403。
- 浏览器打开 `http://127.0.0.1:18766/`，在认证弹层粘贴令牌；令牌仅存当前标签页 `sessionStorage`，不会写入 URL、静态文件或服务端日志。
- 默认允许 Host：`127.0.0.1:<port>`、`localhost:<port>`、`cyrene-mind.ego093.cn`（及 80/443）。仅本机监听 `127.0.0.1:18766`，未开放公网、未修改防火墙。
- 远程试看建议通过 SSH 本地端口转发：`ssh -L 18766:127.0.0.1:18766 <host>`，再访问本机地址。后续反代子域 `cyrene-mind.ego093.cn` 需由运维单独配置 TLS 与访问控制，并保留独立 Bearer 认证。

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
- 接口失败时保留上次成功数据并标记“数据过期”，无数据时显示“数据异常/未认证”；不回退到示例数值。

## 检查

```sh
python3 -m unittest discover -s apps/matrix/tests -p 'test_*.py'
cd apps/matrix && node tests/smoke.cjs
```

后端测试使用临时 SQLite 夹具验证主体隔离、无写入、认证/Host 拒绝、降级和无正文；前端 smoke 使用最小 DOM 替身验证认证门、实时视图、静态验收分区、异常过期状态、筛选/搜索/弹窗/导出。已用 Google Chrome headless 在 1440px 桌面视口截取实时首页与记忆页；移动端布局仍待人工目测。

## 回滚

停止 Matrix 进程即可；删除本分支或撤回 Draft PR 不改变生产进程、数据库与配置；本服务未注册自启、未改防火墙/反代。若需清理试看令牌，可停止后删除 `MATRIX_TOKEN_FILE`。
