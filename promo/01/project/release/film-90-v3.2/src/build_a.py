#!/usr/bin/env python3
"""Task A (R2): rebuild sample A (shots 01-03) with corrected highlights.

Changes vs the original _tmp/render/build.py:
  * 01 镜「跑完了」: the quote <text> is split into three <tspan> segments of
    the SAME text layer ("这会儿 / 跑完了 / 。"). The base layer carries the
    full sentence in white; a sibling segment layer (same geometry, same
    single text element layout) carries only 「跑完了」 in brand pink and is
    animated with the ORIGINAL pulse curve (fade-in f0037-0045, hold to
    f0050, fade-out f0050-0058). 「这会儿」, the period and the quotes keep
    the base white fill; from f0058 the whole sentence is white again.
    No overlay mask, no second full-sentence copy.
  * 02 镜「关键帧」: the second answer line is split into the same three-part
    segmentation ("明天我再抽查一遍 / 关键帧 / 。"). The 「关键帧」 segment
    layer transitions to brand pink f0196-0200, holds f0201-0208, recovers
    f0209-0216 (opacity ramps; geometry/baseline/letter-spacing untouched).
    Footer still enters at f0208; f0217-0269 frozen.
Everything else (copy, sizes, layout, corner labels, background) unchanged.

Note on technique: this headless Chrome build does not reliably repaint
in-place SVG <tspan> fill/opacity mutations (verified: identical bytes for
different frames), while group-level opacity/transform mutations repaint
every frame. The segment layers therefore animate group opacity, which is
pixel-identical to per-tspan coloring and keeps the frozen geometry.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from svg_helpers import (PINK, SHOTS_WINDOWS, assemble_svg, build_page,
                         cut_element, cut_g, load_svg, static_page, text_of)

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
PAGES = os.path.join(WORK, "pages")
os.makedirs(PAGES, exist_ok=True)


def split_text_segments(text_markup, segments, seg_fill=None):
    """Split a <text>...</text> into per-segment markup strings.

    Returns (base_markup, [seg_markup...]) where base_markup is the original
    <text> element with each segment wrapped in a plain <tspan> (geometry
    unchanged) and each seg_markup is a full <text> element copying the
    original attributes (fill replaced by seg_fill when given) but
    containing exactly one segment.
    """
    open_end = text_markup.index(">")
    head = text_markup[: open_end + 1]
    body = text_markup[open_end + 1: text_markup.rindex("</text>")]
    # validate segmentation covers the body exactly
    joined = "".join(segments)
    assert joined == body, "segments must cover the text exactly: %r vs %r" % (joined, body)
    base = head + "".join("<tspan>%s</tspan>" % s for s in segments) + "</text>"
    segs = []
    for s in segments:
        h = head
        if seg_fill is not None:
            import re as _re
            h = _re.sub(r'fill="#[0-9A-Fa-f]{6}"', 'fill="%s"' % seg_fill, head, count=1)
        segs.append(h + s + "</text>")
    return base, segs


def segmented_text(text_markup, segments, hl_idx, seg_id):
    """One <text> element split into <tspan> segments; highlight segment
    carries an id and starts white so JS can recolor it in place."""
    open_end = text_markup.index(">")
    head = text_markup[: open_end + 1]
    body = text_markup[open_end + 1: text_markup.rindex("</text>")]
    assert "".join(segments) == body, "segments must cover the text exactly"
    parts = []
    for i, seg in enumerate(segments):
        if i == hl_idx:
            parts.append('<tspan id="%s" fill="#F8F6FF">%s</tspan>' % (seg_id, seg))
        else:
            parts.append("<tspan>%s</tspan>" % seg)
    return head + "".join(parts) + "</text>"


def build_01():
    svg = load_svg("01")
    body = svg
    body, logo = cut_g(body, '<g transform="translate(130 80)')
    body, rings = cut_g(body, '<g transform="translate(960 778)')
    body, quote = text_of(body, "960", "494")
    body, question = text_of(body, "960", "627")
    quote_seg = segmented_text(quote, ["“这会儿", "跑完了", "。”"], 1, "S-quote-seg")
    layers = [
        ("corner-logo", logo),
        ("rings", rings),
        ("quote", quote_seg),
        ("question", question),
    ]
    cues = [
        dict(id="quote", kind="fade", frame=0, dur=8, dy=10),
        dict(id="rings", kind="fade", frame=0, dur=8, dy=8),
        dict(id="corner-logo", kind="fade", frame=0, dur=1, dy=0, mode="hold"),
        dict(id="question", kind="fade", frame=71, dur=8, dy=12),
        dict(id="quote-seg", kind="color", mode="pulse", from_="#F8F6FF",
             to=PINK, frame=37, dur=8, hold=13),
    ]
    return build_page(assemble_svg(body, layers), cues), svg


def build_02():
    svg = load_svg("02")
    body = svg
    body, rrect = cut_element(body, r'<rect x="1384" y="298"[^>]*/>')
    body, rtext = text_of(body, "1426", "369")
    body, llogo = cut_g(body, '<g transform="translate(141 500)')
    body, lrect = cut_element(body, r'<rect x="272" y="482"[^>]*/>')
    body, ltext1 = text_of(body, "321", "565")
    body, ltext2 = text_of(body, "321", "637")
    j = body.find('<path d="M142 806')
    end = body.find("</path>", j) + len("</path>")
    footer_line = body[j:end]
    body = body[:j] + body[end:]
    body, fstar = cut_g(body, '<g transform="translate(161 914)')
    body, ftext1 = text_of(body, "216", "929")
    body, ftext2 = text_of(body, "1760", "929")
    ltext2_seg = segmented_text(
        ltext2, ["明天我再抽查一遍", "关键帧", "。"], 1, "S-answer-seg")
    layers = [
        ("quote-right", rrect + rtext),
        ("answer-left", llogo + lrect + ltext1 + ltext2_seg),
        ("footer", footer_line + fstar + ftext1 + ftext2),
    ]
    cues = [
        dict(id="quote-right", kind="fade", frame=120, dur=8, dy=-10),
        dict(id="answer-left", kind="fade", frame=166, dur=8, dy=10),
        dict(id="footer", kind="fade", frame=208, dur=8, dy=8),
        dict(id="answer-seg", kind="color", mode="ramp", from_="#F8F6FF",
             to=PINK, f_in=[196, 200], f_hold=[200, 209], f_out=[209, 216]),
    ]
    return build_page(assemble_svg(body, layers), cues), svg


def build_03():
    """03 unchanged from the original pipeline."""
    svg = load_svg("03")
    body = svg
    body, logo = cut_g(body, '<g transform="translate(606 310)')
    body, tagline = text_of(body, "960", "594")
    body, connect = text_of(body, "960", "700")
    layers = [
        ("brand", logo),
        ("tagline", tagline),
        ("connect", connect),
    ]
    cues = [
        dict(id="brand", kind="fade", frame=270, dur=9, dy=8),
        dict(id="tagline", kind="fade", frame=316, dur=8, dy=10),
        dict(id="connect", kind="fade", frame=358, dur=8, dy=8),
    ]
    svg_block = assemble_svg(body, layers)
    return build_page(svg_block, cues), svg


BUILDERS = {"01": build_01, "02": build_02, "03": build_03}

if __name__ == "__main__":
    manifest = {}
    for shot, fn in BUILDERS.items():
        page, svg_full = fn()
        path = os.path.join(PAGES, shot + ".html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(page)
        spath = os.path.join(PAGES, "static-" + shot + ".html")
        with open(spath, "w", encoding="utf-8") as f:
            f.write(static_page(svg_full))
        start, end = SHOTS_WINDOWS[shot]
        manifest[shot] = dict(page=path, static_page=spath, start=start, end=end)
        print("built", shot, "->", path)
    with open(os.path.join(WORK, "manifest.json"), "w") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print("manifest written")
