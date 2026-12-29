#!/usr/bin/env python3
"""Chrome-headless CDP frame renderer (R2 pipeline, same engine as R1).

usage:
  render.py video A                 -> work/frames/A/f%04d.png   (abs 0..419)
  render.py video 04                -> work/frames/shot-04/f%04d.png (abs 420..599)
  render.py shots 01 41 58 ...      -> work/shots/<shot>-f<abs>.png (local frames)
  render.py static                  -> work/statics/<shot>.png for every built shot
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
# R3: chrome-headless-shell lives under the repo in this container; overridable.
CHROME = os.environ.get(
    "R3_CHROME",
    "/workspace/Cyrene-Promo/repo/video/node_modules/.remotion/"
    "chrome-headless-shell/158.0.8127.2-remotion-v3/linux64/"
    "chrome-headless-shell-linux64/chrome-headless-shell",
)
PROFILE = os.path.join(HERE, "chrome-prof")
PORT = int(os.environ.get("R2_PORT", "9423"))
FONTCONFIG = os.path.join(HERE, "fonts", "fonts-local.conf")

MANIFEST = json.load(open(os.path.join(WORK, "manifest.json")))

# shot absolute windows for per-shot video rendering
SHOT_WINDOW = {
    "01": (0, 120), "02": (120, 270), "03": (270, 420),
    "04": (420, 600), "05": (600, 750), "06": (750, 960),
    "07": (960, 1140), "08": (1140, 1320),
    "10": (1500, 1650), "11": (1650, 1830), "12": (1830, 1980),
    "13": (1980, 2160), "14": (2160, 2340), "15": (2340, 2490),
}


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
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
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
        for _ in range(240):
            try:
                r = self.send("Runtime.evaluate", {
                    "expression": "window.__ready === true", "returnByValue": True,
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


def frame_path(seg_key, i):
    return os.path.join(WORK, "frames", seg_key, "f%04d.png" % i)


def main():
    mode = sys.argv[1]
    chrome = Chrome()
    try:
        if mode == "static":
            os.makedirs(os.path.join(WORK, "statics"), exist_ok=True)
            for shot in MANIFEST:
                url = "file://" + os.path.join(PAGES, "static-%s.html" % shot)
                assert chrome.goto(url), "page not ready: " + shot
                time.sleep(0.4)
                out = os.path.join(WORK, "statics", shot + ".png")
                print("static", shot, chrome.shot(out), "bytes")
        elif mode == "shots":
            shot = sys.argv[2]
            locals_ = [int(x) for x in sys.argv[3:]]
            os.makedirs(os.path.join(WORK, "shots"), exist_ok=True)
            url = "file://" + os.path.join(PAGES, shot + ".html")
            assert chrome.goto(url), "page not ready: " + shot
            for f in locals_:
                absf = f + SHOT_WINDOW[shot][0]
                chrome.send("Runtime.evaluate",
                            {"expression": "window.renderFrame(%d)" % absf})
                time.sleep(0.05)
                out = os.path.join(WORK, "shots", "%s-f%04d.png" % (shot, absf))
                chrome.shot(out)
            print("shots", shot, len(locals_), "frames")
        elif mode == "video":
            key = sys.argv[2]
            if key == "A":
                base, total = 0, 420
                seq = [(absf, "01" if absf < 120 else ("02" if absf < 270 else "03"))
                       for absf in range(0, 420)]
            else:
                shot = key
                base, end = SHOT_WINDOW[shot]
                total = end - base
                seq = [(absf, shot) for absf in range(base, end)]
            frames_dir = os.path.join(WORK, "frames", key)
            os.makedirs(frames_dir, exist_ok=True)
            cur = None
            t0 = time.time()
            for i, (absf, shot) in enumerate(seq):
                if shot != cur:
                    url = "file://" + os.path.join(PAGES, shot + ".html")
                    assert chrome.goto(url), "page not ready: " + shot
                    cur = shot
                chrome.send("Runtime.evaluate",
                            {"expression": "window.renderFrame(%d)" % absf})
                chrome.shot(frame_path(key, i))
                if i % 60 == 0:
                    print("%s frame %d/%d  %.1fs" % (key, i, total, time.time() - t0),
                          flush=True)
            print("%s done in %.1fs" % (key, time.time() - t0))
        else:
            raise SystemExit("unknown mode " + mode)
    finally:
        chrome.close()


if __name__ == "__main__":
    main()
