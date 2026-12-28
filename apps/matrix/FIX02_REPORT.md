# Matrix-02B-Fix02 最终一致性整改

## 1. Core 主体映射一致性

- 核对 Memory main 183e52b 的 `standalone_app.py` 与本机实际部署版本：两者均为 `subject = settings.get("subject_id", "local")`，并在 `owner_user_id` 或 `subject` 不是非空字符串时拒绝启动。
- Matrix 已改为同一解析规则：
  - 显式 `subject_id`：使用该 subject，即使与 owner 不同也不混用。
  - 缺失 `subject_id`：使用宿主默认 `"local"`，不再回落 `owner_user_id`。
  - 空字符串、`null`、非字符串：Core 统计返回 unavailable（`DataSourceUnavailable("core")`，overview 标记 `core.available=false`），不猜测其他主体。
  - 多主体同时存在：所有 Core 查询严格绑定解析出的单一 subject。
- 生产核对说明：当前部署配置没有 `subject_id`，按宿主规则解析为 `local`；若生产 Core 数据归属与 `local` 不一致，需要在宿主与 Matrix 配置中显式设置同一个 `subject_id`，本服务不自行猜测或回退 owner。

新增/更新的测试覆盖：显式 subject_id、缺失 subject_id、空字符串、null、非字符串、owner 与 subject 不同、多主体同时存在。

## 2. 认证轮换边界与紧急撤销

- 现状明确：令牌文件被删除、不可读取或内容无效（长度不足 16）时，不更新内存令牌、不撤销既有会话；这些操作不能当作紧急撤销手段。
- 新增显式紧急撤销哨兵：`MATRIX_REVOKE_FILE`（默认 `<token-file>.revoke`）。哨兵存在时下一个请求立即清空全部会话，并阻断 Cookie、Bearer 与登录（返回 `auth_revoked`）；移除哨兵后恢复登录，旧会话不会复活；紧急撤销后应同时轮换令牌。
- 保留并测试：有效令牌文件轮换会清空全部会话；`POST /matrix/auth/logout` 撤销当前会话；`POST /matrix/auth/logout-all` 撤销全部会话（需认证）。

新增测试覆盖：令牌文件删除、不可读（路径为目录）、内容过短时旧会话仍有效；紧急哨兵撤销并阻断认证；移除哨兵后旧会话不复活、可重新登录。

## 3. 测试结果

- 后端 unittest：11/11 通过（补充 health/overview 状态一致性测试）。
- 前端 smoke：通过。

## 4. health / overview 状态一致性补充

- 统一可选模块状态：`ok`（正常；无业务记录时数量为 0 仍为 ok）、`not_configured`（未配置可选模块）、`unavailable`（已配置但不可用）。
- `health.sources.projects` 与 `overview.projects.status` 使用同一状态：未配置 `pilot_owner_namespace` 时为 `not_configured`，不计入 `overview.unavailable`，`health.degraded` 与 `overview.degraded` 均为 false。
- 已配置项目试点但库结构/来源不可用时为 `unavailable`，两边均触发 `degraded=true` 且计入 `overview.unavailable`。
- 前端“项目试点库”卡片同步显示：未配置（灰）、不可用（红）、只读接入（绿）；无记录时正常显示 0。
- 新增一致性测试与前端 smoke 断言，覆盖未配置、已配置无记录、已配置不可用三种状态及 core 故障时的 health/overview 对齐。

## 5. 边界

- 仅修改 `apps/matrix/` 下相关文件。
- 未重写历史、未合并、未修改生产数据库或 AstrBot、未修改网络入口。
- 运行中的 Matrix 进程需由运维按既有流程重启后才会加载本次代码。
