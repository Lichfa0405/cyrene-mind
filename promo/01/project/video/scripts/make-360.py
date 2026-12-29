#!/usr/bin/env python3
"""CyreneFilm90 v2 · 360px 对照页与联系表。

用法:
  python3 scripts/make-360.py            # 关键帧 360px 对照页（原尺寸+360px 双列）
  python3 scripts/make-360.py --sheet    # 16 镜联系表（v2 关键帧）
输出:
  renders/film90-v2-360-compare.png   关键帧对照页
  renders/film90-v2-contact-sheet.png 16 镜联系表
  renders/film90-v2-covers-360.png    两张封面 360px 对照

v2 视觉修正（人工审片第 8 条）：右侧中文说明此前用 DejaVuSans 渲染，
CJK 字形缺失全部显示为豆腐块。现改用项目已有的 Noto Sans/Serif SC
（video/public/fonts/ 下 fetch-fonts.mjs 抓取的 woff2 分片）：
按本脚本所有中文标签的字符集，从分片中挑选含对应字形的 woff2，
用 fontTools 合并为一个 TTF（_tmp/fonts/make360-sans.ttf），PIL 直接
加载 TTF 渲染中文。脱糖（woff2→flavor=None）由 fontTools 完成。
"""
import os
import sys

from PIL import Image, ImageDraw, ImageFont
from fontTools.ttLib import TTFont

HERE = os.path.dirname(os.path.abspath(__file__))
VIDEO = os.path.abspath(os.path.join(HERE, ".."))
REPO = os.path.abspath(os.path.join(VIDEO, ".."))
RENDERS = os.path.join(REPO, "renders")
STILLS = os.path.join(RENDERS, "film90-v2-mp4frames")
STILLS_REVIEW = os.path.join(RENDERS, "film90-v2-mp4frames")
DFONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_DIR = os.path.join(VIDEO, "public", "fonts")
# 分片 TTF 缓存目录（人工审片第 8 条：改用项目 Noto Sans SC）。

# 复核报告 9 组同帧 + v2 重点帧。
KEY_FRAMES = [
    (674, "f0674 登记（发送者+回复）"),
    (950, "f0950 确认（M9+星点）"),
    (1310, "f1310 查询返回（A17#42）"),
    (1510, "f1510 来源连线"),
    (1840, "f1840 接入链路（三层）"),
    (2115, "f2115 双轨预告"),
    (2420, "f2420 委托回传（清单结果）"),
    (2594, "f2594 片尾提问（无网址）"),
    (2699, "f2699 最后帧（组合标+网址）"),
]

MIDS = [59, 179, 329, 509, 674, 824, 974, 1099, 1319, 1499, 1679, 1859, 2039, 2219, 2399, 2594]

# 四种视觉形态（BRIEF-v2 硬性要求）：每镜所属阶段，用于联系表分区标注。
# 1 开场（星空/水面/情感化）| 2 产品展示（真实界面）| 3 技术介绍（信息流动）
# 4 未来预告（双轨演化）| 5 片尾（品牌）。
PHASES = {
    1: ("开场 · 星空情感", "#A9CDFF"),
    2: ("产品展示 · 界面", "#FFB9D9"),
    3: ("技术介绍 · 流动", "#B9DAFF"),
    4: ("未来预告 · 双轨", "#C9B8F0"),
    5: ("片尾 · 品牌", "#FAF7FF"),
}
SHOT_PHASE = [1, 1, 5, 2, 2, 2, 2, 2, 2, 2, 2, 3, 4, 4, 4, 5]

# 本脚本会绘制的全部中文 + 拉丁字符（标签、页眉、封面说明）。
LABEL_TEXT = "".join(
    [
        "CyreneFilm90 v2 关键帧 · 原尺寸缩放 + 360px 宽对照",
        "封面 A · 突出问题（360px）",
        "封面 B · 突出找回结果（360px）",
        "shot 0123456789",
        "f0674 登记（发送者+回复）",
        "f0950 确认（M9+星点）",
        "f1310 查询返回（A17#42）",
        "f1510 来源连线",
        "f1840 接入链路（三层）",
        "f2115 双轨预告",
        "f2420 委托回传（清单结果）",
        "f2594 片尾提问（无网址）",
        "f2699 最后帧（组合标+网址）",
        "Cyrene Mind github.com/Lichfa0405/cyrene-mind 查看代码 · 参与讨论",
        # 备用：联系表/对照页可能用到的全部中文（保证分片覆盖完整）。
        "流程示意授权私聊昔涟新会话登记发送者回复确认星点查询返回来源连线接入链路三层双轨预告委托清单结果片尾提问无网址最后帧组合标关键帧原尺寸缩放宽对照封面突出找回覆盖原约定保留不周六待提议整理记忆周五起看星星原消息周一晚同一出处未来预览规划中情景演示",
        # 联系表阶段标签（人工审片第 9 条：四阶段分区标注）。
        "产品展示界面技术介绍信息流动空间运镜未来预告双轨演化开场星空情感片尾品牌",
        "missing",
    ]
)
LABEL_CHARS = sorted({c for c in LABEL_TEXT if not c.isspace()})


def _parse_range(spec):
    ranges = []
    for part in spec.split(","):
        part = part.strip().removeprefix("U+").removeprefix("u+")
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-")
            ranges.append((int(a, 16), int(b, 16)))
        else:
            v = int(part, 16)
            ranges.append((v, v))
    return ranges


_SLICE_CACHE = {}  # cp -> ttf path
_FONT_CACHE = {}  # (path, size) -> ImageFont


def _prepare_slices():
    """把项目 Noto Sans SC woff2 分片转成 TTF（缓存），按字符建 cp→路径表。"""
    global _SLICE_CACHE
    if _SLICE_CACHE:
        return
    import re

    css_path = os.path.join(FONT_DIR, "noto-sans-sc.css")
    with open(css_path, encoding="utf-8") as fh:
        css = fh.read()
    blocks = re.findall(
        r"src:\s*url\((noto-sans-sc/[^)]+\.woff2)\)\s*format\('woff2'\);\s*"
        r"unicode-range:\s*([^;]+);",
        css,
    )
    if not blocks:
        raise SystemExit("noto-sans-sc.css 中未找到 woff2 分片")

    slice_dir = os.path.join(REPO, "_tmp", "fonts", "make360-slices")
    os.makedirs(slice_dir, exist_ok=True)
    needed = {ord(c) for c in LABEL_CHARS}
    covered = set()
    for idx, (rel, spec) in enumerate(blocks):
        ranges = _parse_range(spec)
        cov = {c for c in needed if any(lo <= c <= hi for lo, hi in ranges)}
        if not cov:
            continue
        ttf_path = os.path.join(slice_dir, f"slice{idx:03d}.ttf")
        if not os.path.exists(ttf_path):
            sub = TTFont(os.path.join(FONT_DIR, rel))  # 自动解 woff2
            sub.flavor = None  # 去糖 → 普通 TTF，PIL 可加载
            sub.save(ttf_path)
        for c in cov:
            _SLICE_CACHE.setdefault(c, ttf_path)
        covered |= cov
    missing = needed - covered
    if missing:
        raise SystemExit(
            "Noto Sans SC 分片缺字: " + "".join(chr(c) for c in sorted(missing))
        )


def cjk_font_for(ch, size):
    """返回覆盖该字符的项目 Noto Sans SC 分片字体（缺字符回退 DejaVu）。"""
    _prepare_slices()
    path = _SLICE_CACHE.get(ord(ch), DFONT)
    key = (path, size)
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(path, size)
    return _FONT_CACHE[key]


def draw_cjk(d, xy, text, size, fill):
    """逐字符用项目 Noto Sans SC 分片绘制（修复中文豆腐块）。"""
    x, y = xy
    for ch in text:
        font = cjk_font_for(ch, size)
        d.text((x, y), ch, font=font, fill=fill)
        x += d.textlength(ch, font=font)


def compare_page():
    """关键帧对照页：每行 = 原尺寸缩略 + 360px 宽 + 说明。"""
    row_h = 200
    w = 1920
    h = row_h * len(KEY_FRAMES) + 60
    sheet = Image.new("RGB", (w, h), "#070D22")
    d = ImageDraw.Draw(sheet)
    draw_cjk(d, (20, 12), "CyreneFilm90 v2 关键帧 · 原尺寸缩放 + 360px 宽对照", 24, "#A9CDFF")
    y = 50
    for fr, label in KEY_FRAMES:
        p = os.path.join(STILLS_REVIEW, f"review_f{fr:04d}.png")
        if not os.path.exists(p):
            draw_cjk(d, (20, y + 80), f"missing {p}", 24, "#FFB9D9")
            y += row_h
            continue
        im = Image.open(p).convert("RGB")
        # 原尺寸缩放（800px 宽）
        full = im.resize((800, 450))
        full = full.resize((int(800 * row_h / 450), row_h))
        # 360px 宽
        small = im.resize((360, 203))
        sheet.paste(full, (20, y))
        sheet.paste(small, (20 + full.width + 30, y))
        draw_cjk(d, (20 + full.width + 410, y + 80), f"{label}  (f{fr})", 24, "#F8F6FF")
        y += row_h
    out = os.path.join(RENDERS, "film90-v2-360-compare.png")
    sheet.save(out)
    print("360 compare ->", out)


def contact_sheet():
    """16 镜联系表：每格左上角色带 = 所属视觉形态（人工审片第 9 条：
    四种形态一眼可区分）。"""
    cw, ch = 480, 270
    label_h = 34
    sheet = Image.new("RGB", (cw * 4, (ch + label_h) * 4), "#070D22")
    d = ImageDraw.Draw(sheet)
    for i, fr in enumerate(MIDS):
        p = os.path.join(STILLS_REVIEW, f"review_f{fr:04d}.png")
        if not os.path.exists(p):
            print(f"missing {p}")
            continue
        im = Image.open(p).convert("RGB").resize((cw, ch))
        col, row = i % 4, i // 4
        x0, y0 = col * cw, row * (ch + label_h)
        sheet.paste(im, (x0, y0 + label_h))
        # 阶段色带 + 阶段名（四种形态分区标注）。
        phase_name, phase_color = PHASES[SHOT_PHASE[i]]
        d.rectangle([x0, y0, x0 + cw, y0 + label_h], fill="#0A1226")
        d.rectangle([x0, y0, x0 + 8, y0 + label_h], fill=phase_color)
        draw_cjk(
            d,
            (x0 + 16, y0 + 6),
            f"{i+1:02d} f{fr:04d} · {phase_name}",
            20,
            phase_color,
        )
    out = os.path.join(RENDERS, "film90-v2-contact-sheet.png")
    sheet.save(out)
    print("contact sheet ->", out)


def covers_360():
    """两张封面 360px 对照。"""
    a = Image.open(os.path.join(RENDERS, "film90-v2-cover-a.png")).convert("RGB")
    b = Image.open(os.path.join(RENDERS, "film90-v2-cover-b.png")).convert("RGB")
    sa = a.resize((360, 203))
    sb = b.resize((360, 203))
    sheet = Image.new("RGB", (360 * 2 + 60, 203 + 80), "#070D22")
    sheet.paste(sa, (20, 20))
    sheet.paste(sb, (400, 20))
    d = ImageDraw.Draw(sheet)
    draw_cjk(d, (20, 240), "封面 A · 突出问题（360px）", 22, "#F8F6FF")
    draw_cjk(d, (400, 240), "封面 B · 突出找回结果（360px）", 22, "#F8F6FF")
    out = os.path.join(RENDERS, "film90-v2-covers-360.png")
    sheet.save(out)
    print("covers 360 ->", out)


if __name__ == "__main__":
    if "--sheet" in sys.argv:
        contact_sheet()
    elif "--covers" in sys.argv:
        covers_360()
    else:
        compare_page()
        covers_360()
