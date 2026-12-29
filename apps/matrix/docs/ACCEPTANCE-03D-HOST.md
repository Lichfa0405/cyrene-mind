# Matrix-03D-Host 实机验收（项目与任务）

- 仓库：Lichfa0405/cyrene-mind；PR #35；分支 `agent/codex/matrix-03d-work`
- 验收提交：`69cd6f2a4b9fb4051222432ae27376f418690aea`
- 环境：按 `MATRIX-03D.md` 生成全新隔离演示（合成数据 + 回环 + 临时凭据），演示实例未接入生产库。宿主另行报告只读调查，证据范围见第八节。未合并、未部署。

> 复查说明：原始 JSON 的手工检查为 **7/8**，其中 `body-on records appear` 标为 false，detail 为空。浏览器自动化日志与截图显示部分场景已有记录，但无法还原该失败原因。原始 JSON 保留，修订脚本需另行回归。

## 一、原始自动化复验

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
- 「展览筹备」+ 进行中组合筛选首次计数 22 条。原浏览器脚本只对未加关键词的 23 条进行中任务检查了第 2 页 3 条。组合查询的 20 + 2 已通过新增隔离 HTTP 用例核实，浏览器待重跑。
- 单独按 done/paused/other 筛选均命中 1 条，且请求携带对应 `task_status`。
- 原浏览器脚本检查详情正文节点可见及返回查询结果。新增 HTTP 用例核实组合查询第 2 页的标题与摘要。
- 搜索请求 `kind=tasks`；跨页切到记忆中心后请求 `kind=all`，work 列表清空。

## 四、项目归属 / 跨主体隔离 / 异常数据（test_work.py）

- 聚合：授权项目 2 个、可核实版本 2 个，覆盖其中 1 个项目（50%）。
- 跨主体：`hidden-other`、`sample`、`OWNER` 等不进入汇总载荷。
- 异常：重复绑定编号的写入被排除，歧义测试中版本计数归 0；COLLATE NOCASE 不影响精确匹配范围；试点库缺失时任务计数仍可读、项目标记为不可用。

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

## 八、任务归属调查边界

宿主原调查只列举了 thinker 三张调度表。03D 的个人任务来自 Memory 的 `tasks`，不能据调度表推定历史任务的项目归属。

- 已核对 [Memory 任务表定义](https://github.com/Lichfa0405/cyrene-memory/blob/183e52bd1ebc5e60adeda0511d9b4e128ad333c3/storage.py#L354-L363)，该基线没有直接项目键。[试点项目结构](https://github.com/Lichfa0405/cyrene-memory/blob/183e52bd1ebc5e60adeda0511d9b4e128ad333c3/experiments/project_memory_plan/schema/project_store.sql)没有直接关联任务编号的字段。
- [旧任务过渡演练](https://github.com/Lichfa0405/cyrene-memory/blob/183e52bd1ebc5e60adeda0511d9b4e128ad333c3/experiments/project_memory_plan/transition/README.md)已有逐行核准方案。演练中的凭据属于合成样本，不能据此认定生产有或没有历史映射。
- 宿主待补核生产 Memory 任务表、试点库和独立授权映射的结构或配置存在性。只需报告字段和机制是否存在，不读取正文，不提交账号、配置内容或路径。未有明确授权依据时继续分开统计。
