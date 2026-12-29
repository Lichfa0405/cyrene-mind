#!/usr/bin/env python3
"""Task B (R3 rework of 04/06/07/08): silent animation drafts for the
remaining shots 04-08, 10-15, following the R1 rendering approach:

  * each frozen SVG is split into a static background (kept from the first
    frame) + animated cue layers,
  * each cue layer fades in over 6-9 frames (smoothstep) with <=12px
    displacement, then stays still until the shot's last frame,
  * no full-page push/pull, no per-character bounce, no continuous flashing,
  * corner labels (角标) stay visible from the first frame.

R3 fix (04/06/07/08 only): the old `seg_layer` built a SECOND <text> copy
containing only the keyword, which re-rendered the keyword at the line start
(x=321) on top of the original line. That duplicate layer is deleted.
Emphasis now uses the accepted A-segment technique: the original line is
split into <tspan> segments INSIDE the same <text> element (no independent
coordinates, no manual x-shift, no background mask), and the `kind:"color"`
cue recolors only the keyword tspan in place. Prefix + keyword + suffix
re-join to the frozen copy verbatim (asserted at build time). Every highlight
returns to the original fill no later than the shot's holdFrom frame:
04->f535, 06->f883, 07->f1075, 08->f1255. Keywords that share their cue
frame with the footer (04 「二十分钟」, 06 「没再看到相关报错」,
07 「网络出口」, 08 「值得再查」) ramp in earlier (A-segment pulse style)
while the footer frame numbers stay unchanged.

Cue frames come from timeline-v3.1.json. Shots 05, 10-15 are unchanged.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from svg_helpers import (PINK, SHOTS_WINDOWS, assemble_svg, build_page,
                         cut_element, cut_g, load_svg, static_page, text_of)

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
PAGES = os.path.join(WORK, "pages")
os.makedirs(PAGES, exist_ok=True)


def inline_segments(text_markup, segments, hl_idx, seg_id):
    """R3: split ONE <text> line into <tspan> segments inside the SAME text
    element (accepted A-segment technique, see build_a.segmented_text).

    No second <text> copy, no independent tspan coordinates, no manual
    x-shift, no background mask. The highlight segment carries
    id="S-<seg_id>" and keeps the ORIGINAL fill so the kind:"color" cue can
    recolor it in place and restore it later. Prefix + keyword + suffix are
    asserted to re-join to the frozen line verbatim.

    Returns (new_markup, base_fill_hex).
    """
    open_end = text_markup.index(">")
    head = text_markup[: open_end + 1]
    body = text_markup[open_end + 1: text_markup.rindex("</text>")]
    assert "".join(segments) == body, \
        "segments must cover the line verbatim: %r vs %r" % (segments, body)
    m = re.search(r'fill="(#[0-9A-Fa-f]{6})"', head)
    assert m, "no fill on <text>: %r" % head
    base_fill = m.group(1)
    parts = []
    for i, seg in enumerate(segments):
        if i == hl_idx:
            parts.append('<tspan id="S-%s" fill="%s">%s</tspan>'
                         % (seg_id, base_fill, seg))
        else:
            parts.append("<tspan>%s</tspan>" % seg)
    return head + "".join(parts) + "</text>", base_fill


def footer_parts(body):
    """Cut the bottom footer row (divider + star + left label + right note)."""
    j = body.find('<path d="M142 806')
    end = body.find("</path>", j) + len("</path>")
    line = body[j:end]
    body = body[:j] + body[end:]
    body, star = cut_g(body, '<g transform="translate(161 914)')
    body, t1 = text_of(body, "216", "929")
    body, t2 = text_of(body, "1760", "929")
    return body, line + star + t1 + t2


def highlight_line(text_markup, keyword, seg_id):
    """R3: split ONE answer line into prefix / keyword / suffix <tspan>
    segments inside the SAME <text> element. The keyword tspan carries
    id="S-<seg_id>" and keeps the original fill so a kind:"color" cue can
    recolor it in place and restore it. Returns (new_markup, base_fill)."""
    assert keyword in text_markup, keyword
    body = text_markup[text_markup.index(">") + 1:
                       text_markup.rindex("</text>")]
    i = body.index(keyword)
    return inline_segments(text_markup, [body[:i], keyword, body[i + len(keyword):]],
                           1, seg_id)


def chat_layout(shot, q_x, q_y=369, a1_y=565, a2_y=637, hls=None):
    """Common 04/06/07/08 layout: right question bubble + left answer bubble
    + footer.

    R3: hls is a list of (line_index, keyword, fill, seg_id, color_cue) where
    color_cue supplies f_in/f_out. Each keyword is emphasized by recoloring a
    <tspan> INSIDE the original line (no duplicate answer-hl text layer)."""
    svg = load_svg(shot)
    body = svg
    # right bubble rect: find the one at y=298
    m = re.search(r'<rect x="(\d+)" y="298"[^>]*/>', body)
    body, rrect = cut_element(body, re.escape(m.group(0)))
    body, qtext = text_of(body, str(q_x), str(q_y))
    body, llogo = cut_g(body, '<g transform="translate(141 500)')
    m = re.search(r'<rect x="272" y="482"[^>]*/>', body)
    body, lrect = cut_element(body, re.escape(m.group(0)))
    body, a1 = text_of(body, "321", str(a1_y))
    body, a2 = text_of(body, "321", str(a2_y))
    body, footer = footer_parts(body)

    color_cues = []
    for idx, keyword, fill, seg_id, ccue in (hls or []):
        if idx == 0:
            a1, base = highlight_line(a1, keyword, seg_id)
        else:
            a2, base = highlight_line(a2, keyword, seg_id)
        ccue = dict(ccue)
        ccue.update(id=seg_id, kind="color", from_=base, to=fill)
        color_cues.append(ccue)

    layers = [
        ("quote-right", rrect + qtext),
        ("answer-left", llogo + lrect + a1 + a2),
        ("footer", footer),
    ]
    cues = [
        dict(id="quote-right", kind="fade", frame=None, dur=8, dy=-10),
        dict(id="answer-left", kind="fade", frame=None, dur=8, dy=10),
        dict(id="footer", kind="fade", frame=None, dur=8, dy=8),
    ] + color_cues
    return body, layers, cues


SHOTS = {}


def reg(shot):
    def deco(fn):
        SHOTS[shot] = fn
        return fn
    return deco


@reg("04")
def build_04():
    # cues: f420 选卷问题 / f476 回答落下突出「填空题」 / f526 点亮「二十分钟」+复习计划
    # R3: holdFrom=535, both highlights fully restored by f535.
    # 「填空题」: in f476-484, out f523-535 (line 1, its own beat).
    # 「二十分钟」: shares the f526 footer beat -> ramps in early f510-518
    # (A-segment pulse style), footer frame unchanged, out f527-535.
    body, layers, cues = chat_layout(
        "04", 1074,
        hls=[
            (0, "填空题", "#274B9E", "t04-k1",
             dict(f_in=[476, 484], f_out=[523, 535])),
            (1, "二十分钟", "#99466B", "t04-k2",
             dict(f_in=[510, 518], f_out=[527, 535])),
        ],
    )
    cues[0]["frame"] = 420
    cues[1]["frame"] = 476
    cues[2]["frame"] = 526
    return body, layers, cues


@reg("05")
def build_05():
    # cues: f600 左侧问题 / f646 依次展开考点和题型 / f688 停在「二十分钟做填空」
    svg = load_svg("05")
    body = svg
    body, star = cut_g(body, '<g transform="translate(148 113)')
    body, card = cut_g(body, '<g transform="translate(1050 236)')
    body, t_question = text_of(body, "162", "391")
    body, t_question2 = text_of(body, "162", "489")
    body, t_note1 = text_of(body, "165", "660")
    body, t_note2 = text_of(body, "165", "734")
    layers = [
        ("question", t_question + t_question2),          # f600
        ("card", card),                                   # f646 考点/题型展开
        ("notes", t_note1 + t_note2),                     # f688 停在二十分钟
    ]
    cues = [
        dict(id="question", kind="fade", frame=600, dur=8, dy=10),
        dict(id="card", kind="fade", frame=646, dur=8, dy=10),
        dict(id="notes", kind="fade", frame=688, dur=8, dy=10),
    ]
    return body, layers, cues


@reg("06")
def build_06():
    # cues: f750 重启问题 / f815 先不用+依据 / f874 突出「没再看到相关报错」
    # R3: holdFrom=883. 「没再看到相关报错」 shares the f874 footer beat ->
    # ramps in early f858-866 (footer frame unchanged), out f875-883.
    body, layers, cues = chat_layout(
        "06", 1074,
        hls=[
            (1, "没再看到相关报错", PINK, "t06-k1",
             dict(f_in=[858, 866], f_out=[875, 883])),
        ],
    )
    cues[0]["frame"] = 750
    cues[1]["frame"] = 815
    cues[2]["frame"] = 874
    return body, layers, cues


@reg("07")
def build_07():
    # cues: f960 连接问题入场 / f1016 客户端和连接状态 / f1066 强调「网络出口」
    # R3: holdFrom=1075. 「网络出口」 shares the f1066 footer beat ->
    # ramps in early f1050-1058 (footer frame unchanged), out f1067-1075.
    body, layers, cues = chat_layout(
        "07", 1118,
        hls=[
            (1, "网络出口", "#99466B", "t07-k1",
             dict(f_in=[1050, 1058], f_out=[1067, 1075])),
        ],
    )
    cues[0]["frame"] = 960
    cues[1]["frame"] = 1016
    cues[2]["frame"] = 1066
    return body, layers, cues


@reg("08")
def build_08():
    # cues: f1140 进度询问 / f1196 「八份报告」 / f1246 点亮「值得再查」
    # R3: holdFrom=1255.
    # 「八份报告」 (line 1, own beat f1196): pulse in f1196-1204,
    # out f1220-1228, fully restored before the f1246 beat.
    # 「值得再查」 (line 2) shares the f1246 footer beat -> ramps in early
    # f1230-1238 (footer frame unchanged), out f1247-1255.
    body, layers, cues = chat_layout(
        "08", 1338,
        hls=[
            (0, "八份报告", "#99466B", "t08-k1",
             dict(f_in=[1196, 1204], f_out=[1220, 1228])),
            (1, "值得再查", "#99466B", "t08-k2",
             dict(f_in=[1230, 1238], f_out=[1247, 1255])),
        ],
    )
    cues[0]["frame"] = 1140
    cues[1]["frame"] = 1196
    cues[2]["frame"] = 1246
    return body, layers, cues


@reg("10")
def build_10():
    # cues: f1500 回放开场原句 / f1546 没有项目名+当前任务 / f1588 亮起「复查关键帧」
    svg = load_svg("10")
    body = svg
    body, star = cut_g(body, '<g transform="translate(148 113)')
    body, hub = cut_g(body, '<g transform="translate(777 483)')
    body, line1 = cut_element(body, r'<path d="M777 483 L993 360"[^>]*/>')
    body, line2 = cut_element(body, r'<path d="M777 483 L993 694"[^>]*/>')
    body, quote = text_of(body, "164", "452")
    body, note = text_of(body, "168", "573")
    body, t_now_h = text_of(body, "1058", "345")
    body, t_now = text_of(body, "1058", "420")
    body, t_next_h = text_of(body, "1058", "673")
    body, t_next = text_of(body, "1058", "748")
    layers = [
        ("quote", quote + note),                        # f1500 回放开场原句
        ("now", line1 + hub + t_now_h + t_now),         # f1546 当前任务
        ("next", line2 + t_next_h + t_next),            # f1588 复查关键帧
    ]
    cues = [
        dict(id="quote", kind="fade", frame=1500, dur=8, dy=10),
        dict(id="now", kind="fade", frame=1546, dur=8, dy=10),
        dict(id="next", kind="fade", frame=1588, dur=8, dy=10),
    ]
    return body, layers, cues


@reg("11")
def build_11():
    # cues: f1650 授权私聊范围+确认条件 / f1706 换窗找回结果 / f1756 账号群聊限制
    svg = load_svg("11")
    body = svg
    body, logo = cut_g(body, '<g transform="translate(130 80)')
    body, rings = cut_g(body, '<g transform="translate(960 791)')
    body, t1 = text_of(body, "960", "428")
    body, t2 = text_of(body, "960", "568")
    body, t3 = text_of(body, "960", "657")
    layers = [
        ("logo", logo),
        ("line1", t1),
        ("line2", t2),
        ("line3", t3),
        ("rings", rings),
    ]
    cues = [
        dict(id="logo", kind="fade", frame=1650, dur=1, dy=0, mode="hold"),
        dict(id="line1", kind="fade", frame=1650, dur=8, dy=10),
        dict(id="line2", kind="fade", frame=1706, dur=8, dy=10),
        dict(id="line3", kind="fade", frame=1756, dur=8, dy=10),
        dict(id="rings", kind="fade", frame=1650, dur=8, dy=8),
    ]
    return body, layers, cues


@reg("12")
def build_12():
    # cues: f1830 规划标注+主句 / f1876 左侧即时对话 / f1918 右侧后台整理
    svg = load_svg("12")
    body = svg
    body, logo = cut_g(body, '<g transform="translate(130 80)')
    body, connector = cut_element(
        body, r'<g stroke="#BFA4DA"[^>]*>.*?</g>')
    body, core = cut_g(body, '<g transform="translate(960 420)')
    body, left = cut_g(body, '<g transform="translate(491 644)')
    body, right = cut_g(body, '<g transform="translate(1429 644)')
    body, main = text_of(body, "960", "310")
    body, lt = text_of(body, "491", "754")
    body, rt = text_of(body, "1429", "754")
    body, ls = text_of(body, "491", "850")
    body, rs = text_of(body, "1429", "850")
    layers = [
        ("logo", logo),
        ("main", main),                                   # f1830
        ("left", core + connector + left + lt + ls),      # f1876
        ("right", right + rt + rs),                       # f1918
    ]
    cues = [
        dict(id="logo", kind="fade", frame=1830, dur=1, dy=0, mode="hold"),
        dict(id="main", kind="fade", frame=1830, dur=8, dy=10),
        dict(id="left", kind="fade", frame=1876, dur=8, dy=10),
        dict(id="right", kind="fade", frame=1918, dur=8, dy=10),
    ]
    return body, layers, cues


@reg("13")
def build_13():
    # cues: f1980 委托原句 / f2036 主对话高数题 / f2086 后台宣传片进度
    svg = load_svg("13")
    body = svg
    body, logo = cut_g(body, '<g transform="translate(130 80)')
    body, divider = cut_element(body, r'<path d="M912 550 L912 825"[^>]*/>')
    body, quote = text_of(body, "960", "362")
    body, l_h = text_of(body, "211", "631")
    body, l_t = text_of(body, "211", "730")
    body, r_h = text_of(body, "1040", "631")
    body, r_t = text_of(body, "1040", "730")
    layers = [
        ("logo", logo),
        ("quote", quote),                                 # f1980
        ("left", divider + l_h + l_t),                    # f2036
        ("right", r_h + r_t),                             # f2086
    ]
    cues = [
        dict(id="logo", kind="fade", frame=1980, dur=1, dy=0, mode="hold"),
        dict(id="quote", kind="fade", frame=1980, dur=8, dy=10),
        dict(id="left", kind="fade", frame=2036, dur=8, dy=10),
        dict(id="right", kind="fade", frame=2086, dur=8, dy=10),
    ]
    return body, layers, cues


@reg("14")
def build_14():
    # cues: f2160 问题+临时决定 / f2216 原计划降亮+新提议亮起 / f2266 强调「等你确认」
    svg = load_svg("14")
    body = svg
    body, logo = cut_g(body, '<g transform="translate(130 80)')
    body, divider = cut_element(body, r'<path d="M1126 319 L1126 797"[^>]*/>')
    body, row1g = cut_g(body, '<g transform="translate(1126 350)')
    body, row2g = cut_g(body, '<g transform="translate(1126 560)')
    body, row3g = cut_g(body, '<g transform="translate(1126 770)')
    body, title = text_of(body, "176", "399")
    body, decide = text_of(body, "177", "541")
    body, note = text_of(body, "177", "692")
    body, r1 = text_of(body, "1196", "366")
    body, r2 = text_of(body, "1196", "576")
    body, r3 = text_of(body, "1196", "786")
    layers = [
        ("logo", logo),
        ("left", title + decide),                         # f2160
        ("row1", divider + row1g + r1),                   # f2160 原计划(随后降亮)
        ("row2", row2g + r2),                             # f2216 新提议
        ("row3", row3g + r3),                             # f2266 等你确认
        ("note", note),                                   # f2216
    ]
    cues = [
        dict(id="logo", kind="fade", frame=2160, dur=1, dy=0, mode="hold"),
        dict(id="left", kind="fade", frame=2160, dur=8, dy=10),
        dict(id="row1", kind="fade", frame=2160, dur=8, dy=8),
        dict(id="row2", kind="fade", frame=2216, dur=8, dy=10),
        dict(id="row3", kind="fade", frame=2266, dur=8, dy=10),
        dict(id="note", kind="fade", frame=2216, dur=8, dy=8),
    ]
    return body, layers, cues


@reg("15")
def build_15():
    # cues: f2340 进展标题 / f2386 已整理分镜 / f2428 突出待选开场
    svg = load_svg("15")
    body = svg
    body, logo = cut_g(body, '<g transform="translate(130 80)')
    body, card = cut_g(body, '<g transform="translate(1065 240)')
    body, t1 = text_of(body, "166", "404")
    body, t2 = text_of(body, "166", "500")
    body, note = text_of(body, "167", "663")
    layers = [
        ("logo", logo),
        ("title", t1 + t2),                               # f2340
        ("card", card),                                   # f2386 分镜对照稿
        ("note", note),                                   # f2428
    ]
    cues = [
        dict(id="logo", kind="fade", frame=2340, dur=1, dy=0, mode="hold"),
        dict(id="title", kind="fade", frame=2340, dur=8, dy=10),
        dict(id="card", kind="fade", frame=2386, dur=8, dy=10),
        dict(id="note", kind="fade", frame=2428, dur=8, dy=10),
    ]
    return body, layers, cues


if __name__ == "__main__":
    manifest = {}
    for shot in sorted(SHOTS):
        background, layers, cues = SHOTS[shot]()
        for c in cues:
            if c.get("kind") == "color":
                assert "f_in" in c and "f_out" in c, (shot, c)
            else:
                assert c.get("frame") is not None, (shot, c)
        svg_block = assemble_svg(background, layers)
        page = build_page(svg_block, cues)
        path = os.path.join(PAGES, shot + ".html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(page)
        spath = os.path.join(PAGES, "static-" + shot + ".html")
        with open(spath, "w", encoding="utf-8") as f:
            f.write(static_page(load_svg(shot)))
        start, end = SHOTS_WINDOWS[shot]
        manifest[shot] = dict(page=path, static_page=spath, start=start, end=end)
        print("built", shot, "->", path, "layers:", [l[0] for l in layers])
    with open(os.path.join(WORK, "manifest-b.json"), "w") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print("manifest-b written")
