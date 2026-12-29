# Cyrene Mind 90 秒宣传片 · 进度记录（星落成涟）

执行人：dsh ｜ 分支：feat/film-90-v1 ｜ 开始：2026-12-20 ｜ **完成：2026-12-20（收尾轮）**

## 阶段 0 · 工程整合（完成）

- 基线：main = 4e4db39（仅策划与资产）。
- PR #1 head = 98efc72（主工程，含 15s 样片 CyreneTeaser）；PR #2 head = d807c0c（video/src/effects/ MemoryRipple）。
- Cyrene-Review-v1.zip 未提供 → 按任务书回退：以 PR #1 为基底合并 PR #2 的 effects 目录，删除 scenes/MemoryRipplePlaceholder.tsx，CyreneTeaser 具名导入 ./effects/MemoryRipple 并以 `<AbsoluteFill>` 包裹、置于底图之后文字之前。
- 环境：Node v22.23.3 + npm 10.9.9，Remotion 4.0.550 全部通过，**未安装 Node 24**。
- 验证：MemoryRipple 测试 14/14 通过；npm run stills 四帧核验通过。
- 提交：b098760（merge PR#2）、4be80f8（接线+占位删除+四帧核验）。
- npm 缓存目录：/workspace/Cyrene-Promo/.npm-cache。

## 阶段 1 · CyreneFilm90 合成（完成，提交 a27a49f）

- 16 镜场景、合成 CyreneFilm90、时间表 timeline90.ts（0–2699，2700 帧，30fps，90s，无重叠无空档）。
- 字幕/角标口径/文案/字体/UI/布局齐备；Root.tsx 注册 Review/Clean/Rough + 保留 CyreneTeaser。
- 脚本：film-stills.mjs（32 张关键帧，断点续跑）、film-render.mjs（分段渲染→concat→ffprobe 核验）。
- 复验：timeline90.test.mjs → 4/4 通过。

## 阶段 2 · 粗剪与正式渲染（完成）

- [x] 粗剪 `npm run film:render -- --rough` → renders/film90-rough.mp4（640×360）
- [x] 审片版 `npm run film:render -- --comp=review` → renders/film90-review.mp4
- [x] 干净版 `npm run film:render -- --comp=clean` → renders/film90-clean.mp4
- [x] 封面 A/B、联系表、SRT/TTS/旁白起止表交付
- [x] ffprobe 验收 + 360px 可读性检查 + review/film90-report.md

### 阶段 2 证据（保留）

- ffprobe：`_tmp/review-ffprobe.json`、`_tmp/clean-ffprobe.json`（1920×1080/30fps/2700 帧/90s/无音轨/h264/yuv420p）
- 渲染日志：`renders/full-render.log`、`renders/rough-render.log`
- 关键帧：`renders/film90-stills/`（f0000–f2699）
- 审片检查帧：`_tmp/review_f59.png`、`_tmp/review_f999.png`、`_tmp/clean_f999.png`、`_tmp/clean_f2595.png`

### 交付物（review/deliver/）

- `film90-captions.srt`（SRT）
- `film90-tts.txt`（TTS 稿）
- `film90-narration-table.md`（旁白起止表）
- `film90-timeout-markers.md`（超时句标注：无超时句）
- 封面：`renders/film90-cover-a.png`、`renders/film90-cover-b.png`
- 联系表：`renders/film90-contact-sheet.png`

## 收尾轮新增（本轮完成）

- 修复 `video/scripts/make-covers.py`：MERGED 字体路径指向错误目录（video/_tmp/fonts），改为仓库根 _tmp/fonts；删除 `make_cover` 内无效死代码行 `im._image.getbbox`。
- 生成封面 A/B：`renders/film90-cover-a.png`、`film90-cover-b.png`（均 1920×1080，标题宽度 1144/936px 均在 1920 内无溢出）。
- 整理交付物到 `review/deliver/`。
- 写 `review/film90-report.md`。
- 已知问题：无声审片（旁白为预估时间）；360px 角标可读性边际（32px→约6px）；未来功能均标注「规划中」。

## 下次起点

- 全部主流程已完成。若需接入真实 TTS：按波形重排旁白起止表并复核时间轴。
- 若要扩大 360px 可读性：放大角落口径标签字号后重渲染。
- 未推送成片；分支 feat/film-90-v1 可开 Draft PR，不合并、不公开发布。
