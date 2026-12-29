#!/usr/bin/env python3
"""CyreneFilm90 v2 交付物生成：旁白 SRT、画面配套 SRT、TTS 稿、旁白起止表、超时句标注。
用法: python3 scripts/make-deliverables.py
输出目录: review/deliver-v2/
说明:
- film90-v2-narration.srt：完整旁白 SRT（16 段，含片尾提问；供负责人合成 TTS 与审片）。
- film90-v2-screen.srt：画面配套 SRT（避免与旁白重复：片尾提问由画面承载，
  此 SRT 只含画面内需要读出的关键文本时刻，供后期按需使用）。
- film90-v2-tts.txt：TTS 纯文本（每段一行，供分段合成；昔涟读 xī lián）。
- film90-v2-narration-table.md：旁白起止表（帧号 + 秒 + 文本 + 所属镜）。
- film90-v2-timeout-markers.md：超时句标注（按 30fps 预估时长与镜时长对比）。
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
VIDEO = os.path.abspath(os.path.join(HERE, ".."))
REPO = os.path.abspath(os.path.join(VIDEO, ".."))
OUT = os.path.join(REPO, "review", "deliver-v2")
os.makedirs(OUT, exist_ok=True)

FPS = 30

# 16 镜旁白（与 timeline90.ts SHOTS.narration 一致）。
NARRATION = [
    (1, 0, 119, "换个窗口，你还记得我们的约定吗？"),
    (2, 120, 239, "周五，一起看星星。"),
    (3, 240, 419, "我们叫它 Cyrene Mind，负责长期记忆。"),
    (4, 420, 599, "对话结束以后，什么值得留下？由人选定，她记下来。"),
    (5, 600, 749, "先把这句话登记下来。"),
    (6, 750, 899, "还没确认，这句话就不会出现在约定里。"),
    (7, 900, 1049, "我确认之后，它才算一条约定。"),
    (8, 1050, 1139, "现在，重启服务，再开一个新会话。"),
    (9, 1140, 1409, "重启以后，约定还在。"),
    (10, 1410, 1589, "顺着出处，还能找到当时的原话。"),
    (11, 1590, 1769, "换个账号，或是到群里问，这条约定都不会显示。"),
    (12, 1770, 1949, "昔涟的记忆核心，通过插件接入了聊天窗口。"),
    (13, 1950, 2129, "下一步，我们想让她一边和你聊天，一边在后台整理记忆。"),
    (14, 2130, 2309, "如果周五改到周六，她能不能记住变化，也说清原因？"),
    (15, 2310, 2489, "我们还想让她接下委托，回来告诉你，做到了哪一步。"),
    (16, 2490, 2699, "如果是你，最想让她记住哪一句话？"),
]

# 字幕行（与 captions90.ts CAPTION_LINES 一致；左闭右开）。
CAPTIONS = [
    (1, 0, 108, "换个窗口，你还记得我们的约定吗？", 1),
    (2, 120, 228, "周五，一起看星星。", 2),
    (3, 240, 408, "我们叫它 Cyrene Mind，负责长期记忆。", 3),
    (4, 420, 495, "对话结束以后，什么值得留下？", 4),
    (5, 495, 588, "由人选定，她记下来。", 4),
    (6, 600, 738, "先把这句话登记下来。", 5),
    (7, 750, 888, "还没确认，这句话就不会出现在约定里。", 6),
    (8, 900, 1038, "我确认之后，它才算一条约定。", 7),
    (9, 1050, 1218, "现在，重启服务，再开一个新会话。", 8),
    (10, 1230, 1398, "重启以后，约定还在。", 9),
    (11, 1410, 1578, "顺着出处，还能找到当时的原话。", 10),
    (12, 1590, 1681, "换个账号，或是到群里问，", 11),
    (13, 1681, 1758, "这条约定都不会显示。", 11),
    (14, 1770, 1837, "昔涟的记忆核心，", 12),
    (15, 1837, 1938, "通过插件接入了聊天窗口。", 12),
    (16, 1950, 2053, "下一步，我们想让她一边和你聊天，", 13),
    (17, 2053, 2118, "一边在后台整理记忆。", 13),
    (18, 2130, 2193, "如果周五改到周六，", 14),
    (19, 2193, 2298, "她能不能记住变化，也说清原因？", 14),
    (20, 2310, 2387, "我们还想让她接下委托，", 15),
    (21, 2387, 2478, "回来告诉你，做到了哪一步。", 15),
    # 片尾提问（2490–2610）由画面承载，不进旁白烧录字幕。
]


def srt_time(frame):
    """帧号 → SRT 时间（hh:mm:ss,mmm）。"""
    ms = round(frame * 1000 / FPS)
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(path, lines):
    with open(path, "w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(lines, 1):
            f.write(f"{i}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n\n")
    print("wrote", path)


def main():
    # 1. 完整旁白 SRT（16 段，按镜区间；片尾提问含内）。
    narr = [(s, e + 1, t) for (_, s, e, t) in NARRATION]
    write_srt(os.path.join(OUT, "film90-v2-narration.srt"), narr)

    # 2. 画面配套 SRT（避免与旁白重复：不含片尾提问句）。
    screen = [(s, e, t) for (_, s, e, t, _) in CAPTIONS]
    write_srt(os.path.join(OUT, "film90-v2-screen.srt"), screen)

    # 3. TTS 纯文本（每段一行）。
    with open(os.path.join(OUT, "film90-v2-tts.txt"), "w", encoding="utf-8") as f:
        for (_, _, _, t) in NARRATION:
            f.write(t + "\n\n")
    print("wrote film90-v2-tts.txt")

    # 4. 旁白起止表。
    rows = ["| 镜 | 起帧 | 止帧 | 起秒 | 止秒 | 旁白 |", "|---|---|---|---|---|---|"]
    for (shot, s, e, t) in NARRATION:
        rows.append(f"| {shot:02d} | {s} | {e} | {s/FPS:.2f} | {(e+1)/FPS:.2f} | {t} |")
    with open(os.path.join(OUT, "film90-v2-narration-table.md"), "w", encoding="utf-8") as f:
        f.write("# CyreneFilm90 v2 旁白起止表\n\n")
        f.write("预估时间（无声审片）；真实 TTS 回来后按波形重排。\n\n")
        f.write("\n".join(rows) + "\n")
    print("wrote film90-v2-narration-table.md")

    # 5. 超时句标注：按 4.5 字/秒估算语音时长，对比镜时长。
    marks = ["# CyreneFilm90 v2 超时句标注\n",
             "估算口径：中文约 4.5 字/秒（不含标点停顿）；镜时长为帧区间。\n",
             "超时 = 估算语音时长 > 镜时长 - 0.5s 呼吸余量。\n"]
    any_over = False
    for (shot, s, e, t) in NARRATION:
        chars = len([c for c in t if c not in "，。？！、· "])
        est = chars / 4.5
        avail = (e - s + 1) / FPS - 0.5
        over = est > avail
        any_over = any_over or over
        flag = "⚠ 可能超时" if over else "ok"
        marks.append(f"- 镜 {shot:02d}：{t}（{chars} 字，估算 {est:.1f}s / 可用 {avail:.1f}s）{flag}")
    if not any_over:
        marks.append("\n结论：无预计超时句。")
    with open(os.path.join(OUT, "film90-v2-timeout-markers.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(marks) + "\n")
    print("wrote film90-v2-timeout-markers.md")


if __name__ == "__main__":
    main()