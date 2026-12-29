#!/usr/bin/env python3
"""Post-encode checks: boundary screenshots from the mp4s, 360px contact
sheets, final-frame vs static PNG diffs, stream probes. All outputs go to out/."""
import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(ROOT, "out")
FFMPEG = os.path.join(
    HERE, "..", "venv", "lib", "python3.12", "site-packages", "imageio_ffmpeg",
    "binaries", "ffmpeg-linux-x86_64-v9.0.2",
)

MP4 = {
    "A": os.path.join(OUT, "sample-A-01-03.mp4"),
    "B": os.path.join(OUT, "sample-B-09.mp4"),
    "C": os.path.join(OUT, "sample-C-16A-16B.mp4"),
}
BASE = {"A": 0, "B": 1320, "C": 2490}

# absolute frame -> (segment)
BOUNDARY_FRAMES = [119, 120, 269, 270, 419, 1320, 1499, 2490, 2609, 2610, 2699]

STATIC_PNG = {
    "01": "01-一句话开场-f0119.png",
    "02": "02-接上宣传片进度-f0269.png",
    "03": "03-项目亮相-f0419.png",
    "09": "09-分工-f1499.png",
    "16A": "16A-片尾提问-f2609.png",
    "16B": "16B-项目入口-f2699.png",
}


def seg_of(absf):
    if absf < 420:
        return "A"
    if absf < 1500:
        return "B"
    return "C"


def extract_boundary(absf):
    seg = seg_of(absf)
    local = absf - BASE[seg]
    dst = os.path.join(OUT, "check", "boundary-f%04d.png" % absf)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    cmd = [
        FFMPEG, "-y", "-i", MP4[seg],
        "-vf", "select=eq(n\\,%d)" % local,
        "-frames:v", "1", dst,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(dst):
        print("boundary extract failed", absf, r.stderr[-500:])
        return None
    return dst


def probe_streams(seg):
    cmd = [FFMPEG, "-i", MP4[seg]]
    r = subprocess.run(cmd, capture_output=True, text=True)
    info = r.stderr
    lines = [l.strip() for l in info.splitlines()
             if "Stream" in l or "Duration" in l]
    return lines


def frame_count(seg):
    cmd = [FFMPEG, "-i", MP4[seg], "-map", "0:v", "-c", "copy", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    # count 'frame=' occurrences in final stats line
    for line in r.stderr.splitlines():
        if "frame=" in line and "fps=" in line:
            part = line.split("frame=")[1].split()[0]
            return int(part)
    return -1


def contact_sheet(seg, frames_local, name, cols=3):
    """360px-wide thumbnails of given local frames from the mp4."""
    rows = (len(frames_local) + cols - 1) // cols
    W, H = 360, 203
    sheet = Image.new("RGB", (cols * W + (cols + 1) * 8, rows * (H + 22) + 8), (12, 12, 18))
    draw = ImageDraw.Draw(sheet)
    for i, local in enumerate(frames_local):
        tmp = os.path.join(WORK, "checktmp", "%s-%d.png" % (seg, local))
        os.makedirs(os.path.dirname(tmp), exist_ok=True)
        cmd = [FFMPEG, "-y", "-i", MP4[seg],
               "-vf", "select=eq(n\\,%d),scale=360:-1" % local,
               "-frames:v", "1", tmp]
        subprocess.run(cmd, capture_output=True, text=True)
        if not os.path.exists(tmp):
            print("sheet frame failed", seg, local)
            continue
        im = Image.open(tmp).convert("RGB").resize((W, H))
        r, c = divmod(i, cols)
        x = 8 + c * (W + 8)
        y = 8 + r * (H + 22)
        sheet.paste(im, (x, y))
        draw.text((x + 2, y + H + 4), "f%04d (local %d)" % (BASE[seg] + local, local),
                  fill=(200, 205, 220))
    dst = os.path.join(OUT, "check", name)
    sheet.save(dst)
    print("wrote", dst)


def final_vs_static(seg, local_last, shot):
    """Diff last frame of segment vs provided static PNG."""
    tmp = os.path.join(WORK, "checktmp", "%s-last.png" % seg)
    cmd = [FFMPEG, "-y", "-i", MP4[seg], "-vf", "select=eq(n\\,%d)" % local_last,
           "-frames:v", "1", tmp]
    subprocess.run(cmd, capture_output=True, text=True)
    a = np.array(Image.open(tmp).convert("RGB")).astype(int)
    b = np.array(Image.open(os.path.join(ROOT, "静态设计", STATIC_PNG[shot])).convert("RGB")).astype(int)
    d = np.abs(a - b)
    frac = (d.sum(axis=-1) > 30).mean() * 100
    # save side-by-side + diff heatmap for the report
    comp = Image.new("RGB", (1920, 1080 * 2 + 8), (0, 0, 0))
    comp.paste(Image.fromarray(a.astype(np.uint8)), (0, 0))
    comp.paste(Image.fromarray(b.astype(np.uint8)), (0, 1088))
    dst = os.path.join(OUT, "check", "final-%s-vs-%s.png" % (seg, shot))
    comp.save(dst)
    heat = (np.clip(d.sum(axis=-1), 0, 255)).astype(np.uint8)
    Image.fromarray(heat).save(os.path.join(OUT, "check", "final-%s-diffmap-%s.png" % (seg, shot)))
    return dict(mean=round(float(d.mean()), 3), max=int(d.max()),
                pct_over30=round(float(frac), 3), comp=dst)


if __name__ == "__main__":
    results = {}
    for absf in BOUNDARY_FRAMES:
        p = extract_boundary(absf)
        print("boundary f%04d -> %s" % (absf, "ok" if p else "FAIL"))

    for seg in ("A", "B", "C"):
        results[seg] = dict(streams=probe_streams(seg), frames=frame_count(seg))
        print(seg, results[seg]["frames"], "frames")
        for l in results[seg]["streams"]:
            print("   ", l)

    # contact sheets: key moments per segment at 360px
    contact_sheet("A", [0, 4, 37, 45, 71, 79, 120, 128, 166, 174, 208, 216,
                        270, 279, 316, 324, 358, 366, 419], "check-A-360px.png", cols=5)
    contact_sheet("B", [0, 4, 8, 56, 60, 64, 106, 110, 114, 179], "check-B-360px.png", cols=5)
    contact_sheet("C", [0, 4, 8, 37, 41, 45, 71, 75, 79, 119, 120, 124, 129, 209],
                 "check-C-360px.png", cols=5)

    # final-frame vs static PNG
    results["finalA"] = final_vs_static("A", 419, "03")
    results["finalB"] = final_vs_static("B", 179, "09")
    results["finalC"] = final_vs_static("C", 209, "16B")
    for k in ("finalA", "finalB", "finalC"):
        print(k, results[k])

    json.dump(results, open(os.path.join(WORK, "check-results.json"), "w"),
              ensure_ascii=False, indent=1, default=str)
    print("checks done")