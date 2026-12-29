#!/usr/bin/env python3
"""Shared SVG-splitting helpers for the Cyrene V3.1 R2 pipeline.

Same approach as the original _tmp/render/build.py: cut animated pieces out of
each frozen SVG, keep the rest as a static background, wrap layers in
<g id="L-..." opacity="0"> and drive them with window.renderFrame(absFrame).
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SVG_DIR = os.path.join(ROOT, "矢量源文件")

SVG_FILES = {
    "01": "01-一句话开场-f0119.svg",
    "02": "02-接上宣传片进度-f0269.svg",
    "03": "03-项目亮相-f0419.svg",
    "04": "04-高数复习-f0599.svg",
    "05": "05-为什么先做这页-f0749.svg",
    "06": "06-服务器重启后-f0959.svg",
    "07": "07-接续上次排查-f1139.svg",
    "08": "08-核对外部成果-f1319.svg",
    "09": "09-分工-f1499.svg",
    "10": "10-回扣开场-f1649.svg",
    "11": "11-私聊中的约定-f1829.svg",
    "12": "12-双核心-f1979.svg",
    "13": "13-跟进委托-f2159.svg",
    "14": "14-计划改变-f2339.svg",
    "15": "15-交回结果-f2489.svg",
    "16A": "16A-片尾提问-f2609.svg",
    "16B": "16B-项目入口-f2699.svg",
}

# per-shot absolute frame windows (timeline-v3.1.json)
SHOTS_WINDOWS = {
    "01": (0, 120), "02": (120, 270), "03": (270, 420),
    "04": (420, 600), "05": (600, 750), "06": (750, 960),
    "07": (960, 1140), "08": (1140, 1320), "09": (1320, 1500),
    "10": (1500, 1650), "11": (1650, 1830), "12": (1830, 1980),
    "13": (1980, 2160), "14": (2160, 2340), "15": (2340, 2490),
    "16A": (2490, 2610), "16B": (2610, 2700),
}

PINK = "#FFB9D9"


def load_svg(shot):
    with open(os.path.join(SVG_DIR, SVG_FILES[shot]), encoding="utf-8") as f:
        return f.read()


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
        raise ValueError("pattern %r has %d matches, need %d"
                         % (pattern[:60], len(matches), occurrence + 1))
    m = matches[occurrence]
    return svg[: m.start()] + svg[m.end():], m.group(0)


def cut_g(svg, transform_prefix):
    """Cut a <g transform="transform_prefix..."> ... </g> block out of svg."""
    j = svg.find(transform_prefix)
    if j < 0:
        raise ValueError("group %r not found" % transform_prefix)
    end = find_matching_g(svg, j)
    return svg[:j] + svg[end:], svg[j:end]


def text_of(svg, x, y):
    """Extract the <text x=".." y="..">...</text> element at the given coords."""
    pat = r'<text x="%s" y="%s"[^>]*>[^<]*</text>' % (x, y)
    return cut_element(svg, pat)


def build_page(svg_block, cues, js_extra=""):
    """Compose a full HTML page. svg_block already contains the layer groups."""
    cues_js = __import__("json").dumps(cues, ensure_ascii=False)
    js = """
const CUES = %s;
function clamp(x,a,b){return Math.max(a,Math.min(b,x));}
function ease(t){return t*t*(3-2*t);} // smoothstep
function lerp(a,b,t){return a+(b-a)*t;}
function hex(c){return [parseInt(c.slice(1,3),16),parseInt(c.slice(3,5),16),parseInt(c.slice(5,7),16)];}
function mix(c1,c2,t){const a=hex(c1),b=hex(c2);
  return 'rgb('+Math.round(lerp(a[0],b[0],t))+','+Math.round(lerp(a[1],b[1],t))+','+Math.round(lerp(a[2],b[2],t))+')';}
window.renderFrame = function(abs){
  for (const c of CUES) {
    if (c.kind === 'color') {
      // Per-segment coloring INSIDE the single <text> layer (tspan).
      // Replacing the tspan node forces a reliable repaint in headless Chrome.
      const seg = document.getElementById('S-'+c.id);
      if(!seg) continue;
      let o;
      if (c.mode === 'pulse') {
        const tIn = clamp((abs - c.frame) / c.dur, 0, 1);
        const tOut = clamp((c.frame + c.dur + c.hold - abs) / c.dur, 0, 1);
        o = Math.min(ease(tIn), ease(tOut));
      } else {
        const tIn = clamp((abs - c.f_in[0]) / (c.f_in[1] - c.f_in[0]), 0, 1);
        const tOut = clamp((c.f_out[1] - abs) / (c.f_out[1] - c.f_out[0]), 0, 1);
        o = Math.min(ease(tIn), ease(tOut));
      }
      seg.setAttribute('fill', mix(c.from_ || c.from, c.to, o));
      const clone = seg.cloneNode(true);
      seg.parentNode.replaceChild(clone, seg);
      continue;
    }
    const el = document.getElementById('L-'+c.id);
    if(!el) continue;
    let o = 1, dy = 0;
    if (c.mode === 'hold') {
      // static from first frame
    } else if (c.mode === 'pulse') {
      const tIn = clamp((abs - c.frame) / c.dur, 0, 1);
      const tOut = clamp((c.frame + c.dur + c.hold - abs) / c.dur, 0, 1);
      o = Math.min(ease(tIn), ease(tOut));
    } else if (c.kind === 'ramp') {
      // asymmetric in / hold / out envelope (used for the 02 「关键帧」
      // segment: f0196-0200 in, f0201-0208 hold, f0209-0216 out).
      const tIn = clamp((abs - c.f_in[0]) / (c.f_in[1] - c.f_in[0]), 0, 1);
      const tOut = clamp((c.f_out[1] - abs) / (c.f_out[1] - c.f_out[0]), 0, 1);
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
        document.fonts.load('700 65px "Noto Serif CJK SC"', all),
        document.fonts.load('700 59px "Noto Serif CJK SC"', all),
        document.fonts.load('700 58px "Noto Serif CJK SC"', all),
        document.fonts.load('700 56px "Noto Serif CJK SC"', all),
        document.fonts.load('700 60px "Noto Serif CJK SC"', all),
        document.fonts.load('400 52px "Noto Sans CJK SC"', all),
        document.fonts.load('400 48px "Noto Sans CJK SC"', all),
        document.fonts.load('400 47px "Noto Sans CJK SC"', all),
        document.fonts.load('400 44px "Noto Sans CJK SC"', all),
        document.fonts.load('400 43px "Noto Sans CJK SC"', all),
        document.fonts.load('400 41px "Noto Sans CJK SC"', all),
        document.fonts.load('400 39px "Noto Sans CJK SC"', all),
        document.fonts.load('400 37px "Noto Sans CJK SC"', all),
        document.fonts.load('400 36px "Noto Sans CJK SC"', all),
        document.fonts.load('400 35px "Noto Sans CJK SC"', all),
      ]);
      await document.fonts.ready;
    }
  } catch (e) { console.error('font load', e); }
  window.__ready = true;
})();
%s
""" % (cues_js, js_extra)

    page = (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<style>html,body{margin:0;padding:0;background:#000}svg{display:block}</style>"
        "</head><body>"
        + svg_block
        + "<script>%s</script></body></html>" % js
    )
    return page


def static_page(svg_full):
    """Reference page: complete frozen SVG, all fonts resolved, no animation."""
    return (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<style>html,body{margin:0;padding:0;background:#000}svg{display:block}</style>"
        "</head><body>" + svg_full +
        "<script>window.__ready=false;(async()=>{try{await document.fonts.ready;"
        "const all=document.querySelector('svg').textContent||'';"
        "await Promise.all([document.fonts.load('700 74px \"Noto Serif CJK SC\"',all),"
        "document.fonts.load('400 74px \"Noto Serif CJK SC\"',all),"
        "document.fonts.load('400 48px \"Noto Sans CJK SC\"',all),"
        "document.fonts.load('700 48px \"Noto Sans CJK SC\"',all),"
        "document.fonts.load('400 35px \"Noto Sans CJK SC\"',all)]);"
        "await document.fonts.ready;"
        "}catch(e){console.error(e);}window.__ready=true;})();</script></body></html>"
    )


def assemble_svg(background, layers):
    """Insert layer groups (opacity 0) before </svg> of the background doc."""
    layer_html = "".join('<g id="L-%s" opacity="0">%s</g>' % (lid, markup)
                         for lid, markup in layers)
    return background.replace("</svg>", layer_html + "</svg>")
