# Cyrene Mind 90 秒宣传片 · 测试与交付报告

执行人：dsh ｜ 分支：feat/film-90-v1 ｜ 完成：2026-12-20
仓库根：`/workspace/Cyrene-Promo/repo`（本文件所在的 Git 仓库根）

---

## 1. 测试结果

### 1.1 成片规格（ffprobe 核验）

ffprobe 证据：`_tmp/review-ffprobe.json`、`_tmp/clean-ffprobe.json`
（工具：`video/node_modules/@remotion/compositor-linux-x64-gnu/ffprobe`，FFmpeg n7.1）

| 版本 | 文件 | 分辨率 | fps | 帧数 | 时长 | 音轨 | 编码 | pix_fmt |
|------|------|--------|-----|------|------|------|------|---------|
| 审片版 | `renders/film90-review.mp4` | 1920×1080 | 30 | 2700 | 90.000s | 无 | h264 | yuv420p |
| 干净版 | `renders/film90-clean.mp4` | 1920×1080 | 30 | 2700 | 90.000s | 无 | h264 | yuv420p |
| 粗剪 | `renders/film90-rough.mp4` | 640×360 | — | — | — | 无 | — | — |

全部满足验收标准：1920×1080、30 fps、2700 帧、90 秒、无音轨、H.264、yuv420p。

### 1.2 16 镜时间表

`video/src/film/timeline90.ts`：16 镜闭区间帧号，0–2699 共 2700 帧，无重叠、无空档。
`node --test src/film/timeline90.test.mjs` → 4/4 通过（无重叠/无空档/帧总数/首尾帧断言）。

### 1.3 测试运行

- `node --test src/effects/MemoryRipple.test.mjs` → 14/14 通过（15s 样片特效回归）。
- `node --test src/film/timeline90.test.mjs` → 4/4 通过。
- 15s 样片 `npm run stills` → `renders/60.png`、`201.png`、`330.png`、`408.png` 原测试仍可运行（记录差异：见 §5）。
- 32 张关键帧存于 `renders/film90-stills/`（f0000–f2699），断点续跑由 `scripts/film-stills.mjs` 支持。

## 2. 最终版本

- **审片版** `renders/film90-review.mp4`（5 981 468 B，烧录底部字幕 + 角标口径）
- **干净版** `renders/film90-clean.mp4`（5 814 062 B，保留界面/品牌/状态标签/网址，关闭旁白字幕）
- **粗剪** `renders/film90-rough.mp4`（640×360，转场草检）
- 分段渲染 → concat 流复制 → ffprobe -count_frames 核验 2700 帧；日志 `renders/full-render.log`、`renders/rough-render.log`。
- 命令：`npm run film:stills`、`npm run film:render`（--comp=review|clean、--rough）。

## 3. 已知问题

- 旁白为**无声审片**：时间取预估字幕值（与 `inbox/Cyrene-90s-dsh/Cyrene-90s-zh-CN.srt` 一致），未做真实 TTS 波形重排。真实语音接入后需按波形复核时间轴（见 `_tmp/narration_rows.json`）。
- 360px 宽可读性为**边际**：角标字号 32px（1920 宽），缩到 360px 宽后约 6px，偏小。主标题与字幕（caption 50px）可读；角落口径标签在极小屏上建议放大或改为仅保留品牌。已在进度/交付中如实标注。
- 未来段醒目标注「未来预览 · 规划中」全程常显（帧 1950–2489，含转场首尾帧），符合任务书；但真实产品未上线，成片为演示。
- clean 版不烧录字幕，SRT 与烧录字幕不叠加（避免双字幕），交付时 SRT 单列。

## 4. 宣传口径核查

- **情景演示**：帧 0–239（0–8s）左上角常驻「情景演示」。
- **流程示意 · 授权私聊**：帧 420–1949（14–65s）模拟 UI 常驻；群聊对照（镜 11）由 Scene11 另标「权限边界示意」。
- **未来预览 · 规划中**：帧 1950–2489（65–83s）顶部醒目标注，全程不消失，含转场首尾帧（1950/2489）。
- **83s 后**（帧 2490+）：只保留品牌 `Cyrene Mind` 与 `github.com/Lichfa0405/cyrene-mind`，不出现角标。
- 展示真实流程为**授权私聊**的登记、确认、查询、重启换窗找回；全部聊天为虚构演示。
- 不出现真实账号、数据库、令牌、私人聊天或生产后台。
- 未来功能统一写为「规划中 / 我们想让她…」，不写成已上线。
- 核对：`video/src/film/labels90.tsx`、`copy90.ts`、`timeline90.ts`。

## 5. 15s 样片差异记录

- CyreneTeaser 原合成与脚本完整保留，未改动 main。
- 以 PR #1 为基底整合 PR #2 的 effects 目录；删除 `scenes/MemoryRipplePlaceholder.tsx`，CyreneTeaser 具名导入 `./effects/MemoryRipple`。
- MemoryRipple 原测试 14/14 通过，原 stills 仍可运行。

## 6. Node 版本

- 实际使用：**Node v22.23.3、npm 10.9.9**（容器默认，任务书写 Node 24）。
- Remotion 4.0.550 在 Node 22 下 `npm ci`、`node --test`、`npm run stills`、渲染全部通过。
- **未安装 Node 24**，未改动 /usr/local、/opt、/root。
- npm 缓存目录：`/workspace/Cyrene-Promo/.npm-cache`（/root/.npm 无写权限）。

## 7. 复跑命令（在 `repo/video/` 下）

```bash
npm ci                       # 依赖（Node 22 已验证）
npm run stills               # 15s 样片关键帧（CyreneTeaser 回归）
npm run film:stills          # 90s 32 张关键帧
npm run film:render -- --rough            # 粗剪 640×360
npm run film:render -- --comp=review      # 审片版
npm run film:render -- --comp=clean       # 干净版
python3 video/scripts/make-covers.py      # 封面 A/B（renders/film90-cover-*.png）
python3 video/scripts/make-covers.py --sheet  # 联系表
```

## 8. 交付物清单

- 封面 A：`renders/film90-cover-a.png`（换个窗口，她还记得吗？，1920×1080）
- 封面 B：`renders/film90-cover-b.png`（重启之后，约定还在，1920×1080）
- 联系表：`renders/film90-contact-sheet.png`（16 镜中间帧）
- SRT：`review/deliver/film90-captions.srt`
- TTS 稿：`review/deliver/film90-tts.txt`
- 旁白起止表：`review/deliver/film90-narration-table.md`
- 超时句标注：`review/deliver/film90-timeout-markers.md`（结果：无超时句）
- 审片单：`review/checklist.md`
