# Matrix-03 整体集成验收（03A / 03B / 03C / 03D）

- 仓库：Lichfa0405/cyrene-mind；分支 `agent/codex/matrix-03d-work`；验收基线 `490e419`
- 环境：隔离演示实例（合成数据、回环、临时凭据），覆盖桌面/移动、浅色/深色/自定义主题。未改业务代码、未合并、未部署、未连接生产记忆正文。

## 一、自动化回归

| 项目 | 结果 |
|---|---|
| 后端 unittest（全量） | OK |
| smoke / chat_smoke / theme_smoke / thinker_smoke | 全部 PASS |
| 聊天浏览器测试（chat_smoke） | PASS |
| 记忆中心 browser（`memory_center_browser.cjs`） | 原样运行 FAIL；仅把断言文案从旧版改为当前界面文案后 PASS（见下） |
| 调度中心 browser（`thinker_browser.cjs`） | 8/8 PASS |
| 项目任务 browser（`work_browser.cjs`） | PASS |
| Ruff（仓库 venv） | `apps/matrix` 79 项，`src`/`tests` 7 项（历史风格/导入问题，P3） |

`memory_center_browser.cjs` 失败原因：断言仍在找旧文案「记忆正文接口未启用。下方统计总览仍可使用。」，前端现为「记忆正文接口未启用，仍可查看统计。」。在临时副本（未入库）中只替换该文案后脚本 PASS，说明是测试文案陈旧，不是产品回归。

## 二、真实浏览器整链路（同一隔离实例，27/27 PASS）

顺序：登录 → 总览 → 记忆搜索 → 聊天 → 调度中心 → 项目任务 → 主题设置 → 返回聊天 → 刷新 → 退出登录。
- 记忆搜索命中合成记录，无跨主体泄漏；切页返回关键词已清空
- 聊天发送与回复正常；慢速消息发送后立刻切页，其他页面无回复残留，返回聊天可继续发送并收到回复
- 调度中心与项目任务渲染正常；切页返回无搜索残留；调度活动请求无重复
- 深色 `data-mode=dark`、页面背景 `rgb(22,23,34)`；自定义主题色写入 `--accent`/`--picker-color`；桌面与移动端无横向溢出
- 移动端抽屉导航正常，浅色/深色切换生效；刷新后保持登录、聊天可继续使用
- 连续切换 30 次无页面异常；控制台仅缺省 favicon 404；唯一失败请求是主动切页中断的 `chat/send`（预期内）；无突发重复 API 请求
- 退出登录后回到登录页

脱敏截图 7 张（合成数据）：桌面浅色 总览/记忆/调度、桌面深色 调度、移动端深色/浅色 调度、移动端浅色 聊天。

## 三、权限回归（13/13 PASS）

- 正文关闭：正文搜索 403；总览正常。正文开启：200
- 聊天关闭 `enabled=false`；开启 `enabled=true`
- 跨主体隔离：`FOREIGN_SENTINEL`、`hidden-other` 查询均为 0 结果
- 授权撤销哨兵出现后 overview 返回 401/403，移除后恢复 200
- 令牌轮换后旧令牌 401、新令牌 200
- 局部故障：删除试点库后总览与任务仍可读

## 四、部署准备：生产 Matrix 与验收版差异

- 生产 Matrix 当前运行旧版基线（验收前的部署版本）；本次验收基线为 `490e419`（含 03A–03D）。
- 新增配置/开关：`pilot_owner_namespace`（或 `MATRIX_PILOT_OWNER_NAMESPACE`）、`MATRIX_MEMORY_BODY_ENABLED`、`MATRIX_CHAT_CONFIG`；演示用 `matrix_work_demo` / `matrix_thinker_demo` 仅测试。生产配置与运行环境均未设置试点命名空间、正文与聊天开关（项目聚合为 `not_configured`）。
- 兼容性：均为只读查询，无库结构迁移；`tasks` 表字段兼容（无项目键）；调度库与试点库结构存在且兼容。令牌支持运行中轮换并撤销旧会话；`--revoke-file` 可紧急停权。
- 升级步骤（建议，需另行批准）：①备份应用与配置；②切到 `490e419`；③按授权配置 `pilot_owner_namespace`（未授权则保持不配置）；④正文/聊天默认关闭，确认 HTTPS 后再开；⑤重启 Matrix；⑥只读冒烟 overview、专题页与 401 行为。
- 回滚步骤：切回旧应用与旧配置并重启；无数据库写入，无需回滚数据。
- 尚未满足的上线条件：未启用 HTTPS（域名未解析，当前为明文 HTTP）、监听全部网卡而非回环、缺少安全 Cookie 前提、正文与聊天开关未开、试点授权未配置、`memory_center_browser.cjs` 文案待修、Ruff 基线未清。

## 五、问题分级

- **P2（阻塞自动化）**：`memory_center_browser.cjs` 断言旧文案导致失败；仅改文案后其余断言全过。本轮未改测试与业务代码。
- **P3（基线债务）**：Ruff 报告 `apps/matrix` 79 项、`src/tests` 7 项；缺省 favicon 404。
- 未发现功能性 P0/P1 问题。

## 六、产物与证据

- 入仓：`ACCEPTANCE-03-INTEGRATION.md`、`acceptance-03-integration/{integration_results.json, permission_results.json, integration_flow.log, memory_center_browser.log, memory_center_patched.log, work_browser.log, thinker_browser.log, screenshots/}`
- 完整生产对比原始事实保留在宿主本地，未写入公开仓库；报告无账号、密钥、生产地址与宿主路径。
