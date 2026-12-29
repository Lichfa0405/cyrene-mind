# Cyrene Mind 90 秒宣传片 · V3.2 R3 复审交接

## 给 GPT 的复审请求

本轮只修复 V3.2 复审指出的 04、06、07、08 四镜关键词文字重叠，其余 13 镜与全部时间边界保持 V3.2 基线。请重点核对：

1. 04「填空题」「二十分钟」、06「没再看到相关报错」、07「网络出口」、08「八份报告」「值得再查」是否在原行原位着色，行首无第二份副本或叠字。
2. 每镜末帧是否逐字可读，恢复帧和末帧是否无残留高亮。
3. 其他镜头、B/C 段、时间轴和文案是否未被本轮改动。

## 分支与基线

- 分支：`feat/film-90-v3`
- 本轮基线：`c7f69ca`（V3.2）
- 产物目录：`release/film-90-v3.2/`
- R3 报告：`release/film-90-v3.2/report-r3.md`
- R3 检查：`release/film-90-v3.2/r3/check/`
- 机器可读结果：`release/film-90-v3.2/r3/check-results-r3.json`

## 交付物

| 文件 | 镜头 | 帧数 | 时长 | 规格 |
|---|---|---:|---:|---|
| `release/film-90-v3.2/remaining/shot-04.mp4` | 04 | 180 | 6.00 s | 1920×1080 / 30fps / H.264 / yuv420p / 无音轨 |
| `release/film-90-v3.2/remaining/shot-06.mp4` | 06 | 210 | 7.00 s | 同上 |
| `release/film-90-v3.2/remaining/shot-07.mp4` | 07 | 180 | 6.00 s | 同上 |
| `release/film-90-v3.2/remaining/shot-08.mp4` | 08 | 180 | 6.00 s | 同上 |

配套检查：

- 四镜完整末帧：`release/film-90-v3.2/r3/check/final-frame-shot-{04,06,07,08}.png`
- 6 个关键词的峰值/恢复/末帧局部图（18 张）：`release/film-90-v3.2/r3/check/shot-*-{peak,recover,end}.png`
- 末帧与冻结 PNG 文字区对照（4 张）：`release/film-90-v3.2/r3/check/compare-shot-*-textregion.png`
- 回归脚本与源文件：`release/film-90-v3.2/src/checks_r3.py`、`src/build_b.py`、`src/encode.py`、`src/render.py`

## 自动验收摘要

- 规格：四镜均 1920×1080 / 30fps / yuv420p / 无音轨，帧数 180/210/180/180。
- DOM：每镜冻结句子仅出现 1 次，目标词仅在原句内出现 1 次，旧 `answer-hl` 副本已移除，颜色 cue 均在 holdFrom 前恢复。
- 像素：6 个关键词峰值高亮占比 13.5%–21.5%，峰值↔恢复关键词框外差异均值 0.084–0.430、>60 px 为 0；恢复帧与末帧高亮残留均为 0 px。
- 末帧：四镜与冻结 PNG 文字区域平均绝对差 1.396–1.658，无布局偏移。
- 回归脚本重跑：0 failures。

## 已知边界

- 本轮仍未混音、TTS、配乐、字幕或完整 90 秒合成。
- TTS 按之前方案用手机渲染，音色与速度沿用既有方案，不另开新音色挑选。
- 其余镜头未重渲；04/06/07/08 旧的 `remaining/check/` 检查图已移除，以 `r3/check/` 为准。
