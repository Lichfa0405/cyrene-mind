#!/usr/bin/env python3
"""CyreneFilm90 v2 封面生成（BRIEF-v2：独立构图，直接从 sky.svg、mark.svg、
lockup.svg 生成两张封面；禁止从带字幕或残留 UI 的画面叠标题）。
A 突出问题（换个窗口，她还记得吗？），B 突出找回结果（重启之后，约定还在）。
无角标、无时间码、无旁白条。

用法:
  PYTHONPATH=_tmp/pylibs python3 scripts/make-covers.py          # 生成两张封面
  PYTHONPATH=_tmp/pylibs python3 scripts/make-covers.py --sheet  # 16 镜联系表
输出:
  renders/film90-v2-cover-a.png, film90-v2-cover-b.png, film90-v2-contact-sheet.png
依赖: cairosvg（_tmp/pylibs）、Pillow、Noto Serif SC 子集 TTF（_tmp/fonts）。
"""
import os
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
VIDEO = os.path.abspath(os.path.join(HERE, ".."))
REPO = os.path.abspath(os.path.join(VIDEO, ".."))
RENDERS = os.path.abspath(os.path.join(REPO, "renders"))
BRAND = os.path.join(REPO, "assets", "brand")
SERIF = os.path.join(REPO, "_tmp", "fonts", "noto-serif-sc-cover.ttf")
PYLIBS = os.path.join(REPO, "_tmp", "pylibs")
if PYLIBS not in sys.path:
    sys.path.insert(0, PYLIBS)

import cairosvg  # noqa: E402

COLORS = {
    "night": "#070D22",
    "text": "#F8F6FF",
    "ice": "#A9CDFF",
    "memory": "#FFB9D9",
    "subBlue": "#B9DAFF",
    "warmText": "#FAF7FF",
}

W, H = 1920, 1080


def rasterize(svg_path, out_png, width=W, height=H):
    cairosvg.svg2png(url=svg_path, write_to=out_png, output_width=width, output_height=height)
    return Image.open(out_png).convert("RGBA")


def font(size):
    return ImageFont.truetype(SERIF, size)


def text_width(draw, text, f):
    b = draw.textbbox((0, 0), text, font=f)
    return b[2] - b[0], b[3] - b[1], b


def cover_a():
    """A：突出问题。星空 + 大星核 + 两行大字 + 小字 Cyrene Mind。"""
    base = rasterize(os.path.join(BRAND, "sky.svg"), os.path.join(RENDERS, "_tmp-v2-cover-a-base.png"))
    im = base.copy()
    d = ImageDraw.Draw(im)

    # 大星核（mark.svg 放大，右上区域）。
    mark = rasterize(os.path.join(BRAND, "mark.svg"), os.path.join(RENDERS, "_tmp-v2-mark.png"), 640, 640)
    im.alpha_composite(mark, (1120, 160))

    # 两行大字（左对齐，垂直居中偏左）。
    f1 = font(150)
    l1, l2 = "换个窗口，", "她还记得吗？"
    w1, h1, b1 = text_width(d, l1, f1)
    w2, h2, b2 = text_width(d, l2, f1)
    x = 150
    y1 = 400
    y2 = y1 + 210
    d.text((x - b1[0], y1 - b1[1]), l1, font=f1, fill=COLORS["text"])
    d.text((x - b2[0], y2 - b2[1]), l2, font=f1, fill=COLORS["memory"])

    # 小字 Cyrene Mind。
    fsmall = font(56)
    ws, hs, bs = text_width(d, "Cyrene Mind", fsmall)
    d.text((x - bs[0], y2 + 200 - bs[1]), "Cyrene Mind", font=fsmall, fill=COLORS["ice"])

    out = os.path.join(RENDERS, "film90-v2-cover-a.png")
    im.convert("RGB").save(out)
    print("cover A ->", out, f"title width max={max(w1, w2)}")
    return out


def cover_b():
    """B：突出找回结果。星空 + 组合标 + 大标题 + 已确认卡片（原话）。"""
    base = rasterize(os.path.join(BRAND, "sky.svg"), os.path.join(RENDERS, "_tmp-v2-cover-b-base.png"))
    im = base.copy()
    d = ImageDraw.Draw(im)

    # 组合标 lockup（顶部居中，按原比例 920×160 放大 1.1 倍）。
    lock = rasterize(os.path.join(BRAND, "lockup.svg"), os.path.join(RENDERS, "_tmp-v2-lockup.png"), 1012, 176)
    im.alpha_composite(lock, ((W - 1012) // 2, 120))

    # 大标题（居中）。
    f1 = font(120)
    title = "重启之后，约定还在"
    w, h, b = text_width(d, title, f1)
    tx = (W - w) // 2 - b[0]
    ty = 420 - b[1]
    d.text((tx, ty), title, font=f1, fill=COLORS["text"])

    # 已确认卡片（原话，居中）。
    card_w, card_h = 1100, 180
    cx = (W - card_w) // 2
    cy = 640
    d.rounded_rectangle((cx, cy, cx + card_w, cy + card_h), radius=36,
                        fill="#111F3B", outline="#567095", width=2)
    f2 = font(76)
    quote = "「周五，一起看星星。」"
    wq, hq, bq = text_width(d, quote, f2)
    d.text(((W - wq) // 2 - bq[0], cy + (card_h - hq) // 2 - bq[1]), quote,
           font=f2, fill=COLORS["memory"])

    # 小字 Cyrene Mind。
    fsmall = font(48)
    ws, hs, bs = text_width(d, "Cyrene Mind", fsmall)
    d.text(((W - ws) // 2 - bs[0], 880 - bs[1]), "Cyrene Mind", font=fsmall, fill=COLORS["ice"])

    out = os.path.join(RENDERS, "film90-v2-cover-b.png")
    im.convert("RGB").save(out)
    print("cover B ->", out, f"title width={w}")
    return out


def contact_sheet():
    """16 镜联系表（v2 关键帧）。"""
    stills = os.path.join(RENDERS, "film90-v2-stills")
    mids = [59, 179, 329, 509, 674, 824, 974, 1099, 1319, 1499, 1679, 1859, 2039, 2219, 2399, 2594]
    cw, ch = 480, 270
    sheet = Image.new("RGB", (cw * 4, ch * 4 + 40), COLORS["night"])
    d = ImageDraw.Draw(sheet)
    dfont = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
    for i, fr in enumerate(mids):
        p = os.path.join(stills, f"f{fr:04d}.png")
        if not os.path.exists(p):
            print(f"missing still {p}; run npm run film:stills first")
            sys.exit(1)
        im = Image.open(p).convert("RGB").resize((cw, ch))
        col, row = i % 4, i // 4
        sheet.paste(im, (col * cw, row * ch))
        d.text((col * cw + 10, row * ch + ch + 6), f"shot {i+1:02d}  f{fr:04d}",
               font=dfont, fill=COLORS["ice"])
    out = os.path.join(RENDERS, "film90-v2-contact-sheet.png")
    sheet.save(out)
    print("contact sheet ->", out)


if __name__ == "__main__":
    os.makedirs(RENDERS, exist_ok=True)
    if "--sheet" in sys.argv:
        contact_sheet()
    else:
        cover_a()
        cover_b()