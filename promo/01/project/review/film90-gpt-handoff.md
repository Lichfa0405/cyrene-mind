# Cyrene Mind 90 秒宣传片 · 第一版问题与脚本交接（给 GPT）

## 仓库状态
- 分支：`feat/film-90-v1`
- 当前提交：`a9e9cbe`
- 工作区：`/workspace/Cyrene-Promo`，仓库：`/workspace/Cyrene-Promo/repo`
- 任务书：`/workspace/Cyrene-Promo/BRIEF.md`
- 环境：Node v22.23.3、npm 10.9.9、Remotion 4.0.550

## 第一版成品
- `renders/film90-review.mp4`：5,980,468 B，1920×1080，30fps，2700 帧，90.000s，H.264，yuv420p，无音轨，带烧录字幕与角标（本次随分支上传）
- `renders/film90-clean.mp4`：5,814,062 B，规格同上，无旁白字幕（本次随分支上传）
- `renders/film90-rough.mp4`：640×360，30fps，2700 帧，90s
- 封面：`renders/film90-cover-a.png`、`renders/film90-cover-b.png`（1920×1080）
- 联系表：`renders/film90-contact-sheet.png`（1920×1120）
- 关键帧：`renders/film90-stills/`（32 张，f0000–f2699）
- 交付文件：`review/deliver/`（SRT、TTS 稿、旁白起止表、超时句标注、封面、联系表）
- 报告与进度：`review/film90-report.md`、`review/film90-progress.md`
- 测试：timeline 4/4 + MemoryRipple 14/14，共 18/18 通过

## 验收结论
用户验收不通过，原验收撤回。用户原话要点：文字溢出、超出框架；多处重叠；很多地方写「0 条」；没有真实性，整体很 fail。

## 复核确认的问题
1. 片尾 f2594：主标题「如果是你，最想让她记住哪一句话?」、github 地址、底部字幕三层叠在一起，字幕有重影，标题和字幕重复同一句。
2. 封面 A：标题压在原始 UI 上，左上「情景演示」「新会话」挤在一起，底部字幕未清除。
3. 封面 B：标题压住右侧卡片上沿，底部仍保留「我确认之后，它才算一条约定。」字幕。
4. f0674 等界面镜头：聊天窗口几乎全空，只有按钮「手动登记这句话」，没有真实会话内容，像线框稿。
5. 多个确认列表镜头反复出现「已确认的约定 0 条」或「1 条」，视觉上像占位数据，和真实产品流程脱节。
6. 部分对话气泡文字贴边，疑似超出圆角框。
7. 360px 宽下角标约 6px，基本不可读。
8. 本版为无声审片，旁白时间为预估字幕值，没有真实 TTS 波形重排。

## 创作脚本位置
- 合成注册：`video/src/Root.tsx`（CyreneFilm90Review、CyreneFilm90Clean、CyreneFilm90Rough、CyreneTeaser）
- 主合成：`video/src/film/CyreneFilm90.tsx`
- 16 镜：`video/src/film/scenes/Scene01.tsx`–`Scene16.tsx`
- 时间表：`video/src/film/timeline90.ts`
- 字幕：`video/src/film/captions90.ts`
- 文案：`video/src/film/copy90.ts`
- 角标口径：`video/src/film/labels90.tsx`
- 布局/UI/字体：`video/src/film/layout90.ts`、`ui90.tsx`、`lib.ts`、`fonts90.ts`
- 渲染脚本：`video/scripts/film-render.mjs`、`film-stills.mjs`
- 封面脚本：`video/scripts/make-covers.py`、`film-covers.mjs`
- 复跑：`npm run film:stills`；`npm run film:render -- --rough` / `--comp=review` / `--comp=clean`

## 建议调整方向
- 真实性：不要再用空壳窗口；改用真实 AstrBot / Cyrene 界面的截图或录屏结构，聊天内容、记录列表、状态变化要有连续可信的数据。
- 数据一致性：「0 条」只在剧情确认前出现；确认后应显示真实记录和原话；群聊、换账号场景要体现权限边界，而不是只剩空白。
- 排版：建立全局安全区和层叠规则，标题、字幕、角标、网址、气泡各自固定区域；片尾先重做，彻底去掉字幕重影和多层叠加。
- 封面：从 clean 帧重新取底图，不留底部字幕；标题区做完整遮罩，避免压住 UI。
- 验收：除 ffprobe 外，必须逐镜看 1080p 和 360px 缩略图，检查文字宽度、重叠、空壳和占位数据，再重新验收。
