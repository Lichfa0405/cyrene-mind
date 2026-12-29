#!/usr/bin/env python3
"""V3.2 R3 retime draft: keep TTS at original speed, extend shot tails only."""
import os, json, math, wave, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = "/root/docker-agents/data/workspace/Cyrene-Promo/repo"
REL = os.path.join(REPO, "release")
AUDIO = "/root/docker-agents/data/workspace/Cyrene-Promo/inbox/Cyrene-v3.2-r3/tts-raw"
OUT = os.path.join(HERE, "retime-v32")
SEG = os.path.join(OUT, "segments")
os.makedirs(SEG, exist_ok=True)

PRE, POST = 0.25, 0.35
FPS = 30
IDS = ["01","02","03","04","05","06","07","08","09","10","11","12","13","14","15","16A","16B"]
# original shot frame counts
ORIG = {"01":120,"02":150,"03":150,"04":180,"05":150,"06":210,"07":180,"08":180,"09":180,"10":150,"11":180,"12":150,"13":180,"14":180,"15":150,"16A":120,"16B":90}
# effective seconds measured earlier; re-measured from wav below to avoid stale values
AUDIO_INDEX = {k: str(i) for i, k in enumerate(IDS, start=1)}
SOURCE = {}
for k in ["01","02","03"]:
    SOURCE[k] = ("film-90-v3.2/sample-A-01-03.mp4", {"01":0,"02":120,"03":270}[k], ORIG[k])
for k in ["04","05","06","07","08","10","11","12","13","14","15"]:
    SOURCE[k] = (f"film-90-v3.2/remaining/shot-{k}.mp4", 0, ORIG[k])
SOURCE["09"] = ("film-90-v3.1/sample-B-09.mp4", 0, 180)
SOURCE["16A"] = ("film-90-v3.1/sample-C-16A-16B.mp4", 0, 120)
SOURCE["16B"] = ("film-90-v3.1/sample-C-16A-16B.mp4", 120, 90)

def read_wav(path):
    with wave.open(path, "rb") as w:
        sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    assert sw == 2, (path, sw)
    a = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr

def speech_bounds(a, sr, thr_db=-45.0):
    win = int(sr * 0.02)
    m = len(a) // win
    rms = np.sqrt((a[:m*win].reshape(m, win) ** 2).mean(axis=1)) if m else np.array([0.0])
    thr = 10 ** (thr_db / 20)
    idx = np.where(rms > thr)[0]
    if len(idx) == 0:
        return 0.0, len(a) / sr
    return idx[0] * win / sr, (idx[-1] + 1) * win / sr

def trim_clip(a, sr, start, end):
    x0 = max(0, int(round((start - 0.02) * sr)))
    x1 = min(len(a), int(round((end + 0.08) * sr)))
    clip = a[x0:x1].copy()
    fade = int(sr * 0.005)
    if len(clip) > 2 * fade:
        clip[:fade] *= np.linspace(0, 1, fade)
        clip[-fade:] *= np.linspace(1, 0, fade)
    return clip

# measure + build audio timeline
total_frames = {k: 0 for k in IDS}
clips = {}
sr0 = None
eff = {}
for k in IDS:
    a, sr = read_wav(os.path.join(AUDIO, AUDIO_INDEX[k] + ".wav"))
    if sr0 is None:
        sr0 = sr
    assert sr == sr0
    st, en = speech_bounds(a, sr)
    eff[k] = round(en - st, 3)
    need_frames = math.ceil((PRE + (en - st) + POST) * FPS - 1e-6)
    total_frames[k] = max(ORIG[k], need_frames)
    clips[k] = trim_clip(a, sr, st, en)

starts = {}
cur = 0
for k in IDS:
    starts[k] = cur
    cur += total_frames[k]
N = cur
total_sec = N / FPS
mix = np.zeros(int(round(total_sec * sr0)) + sr0, dtype=np.float32)
for k in IDS:
    pos = int(round((starts[k] / FPS + PRE) * sr0))
    c = clips[k]
    mix[pos:pos+len(c)] += c
mix = mix[:int(round(total_sec * sr0))]
peak = float(np.abs(mix).max())
if peak > 0.98:
    mix *= 0.98 / peak
mix16 = np.clip(mix * 32767.0, -32768, 32767).astype("<i2")
mix_path = os.path.join(OUT, "narration-retimed.wav")
with wave.open(mix_path, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr0); w.writeframes(mix16.tobytes())

# per-shot video segments
seg_files = []
for k in IDS:
    src_rel, src_start, src_len = SOURCE[k]
    src = os.path.join(REL, src_rel)
    target = total_frames[k]
    extra = target - src_len
    vf = f"select='between(n\\,{src_start}\\,{src_start+src_len-1})',setpts=N/({FPS}*TB)"
    if extra > 0:
        vf += f",tpad=stop_mode=clone:stop_duration={extra/FPS:.6f}"
    dst = os.path.join(SEG, f"{k}.mp4")
    cmd = ["ffmpeg","-y","-loglevel","error","-i",src,"-vf",vf,"-frames:v",str(target),
           "-an","-c:v","libx264","-preset","fast","-crf","18","-pix_fmt","yuv420p",
           "-r",str(FPS),"-movflags","+faststart",dst]
    subprocess.run(cmd, check=True)
    seg_files.append(dst)
    print(f"seg {k}: {src_len}->{target} frames (extra {extra})", flush=True)

list_path = os.path.join(OUT, "concat.txt")
with open(list_path, "w") as f:
    for p in seg_files:
        f.write("file '%s'\n" % p)

video_draft = os.path.join(OUT, "Cyrene-V3.2-R3-retimed-draft.mp4")
# concat copy + mux audio
cmd = ["ffmpeg","-y","-loglevel","error","-f","concat","-safe","0","-i",list_path,
       "-i",mix_path,"-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac","-b:a","192k",
       "-t",f"{total_sec:.6f}","-movflags","+faststart",video_draft]
r = subprocess.run(cmd, capture_output=True, text=True)
if r.returncode != 0:
    print("copy concat failed, re-encoding:", r.stderr[-300:], flush=True)
    cmd = ["ffmpeg","-y","-loglevel","error","-f","concat","-safe","0","-i",list_path,
           "-i",mix_path,"-map","0:v:0","-map","1:a:0","-c:v","libx264","-preset","medium","-crf","18",
           "-pix_fmt","yuv420p","-r",str(FPS),"-c:a","aac","-b:a","192k",
           "-t",f"{total_sec:.6f}","-movflags","+faststart",video_draft]
    subprocess.run(cmd, check=True)

# timeline json
meta = {"fps": FPS, "totalFrames": N, "preRoll": PRE, "postRoll": POST, "shots": []}
for k in IDS:
    meta["shots"].append({"id": k, "startFrame": starts[k], "endExclusive": starts[k]+total_frames[k],
                          "durationInFrames": total_frames[k], "origFrames": ORIG[k],
                          "extendedFrames": total_frames[k]-ORIG[k], "effectiveSeconds": eff[k],
                          "audioStartFrame": round(starts[k] + PRE * FPS, 3)})
json.dump(meta, open(os.path.join(OUT, "timeline-v3.2-retimed.json"), "w"), ensure_ascii=False, indent=1)
print("total frames", N, "seconds", total_sec, "peak", peak)
