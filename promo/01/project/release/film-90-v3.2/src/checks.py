#!/usr/bin/env python3
"""R2 verification: extract frames from the encoded MP4s, build the text
local comparison crops required by BRIEF-r2, run pixel-level highlight
checks, final-frame vs frozen-PNG diffs, 360px contact sheets.

Outputs go to out-r2/check/ and out-r2/remaining/check/.
"""
import io
import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
ROOT = os.path.abspath(os.path.join(HERE, ".."))
OUT = ROOT                      # out-r2/
FFMPEG = os.path.join(
    HERE, "..", "..", "_tmp", "venv", "lib", "python3.12", "site-packages",
    "imageio_ffmpeg", "binaries", "ffmpeg-linux-x86_64-v9.0.2",
)

A_MP4 = os.path.join(OUT, "sample-A-01-03.mp4")
REMAIN = os.path.join(OUT, "remaining")
CHECK = os.path.join(OUT, "check")
STATIC_PNG = {
    "01": "01-一句话开场-f0119.png",
    "02": "02-接上宣传片进度-f0269.png",
    "03": "03-项目亮相-f0419.png",
    "04": "04-高数复习-f0599.png",
    "05": "05-为什么先做这页-f0749.png",
    "06": "06-服务器重启后-f0959.png",
    "07": "07-接续上次排查-f1139.png",
    "08": "08-核对外部成果-f1319.png",
    "10": "10-回扣开场-f1649.png",
    "11": "11-私聊中的约定-f1829.png",
    "12": "12-双核心-f1979.png",
    "13": "13-跟进委托-f2159.png",
    "14": "14-计划改变-f2339.png",
    "15": "15-交回结果-f2489.png",
}
LAST_FRAME = {  # absolute last frame of each remaining shot
    "04": 599, "05": 749, "06": 959, "07": 1139, "08": 1319,
    "10": 1649, "11": 1829, "12": 1979, "13": 2159, "14": 2339, "15": 2489,
}
SHOT_START = {
    "04": 420, "05": 600, "06": 750, "07": 960, "08": 1140,
    "10": 1500, "11": 1650, "12": 1830, "13": 1980, "14": 2160, "15": 2340,
}

os.makedirs(CHECK, exist_ok=True)


def extract(mp4, local_frame, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    cmd = [FFMPEG, "-y", "-i", mp4,
           "-vf", "select=eq(n\\,%d)" % local_frame,
           "-frames:v", "1", dst]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(dst):
        print("extract failed", dst, r.stderr[-300:])
        return None
    return dst


def crop(img, box):
    return img.crop(box)


def pink_stats(img, box):
    """Count strict brand-pink and white pixels inside box."""
    a = np.asarray(img.convert("RGB").crop(box)).astype(int)
    # H.264 4:2:0 chroma subsampling desaturates small pink text, so use a
    # hue-difference test rather than the exact source RGB of #FFB9D9.
    pink = ((a[:, :, 0] > 200) & (a[:, :, 0] - a[:, :, 1] > 20)
            & (a[:, :, 2] > 190)).sum()
    white = ((a[:, :, 0] > 230) & (a[:, :, 1] > 230) & (a[:, :, 2] > 235)).sum()
    return int(pink), int(white)


# ---------------------------------------------------------------- task A
QUOTE_BOX = (560, 415, 1360, 515)     # shot01 quote line band
ANSWER2_BOX = (321, 595, 990, 655)    # shot02 answer line 2 band
FOOTER_BOX = (140, 880, 1790, 960)    # shot02 footer band


def task_a_checks():
    results = {}
    frames = {41: "f0041", 58: "f0058", 200: "f0200",
              208: "f0208", 217: "f0217", 269: "f0269"}
    for local, name in frames.items():
        src = extract(A_MP4, local, os.path.join(CHECK, "A-%s.png" % name))
        if not src:
            continue
        img = Image.open(src)
        # text local comparison crop (2x nearest for legibility)
        if local in (41, 58):
            box = QUOTE_BOX
        elif local in (200, 208):
            box = (300, 560, 1000, 680)
        elif local == 217:
            box = (140, 560, 1790, 960)   # answer + footer same screen
        else:
            box = (140, 560, 1790, 960)
        c = crop(img, box)
        c2 = c.resize((c.width * 2, c.height * 2), Image.NEAREST)
        dst = os.path.join(CHECK, "text-%s.png" % name)
        c2.save(dst)
        results[name] = dict(crop=dst, box=box)
    # pixel checks
    im41 = Image.open(os.path.join(CHECK, "A-f0041.png"))
    im58 = Image.open(os.path.join(CHECK, "A-f0058.png"))
    im200 = Image.open(os.path.join(CHECK, "A-f0200.png"))
    im208 = Image.open(os.path.join(CHECK, "A-f0208.png"))
    im217 = Image.open(os.path.join(CHECK, "A-f0217.png"))
    im269 = Image.open(os.path.join(CHECK, "A-f0269.png"))
    results["pixel"] = {
        "f0041_quote_pink_white": pink_stats(im41, QUOTE_BOX),
        "f0058_quote_pink_white": pink_stats(im58, QUOTE_BOX),
        "f0200_answer2_pink_white": pink_stats(im200, ANSWER2_BOX),
        "f0208_answer2_pink_white": pink_stats(im208, ANSWER2_BOX),
        "f0208_footer_pink": pink_stats(im208, FOOTER_BOX)[0],
        "f0217_answer2_pink_white": pink_stats(im217, ANSWER2_BOX),
        "f0269_answer2_pink_white": pink_stats(im269, ANSWER2_BOX),
    }
    # f0217-0269 frozen: compare decoded frames 217 vs 269
    d = np.abs(np.asarray(im217.convert("RGB")).astype(int)
               - np.asarray(im269.convert("RGB")).astype(int)).sum()
    results["frozen_217_vs_269_diff"] = int(d)
    return results


# ---------------------------------------------------------------- task B
def task_b_checks():
    results = {}
    for shot in sorted(SHOT_START):
        mp4 = os.path.join(REMAIN, "shot-%s.mp4" % shot)
        if not os.path.exists(mp4):
            results[shot] = "MISSING MP4"
            continue
        last = LAST_FRAME[shot] - SHOT_START[shot]
        dst = extract(mp4, last,
                      os.path.join(REMAIN, "check", "final-%s.png" % shot))
        if not dst:
            results[shot] = "extract failed"
            continue
        a = np.asarray(Image.open(dst).convert("RGB")).astype(int)
        png = os.path.join(ROOT, "..", "静态设计", STATIC_PNG[shot])
        b = np.asarray(Image.open(png).convert("RGB")).astype(int)
        d = np.abs(a - b)
        results[shot] = dict(
            mean=round(float(d.mean()), 3),
            max=int(d.max()),
            pct_over30=round(float((d.sum(axis=-1) > 30).mean() * 100), 3),
        )
        # side-by-side comparison image
        comp = Image.new("RGB", (1920, 1080 * 2 + 8), (0, 0, 0))
        comp.paste(Image.open(dst).convert("RGB"), (0, 0))
        comp.paste(Image.open(png).convert("RGB"), (0, 1088))
        comp.save(os.path.join(REMAIN, "check", "final-%s-vs-png.png" % shot))
    return results


def contact_sheet(shot, locals_, name, cols=4):
    mp4 = os.path.join(REMAIN, "shot-%s.mp4" % shot)
    W, H = 360, 203
    rows = (len(locals_) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * W + (cols + 1) * 8,
                              rows * (H + 22) + 8), (12, 12, 18))
    draw = ImageDraw.Draw(sheet)
    tmpdir = os.path.join(WORK, "checktmp")
    os.makedirs(tmpdir, exist_ok=True)
    for i, loc in enumerate(locals_):
        tmp = os.path.join(tmpdir, "%s-%d.png" % (shot, loc))
        cmd = [FFMPEG, "-y", "-i", mp4,
               "-vf", "select=eq(n\\,%d),scale=360:-1" % loc,
               "-frames:v", "1", tmp]
        subprocess.run(cmd, capture_output=True, text=True)
        if not os.path.exists(tmp):
            continue
        im = Image.open(tmp).convert("RGB").resize((W, H))
        r, c = divmod(i, cols)
        x = 8 + c * (W + 8)
        y = 8 + r * (H + 22)
        sheet.paste(im, (x, y))
        draw.text((x + 2, y + H + 4),
                  "f%04d" % (SHOT_START[shot] + loc), fill=(200, 205, 220))
    dst = os.path.join(REMAIN, "check", name)
    sheet.save(dst)
    return dst


if __name__ == "__main__":
    out = {}
    if "A" in sys.argv or len(sys.argv) == 1:
        out["A"] = task_a_checks()
        print(json.dumps(out["A"], ensure_ascii=False, indent=1))
    if "B" in sys.argv or len(sys.argv) == 1:
        out["B"] = task_b_checks()
        print(json.dumps(out["B"], ensure_ascii=False, indent=1))
    json.dump(out, open(os.path.join(WORK, "check-results-r2.json"), "w"),
              ensure_ascii=False, indent=1, default=str)
