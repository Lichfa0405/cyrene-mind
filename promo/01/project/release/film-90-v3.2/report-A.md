# Cyrene V3.1 R2 · 任务 A 报告（A 段 01–03 高亮修正）

基线：`bb9758f` · V3.1 冻结稿；产物目录：`out-r2/`（旧 `out/` 未改动）

## 一、交付清单

| 文件 | 说明 |
|---|---|
| `out-r2/sample-A-01-03.mp4` | 420 帧 / 14.00 s / 1920×1080 / 30 fps / H.264 High / yuv420p / CRF 16 / 无音轨 |
| `out-r2/check/text-f0041.png` | 01 镜「跑完了」高亮局部对照（2×） |
| `out-r2/check/text-f0058.png` | 01 镜恢复全白局部对照（2×） |
| `out-r2/check/text-f0200.png` | 02 镜「关键帧」高亮局部对照（2×） |
| `out-r2/check/text-f0208.png` | 02 镜「关键帧」+ 底栏同屏局部对照（2×） |
| `out-r2/check/text-f0217.png` | 02 镜高亮恢复 + 冻结构图 |
| `out-r2/check/text-f0269.png` | 02 镜末帧冻结构图 |
| `out-r2/check/A-f*.png` | 六帧全幅解码帧 |
| `out-r2/source/` | 可复跑构建/渲染/编码/检查脚本与配置 |

B/C 未重渲：`out/sample-B-09.mp4`、`out/sample-C-16A-16B.mp4` 保持原样。

## 二、实现方式（已修正为真正的同层分段设色）

### 01 镜「跑完了」

- 引语仍是**同一个 `<text>` 元素**，拆为三个 `<tspan>`：「“这会儿」「跑完了」「。”」；只有第二个 `<tspan id="S-quote-seg">` 参与设色，没有第二个文字副本、没有覆盖层、没有遮罩。
- 其 `fill` 在 `#F8F6FF` 与品牌粉 `#FFB9D9` 之间按 R1 原脉冲曲线逐帧插值：f0037–0045 淡入 → f0045–0050 全粉 → f0050–0058 淡出 → **f0058 起恢复全白**。
- 「这会儿」、句号和引号始终是基础白色。

### 02 镜「关键帧」

- 第二行仍是**同一个 `<text>` 元素**，拆为「明天我再抽查一遍 / 关键帧 / 。」三个 `<tspan>`；仅 `<tspan id="S-answer-seg">` 的 `fill` 插值。
- 节奏：f0196–0200 过渡到品牌粉，f0201–0208 保持，f0209–0216 恢复白色；底栏仍从 f0208 淡入；f0217–0269 冻结构图。

### 技术说明

本机 `chrome-headless-shell` 对直接修改 `<tspan>` 属性不一定立即重栅格化，因此每帧写入分段 `fill` 后替换该 `<tspan>` 节点（clone + replaceChild）强制重绘；文字内容与几何位置只保留一份。渲染环境曾因 `/workspace/...` 路径迁移失效，已在 `source/render.py` 修正 Chrome 路径、在 `source/fonts/fonts-local.conf` 修正字体目录为真实绝对路径。

## 三、验收结果（从编码后的 MP4 回截）

| 检查项 | 结果 |
|---|---|
| f0041 引语粉色像素（R−G>20） | **3837 px**，粉色包围盒仅落在「跑完了」三字（x 944–1155）✅ |
| f0058 引语粉色像素 | **0 px**，全句恢复白色 ✅ |
| f0200 / f0208 第二行「关键帧」粉色像素 | **1386 / 1386 px**，包围盒 x 668–791，仅三字 ✅ |
| f0208 底栏同屏 | 已入场，与「关键帧」高亮同屏 ✅ |
| f0217 / f0269 「关键帧」粉色像素 | **0 / 0 px**（已恢复白色）✅ |
| 源帧 f0217 vs f0269 | 逐字节一致（冻结成立）；MP4 解码后平均绝对差 0.24，属 H.264 量化噪声 |

规格回读：420 帧、14.00 s、1920×1080、30 fps、H.264 High、yuv420p、无 Audio 流；无黑帧。

## 四、可复跑 source/

```
out-r2/source/
├── svg_helpers.py    # SVG 拆分/页面组装/动画 JS（含颜色 cue）
├── build_a.py        # 01–03 页面构建（同层 tspan 分段设色）
├── build_b.py        # 04–08、10–15 页面构建
├── render.py         # chrome-headless CDP 逐帧渲染
├── encode.py         # PNG 序列 → H.264 无声 MP4
├── checks.py         # 回截/局部对照/像素验证/末帧对照
├── fonts/            # fonts-local.conf + 字体目录软链
└── run.sh            # 一键复跑：build → render → encode → checks
```

复跑：`python3 out-r2/source/build_a.py` → `python3 render.py video A` → `python3 encode.py A` → `python3 checks.py`（依赖同工作区 `_tmp/venv` 与 repo 内 chrome-headless-shell）。
