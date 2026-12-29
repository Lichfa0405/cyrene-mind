# Matrix-03C-Host 思考任务 实机验收

- 仓库：Lichfa0405/cyrene-mind；PR #34；分支 `agent/codex/matrix-03c-thinker`；验收提交 `78f581ac12a89d5a30b31fa594e74d12af45f8ca`
- 环境：按 `apps/matrix/docs/MATRIX-03C.md` 生成全新隔离演示（`make_memory_demo.py work/demo --thinker` + 独立 `server.py`，127.0.0.1:8766，临时 token 文件，`env -i` 清空继承配置）。演示使用合成库，另行只读核对生产结构。未合并、未部署。

> **复核补注** · 初次上传的 4 张 `dark` 截图实际显示浅色卡片和浅色页面背景。首轮 JSON 记录了交互断言，未断言实际主题。深色视觉验收待按 [Fix01 浏览器检查](MATRIX-03C.md#fix01-复查) 重跑，以下保留原轮次观察。

## 一、自动化复验（全部通过）

| 项目 | 结果 |
|---|---|
| Python unittest（apps/matrix/tests） | OK（94 项） |
| `node apps/matrix/tests/smoke.cjs` | PASS |
| `node apps/matrix/tests/chat_smoke.cjs` | PASS |
| `node apps/matrix/tests/theme_smoke.cjs` | PASS |
| `node apps/matrix/tests/thinker_smoke.cjs` | PASS |

## 二、合成演示数据（9 个思考任务）

9 个任务、9 种状态各 1：running、queued、review、insufficient、failed、interrupted、cancelled、completed、timed_out。`completed` 有 2 次尝试（第 1 次 interrupted → 第 2 次 completed）；`review` 的尝试为 review 而运行档案为 interrupted（「一边待复核、另一边已中断」）；`queued` 无尝试；`review` 带 `dispatch_result_unknown` 原因码。

## 三、界面验收（桌面 1440×950 / 移动 390×844 × 浅色 / 深色）

- 从侧栏「思考任务」进入；标题、说明条（合成演示 · 计数覆盖全部任务，列表最多 50 条…）、「查看独立评测」链接可读。
- 6 个筛选页签计数正确：全部 9 / 进行中 1 / 排队 1 / 需关注 5 / 已完成 1 / 已取消 1，`aria-pressed` 正确。
- 9 条任务全部渲染，无横向溢出；浅/深色沿用 03B 主题令牌，无白块残留。
- 展开「待复核」任务：原因提示「请求可能已经发出，执行结果尚未确认。请核对宿主记录，避免重复提交。」、提交/开始/结束三段时间、执行尝试「最新在前」（第 N 次 · 状态 · 运行档案 · 状态 · 起止时间）。
- 多尝试任务顺序正确（第 2 次显示在第 1 次之前）。
- DOM 中不出现原始 job_id / run_id / owner（只出现 10 位短编号）。

## 四、交互与状态保留

- 切筛选仅显示对应任务（「需关注」= 5 条）；空集合有提示文案。
- 展开任务后点右上角刷新：只发 1 次 `/matrix/api/thinker/activity`，筛选保持、展开项保持。
- 切页与迟到响应：数据延迟 1.6s 时切到矩阵总览，页面干净落在总览，之后返回思考任务重新拉取 9 条正常。
- 503：清空列表并显示「调度记录不可用。请检查宿主数据库与授权，然后刷新。」，恢复后刷新可重新加载。

## 五、边界与异常（11 项，全部通过）

空库 → 「当前主体暂无调度任务」+ 计数全 0；缺库 → 「调度记录不可用」且无旧列表；
异常数据（非法状态/来源/类型/原因、大写 owner、插入他人任务）→ 正常渲染、非法标签显示「未知」、不泄漏原值、大写与跨主体均被排除（全部 8）；
全体跨主体 → 空列表；授权撤销（`--revoke-file`）→ 403 后清空并回到登录页；
只读：验收前后 `thinker.db` SHA-256 一致。

## 六、真实宿主库结构对照（只读调查）

以 `mode=ro` 打开生产 `thinker.db`：

- 三张表齐全；03C 读取的列全部存在：`thinker_jobs(job_id, owner, source, job_type, status, created_at REAL, started_at REAL, completed_at REAL, recovery_reason, priority INTEGER)`、`thinker_job_attempts(job_id, attempt_no, run_id, status, started_at, completed_at)`、`thinker_runs(run_id, owner, created_at TEXT, status)`。
- 敏感列 `payload` / `question` / `details` / `token` / `worker` 均未被读取；主体匹配为 `typeof(owner)='text' AND owner COLLATE BINARY = ?`。
- 已核对授权主体配置。当前没有调度任务，03C 将显示「暂无调度任务」，属正常空态，不会报错。
- 差异：演示库 owner 带 `COLLATE NOCASE`，生产为默认 BINARY；聚合层显式 BINARY 比较，两者都按大小写敏感处理。生产 `recovery_reason` 为 NOT NULL 默认空串 → 显示为无原因。
- 结论：**结构兼容，无需迁移**；生产库当前为空，真实状态分布无法采样。

## 七、页面直观性与信息量评价

- 直观：状态色标签 + 带计数筛选 + 展开式时间线，一屏能看清 9 条并定位「需关注」；待复核原因直白，且把「执行尝试」与「运行档案」分列，能看出「尝试待复核但档案中断」这种矛盾状态。
- 信息足够：来源、类型、提交/开始/结束时间、最近 5 次尝试及档案状态、计数覆盖范围与列表上限都有。
- 可改进（低优先级）：
  1. 10 位短编号缺说明（可加 title「任务短编号，仅用于区分列表项」）；
  2. 只显示时间点不显示耗时（开始→结束），看运行中/超时少一个直观依据；
  3. 「证据不足」「已中断」「超时」等状态页内缺静态释义（仅 recovery_reason 有说明），建议加状态图例；
  4. 「需关注」合并了 5 种状态，展开前需靠标签文字区分。

## 八、产物

- `apps/matrix/docs/acceptance-03c/browser_results.json`（主验收 48 项）、`edge_results.json`（边界 11 项）、`screenshots/`（桌面/移动 × 浅/深 列表与展开态、不可用态、撤权态）。
