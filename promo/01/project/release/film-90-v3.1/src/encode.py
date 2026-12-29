#!/usr/bin/env python3
"""Encode rendered PNG frames to mp4 + produce boundary/360px checks + report data."""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
OUT = os.path.abspath(os.path.join(HERE, "..", "..", "out"))
FFMPEG = os.path.join(
    HERE, "..", "venv", "lib", "python3.12", "site-packages", "imageio_ffmpeg",
    "binaries", "ffmpeg-linux-x86_64-v9.0.2",
)

SEGMENTS = {
    "A": dict(frames=os.path.join(WORK, "frames", "A"), count=420,
              out=os.path.join(OUT, "sample-A-01-03.mp4"), base=0),
    "B": dict(frames=os.path.join(WORK, "frames", "B"), count=180,
              out=os.path.join(OUT, "sample-B-09.mp4"), base=1320),
    "C": dict(frames=os.path.join(WORK, "frames", "C"), count=210,
              out=os.path.join(OUT, "sample-C-16A-16B.mp4"), base=2490),
}

# boundary frames required by BRIEF (absolute full-timeline frames)
BOUNDARIES = [119, 120, 269, 270, 419, 1320, 1499, 2490, 2609, 2610, 2699]


def encode(seg):
    cfg = SEGMENTS[seg]
    os.makedirs(OUT, exist_ok=True)
    cmd = [
        FFMPEG, "-y",
        "-framerate", "30",
        "-i", os.path.join(cfg["frames"], "f%04d.png"),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-profile:v", "high", "-crf", "16",
        "-movflags", "+faststart",
        "-an",  # no audio
        cfg["out"],
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print("ENCODE FAIL", seg)
        print(r.stderr[-2000:])
        sys.exit(1)
    print("encoded", cfg["out"])


def probe(seg):
    cfg = SEGMENTS[seg]
    # use ffmpeg to read back stream info
    cmd = [FFMPEG, "-i", cfg["out"]]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.stderr


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "encode"
    if mode == "encode":
        for seg in (sys.argv[2:] or ["A", "B", "C"]):
            encode(seg)
    elif mode == "probe":
        for seg in (sys.argv[2:] or ["A", "B", "C"]):
            print("=====", seg)
            print(probe(seg))