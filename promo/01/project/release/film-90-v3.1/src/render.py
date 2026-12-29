#!/usr/bin/env python3
"""Chrome-headless CDP frame renderer.

usage: render.py <mode> [args]
  mode static : render static-<shot>.html pages -> work/statics/<shot>.png
  mode shots  : render key frames of each shot page -> work/shots/<shot>-f<abs>.png
  mode video  : render all frames of a segment -> work/frames/<seg>/f%04d.png
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

import websocket

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
PAGES = os.path.join(WORK, "pages")
CHROME = (
    "/workspace/Cyrene-Promo/repo/video/node_modules/.remotion/"
    "chrome-headless-shell/158.0.8127.2-remotion-v3/linux64/"
    "chrome-headless-shell-linux64/chrome-headless-shell"
)
PROFILE = os.path.join(HERE, "chrome-prof")
PORT = 9411
FONTCONFIG = os.path.join(HERE, "fonts", "fonts-local.conf")

MANIFEST = json.load(open(os.path.join(WORK, "manifest.json")))


class Chrome:
    def __init__(self):
        os.makedirs(PROFILE, exist_ok=True)
        env = dict(os.environ)
        env["FONTCONFIG_FILE"] = FONTCONFIG
        self.proc = subprocess.Popen(
            [
                CHROME, "--headless", "--no-sandbox", "--disable-gpu",
                "--disable-dev-shm-usage", "--hide-scrollbars",
                "--force-device-scale-factor=1",
                "--user-data-dir=" + PROFILE,
                "--remote-debugging-port=%d" % PORT,
                "--allow-file-access-from-files",
                "--font-render-hinting=none",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=env,
        )
        self.ws_url = None
        for _ in range(80):
            try:
                with urllib.request.urlopen(
                    "http://127.0.0.1:%d/json/list" % PORT, timeout=2
                ) as r:
                    tabs = json.loads(r.read())
                if tabs:
                    self.ws_url = tabs[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                time.sleep(0.25)
        if not self.ws_url:
            raise RuntimeError("chrome devtools not reachable")
        self.ws = websocket.create_connection(self.ws_url, timeout=120)
        self._id = 0
        self.send("Page.enable")
        self.send("Emulation.setDeviceMetricsOverride", {
            "width": 1920, "height": 1080, "deviceScaleFactor": 1, "mobile": False,
        })

    def send(self, method, params=None):
        self._id += 1
        self.ws.send(json.dumps({"id": self._id, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self._id:
                if "error" in msg:
                    raise RuntimeError("%s: %s" % (method, msg["error"]))
                return msg.get("result", {})

    def goto(self, url):
        self.send("Page.navigate", {"url": url})
        # wait for load event ping via polling __ready
        for _ in range(240):
            try:
                r = self.send("Runtime.evaluate", {
                    "expression": "window.__ready === true",
                    "returnByValue": True,
                })
                if r.get("result", {}).get("value") is True:
                    return True
            except Exception:
                pass
            time.sleep(0.25)
        return False

    def shot(self, path):
        r = self.send("Page.captureScreenshot", {"format": "png"})
        import base64
        data = base64.b64decode(r["data"])
        with open(path, "wb") as f:
            f.write(data)
        return len(data)

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


def main():
    mode = sys.argv[1]
    chrome = Chrome()
    try:
        if mode == "static":
            os.makedirs(os.path.join(WORK, "statics"), exist_ok=True)
            for shot in MANIFEST:
                url = "file://" + os.path.join(PAGES, "static-%s.html" % shot)
                assert chrome.goto(url), "page not ready: " + shot
                # small settle delay for paint
                time.sleep(0.4)
                out = os.path.join(WORK, "statics", shot + ".png")
                n = chrome.shot(out)
                print("static", shot, n, "bytes")
        elif mode == "shots":
            os.makedirs(os.path.join(WORK, "shots"), exist_ok=True)
            # key frames: start, mid-fade, pre/post each cue, hold, last
            plan = {
                "01": [0, 4, 8, 36, 41, 45, 70, 75, 79, 100, 119],
                "02": [120, 124, 128, 165, 170, 174, 207, 212, 216, 240, 269],
                "03": [270, 274, 279, 315, 320, 324, 357, 362, 366, 390, 419],
                "09": [1320, 1324, 1328, 1375, 1380, 1384, 1425, 1430, 1434, 1460, 1499],
                "16A": [2490, 2494, 2498, 2526, 2531, 2535, 2560, 2580, 2609],
                "16B": [2610, 2614, 2618, 2619, 2623, 2627, 2633, 2650, 2699],
            }
            for shot, frames in plan.items():
                url = "file://" + os.path.join(PAGES, shot + ".html")
                assert chrome.goto(url), "page not ready: " + shot
                for f in frames:
                    chrome.send("Runtime.evaluate", {
                        "expression": "window.renderFrame(%d)" % f})
                    time.sleep(0.05)
                    out = os.path.join(WORK, "shots", "%s-f%04d.png" % (shot, f))
                    chrome.shot(out)
                print("shots", shot, len(frames), "frames")
        elif mode == "video":
            seg = sys.argv[2]  # A / B / C
            segs = {
                "A": ("01", "02", "03", 0, 420),
                "B": ("09", None, None, 1320, 180),
                "C": ("16A", "16B", None, 2490, 210),
            }
            shot_a, shot_b, _x, base, total = segs[seg]
            frames_dir = os.path.join(WORK, "frames", seg)
            os.makedirs(frames_dir, exist_ok=True)
            pages = {}
            for s in (shot_a, shot_b):
                if s:
                    url = "file://" + os.path.join(PAGES, s + ".html")
                    assert chrome.goto(url), "page not ready: " + s
                    pages[s] = url
            t0 = time.time()
            for i in range(total):
                absf = base + i
                if absf < 1320:
                    shot = "01" if absf < 120 else ("02" if absf < 270 else "03")
                elif absf < 2490:
                    shot = "09"
                else:
                    shot = "16A" if absf < 2610 else "16B"
                # page switch only at shot boundaries
                if shot not in pages or pages.get("_cur") != shot:
                    url = "file://" + os.path.join(PAGES, shot + ".html")
                    assert chrome.goto(url), "page not ready: " + shot
                    pages[shot] = url
                    pages["_cur"] = shot
                chrome.send("Runtime.evaluate", {"expression": "window.renderFrame(%d)" % absf})
                out = os.path.join(frames_dir, "f%04d.png" % i)
                chrome.shot(out)
                if i % 30 == 0:
                    el = time.time() - t0
                    print("seg %s frame %d/%d  %.1fs elapsed" % (seg, i, total, el), flush=True)
            print("seg %s done in %.1fs" % (seg, time.time() - t0))
        else:
            raise SystemExit("unknown mode " + mode)
    finally:
        chrome.close()


if __name__ == "__main__":
    main()