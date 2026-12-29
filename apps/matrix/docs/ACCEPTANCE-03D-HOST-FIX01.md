# Matrix-03D-Fix01 定向复验（项目与任务）

- PR #35；提交：`a4f8247`（`test(matrix): reconcile 03D host evidence and assert body-on pagination and detail`）
- 环境：隔离演示（合成数据 + 回环 + 临时凭据），未修改生产、未部署、未合并。报告已脱敏。

## 一、重新运行更新后的自动化

| 套件 | 结果 |
|---|---|
| Python unittest（含新增 HTTP 用例 `test_authorized_work_pages_and_detail`） | OK |
| smoke / chat_smoke / theme_smoke / thinker_smoke | PASS |
| 更新后的 `work_browser.cjs` | PASS（原始日志 `work_browser.log`） |
| `thinker_browser.cjs` | 8/8 PASS |

`work_browser.cjs` 输出：
- `PASS summary only`（正文关闭：列表空、无详情、无正文搜索请求）
- `PASS body-on records appear: 26 total, 20 rendered`
- `PASS combined search: 20 + 2 distinct, detail, return`
- 桌面/移动 × 浅色/深色 4 项背景色与无横向溢出断言 PASS

## 二、原始 `body-on records appear = false` 的原因与处理

- 原始失败记录保留在 `acceptance-03d/03d_original_failure.json`（7 通过 / 1 失败），未改写。
- 原因查明：验收脚本自建“正文开启”实例时，只设置了 `MATRIX_MEMORY_BODY_ENABLED=1`，没有同时设置 `MATRIX_COOKIE_SECURE=1`。`server.py` 因此直接以退出码 2 结束：
  `server.py: error: Memory body requires MATRIX_COOKIE_SECURE=1 and literal IPv4 loopback bind`
  进程未监听端口，浏览器连接被拒，于是 `body-on records appear` 记为 false。属于验收脚本启动环境缺失，不是产品缺陷。
- 修正环境后重跑（新结果 `fix01_manual_results.json`，26 项全部通过）。

## 三、组合搜索与分页、第二页详情（实际验证）

在正文开启的隔离实例上实测：
- 首次计数 26 条，首页渲染 20 条
- 「展览筹备」+ 进行中：首次计数 22 条；第 1 页 20 条，第 2 页 2 条；两页 22 条去重一致；两页预览均含「展览筹备」
- 请求体含 `kind=tasks`、`task_status=active`、`q=展览筹备`
- 第 2 页打开「查看详情」：正文包含「展览筹备」与「核对展签与展位」；返回后回到第 1 页内容一致
- 切换页面后搜索 `kind=all`，work 列表清空；无 `hidden-other` 泄漏

## 四、生产只读核查（不写入，仅结构与存在性）

对生产数据只做 schema / 行数检查，未读取正文、摘要、账号或路径。

- Memory `tasks` 表：284 行，列 `id, user_id, title, status, summary, created_at, updated_at`，**没有项目键**；状态分布 active 25 / done 251 / paused 8。整库未发现任务-项目映射表或迁移回执表。
- 项目试点库 `pilot_projects_qq_canary.db`：表 `projects`(1)、`binding_events`(1)、`project_refs`(0)、`state_versions`(2)、`share_events`(7)。`project_refs` 列为 `project_key, ref_id, source_ref, writer_binding_id, created_at`，没有任务编号字段且为空表；其他表也无任务关联列。**不存在可用的任务↔项目关联**。
- 独立授权映射：生产 Matrix 进程环境中没有 `MATRIX_PILOT_OWNER_NAMESPACE`，生产配置 `cyrene.prod.json` 也没有 `pilot_owner_namespace`（无 `matrix_work_demo`）。按 `aggregator.py` 逻辑，未配置命名空间时项目聚合返回 `not_configured`，不会按裸账号暴露。`pilot_bridge.py` 使用 `PILOT_PROJECT_DB` 等聊天试点环境变量，与任务归属无关。
- 生产数据目录未发现 transition 的 proofs / corrections / assignment 等逐行核准文件；运行时代码也没有引用 `transition_drill` 或核准凭据。

## 五、对照 Memory `experiments/project_memory_plan/transition/`

- 目录含 `README.md`、`transition_drill.py`、`probe_memory8.py`、`test_transition_drill.py`。
- README 明确：旧任务表只有编号、用户键、标题、状态、摘要和两个时间字段，**只凭这些字段可自动确定归属的下限是零**；可归属行必须依赖另备的逐行核准凭据（来源库代号、表、行号、原行摘要指纹 + 唯一已核准的主人/项目映射）。
- 该方案是合成样本演练，不是已接通的线上机制；生产既没有逐行核准批次，也没有可核对的映射来源。
- 结论：现有 transition 机制**不能直接复用**为生产任务归属；没有明确授权依据时，继续把个人任务与项目分开统计。
- 同时修正上轮错误：不能用 thinker 三张调度表推断历史任务归属（本次只读核查的是 Memory 的 `tasks` 表本身）。

## 六、脱敏扫描

提交前对 `apps/matrix/docs`、`apps/matrix/README.md` 扫描真实账号、宿主路径、域名、密钥样式，结果为空。

## 七、产物（分支 `agent/codex/matrix-03d-work`）

- `apps/matrix/docs/ACCEPTANCE-03D-HOST-FIX01.md`
- `apps/matrix/docs/acceptance-03d/03d_original_failure.json`（原始失败记录）
- `apps/matrix/docs/acceptance-03d/fix01_manual_results.json`、`fix01_results.json`
- `apps/matrix/docs/acceptance-03d/work_browser.log`、`thinker_browser.log`
- `apps/matrix/docs/acceptance-03d/screenshots/`（重生成的 work 4 张 + thinker 8 张）
