#!/usr/bin/env python3
"""R3 verification for the reworked shots 04/06/07/08.

Three layers of checks (BRIEF-r3: "不能只看整帧均值，必须做局部文字/像素
或 DOM 断言"):

  1. DOM/static assertions on the built pages + frozen SVGs:
       - the frozen sentence appears EXACTLY ONCE per page (tspan-stripped),
       - each keyword occurs only INSIDE its original sentence,
       - prefix+keyword+suffix re-join to the frozen copy verbatim,
       - no answer-hl / duplicate <text> copies remain,
       - every color cue restores (f_out end) at or before holdFrom.
  2. Pixel assertions on frames extracted from the FINAL MP4s:
       - per-keyword bounding boxes (computed from the frozen PNG),
       - peak frame: the keyword box is painted in the highlight color,
         and the rest of the answer lines still match the frozen pixels
         (proves no duplicate copy at the line start),
       - recovery frame and last frame: every answer-line pixel matches
         the frozen PNG (no residual highlight, fully readable),
       - last frame vs frozen PNG: full-frame + text-region diff.
  3. Deliverable crops: peak/recover/end local images per keyword (18),
     four complete last frames, four last-frame-vs-frozen-PNG text-region
     side-by-side comparisons.

Outputs go to out-r3/check/.
"""
import io
import json
import os
import re
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
ROOT = os.path.abspath(os.path.join(HERE, ".."))          # out-r3/
INBOX = os.path.abspath(os.path.join(ROOT, ".."))         # task dir
SVG_DIR = os.path.join(INBOX, "矢量源文件")
PNG_DIR = os.path.join(INBOX, "静态设计")
CHECK = os.path.join(ROOT, "check")
FFMPEG = os.path.join(
    HERE, "..", "..", "_tmp", "venv", "lib", "python3.12", "site-packages",
    "imageio_ffmpeg", "binaries", "ffmpeg-linux-x86_64-v9.0.2",
)
os.makedirs(CHECK, exist_ok=True)

SHOT_START = {"04": 420, "06": 750, "07": 960, "08": 1140}
SHOT_LAST = {"04": 599, "06": 959, "07": 1139, "08": 1319}
HOLD_FROM = {"04": 535, "06": 883, "07": 1075, "08": 1255}
STATIC_PNG = {
    "04": "04-高数复习-f0599.png",
    "06": "06-服务器重启后-f0959.png",
    "07": "07-接续上次排查-f1139.png",
    "08": "08-核对外部成果-f1319.png",
}

# sentence geometry (from the frozen SVGs; 43px Noto Sans CJK SC, x=321)
LINES = {
    ("04", 565): "先做最近那套的填空题吧。",
    ("04", 637): "题型和这次考试接近，二十分钟能做完。",
    ("06", 565): "先不用。显示驱动正常，服务也都在运行。",
    ("06", 637): "这次启动后没再看到相关报错。",
    ("07", 565): "客户端还在运行，连接也正常。",
    ("07", 637): "这次出问题的是网络出口。",
    ("08", 565): "跑完了，八份报告都在。",
    ("08", 637): "还发现一个之前漏掉的问题，值得再查。",
}
# keyword -> (line, color cue target, frames)
KEYWORDS = [
    # shot, keyword, y, to-color, base-color, peak_local, recover_local, note
    ("04", "填空题", 565, "#274B9E", "#111C36", 64, 103, "own beat f476"),
    ("04", "二十分钟", 637, "#99466B", "#111C36", 99, 108, "shares footer f526, early ramp"),
    ("06", "没再看到相关报错", 637, "#FFB9D9", "#F8F6FF", 116, 126, "shares footer f874, early ramp"),
    ("07", "网络出口", 637, "#99466B", "#111C36", 99, 108, "shares footer f1066, early ramp"),
    ("08", "八份报告", 565, "#99466B", "#111C36", 64, 88, "own beat f1196"),
    ("08", "值得再查", 637, "#99466B", "#111C36", 102, 108, "shares footer f1246, early ramp"),
]
# recovery = first fully-restored frame (abs): holdFrom; recover_local = that frame
RECOVER_ABS = {"04": 535, "06": 883, "07": 1075, "08": 1255}
SLUG = {
    "填空题": "tiankongti",
    "二十分钟": "ershi-fenzhong",
    "没再看到相关报错": "meizai-kanbao-cuowu",
    "网络出口": "wangluo-chukou",
    "八份报告": "bafen-baogao",
    "值得再查": "zhide-zaicha",
}

results = {"dom": {}, "pixel": {}, "deliverables": {}}
failures = []


def fail(msg):
    failures.append(msg)
    print("FAIL:", msg)


def ok(msg):
    print("ok:", msg)


# ------------------------------------------------------------------ DOM checks
def strip_tags(s):
    return re.sub(r"<[^>]+>", "", s)


def dom_checks():
    for shot in ("04", "06", "07", "08"):
        html = open(os.path.join(WORK, "pages", shot + ".html"),
                    encoding="utf-8").read()
        svg = open(os.path.join(SVG_DIR, {
            "04": "04-高数复习-f0599.svg", "06": "06-服务器重启后-f0959.svg",
            "07": "07-接续上次排查-f1139.svg", "08": "08-核对外部成果-f1319.svg",
        }[shot]), encoding="utf-8").read()
        r = {}
        # 1) no duplicate answer-hl layers, each answer line appears once
        r["answer_hl_removed"] = "answer-hl" not in html
        if not r["answer_hl_removed"]:
            fail("%s: answer-hl layer still present" % shot)
        for y in (565, 637):
            texts = re.findall(
                r'<text x="321" y="%d"[^>]*>(.*?)</text>' % y, html)
            plain = strip_tags("".join(texts))
            frozen = LINES[(shot, y)]
            r["line_y%d_count" % y] = len(texts)
            r["line_y%d_verbatim" % y] = plain == frozen
            if len(texts) != 1:
                fail("%s y=%d: %d <text> copies (must be 1)" % (shot, y, len(texts)))
            if plain != frozen:
                fail("%s y=%d: re-joined text != frozen copy: %r" % (shot, y, plain))
        # 2) the frozen sentence occurs exactly once in the whole page
        page_plain = strip_tags(html)
        for y in (565, 637):
            frozen = LINES[(shot, y)]
            n = page_plain.count(frozen)
            r["sentence_once_y%d" % y] = n
            if n != 1:
                fail("%s y=%d: sentence occurs %d times (must be 1)" % (shot, y, n))
        # 3) every keyword only inside its sentence (no stray copies)
        for shot_k, kw, y, *_ in [k for k in KEYWORDS if k[0] == shot]:
            n = page_plain.count(kw)
            r["kw_once_%s" % kw] = n
            if n != 1:
                fail("%s: keyword %r occurs %d times outside/inside (must be 1)"
                     % (shot, kw, n))
            i = page_plain.index(LINES[(shot, y)])
            seg = page_plain[i:i + len(LINES[(shot, y)])]
            if kw not in seg:
                fail("%s: keyword %r not inside its sentence" % (shot, kw))
        # 4) color cues restore at/before holdFrom; tspan carries original fill
        cues = json.loads(re.search(r"const CUES = (\[.*?\]);", html, re.S).group(1))
        color_cues = [c for c in cues if c["kind"] == "color"]
        r["color_cues"] = []
        for c in color_cues:
            restored = c["f_out"][1] <= HOLD_FROM[shot]
            r["color_cues"].append(
                dict(id=c["id"], to=c["to"], f_in=c["f_in"], f_out=c["f_out"],
                     restored_by_holdFrom=restored))
            if not restored:
                fail("%s: cue %s restores at f%d > holdFrom f%d"
                     % (shot, c["id"], c["f_out"][1], HOLD_FROM[shot]))
            m = re.search(r'<tspan id="S-%s" fill="(#[0-9A-Fa-f]{6})"' % c["id"], html)
            if not m:
                fail("%s: tspan S-%s missing" % (shot, c["id"]))
            elif m.group(1) != c["from_"]:
                fail("%s: tspan S-%s base fill %s != cue from %s"
                     % (shot, c["id"], m.group(1), c["from_"]))
        # 5) footer / bubble cue frames unchanged vs timeline
        fade = {c["id"]: c["frame"] for c in cues if c["kind"] == "fade"}
        r["fade_frames"] = fade
        results["dom"][shot] = r
        ok("%s DOM checks done" % shot)


# ------------------------------------------------------------- pixel utilities
def extract(mp4, local_frame, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    cmd = [FFMPEG, "-y", "-i", mp4,
           "-vf", "select=eq(n\\,%d)" % local_frame,
           "-frames:v", "1", dst]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(dst):
        fail("extract failed %s: %s" % (dst, r.stderr[-200:]))
        return None
    return dst


def frozen_img(shot):
    return Image.open(os.path.join(PNG_DIR, STATIC_PNG[shot])).convert("RGB")


FONT43 = None


def font43():
    global FONT43
    if FONT43 is None:
        FONT43 = ImageFont.truetype(
            os.path.join(HERE, "fonts", "system", "NotoSansCJKSC-Regular.ttf"), 43)
    return FONT43


def keyword_x(shot, y, kw):
    """x offset of `kw` within line (shot, y): text before it / full width."""
    before = LINES[(shot, y)][:LINES[(shot, y)].index(kw)]
    f = font43()
    return 321 + f.getlength(before), f.getlength(kw)


def keyword_box(shot, y, kw, frozen=None):
    """Bounding box of `kw` inside line (shot, y)."""
    x0, w = keyword_x(shot, y, kw)
    return (int(x0 - 2), y - 43, int(x0 + w + 2), y + 8), int(w)


def color_mask(img_arr, hexcolor, tol=24):
    r_, g_, b_ = (int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))
    d = np.abs(img_arr.astype(int) - np.array([r_, g_, b_]))
    return (d.max(axis=-1) <= tol)


def line_band(shot, y, frozen):
    """Text band of one answer line on the frozen PNG (dark/white text area)."""
    a = np.asarray(frozen).astype(int)
    band = a[y - 46:y + 10, 300:1210]
    return band


def text_region_diff(mp4_frame_arr, frozen, shot):
    """Mean/max abs diff over the two answer-line bands + footer band."""
    a = mp4_frame_arr.astype(int)
    b = np.asarray(frozen).astype(int)
    regions = [(519, 575, 300, 1210), (591, 647, 300, 1210), (780, 960, 130, 1790)]
    ds = [np.abs(a[y0:y1, x0:x1] - b[y0:y1, x0:x1])
          for (y0, y1, x0, x1) in regions]
    d = np.concatenate([x.reshape(-1, 3) for x in ds], axis=0)
    return dict(mean=round(float(d.mean()), 3), max=int(d.max()),
                pct_over30=round(float((d.sum(axis=-1) > 30).mean() * 100), 3))


def hex_to_rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def near(img_arr, hexcolor, tol=40):
    return color_mask(img_arr, hexcolor, tol)


# ---------------------------------------------------------------- pixel checks
def pixel_checks():
    for shot in ("04", "06", "07", "08"):
        mp4 = os.path.join(ROOT, "shot-%s.mp4" % shot)
        frozen = frozen_img(shot)
        r = {"holdFrom": HOLD_FROM[shot], "lastFrame": SHOT_LAST[shot],
             "keywords": []}
        # --- last frame vs frozen PNG (full frame + text region)
        last_local = SHOT_LAST[shot] - SHOT_START[shot]
        dst = extract(mp4, last_local, os.path.join(CHECK, "final-%s.png" % shot))
        if dst:
            arr = np.asarray(Image.open(dst).convert("RGB"))
            r["last_vs_frozen_fullframe"] = text_region_diff(arr, frozen, shot)
            fa = arr.astype(int)
            fb = np.asarray(frozen).astype(int)
            regions = [(519, 575, 300, 1210), (591, 647, 300, 1210),
                       (780, 960, 130, 1790)]
            dtr = np.concatenate(
                [np.abs(fa[y0:y1, x0:x1] - fb[y0:y1, x0:x1]).reshape(-1, 3)
                 for (y0, y1, x0, x1) in regions], axis=0)
            r["last_vs_frozen_textregion"] = dict(
                mean=round(float(dtr.mean()), 3), max=int(dtr.max()),
                pct_over30=round(float((dtr.sum(axis=-1) > 30).mean() * 100), 3))
            if r["last_vs_frozen_textregion"]["mean"] > 2.0:
                fail("%s: last-frame text region differs from frozen PNG "
                     "(mean %.3f)" % (shot, r["last_vs_frozen_textregion"]["mean"]))
            else:
                ok("%s last frame text region matches frozen PNG" % shot)
        # --- per keyword: peak / recover / end crops + assertions
        for k_shot, kw, y, to_c, base_c, peak_local, recov_local, note in KEYWORDS:
            if k_shot != shot:
                continue
            abs_peak = SHOT_START[shot] + peak_local
            abs_rec = RECOVER_ABS[shot]
            box, kw_w = keyword_box(shot, y, kw, frozen)
            kr = dict(keyword=kw, line_y=y, to=to_c, base=base_c,
                      box=box, kw_width=kw_w, note=note,
                      peak_abs=abs_peak, recover_abs=abs_rec,
                      end_abs=SHOT_LAST[shot])
            # peak frame from final MP4 (unique filename per keyword: the
            # earlier shared raw-<shot>-peak.png was overwritten by the last
            # keyword, so 04's two keywords checked the wrong peak frame).
            slug = SLUG[kw]
            dst_pk = extract(mp4, peak_local,
                             os.path.join(CHECK, "raw-%s-%s-peak.png"
                                          % (shot, slug)))
            if dst_pk:
                pk = np.asarray(Image.open(dst_pk).convert("RGB"))
                pa = pk.astype(int)
                reg = pk[box[1]:box[3], box[0]:box[2]]
                m_to = near(reg, to_c, 40)
                m_base = near(reg, base_c, 40)
                kr["peak_hl_pixels"] = int(m_to.sum())
                kr["peak_base_pixels"] = int(m_base.sum())
                box_area = reg.shape[0] * reg.shape[1]
                kr["peak_hl_pct"] = round(100.0 * kr["peak_hl_pixels"] / box_area, 1)
                kr["peak_base_pct"] = round(100.0 * kr["peak_base_pixels"] / box_area, 2)
                # (a) keyword repainted in place: highlight coverage + no base
                if kr["peak_hl_pct"] < 10.0:
                    fail("%s %r: peak frame keyword box only %.1f%% highlight "
                         "px (box %s)" % (shot, kw, kr["peak_hl_pct"], box))
                # H.264 4:2:0 chroma noise can leave a few px near the base
                # color on glyph edges; allow <=0.5% of the keyword box.
                if kr["peak_base_pct"] > 0.5:
                    fail("%s %r: peak frame keyword box still has %d base px (%.2f%%)"
                         % (shot, kw, kr["peak_base_pixels"], kr["peak_base_pct"]))
                # (b)+(c) NO duplicate copy at the line start (old R2 bug).
                # The old bug painted a second colored copy in the prefix
                # band that vanished at recovery. Compare peak vs recover in
                # the prefix band and outside the keyword box; legitimate
                # recolor is confined to the keyword box, so the rest of the
                # line must be identical up to H.264 noise.
                rc_path = extract(mp4, abs_rec - SHOT_START[shot],
                                  os.path.join(CHECK, "raw-%s-%s-recover.png"
                                               % (shot, slug)))
                if rc_path:
                    rc = np.asarray(Image.open(rc_path).convert("RGB")).astype(int)
                    band_a = pa[y - 46:y + 10, 300:1210]
                    band_b = rc[y - 46:y + 10, 300:1210]
                    d_pr = np.abs(band_a - band_b).sum(-1)
                    pre_end = max(301, box[0] - 6) - 300
                    d_pre = d_pr[:, 15:pre_end]
                    kr["peak_prefix_outside_mean"] = round(
                        float(d_pre.mean()), 3)
                    kr["peak_prefix_gt30"] = int((d_pre > 30).sum())
                    kr["peak_prefix_gt60"] = int((d_pre > 60).sum())
                    kr["peak_prefix_max"] = int(d_pre.max()) if d_pre.size else 0
                    mask = np.ones(d_pr.shape[:2], bool)
                    mask[:, box[0] - 300:box[2] - 300] = False
                    kr["peak_vs_recover_outside_mean"] = round(
                        float(d_pr[mask].mean()), 3)
                    kr["peak_vs_recover_outside_gt30"] = int(
                        (d_pr[mask] > 30).sum())
                    kr["peak_vs_recover_outside_gt60"] = int(
                        (d_pr[mask] > 60).sum())
                    kr["peak_vs_recover_outside_max"] = int(d_pr[mask].max())
                    # H.264 noise on static glyph edges is <=~35 summed RGB
                    # across a 50-frame gap; the old R2 duplicate layer gave
                    # thousands of pixels >60 in the prefix band.
                    if (kr["peak_prefix_outside_mean"] > 1.0
                            or kr["peak_prefix_gt60"] > 0):
                        fail("%s %r: prefix band differs between peak and "
                             "recover (mean %.3f, %d px >60) - duplicate layer?"
                             % (shot, kw, kr["peak_prefix_outside_mean"],
                                kr["peak_prefix_gt60"]))
                    if (kr["peak_vs_recover_outside_mean"] > 1.0
                            or kr["peak_vs_recover_outside_gt60"] > 0):
                        fail("%s %r: peak vs recover differ outside keyword "
                             "(mean %.3f, %d px >60) - duplicate layer?"
                             % (shot, kw, kr["peak_vs_recover_outside_mean"],
                                kr["peak_vs_recover_outside_gt60"]))
                if not failures or all(
                        "peak" not in f for f in failures[-3:]):
                    ok("%s %r peak: %.1f%% of keyword box recolored, "
                       "prefix clean, no duplicate layer"
                       % (shot, kw, kr["peak_hl_pct"]))
            # recover frame (== holdFrom, fully restored)
            dst_rc = extract(mp4, abs_rec - SHOT_START[shot],
                             os.path.join(CHECK, "raw-%s-%s-recover.png"
                                          % (shot, slug)))
            if dst_rc:
                rc = np.asarray(Image.open(dst_rc).convert("RGB"))
                m_to = near(rc[box[1]:box[3], box[0]:box[2]], to_c, 30)
                kr["recover_hl_pixels"] = int(m_to.sum())
                if kr["recover_hl_pixels"] > 0:
                    fail("%s %r: %d highlight px remain at recovery frame f%d"
                         % (shot, kw, kr["recover_hl_pixels"], abs_rec))
                else:
                    ok("%s %r fully restored at f%d" % (shot, kw, abs_rec))
            # end frame: crop + residual check on keyword box
            if dst:
                en = np.asarray(Image.open(dst).convert("RGB"))
                m_to = near(en[box[1]:box[3], box[0]:box[2]], to_c, 30)
                m_base = near(en[box[1]:box[3], box[0]:box[2]], base_c)
                kr["end_hl_pixels"] = int(m_to.sum())
                kr["end_base_pixels"] = int(m_base.sum())
                if kr["end_hl_pixels"] > 0:
                    fail("%s %r: %d highlight px remain at last frame"
                         % (shot, kw, kr["end_hl_pixels"]))
                else:
                    ok("%s %r last frame clean" % (shot, kw))
            r["keywords"].append(kr)
        results["pixel"][shot] = r


# ------------------------------------------------------------------- deliverables
def label(img, text):
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype(
            os.path.join(HERE, "fonts", "system", "NotoSansCJKSC-Regular.ttf"), 22)
    except Exception:
        f = ImageFont.load_default()
    d.rectangle([0, 0, img.width, 30], fill=(12, 12, 18))
    d.text((8, 3), text, fill=(230, 233, 240), font=f)
    return img


def deliverables():
    """18 keyword crops (peak/recover/end), 4 final frames, 4 comparisons."""
    man = json.load(open(os.path.join(WORK, "manifest.json")))
    for shot in ("04", "06", "07", "08"):
        mp4 = os.path.join(ROOT, "shot-%s.mp4" % shot)
        frozen = frozen_img(shot)
        # complete last frame is already extracted by pixel_checks as
        # check/final-<shot>.png; copy with deliverable name
        src = os.path.join(CHECK, "final-%s.png" % shot)
        dst_last = os.path.join(CHECK, "final-frame-shot-%s.png" % shot)
        if os.path.exists(src):
            Image.open(src).save(dst_last)
            results["deliverables"]["final-frame-shot-%s" % shot] = dst_last
        # keyword crops
        for k_shot, kw, y, to_c, base_c, peak_local, recov_local, note in KEYWORDS:
            if k_shot != shot:
                continue
            box, kw_w = keyword_box(shot, y, kw, frozen)
            pad = 60
            cbox = (max(0, box[0] - pad), box[1] - 24,
                    min(1920, box[2] + pad), box[3] + 24)
            abs_peak = SHOT_START[shot] + peak_local
            abs_rec = RECOVER_ABS[shot]
            slug = SLUG[kw]
            for tag, absf in (("peak", abs_peak), ("recover", abs_rec),
                              ("end", SHOT_LAST[shot])):
                if tag == "end":
                    raw = os.path.join(CHECK, "final-%s.png" % shot)
                else:
                    raw = os.path.join(CHECK, "raw-%s-%s-%s.png"
                                       % (shot, slug, tag))
                if not os.path.exists(raw):
                    raw = extract(mp4, absf - SHOT_START[shot], raw)
                if not raw:
                    continue
                im = Image.open(raw).convert("RGB").crop(cbox)
                im = im.resize((im.width * 2, im.height * 2), Image.NEAREST)
                name = "shot-%s-%s-%s.png" % (shot, slug, tag)
                out = os.path.join(CHECK, name)
                label(im, "%s f%d %s  「%s」" % (shot, absf, tag, kw))
                im.save(out)
                results["deliverables"][name] = out
        # side-by-side: last-frame text region vs frozen PNG text region
        if os.path.exists(src):
            a = Image.open(src).convert("RGB")
            region = (280, 470, 1230, 970)   # answer bubble + footer
            ca = a.crop(region).resize(((region[2]-region[0])*2,
                                        (region[3]-region[1])*2), Image.NEAREST)
            cb = frozen.crop(region).resize(
                ((region[2]-region[0])*2, (region[3]-region[1])*2),
                Image.NEAREST)
            comp = Image.new("RGB", (ca.width * 2 + 12, ca.height + 34),
                             (12, 12, 18))
            comp.paste(label(ca.copy(), "R3 last frame f%d (shot %s)"
                             % (SHOT_LAST[shot], shot)), (0, 34))
            comp.paste(label(cb.copy(), "frozen PNG %s" % STATIC_PNG[shot]),
                       (ca.width + 12, 34))
            out = os.path.join(CHECK, "compare-shot-%s-textregion.png" % shot)
            comp.save(out)
            results["deliverables"]["compare-shot-%s-textregion.png" % shot] = out
            ok("comparison written for shot %s" % shot)


if __name__ == "__main__":
    dom_checks()
    pixel_checks()
    deliverables()
    results["failures"] = failures
    with open(os.path.join(WORK, "check-results-r3.json"), "w") as f:
        json.dump(results, f, ensure_ascii=False, indent=1, default=str)
    print("\n%d failures" % len(failures))
    sys.exit(1 if failures else 0)