# Matrix-03-Integration-Fix01 复验

- 基线：`c0f51da`（PR #35 分支 `agent/codex/matrix-03d-work`）；本轮只修测试、权限证据与文档，不新增业务功能，不合并、不部署。

## 一、记忆中心测试修复

- 更新 `apps/matrix/tests/memory_center_browser.cjs` 陈旧文案断言为当前界面文案「记忆正文接口未启用，仍可查看统计。」，未删减任何断言。
- 使用仓库原文件重新运行：PASS（日志 `fix01/memory_center_browser.log`）。

## 二、权限验收误判纠正

- 原始 `permission_results.json` 末项把不存在接口的 HTTP 404 记为 PASS，属误判；原文件保留为证据。
- 修正后实测（删除合成试点库后）：
  - `GET /matrix/api/tasks/summary` → 200
  - `projects.status = unavailable`，`tasks.total = 26`
  - `POST /matrix/api/memory-center/search` 正常返回授权任务（26 / 首页 20）
  - 「展览筹备」+ 进行中：22 条，分页 20 + 2，第二页详情正文正常
  - `hidden-other` 跨主体查询 0 条，响应不含该文本
- 结果 19/19 PASS（`fix01/permission_fix01_results.json`）；该场景已加入正式自动化回归 `test_work.py::test_pilot_unavailable_keeps_authorized_task_http`。

## 三、Ruff 清理

- `test_chat.py`、`test_thinker_activity.py`、`test_work.py` 的 13 项新增问题（E402/I001）已通过重构导入方式清零；未添加全局忽略规则。
- `apps/matrix` 剩余 66 项历史问题（`test_backend.py` 63、`aggregator.py` 2、`server.py` 1），与本次无关，单独记录。

## 四、最终复验

- 全量 unittest：OK（含新增试点库缺失 HTTP 用例）
- smoke / chat_smoke / theme_smoke / thinker_smoke：PASS
- memory_center_browser（仓库原文件）：PASS
- thinker_browser：8/8 PASS
- work_browser：PASS
- 修正后的权限回归：19/19 PASS
- Ruff 增量：13 → 0；其余 66 项为历史基线

## 五、报告更正

- `ACCEPTANCE-03-INTEGRATION.md` 已区分 smoke（Node 桩）、真实浏览器、HTTP 自动化与人工观察；并明确只读聚合与聊天写入能力的边界。
