#!/usr/bin/env python3
"""PMV builder: fast cuts from the pool, set to a music track.

Cuts land on a beat grid estimated from the track (energy-onset
autocorrelation for BPM), one cut every 4 beats. Clip choice follows
an intensity arc (tease -> build -> finish) from the pool index,
excluding portrait/other. Phase captions are burned in centre-frame,
Cock-Hero style: short, huge, held, changed only on a phase change.
"""
import json
import math
import os
import random
import shutil
import sqlite3
import struct
import subprocess
import sys
import wave
from datetime import datetime

FF = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/ffmpeg"
FP = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/ffprobe"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
ENV = dict(os.environ,
           LD_LIBRARY_PATH="/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/lib")
POOL = "/home/phishy/random-inputs"
OUT_DIR = "/home/phishy/tng-vialle"
WORK = "/tmp/pmv-build"
FINISH = {"facial", "cumshot", "creampie"}


def run(cmd, timeout=900):
    r = subprocess.run(cmd, capture_output=True, text=True,
                       env=ENV, timeout=timeout)
    if r.returncode != 0:
        print("FAIL", " ".join(cmd[:8]), r.stderr[-500:], flush=True)
        raise SystemExit(1)
    return r


def duration(path):
    r = subprocess.run([FP, "-v", "error", "-show_entries",
                        "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, env=ENV)
    return float(r.stdout or 0)


def estimate_bpm(wav_path):
    """Energy-onset autocorrelation over 80-170 BPM."""
    w = wave.open(wav_path)
    n, sr = w.getnframes(), w.getframerate()
    raw = w.readframes(n)
    samples = struct.unpack("<%dh" % (len(raw) // 2), raw)
    hop = sr // 100  # 10 ms frames
    energy = []
    for i in range(0, len(samples) - hop, hop):
        seg = samples[i:i + hop]
        energy.append(sum(s * s for s in seg) / hop)
    onset = [max(0.0, energy[i] - energy[i - 1])
             for i in range(1, len(energy))]
    best = (0.0, 128.0)
    for bpm10 in range(800, 1701, 5):
        bpm = bpm10 / 10.0
        lag = int(round(6000.0 / bpm))  # frames per beat
        score = sum(onset[i] * onset[i - lag]
                    for i in range(lag, len(onset), 2))
        if score > best[0]:
            best = (score, bpm)
    return best[1]


def pick_clips(count, rng):
    db = sqlite3.connect("/home/phishy/comp-ui/pool.db")
    rows = db.execute(
        "SELECT name, duration, acts, intensity FROM pool_index "
        "WHERE kind IN ('clip','gif')").fetchall()
    cands = []
    for name, dur, acts, inten in rows:
        act_list = [a for a in (acts or "").split(",") if a]
        if "portrait" in act_list or "other" in act_list:
            continue
        if not os.path.isfile(os.path.join(POOL, name)):
            continue
        cands.append({"name": name, "dur": dur or 0,
                      "acts": act_list, "intensity": inten or 3})
    picks, used, prev = [], {}, None
    for i in range(count):
        t = i / max(1, count - 1)
        target = 1.0 + 4.0 * (t ** 1.15)
        last = i >= count - 6

        def score(c):
            s = abs(c["intensity"] - target)
            s += used.get(c["name"], 0) * 1.2
            if c["acts"] and c["acts"][0] == prev:
                s += 1.0
            if last:
                if FINISH & set(c["acts"]):
                    s -= 2.0
                s += abs(c["intensity"] - 5) * 0.5
            return s + rng.random() * 0.35

        choice = min(cands, key=score)
        picks.append(choice)
        used[choice["name"]] = used.get(choice["name"], 0) + 1
        prev = choice["acts"][0] if choice["acts"] else None
    return picks


def clip_offset(clip, cut, rng):
    dur = clip["dur"]
    if dur > cut + 4:
        return rng.uniform(2.0, dur - cut - 1.0)
    if dur > cut:
        return rng.uniform(0, dur - cut)
    return 0.0


def input_args(clip, cut, offset):
    args = []
    if clip["dur"] and clip["dur"] < cut - 0.05:
        args += ["-stream_loop", "-1"]
    args += ["-ss", "%.2f" % offset, "-t", "%.3f" % cut,
             "-i", os.path.join(POOL, clip["name"])]
    return args


def main():
    track_src = sys.argv[1]
    layout = sys.argv[2] if len(sys.argv) > 2 else "single"
    rng = random.Random({"single": 20261211, "triple": 20261212}.get(layout, 20261213))
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    total = duration(track_src)
    print("track duration", round(total, 1), flush=True)
    wav_path = os.path.join(WORK, "track.wav")
    run([FF, "-y", "-v", "error", "-i", track_src, "-vn",
         "-ac", "1", "-ar", "22050", wav_path])
    bpm = estimate_bpm(wav_path)
    # Single: cut every 4 beats. Triple (GoonDream): every 8 beats,
    # outer panels mirrored copies of one clip, middle a different clip.
    # triple-v uses vertical panels so the subject is not cropped away.
    beats = 8 if layout.startswith("triple") else 4
    cut = beats * 60.0 / bpm
    cut = max(1.5, min(2.8, cut)) if layout == "single" else cut
    count = int(total // cut)
    print(f"layout {layout} bpm {bpm:.1f} cut {cut:.2f}s "
          f"segments {count}", flush=True)
    picks = pick_clips(count * 2 if layout.startswith("triple") else count, rng)
    print("first", [p["name"] for p in picks[:3]], flush=True)
    print("last", [p["name"] for p in picks[-3:]], flush=True)

    seg_paths = []
    for i in range(count):
        seg = os.path.join(WORK, "seg%03d.mp4" % i)
        if layout.startswith("triple"):
            outer, middle = picks[2 * i], picks[2 * i + 1]
            attempts = [(clip_offset(outer, cut, rng),
                         clip_offset(middle, cut, rng)),
                        (outer["dur"] / 2 if outer["dur"] > cut + 4 else 0,
                         middle["dur"] / 2 if middle["dur"] > cut + 4 else 0),
                        (2.0, 2.0)]
            ok = False
            for off_o, off_m in attempts:
                if layout == "triple-v":
                    # Vertical panels preserve the subject: the
                    # horizontal strips cropped most of the frame.
                    outer_panel = (
                        "scale=427:720:force_original_aspect_ratio=increase,"
                        "crop=427:720,fps=30,setsar=1")
                    mid_panel = (
                        "scale=426:720:force_original_aspect_ratio=increase,"
                        "crop=426:720,fps=30,setsar=1")
                    fc = ("[0:v]%s,split=2[left][right];"
                          "[right]hflip[rightf];"
                          "[1:v]%s[mid];"
                          "[left][mid][rightf]hstack=inputs=3[v]"
                          % (outer_panel, mid_panel))
                else:
                    panel = ("scale=1280:240:"
                             "force_original_aspect_ratio=increase,"
                             "crop=1280:240,fps=30,setsar=1")
                    fc = ("[0:v]%s,split=2[top][bot];"
                          "[bot]vflip[botf];"
                          "[1:v]%s[mid];"
                          "[top][mid][botf]vstack=inputs=3[v]"
                          % (panel, panel))
                cmd = [FF, "-y", "-v", "error"]
                cmd += input_args(outer, cut, off_o)
                cmd += input_args(middle, cut, off_m)
                cmd += ["-filter_complex", fc, "-map", "[v]",
                        "-an", "-c:v", "libx264", "-preset", "ultrafast",
                        "-crf", "20", seg]
                r = subprocess.run(cmd, capture_output=True, text=True,
                                   env=ENV, timeout=300)
                if r.returncode == 0 and os.path.exists(seg) \
                        and os.path.getsize(seg) > 10000:
                    ok = True
                    break
                print("retry", i, outer["name"], middle["name"],
                      flush=True)
            if not ok:
                raise SystemExit("segment failed: %s / %s"
                                 % (outer["name"], middle["name"]))
        else:
            clip = picks[i]
            dur = clip["dur"]
            offsets = [clip_offset(clip, cut, rng)]
            if dur > cut + 4:
                offsets += [dur / 2, 10.0, 2.0]
            ok = False
            for off in offsets:
                cmd = [FF, "-y", "-v", "error"]
                cmd += input_args(clip, cut, off)
                cmd += ["-vf", ("scale=1280:720:"
                                "force_original_aspect_ratio=increase,"
                                "crop=1280:720,fps=30,setsar=1"),
                        "-an", "-c:v", "libx264", "-preset", "ultrafast",
                        "-crf", "20", seg]
                r = subprocess.run(cmd, capture_output=True, text=True,
                                   env=ENV, timeout=180)
                if r.returncode == 0 and os.path.getsize(seg) > 10000:
                    ok = True
                    break
                print("retry", i, clip["name"], "offset", round(off, 1),
                      flush=True)
            if not ok:
                raise SystemExit("segment failed: %s" % clip["name"])
        seg_paths.append(seg)
        if i % 10 == 0:
            print("segment", i, "/", count, flush=True)

    list_path = os.path.join(WORK, "list.txt")
    with open(list_path, "w") as f:
        for seg in seg_paths:
            f.write("file '%s'\n" % os.path.basename(seg))

    phases = [(0.02, "ROUND ONE"), (0.25, "THE BUILD"),
              (0.50, "NO BREAKS"), (0.72, "FULL SPEED"),
              (0.90, "THE FINISH")]
    draws = []
    for frac, text in phases:
        start = total * frac
        draws.append(
            "drawtext=fontfile=%s:text='%s':x=(w-text_w)/2:y=(h-text_h)/2:"
            "fontsize=84:fontcolor=white:borderw=4:bordercolor=black:"
            "enable='between(t,%.1f,%.1f)'"
            % (FONT, text, start, start + 6))
    prefix = "pmv-triplev-" if layout == "triple-v" else "pmv-triple-" if layout == "triple" else "pmv-"
    out_name = prefix + datetime.now().strftime("%Y%m%d-%H%M") + ".mp4"
    out_path = os.path.join(OUT_DIR, out_name)
    run([FF, "-y", "-v", "error",
         "-f", "concat", "-safe", "0", "-i", list_path,
         "-i", track_src,
         "-map", "0:v", "-map", "1:a",
         "-vf", ",".join(draws),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
         "-c:a", "aac", "-b:a", "192k", "-shortest", out_path],
        timeout=1800)
    print("OUTPUT", out_name, os.path.getsize(out_path),
          round(duration(out_path), 1), flush=True)
    json.dump({"output": out_name, "bpm": bpm, "cut": cut,
               "segments": count,
               "picks": [p["name"] for p in picks]},
              open(os.path.join(WORK, "manifest.json"), "w"))


if __name__ == "__main__":
    main()
