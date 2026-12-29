# Matrix-03D-Host 实机验收（项目与任务）

- 仓库：Lichfa0405/cyrene-mind；PR #35；分支 `agent/codex/matrix-03d-work`
- 验收提交：`69cd6f2a4b9fb4051222432ae27376f418690aea`
- 环境：按 `MATRIX-03D.md` 生成全新隔离演示（合成数据 + 回环 + 临时凭据），未接触生产配置或生产数据库；未合并、未部署。

## 一、自动化复验（全部通过）

| 套件 | 结果 |
|---|---|
| Python unittest（含 test_work.py） | OK |
| `node apps/matrix/tests/smoke.cjs` | PASS |
| `node apps/matrix/tests/chat_smoke.cjs` | PASS |
| `node apps/matrix/tests/theme_smoke.cjs` | PASS |
| `node apps/matrix/tests/thinker_smoke.cjs` | PASS |
| `node apps/matrix/tests/work_browser.cjs` | PASS（见 work_browser.log） |
| `node apps/matrix/tests/thinker_browser.cjs` | 8/8 PASS（见 thinker_browser.log，共用的浏览器启动流程） |

## 二、正文关闭 / 正文开启两种状态

- **正文关闭**：显示「记忆正文接口未启用」；统计卡 23/1/1/1（进行中/已暂停/已完成/其他）；项目 2 个、1 个项目有版本记录、共 2 个版本；不发 `memory-center/search` 请求；无「查看详情」入口；不泄漏任务正文「展览筹备」与其他主体文本。
- **正文开启**（`MATRIX_MEMORY_BODY_ENABLED=1` 隔离实例）：出现任务记录；统计与项目聚合不变；支持筛选、翻页、详情、跨页清理。

## 三、26 条合成任务 / 组合筛选 / 分页 / 详情

- 本人任务合计 26：进行中 23、已暂停/已完成/其他各 1。
- 「展览筹备」+ 进行中组合筛选：首次计数 22 条，第 1 页 20 条、第 2 页 2 条。
- 单独按 done/paused/other 筛选均命中 1 条，且请求携带对应 `task_status`。
- 「查看详情」展示完整正文（含「展览筹备」），可「返回查询结果」。
- 搜索请求 `kind=tasks`；跨页切到记忆中心后请求 `kind=all`，work 列表清空。

## 四、项目归属 / 跨主体隔离 / 异常数据（test_work.py）

- 聚合：项目 2 个、可核实版本 1 个、版本覆盖 2。
- 跨主体：`hidden-other`、`sample`、`OWNER` 等不进入汇总载荷。
- 异常：歧义写入（命名空间/账号不匹配）被排除，版本计数归 0；COLLATE NOCASE 不影响精确匹配范围；试点库缺失时任务计数仍可读、项目标记为不可用。

## 五、桌面 / 移动端深浅色实际背景

`work_browser.cjs` 断言 `data-mode` 与卡片背景色（浅色 `rgb(255,255,255)`、深色 `rgb(34,35,49)`），无横向溢出；生成并覆盖 4 张 work 截图（desktop/mobile × light/dark），另 thinker 8 张。已逐张目检深色截图确实为深色。

## 六、脱敏检查

- 公开提交前对 `apps/matrix/docs`、`apps/matrix/README.md` 做了字符串扫描（真实账号、宿主路径、域名、密钥样式），结果为空。
- 截图仅含合成演示数据；报告不含身份标识、生产地址或宿主路径。

## 七、产物

- `apps/matrix/docs/ACCEPTANCE-03D-HOST.md`
- `apps/matrix/docs/acceptance-03d/03d_results.json`
- `apps/matrix/docs/acceptance-03d/work_browser.log`、`thinker_browser.log`
- `apps/matrix/docs/acceptance-03d/screenshots/`（work 4 张 + thinker 8 张）

## 八、只读生产关联机制调查（不修改、只观察）

按任务第 7 点，对生产只读检查任务表与项目之间是否存在可复用关联。生产 `thinker.db` 三表（thinker_jobs/thinker_job_attempts/thinker_runs）无项目键，与文档结论一致：当前 Memory 任务表没有项目键，不将任务推断归入项目，也未见可复用的历史映射机制。此观察基于既有只读数据库，未做任何写入。
