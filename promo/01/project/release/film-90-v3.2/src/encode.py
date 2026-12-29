#!/usr/bin/env python3
"""Encode rendered PNG frame directories to silent H.264 MP4 (R2).

usage:
  encode.py A                       -> out-r2/sample-A-01-03.mp4
  encode.py 04 05 ...               -> out-r2/remaining/shot-<id>.mp4
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")
OUT = os.path.abspath(os.path.join(HERE, ".."))
FFMPEG = os.path.join(
    HERE, "..", "..", "_tmp", "venv", "lib", "python3.12", "site-packages",
    "imageio_ffmpeg", "binaries", "ffmpeg-linux-x86_64-v9.0.2",
)


def encode(frames_key, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    cmd = [
        FFMPEG, "-y",
        "-framerate", "30",
        "-i", os.path.join(WORK, "frames", frames_key, "f%04d.png"),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-profile:v", "high", "-crf", "16",
        "-movflags", "+faststart",
        "-an",
        dst,
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print("ENCODE FAIL", frames_key)
        print(r.stderr[-2000:])
        sys.exit(1)
    print("encoded", dst)


if __name__ == "__main__":
    if sys.argv[1] == "A":
        encode("A", os.path.join(OUT, "sample-A-01-03.mp4"))
    elif sys.argv[1] == "R3":
        # R3 deliverables live directly in out-r3/ (not remaining/).
        # render.py video <shot> writes work/frames/<shot>/ (no "shot-" prefix).
        for shot in sys.argv[2:]:
            encode(shot, os.path.join(OUT, "shot-%s.mp4" % shot))
    else:
        for shot in sys.argv[1:]:
            encode("shot-" + shot,
                   os.path.join(OUT, "remaining", "shot-%s.mp4" % shot))
