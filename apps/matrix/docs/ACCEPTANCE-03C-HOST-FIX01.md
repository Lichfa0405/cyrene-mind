# Matrix-03C-Fix01 回归验收（思考任务 · 主题与信息补充）

- 仓库：Lichfa0405/cyrene-mind；PR #34；分支 `agent/codex/matrix-03c-thinker`
- 回归目标提交：`6be08427880c862946dc8337898d6b2336ef27b2`
- 环境：按 `MATRIX-03C.md` 生成全新隔离演示（临时目录 + 合成数据 + 回环端口 + 临时令牌），未接触生产配置或生产数据库；未合并、未部署。

## 一、自动化复验（全部通过）

| 项目 | 结果 |
|---|---|
| Python unittest（apps/matrix/tests） | OK |
| `node apps/matrix/tests/smoke.cjs` | PASS |
| `node apps/matrix/tests/chat_smoke.cjs` | PASS |
| `node apps/matrix/tests/theme_smoke.cjs` | PASS |
| `node apps/matrix/tests/thinker_smoke.cjs` | PASS |
| `node apps/matrix/tests/thinker_browser.cjs` | 8/8 PASS（日志见 `thinker_browser.log`） |

## 二、截图主题核对（修正上轮四张“dark 实为浅色”）

`thinker_browser.cjs` 在每次截图前断言 `data-mode`、卡片背景色、页面背景色：

| 设备/模式 | data-mode | 卡片背景 | 页面背景 |
|---|---|---|---|
| desktop light | light | rgb(255, 255, 255) | rgb(247, 248, 252) |
| desktop dark | dark | rgb(34, 35, 49) | rgb(22, 23, 34) |
| mobile light | light | rgb(255, 255, 255) | rgb(247, 248, 252) |
| mobile dark | dark | rgb(34, 35, 49) | rgb(22, 23, 34) |

另对生成的 4 张 `*_dark_*.png` 做像素抽样：角落与中部均为 (22,23,34) / (34,35,49)，平均亮度 31（确为深色）；两张 `*_light_*` 为浅色。8 张截图（桌面/移动 × 浅/深 × 列表/展开）已重新生成并覆盖入仓。

## 三、Fix01 新增项验收（桌面 + 移动，33 项全过，明细 `fix01_results.json`）

1. **耗时**：已完成任务摘要显示「耗时 15 秒」，展开后各次尝试分别显示耗时（第 2 次 9 秒 / 第 1 次 5 秒）；运行中任务显示「截至快照已运行 N 秒」而非推断；结束时间缺失时不估算。
2. **短编号说明**：列表说明条追加「短编号仅用于区分任务」；每条任务短编号带 `title="任务短编号，仅用于区分列表项"`。
3. **状态释义**：展开「证据不足」显示「已有证据不足以得出结论。」；「超时」显示「任务超过宿主设定的时限。」；「失败」显示「执行失败，具体原因请核对宿主记录。」；「已中断」在无原因码时显示「本次执行中途停止，未正常结束。」；「待复核」带 `dispatch_result_unknown` 时仍优先显示具体原因提示。
4. **需关注二级筛选**：点击「需关注」后出现「按状态细分」下拉（全部需关注 + 待复核/已中断/失败/超时/证据不足/未知状态及计数）；选「待复核 · 1」剩 1 条并显示该状态释义「结果仍需人工核实，请先检查宿主记录。」；选「全部需关注」回到 5 条；离开「需关注」后二级筛选自动清除；桌面与移动端均无横向溢出。

## 四、脱敏与公开仓库检查

- 本次新增报告、JSON、日志与截图均不含真实账号、身份标识、密钥、生产地址或宿主路径。
- 提交前对 `apps/matrix/docs` 做了字符串扫描（账号、宿主路径、域名、密钥样式），结果为空。
- 截图只包含合成演示数据（9 个合成任务、短编号、演示时间戳）。

## 五、产物

- `apps/matrix/docs/ACCEPTANCE-03C-HOST-FIX01.md`
- `apps/matrix/docs/acceptance-03c/fix01_results.json`（33 项）
- `apps/matrix/docs/acceptance-03c/thinker_browser.log`（ thinker_browser.cjs 原始输出）
- `apps/matrix/docs/acceptance-03c/screenshots/`（重生成的 8 张，覆盖旧文件）
