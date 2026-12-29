# Matrix-03B-Fix01 回归验收（主题系统修正）

- 仓库：Lichfa0405/cyrene-mind；PR #32；分支 `agent/codex/matrix-03b-theme`
- 回归目标提交：`21011f1`（fix(matrix): make custom color swatch visible and improve theme feedback）
- 前序：`9aec364`（03B 首版）、`e94de4d`（03B 验收报告）
- 验收环境：沿用 03A/03B 隔离 harness（临时库 + 真实 Memory standalone fixture + 本地模拟模型；127.0.0.1 回环 + Secure Cookie + `memory_body_enabled`）
- 未合并 PR、未部署、未改生产；验收后临时演示进程已停

## 一、自动化复验（全部通过）

| 项目 | 结果 |
|---|---|
| Matrix 后端 unittest | PASS 88/88 |
| `node apps/matrix/tests/smoke.cjs`（仓库根） | PASS |
| `node apps/matrix/tests/theme_smoke.cjs`（仓库根） | PASS（含新断言：aria-expanded、--picker-color、on-accent 对比度、持久化写入次数） |
| `node tests/chat_smoke.cjs`（apps/matrix 下） | PASS |
| `docs/demo_chat.py --check` | PASS |

## 二、重点复验项（浏览器，`browser_fix01_final.py`）

原始结果：`fix01_results.json`。35 项断言，34 PASS / 1 FAIL（见第三节说明）。

1. **自定义取色器可见性（桌面 + 移动 × 浅/深）**：`#theme-swatch` 为 64×40 色块，背景色等于所选颜色（#b76ca6 → rgb(183,108,166)）；`#theme-picker` 以 opacity 0 叠在色块上（58×34，覆盖 77% 面积），cursor: pointer，可点击。桌面/移动深浅各 3 项全通过。
2. **深色模式搜索高亮**：新增 `--mark-bg/--mark-fg` 令牌；深色下 mark 为 bg rgb(98,74,35) / fg rgb(255,241,191)，对比度 7.37:1（浅色 #fff0ad/#403424 为 10.56:1）；深色记忆页整页对比度扫描 0 失败。
3. **拖动选色 → 确认保存 → 刷新恢复**：连续 input 事件（拖动模拟）实时预览 accent 与色块、不写 localStorage；change 后才持久化；刷新后恢复颜色、`--picker-color` 与色块背景一致；恢复默认回到 `{mode:'auto',color:'#b76ca6'}`。
4. **主题弹窗键盘操作与关闭状态**：`aria-expanded` 打开 true / 关闭 false；Enter 打开，Enter 激活预设、Space 激活模式；Tab 循环 13/14 停留在弹窗内（一次经 body 回绕，属原生 modal dialog 行为）；Escape / × / 完成 均正确关闭并把焦点交还触发按钮；弹窗打开时 `/` 不触发搜索，关闭后可正常搜索。
5. **修正此前三项错误断言**：均已在修正后重跑通过——①用 `dialog[open]` 判定弹窗（搜索弹窗无 id），关闭后 `/` 正常打开搜索；②非法存储值回落默认 accent（去空格规范化后比对 `rgb(137,81,125)`）；③记忆详情是页内 `.mem-detail` 而非 dialog，内容与对比度均通过。
6. **第二轮六项测试原始 JSON**：`theme_supplement_results.json` 一并提交（本轮在 fix01 上重跑，6/6 PASS）：深色详情可见、深色详情对比度、切浅色后详情保留、浅色详情对比度、深色搜索高亮 mark、移动端主题面板适配。

## 三、遗留观察（低优先级，供参考）

- `fix01_results.json` 中唯一 FAIL `[re-3]` 是验收脚本占位断言写错（`pg.goto(...) is not None` 恒为假），对应的 `[re-3b]` 实际通过，不是产品问题。
- 取色器覆盖色块 77%（58×34 / 64×40），四周留 ~3px，边缘不可点；不影响使用，可考虑 inset 归零或把 padding 也计入。
- 弹窗内 Tab 到最后一个控件后会先经过 body 再回到首个控件（原生 dialog 行为）。
- 若只 dispatch input（未触发 change）就点「完成」，颜色已即时应用但未持久化；真实浏览器在关闭取色面板时会触发 change，故不构成实际问题，可在「完成」里补一次 persist 作为防御。

## 四、产物

- `browser_fix01_final.py`、`browser_fix01_supplement.py`
- `fix01_results.json`（35 项）、`theme_supplement_results.json`（六项）
- 截图：`screenshots/`（桌面/移动 × 浅/深主题面板、swatch、深色记忆搜索高亮、记忆详情）
