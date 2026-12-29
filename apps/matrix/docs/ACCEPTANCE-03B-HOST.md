# Matrix-03B-Host 主题系统 独立验收报告（草稿）

- 仓库：Lichfa0405/cyrene-mind；PR #32；提交 `9aec3646fd55e74cc19aedadd9566ab94c3b6d6d`（+ 父提交 4de49ea）
- 隔离检出：`（隔离 worktree，评审机临时检出）`（detached worktree，未覆盖现有部署）
- Memory 开发基线：沿用 03A 的 `03A 的 Memory 独立检出（基线 183e52b）`（183e52b）
- 验收方式：沿用 03A 的 demo_harness（临时库 + 真实 Memory standalone fixture + 本地模拟模型），Matrix 绑定 127.0.0.1:18951、Secure Cookie、`memory_body_enabled=1` 以覆盖记忆中心；另起 18950（聊天开、正文关）
- 未合并 PR、未部署、未改生产数据库/配置/服务；验收前后生产进程 PID 未变

## 一、自动化复验（全部通过）

| 项目 | 结果 |
|---|---|
| Matrix 后端 unittest | PASS 88/88（29.5s） |
| `node tests/smoke.cjs`（apps/matrix 下） | PASS |
| `node tests/chat_smoke.cjs` | PASS |
| `node tests/theme_smoke.cjs` | PASS |
| `docs/demo_chat.py --check` | PASS |

说明：文档里 `node apps/matrix/tests/...` 相对路径问题（03A 已记录）依旧存在，需在 `apps/matrix` 下执行。

## 二、真实浏览器主题验收（`browser_theme_accept.py`，结果 `theme_results.json`）

总计 116 项断言，113 PASS / 3 FAIL；逐条复核后 3 条 FAIL 均为验收脚本自身的问题，不是功能缺陷（已补测确认，见第六节）：

1. `slash opens search after panel closed`：脚本用了不存在的 `#dialog[open]` 选择器（搜索弹窗是无 id 的 `<dialog>`），选择器写错，实际「弹窗打开时 / 不触发搜索」的守卫生效。
2. `invalid stored color ignored`：值正确回落到默认（`rgb(137,81,125)` = 默认 #b76ca6 在浅色下适配后的结果），只是字符串带空格导致比较失败。
3. `memory detail dialog opened`：脚本点中的是记忆中心页首批按钮（筛选/统计），不是记录详情入口，详情弹窗的深浅色对比 **尚未验证**，需要补测。

### 覆盖到的内容

- 8 个视图（home / chat / flag / grid / db / star / alert / book）× 桌面 1440x950 / 移动 390x844 × 浅色/深色：无横向溢出；逐元素文字-背景对比度扫描（WCAG AA，大字号 3:1、正文 4.5:1）0 失败项。
- 3 种显示模式（跟随系统/浅色/深色）：显式模式不受系统影响；跟随系统随 `prefers-color-scheme` 实时切换。
- 6 套预设：名称与色值一一对应（昔涟 #b76ca6、紫藤 #7757d6、湖蓝 #397ecd、松绿 #218678、琥珀 #ca812b、玫瑰 #cc526d），点击即生效、`aria-pressed` 正确、写入 `cyrene.matrix.appearance.v1`。
- 自定义颜色：浅/深两模式下各测 #000000、#ffffff、#ffff00、#ff0000、#00ff00、#0000ff、#676767，home 页对比度扫描 0 失败；十六进制回显大写。
- 持久化：刷新后 mode/color/--accent 一致；非法/被篡改的存储值回落默认；localStorage 被禁用时仍当页生效并提示「仅本页有效」。
- 恢复默认：回到 `{mode:"auto",color:"#b76ca6"}`，选中态回到「昔涟」。
- 主题切换不触发任何 `/matrix/api/` 请求；聊天草稿保留、`.chat-panel` 未重挂载；聊天用户/助手气泡在深色下对比度达标。
- 主题面板在桌面与移动端均不超出视口；主题面板打开时 `/` 不再触发搜索。
- 截图 17 张：`desktop_{light,dark}_{home,chat,memory,theme}.png`、`mobile_{light,dark}_{home,chat,memory,theme}.png`、`chat_dark_with_draft.png`。

## 三、记录的问题与改进建议（供 GPT 统一整改）

1. **（低，视觉）** 记忆中心高亮 `mark` 仍是写死的 `#fff0ad/#403424`，深色下是一块亮黄，建议提成 `--mark-bg/--mark-fg` 令牌。
2. **（低，健壮性）** `--on-accent` 只按模式取白/深色（浅色 `#ffffff`、深色 `#151521`），不随最终 accent 亮度计算；当前 5:1 约束下实测都达标，但建议直接按最终 accent 亮度在 `#fff/#151521` 里择优，避免阈值边界情况。
3. **（低，性能）** 颜色选择器 `oninput` 每帧写一次 localStorage，拖动时会高频写；可节流到 change 或 `requestAnimationFrame`。
4. **（低，可访问性）** `#appearance` 按钮有 `aria-haspopup="dialog"`，但没有 `aria-expanded` 状态；预设色点显示的是原始预设色，而实际渲染的是适配后的 accent，二者可能看起来不同。
5. **（信息）** 主题偏好仅存本浏览器 localStorage，不跨设备同步、不可导出；按 03B 设计如此，需在文档说明。
6. **（中，视觉）** 自定义颜色选择器 `input[type=color]` 被 `border:0;background:transparent` 去掉外观，截图中只呈现一条细线，辨识度很低，建议包裹成可见色块按钮。
7. **（低，视觉）** 深色下 hero 插画压到 0.32 后整体偏灰发闷，可考虑给深色单独调一版插画或加渐变过渡。

## 四、与 AstrBot 调色盘插件（v0.5.12）对照

插件机制（`palette/colors.py`、`palette/theme.py`）：从壁纸像素聚类提取主色/辅色（`_select_primary/_select_secondary`，按 count/饱和度/亮度/色相距离筛选），`_normalize_ui_color` 把颜色压到安全亮度带，`_derive_secondary` 色相旋转派生辅色；再叠整页 CSS 变量 + 玻璃/模糊/遮罩/滤镜 + 文字阴影/描边增强可读性，并自动建议切深色。

可借鉴点：
- 由单一用户色派生一对主/辅色（色相距离规则），Matrix 目前只有一个 accent；
- 用「亮度带钳制」替代当前逐步 mix 循环，语义更直观，也便于给出稳定色阶；
- 低对比场景用文字阴影/描边兜底，而不是只靠改色；
- 从当前主题/背景图自动取色并同步主色，可作为后续「跟随系统/跟随壁纸」的候选。


## 六、补测与视觉复核（第 2 轮）

### 补测（`browser_theme_supplement.py`，结果 `theme_supplement_results.json`）
- 共 6 项，全部 PASS：记忆详情在浅色/深色下打开、对比度扫描 0 失败、切换主题后详情保留且重新扫描仍 0 失败；深色下搜索高亮 `mark` 存在（bg rgb(255,240,173) / fg rgb(64,52,36)）；移动端主题面板不超视口。
- 第 1 轮 3 条 FAIL 已复核确认为脚本问题：`/` 关弹窗后能正常打开搜索（弹窗为无 id 的 `<dialog>`，原选择器写错）；非法存储值确实回落默认（`rgb(137,81,125)`）；记忆详情是页内 `.mem-detail` 而非 `<dialog>`。

### 逐张看图（重点：实际视觉效果）
- 浅色首页：hero 插画、卡片、状态条、侧栏都正常，层次清楚；强调色（昔涟适配后为偏灰紫）在按钮和选中项上统一。
- 深色首页：深色表面 `#222331/#161722` 与文字层次舒服，卡片边框/状态条（红/绿）在深色下明显改了底色，不是简单反色；hero 插画被压到 0.32 不透明度，整体偏灰紫、略显发闷，但文字仍清晰。
- 深色记忆中心 / 深色聊天：筛选控件、日期输入、下拉框、气泡和输入框都跟着变色，没有白块残留；「查询」「发送」为浅色 accent 配深色字（`--on-accent`），对比明显。
- 主题面板（桌面深色 & 移动浅色）：三模式、六预设、说明文字、恢复默认/完成按钮都清楚；**但「自定义颜色」这一行的 `input[type=color]` 被 `border:0;background:transparent` 清掉了外观，截图里只剩一条细线，几乎看不出是取色器**——建议给它加可见的色块/圆角边框（这是本轮最主要的视觉问题）。
- 移动端首页：单列排布正常，顶栏按钮（刷新/搜索/主题/说明）能一起放下，没有压缩变形。

## 五、产物

- `（本机临时验收目录）/browser_theme_accept.py`、`theme_results.json`
- `（本机临时验收目录）screenshots/`（主截图 17 张 + 补测：`desktop_{{light,dark}}_memory_detail*.png`、`desktop_dark_memory_search_mark.png`、`mobile_theme_open.png`）
- `browser_theme_supplement.py`、`theme_supplement_results.json`
- `（本机临时验收目录）/demo_harness.py`（沿用 03A 并加 `MEMORY_BODY` 开关）


## 七、复现方式（隔离环境）

```bash
# 1) 代码检出
git worktree add --detach <隔离目录>/repo 9aec3646fd55e74cc19aedadd9566ab94c3b6d6d
# 2) 自动化
python3 -B -m unittest discover -s apps/matrix/tests -p 'test_*.py'      # 88/88
cd apps/matrix && node tests/smoke.cjs && node tests/chat_smoke.cjs && node tests/theme_smoke.cjs
python docs/demo_chat.py --check <Memory 基线检出>
# 3) 浏览器主题验收：沿用 03A 的隔离演示 harness
#    （临时库 + 真实 Memory standalone fixture + 本地模拟模型；127.0.0.1 回环 + Secure Cookie）
#    分别以 memory_body_enabled 打开/关闭起两个实例，再跑主题验收脚本
```
