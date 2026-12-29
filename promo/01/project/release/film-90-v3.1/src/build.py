#!/usr/bin/env python3
"""Split each shot SVG into background + animated cue layers.

Writes for each shot:
  pages/<shot>.html   - animated page, driven by window.renderFrame(absFrame)
  statics/<shot>.png  - full SVG rendered at 1920x1080 via chrome (reference)
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SVG_DIR = os.path.join(ROOT, "矢量源文件")
OUT = os.path.join(HERE, "work")
PAGES = os.path.join(OUT, "pages")
STATICS = os.path.join(OUT, "statics")
os.makedirs(PAGES, exist_ok=True)
os.makedirs(STATICS, exist_ok=True)

FONT_CSS = """
@font-face { font-family: 'Noto Sans SC'; font-style: normal; font-weight: 400;
  src: url(fonts/noto-sans-sc/k3kCo84MPvpLmixcA63oeAL7Iqp5IZJF9bmaG9_FnYkldv7JjxkkgFsFSSOPMOkySAZ73y9ViAt3acb8NexQ2w.100.woff2) format('woff2'); }
"""

SVG_FILES = {
    "01": "01-一句话开场-f0119.svg",
    "02": "02-接上宣传片进度-f0269.svg",
    "03": "03-项目亮相-f0419.svg",
    "09": "09-分工-f1499.svg",
    "16A": "16A-片尾提问-f2609.svg",
    "16B": "16B-项目入口-f2699.svg",
}


def find_matching_g(svg, start):
    """Given index of an opening <g ...>, return index after its matching </g>."""
    depth = 0
    for m in re.finditer(r"<g\b|</g>", svg[start:]):
        if m.group(0) == "<g":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return start + m.end()
    raise ValueError("unbalanced <g> from %d" % start)


def cut_element(svg, pattern, occurrence=0):
    """Find regex match #occurrence, return (svg_without, extracted)."""
    matches = list(re.finditer(pattern, svg, re.S))
    if len(matches) <= occurrence:
        raise ValueError("pattern %r has %d matches, need %d" % (pattern[:40], len(matches), occurrence + 1))
    m = matches[occurrence]
    return svg[: m.start()] + svg[m.end():], m.group(0)


def split_shot(shot):
    svg = open(os.path.join(SVG_DIR, SVG_FILES[shot]), encoding="utf-8").read()
    body = svg  # operate on full doc; we cut pieces out

    layers = []   # (id, markup, wrap_transform_or_None)
    cuts = []     # descriptions for the report

    if shot == "01":
        # corner logo (角标) at translate(130 80) scale(0.43)
        j = body.find('<g transform="translate(130 80)')
        end = find_matching_g(body, j)
        logo = body[j:end]
        body = body[:j] + body[end:]
        cuts.append("corner-logo")
        # rings + star group at translate(960 778) scale(0.66)
        j = body.find('<g transform="translate(960 778)')
        end = find_matching_g(body, j)
        rings = body[j:end]
        body = body[:j] + body[end:]
        cuts.append("rings")
        # quote text
        body, quote = cut_element(body, r'<text x="960" y="494"[^>]*>[^<]*</text>')
        cuts.append("quote")
        # question text
        body, question = cut_element(body, r'<text x="960" y="627"[^>]*>[^<]*</text>')
        cuts.append("question")
        # header pair (昔涟 + 据真实对话改编) stay in background (角标 from first frame)
        layers = [
            ("corner-logo", logo, None),
            ("rings", rings, None),
            ("quote", quote, None),
            ("question", question, None),
        ]

    elif shot == "02":
        # right bubble group: rect + its text  (rect x=1384 ... then text at 1426)
        body, rrect = cut_element(body, r'<rect x="1384" y="298"[^>]*/>')
        body, rtext = cut_element(body, r'<text x="1426" y="369"[^>]*>[^<]*</text>')
        # left bubble group: logo mini + rect + two texts
        j = body.find('<g transform="translate(141 500)')
        end = find_matching_g(body, j)
        llogo = body[j:end]
        body = body[:j] + body[end:]
        body, lrect = cut_element(body, r'<rect x="272" y="482"[^>]*/>')
        body, ltext1 = cut_element(body, r'<text x="321" y="565"[^>]*>[^<]*</text>')
        body, ltext2 = cut_element(body, r'<text x="321" y="637"[^>]*>[^<]*</text>')
        # bottom footer row: divider + star + 上次聊到的事 + right note
        j = body.find('<path d="M142 806')
        end = body.find('">', j)
        end = body.find("</path>", j) + len("</path>")
        footer_line = body[j:end]
        body = body[:j] + body[end:]
        j = body.find('<g transform="translate(161 914)')
        end = find_matching_g(body, j)
        fstar = body[j:end]
        body = body[:j] + body[end:]
        body, ftext1 = cut_element(body, r'<text x="216" y="929"[^>]*>[^<]*</text>')
        body, ftext2 = cut_element(body, r'<text x="1760" y="929"[^>]*>[^<]*</text>')
        layers = [
            ("quote-right", rrect + rtext, None),            # cue f120 保留原句，移入右侧气泡
            ("answer-left", llogo + lrect + ltext1 + ltext2, None),  # cue f166 分两行
            ("footer", footer_line + fstar + ftext1 + ftext2, None), # cue f208 强调+带出上次聊到的事
        ]
        cuts.append("quote-right/answer-left/footer")

    elif shot == "03":
        # brand logo lockup translate(606 310) scale(0.77)  (includes wordmark paths)
        j = body.find('<g transform="translate(606 310)')
        end = find_matching_g(body, j)
        logo = body[j:end]
        body = body[:j] + body[end:]
        body, tagline = cut_element(body, r'<text x="960" y="594"[^>]*>[^<]*</text>')
        body, connect = cut_element(body, r'<text x="960" y="700"[^>]*>[^<]*</text>')
        layers = [
            ("brand", logo, None),        # cue f270 品牌标志显现
            ("tagline", tagline, None),   # cue f316 接得上上一次
            ("connect", connect, None),   # cue f358 接入说明淡入
        ]
        cuts.append("brand/tagline/connect")

    elif shot == "09":
        rows = []
        for i, (ly, ty) in enumerate([(511, 529), (681, 699), (851, 869)]):
            j = body.find('<g transform="translate(185 %d)' % ly)
            end = find_matching_g(body, j)
            star = body[j:end]
            body = body[:j] + body[end:]
            body, ltext = cut_element(body, r'<text x="247" y="%d"[^>]*>[^<]*</text>' % ty)
            body, rtext = cut_element(body, r'<text x="1755" y="%d"[^>]*>[^<]*</text>' % ty)
            rows.append(star + ltext + rtext)
        layers = [
            ("row1", rows[0], None),  # cue f1320 AstrBot
            ("row2", rows[1], None),  # cue f1376 外部 Agent
            ("row3", rows[2], None),  # cue f1426 Cyrene Mind
        ]
        cuts.append("row1/row2/row3 (star+left text+right text)")

    elif shot == "16A":
        j = body.find('<g transform="translate(960 316)')
        end = find_matching_g(body, j)
        star = body[j:end]
        body = body[:j] + body[end:]
        body, line1 = cut_element(body, r'<text x="960" y="484"[^>]*>[^<]*</text>')
        body, line2 = cut_element(body, r'<text x="960" y="610"[^>]*>[^<]*</text>')
        layers = [
            ("star", star, None),      # with line1 fade (f2490)
            ("line1", line1, None),    # cue f2490 第一行淡入
            ("line2", line2, None),    # cue f2527 补出下半句
        ]
        cuts.append("star/line1/line2")

    elif shot == "16B":
        j = body.find('<g transform="translate(606 270)')
        end = find_matching_g(body, j)
        logo = body[j:end]
        body = body[:j] + body[end:]
        body, url = cut_element(body, r'<text x="960" y="581"[^>]*>[^<]*</text>')
        body, invite = cut_element(body, r'<text x="960" y="718"[^>]*>[^<]*</text>')
        layers = [
            ("logo-url", logo + url, None),  # cue f2610 标志和网址首帧可见
            ("invite", invite, None),        # cue f2619 邀请语轻淡入
        ]
        cuts.append("logo-url/invite")

    # what remains is the static background: svg root with defs, bg rect, halo, stars,
    # header texts (shot-specific corner labels), dividers not cut.
    background = body
    return background, layers, cuts


def rewrite_fonts(svg):
    """SVG asks for 'Noto Serif/Sans CJK SC'; local webfonts publish as
    'Noto Serif/Sans SC' (same convention as repo video/src/fonts.ts)."""
    svg = svg.replace(
        'font-family="Noto Serif CJK SC"',
        "font-family=\"'Noto Serif SC','Noto Serif CJK SC',serif\"",
    )
    svg = svg.replace(
        'font-family="Noto Sans CJK SC"',
        "font-family=\"'Noto Sans SC','Noto Sans CJK SC',sans-serif\"",
    )
    return svg


def build_page(shot, background, layers, cues, start_frame, end_frame):
    """cues: list of dicts {id, frame, dur, dy, mode} mode in fade|hold."""
    layer_html = []
    js_layers = []
    for lid, markup, _ in layers:
        layer_html.append('<g id="L-%s" opacity="0">%s</g>' % (lid, markup))
        js_layers.append(lid)

    m = re.match(r"<svg[^>]*>", background)
    root_open = m.group(0)
    bg_inner = background[m.end():]
    bg_inner = bg_inner[: bg_inner.rfind("</svg>")]
    layers_block = "".join(layer_html)
    svg_block = root_open + bg_inner + layers_block + "</svg>"
    pass  # system fontconfig provides Noto * CJK SC

    # JS: window.renderFrame(abs) sets each layer's opacity/transform.
    cues_js = json.dumps(cues)
    js = """
const CUES = %s;
function clamp(x,a,b){return Math.max(a,Math.min(b,x));}
function ease(t){return t*t*(3-2*t);} // smoothstep
window.renderFrame = function(abs){
  for (const c of CUES) {
    const el = document.getElementById('L-'+c.id);
    if(!el) continue;
    let o = 1, dy = 0;
    if (c.mode === 'hold') {
      // static from first frame
    } else if (c.mode === 'pulse') {
      const tIn = clamp((abs - c.frame) / c.dur, 0, 1);
      const tOut = clamp((c.frame + c.dur + c.hold - abs) / c.dur, 0, 1);
      o = Math.min(ease(tIn), ease(tOut));
    } else {
      const t = clamp((abs - c.frame) / c.dur, 0, 1);
      o = ease(t);
      dy = (1-o) * c.dy;
    }
    el.setAttribute('opacity', o.toFixed(4));
    if (dy !== 0) el.setAttribute('transform', 'translate(0 '+dy.toFixed(2)+')');
    else el.removeAttribute('transform');
  }
};
window.__ready = false;
(async () => {
  try {
    if (document.fonts) {
      await document.fonts.ready;
      const all = document.querySelector('svg').textContent || '';
      await Promise.all([
        document.fonts.load('700 74px "Noto Serif CJK SC"', all),
        document.fonts.load('400 74px "Noto Serif CJK SC"', all),
        document.fonts.load('400 48px "Noto Sans CJK SC"', all),
        document.fonts.load('700 48px "Noto Sans CJK SC"', all),
      ]);
      await document.fonts.ready;
    }
  } catch (e) { console.error('font load', e); }
  window.__ready = true;
})();
""" % (cues_js,)

    page = (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<link rel=\"stylesheet\" href=\"\">"
        "<link rel=\"stylesheet\" href=\"\">"
        "<style>html,body{margin:0;padding:0;background:#000}svg{display:block}</style>"
        "</head><body>"
        + svg_block
        + "<script>%s</script></body></html>" % js
    )
    path = os.path.join(PAGES, shot + ".html")
    open(path, "w", encoding="utf-8").write(page)
    return path


# ---- cue tables -------------------------------------------------------------
# abs frame numbers from timeline-v3.1.json. Fade 8 frames, dy <= 12px.
# 'light' = element appears as dim base at cue-1 then full overlay fades in.
CUE_TABLES = {
    "01": dict(
        start=0, end=120, cues=[
            dict(id="quote", frame=0, dur=8, dy=10, mode="fade"),
            dict(id="rings", frame=0, dur=8, dy=8, mode="fade"),
            dict(id="corner-logo", frame=0, dur=1, dy=0, mode="hold"),
            dict(id="question", frame=71, dur=8, dy=12, mode="fade"),
        ],
        # 「跑完了」light-up: overlay text layer added separately below
        extra_light=dict(
            markup=None, frame=37, dur=8, dim=0.0,
        ),
    ),
    "02": dict(
        start=120, end=270, cues=[
            dict(id="quote-right", frame=120, dur=8, dy=-10, mode="fade"),
            dict(id="answer-left", frame=166, dur=8, dy=10, mode="fade"),
            dict(id="footer", frame=208, dur=8, dy=8, mode="fade"),
        ],
    ),
    "03": dict(
        start=270, end=420, cues=[
            dict(id="brand", frame=270, dur=9, dy=8, mode="fade"),
            dict(id="tagline", frame=316, dur=8, dy=10, mode="fade"),
            dict(id="connect", frame=358, dur=8, dy=8, mode="fade"),
        ],
    ),
    "09": dict(
        start=1320, end=1500, cues=[
            dict(id="row1", frame=1320, dur=8, dy=10, mode="fade"),
            dict(id="row2", frame=1376, dur=8, dy=10, mode="fade"),
            dict(id="row3", frame=1426, dur=8, dy=10, mode="fade"),
        ],
    ),
    "16A": dict(
        start=2490, end=2610, cues=[
            dict(id="line1", frame=2490, dur=8, dy=10, mode="fade"),
            dict(id="star", frame=2490, dur=8, dy=8, mode="fade"),
            dict(id="line2", frame=2527, dur=8, dy=10, mode="fade"),
        ],
    ),
    "16B": dict(
        start=2610, end=2700, cues=[
            dict(id="logo-url", frame=2610, dur=1, dy=0, mode="hold"),
            dict(id="invite", frame=2619, dur=8, dy=8, mode="fade"),
        ],
    ),
}

if __name__ == "__main__":
    manifest = {}
    for shot in SVG_FILES:
        background, layers, cuts = split_shot(shot)
        spec = CUE_TABLES[shot]
        # for shot 01: add pink overlay of quote for 「跑完了」 light-up
        if shot == "01":
            svg = open(os.path.join(SVG_DIR, SVG_FILES[shot]), encoding="utf-8").read()
            _, quote = cut_element(svg, r'<text x="960" y="494"[^>]*>[^<]*</text>')
            overlay = quote.replace('fill="#F8F6FF"', 'fill="#FFB9D9"')
            layers.append(("quote-hl", overlay, None))
            spec["cues"].append(dict(id="quote-hl", frame=37, dur=8, hold=13, dy=0, mode="pulse"))
        path = build_page(shot, background, layers, spec["cues"], spec["start"], spec["end"])

        # static reference page: complete SVG, all fonts resolved, no animation
        full = open(os.path.join(SVG_DIR, SVG_FILES[shot]), encoding="utf-8").read()
        pass  # system fontconfig provides Noto * CJK SC
        static_page = (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            "<link rel=\"stylesheet\" href=\"\">"
            "<link rel=\"stylesheet\" href=\"\">"
            "<style>html,body{margin:0;padding:0;background:#000}svg{display:block}</style>"
            "</head><body>" + full +
            "<script>window.__ready=false;(async()=>{try{await document.fonts.ready;"
            "const all=document.querySelector('svg').textContent||'';"
            "await Promise.all([document.fonts.load('700 74px \"Noto Serif CJK SC\"',all),"
            "document.fonts.load('400 74px \"Noto Serif CJK SC\"',all),"
            "document.fonts.load('400 48px \"Noto Sans CJK SC\"',all),"
            "document.fonts.load('700 48px \"Noto Sans CJK SC\"',all)]);await document.fonts.ready;"
            "}catch(e){console.error(e);}window.__ready=true;})();</script></body></html>"
        )
        spath = os.path.join(PAGES, "static-" + shot + ".html")
        open(spath, "w", encoding="utf-8").write(static_page)

        manifest[shot] = dict(
            page=path, static_page=spath, start=spec["start"], end=spec["end"],
            layers=[l[0] for l in layers], cuts=cuts,
        )
        print("built", shot, "->", path, "layers:", [l[0] for l in layers])
    json.dump(manifest, open(os.path.join(OUT, "manifest.json"), "w"), ensure_ascii=False, indent=1)
    print("manifest written")