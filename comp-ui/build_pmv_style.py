#!/usr/bin/env python3
"""Throat-Goat-style PMV prototype.

Variable beat cuts (8/4/2 beats by phase), thermal flash frames at
cuts, drifting bokeh overlay, pink/purple grade, rotating segment
effects (circular mask, RGB split, zoom punch, lip stickers), one
act family (oral/deepthroat) with facial/cumshot finish.
"""
import os
import random
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, "/tmp")
import build_pmv as base

FF, FP, FONT, ENV, POOL, OUT_DIR = (base.FF, base.FP, base.FONT,
                                    base.ENV, base.POOL, base.OUT_DIR)
WORK = "/tmp/pmv-style-build"
GRADE = ("eq=saturation=1.3:contrast=1.06:brightness=0.02,"
         "colorbalance=rs=0.12:gs=-0.05:bs=0.18:rm=0.08:bm=0.12")


def _write_png(path, w, h, pixels):
    """Minimal RGBA PNG writer (no PIL on Debian)."""
    import struct
    import zlib
    raw = b"".join(b"\x00" + bytes(pixels[y * w * 4:(y + 1) * w * 4])
                   for y in range(h))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def _ellipse(px, w, h, cx, cy, rx, ry, rgba, soft=False):
    x0, x1 = max(0, int(cx - rx)), min(w - 1, int(cx + rx))
    y0, y1 = max(0, int(cy - ry)), min(h - 1, int(cy + ry))
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            d = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
            if d > 1:
                continue
            a = rgba[3] * (1 - d) if soft else rgba[3]
            i = (y * w + x) * 4
            old_a = px[i + 3] / 255.0
            new_a = a / 255.0
            out_a = new_a + old_a * (1 - new_a)
            if out_a <= 0:
                continue
            for ch in range(3):
                px[i + ch] = int((rgba[ch] * new_a
                                  + px[i + ch] * old_a * (1 - new_a))
                                 / out_a)
            px[i + 3] = int(out_a * 255)


def make_overlays():
    """Bokeh sheet + lip stickers as transparent PNGs."""
    rng = random.Random(7)
    w, h = 1600, 900
    px = bytearray(w * h * 4)
    for _ in range(90):
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        r = rng.uniform(10, 60)
        col = rng.choice([(255, 120, 200), (170, 120, 255),
                          (120, 200, 255), (255, 200, 230)])
        _ellipse(px, w, h, x, y, r, r,
                 col + (rng.randint(40, 110),), soft=True)
    _write_png(os.path.join(WORK, "bokeh.png"), w, h, px)

    w, h = 1280, 720
    px = bytearray(w * h * 4)
    for cx in (110, 1170):
        cy = 640
        _ellipse(px, w, h, cx, cy, 85, 38, (235, 30, 90, 235))
        _ellipse(px, w, h, cx, cy, 60, 22, (255, 90, 140, 235))
        _ellipse(px, w, h, cx - 15, cy - 18, 28, 9,
                 (255, 220, 235, 170), soft=True)
        for x in range(cx - 80, cx + 81):
            for y in range(cy - 3, cy + 4):
                i = (y * w + x) * 4
                px[i:i + 4] = bytes([120, 0, 40, 255])
    _write_png(os.path.join(WORK, "lips.png"), w, h, px)


def pick_pool(family):
    db = sqlite3.connect("/home/phishy/comp-ui/pool.db")
    rows = db.execute(
        "SELECT name, duration, acts, intensity FROM pool_index "
        "WHERE kind IN ('clip','gif')").fetchall()
    oral, finish = [], []
    for name, dur, acts, inten in rows:
        act_list = [a for a in (acts or "").split(",") if a]
        if "portrait" in act_list or "other" in act_list:
            continue
        if not os.path.isfile(os.path.join(POOL, name)):
            continue
        c = {"name": name, "dur": dur or 0, "acts": act_list,
             "intensity": inten or 3}
        if family & set(act_list):
            oral.append(c)
        if base.FINISH & set(act_list):
            finish.append(c)
    return oral, finish


def segment_plan(total, beat, rng):
    """(start, dur_beats) list: holds early, bursts late."""
    plan, t = [], 0.0
    while t < total - 2 * beat:
        frac = t / total
        if frac < 0.15:
            beats = rng.choice([8, 8, 4])
        elif frac < 0.55:
            beats = rng.choice([4, 4, 4, 8, 2])
        elif frac < 0.85:
            beats = rng.choice([4, 2, 2, 4])
        else:
            beats = rng.choice([2, 4, 2])
        dur = beats * beat
        if t + dur > total:
            dur = total - t
        plan.append((t, dur))
        t += dur
    return plan


def build_segment(i, clip, dur, offset, effect, flash, rng):
    seg = os.path.join(WORK, "seg%03d.mp4" % i)
    src = os.path.join(POOL, clip["name"])
    inputs = []
    if clip["dur"] and clip["dur"] < dur - 0.05:
        inputs += ["-stream_loop", "-1"]
    inputs += ["-ss", "%.2f" % offset, "-t", "%.3f" % dur, "-i", src]
    inputs += ["-loop", "1", "-t", "%.3f" % dur, "-i",
               os.path.join(WORK, "bokeh.png")]
    inputs += ["-loop", "1", "-t", "%.3f" % dur, "-i",
               os.path.join(WORK, "lips.png")]
    base_vf = ("scale=1280:720:force_original_aspect_ratio=increase,"
               "crop=1280:720,fps=30,setsar=1," + GRADE)
    if effect == "circle":
        fc = ("[0:v]%s,split=2[bg][fg];"
              "[bg]gblur=sigma=28,eq=brightness=-0.12[bgb];"
              "[fg]format=rgba,geq=lum='lum(X,Y)':cb='cb(X,Y)':"
              "cr='cr(X,Y)':a='if(lte(pow(X-640,2)+pow(Y-360,2),"
              "pow(330,2)),255,0)'[fgc];"
              "[bgb][fgc]overlay=0:0[v0]" % base_vf)
    elif effect == "rgb":
        fc = "[0:v]%s,rgbashift=rh=7:bh=-7[v0]" % base_vf
    elif effect == "zoom":
        fc = ("[0:v]scale=1536:864:force_original_aspect_ratio=increase,"
              "crop=1280:720:x='(in_w-out_w)/2+40*sin(t*2.2)':"
              "y='(in_h-out_h)/2+24*cos(t*1.7)',fps=30,setsar=1,%s[v0]"
              % GRADE)
    else:
        fc = "[0:v]%s[v0]" % base_vf
    # bokeh drift + optional lips
    fc += (";[1:v]scale=1600:900,format=rgba[bk];"
           "[v0][bk]overlay=x='-160+60*sin(t*0.35+%d)':"
           "y='-90+40*cos(t*0.27+%d)'[v1]" % (i, i))
    if effect == "lips":
        fc += ";[v1][2:v]overlay=0:0[v2]"
        last = "v2"
    else:
        last = "v1"
    if flash:
        # first 0.1s thermal false-colour, then normal
        fc += (";[%s]split=2[fa][fb];"
               "[fa]trim=end=0.1,setpts=PTS-STARTPTS,"
               "pseudocolor=preset=turbo,eq=saturation=2.2[flash];"
               "[fb]trim=start=0.1,setpts=PTS-STARTPTS[rest];"
               "[flash][rest]concat=n=2:v=1:a=0[vout]" % last)
    else:
        fc += ";[%s]null[vout]" % last
    cmd = [FF, "-y", "-v", "error"] + inputs + [
        "-filter_complex", fc, "-map", "[vout]", "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-r", "30", "-t", "%.3f" % dur, seg]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       env=ENV, timeout=600)
    if r.returncode != 0:
        print("seg fail", i, clip["name"], effect,
              r.stderr[-300:], flush=True)
        return None
    return seg


def main():
    track_src = sys.argv[1]
    family_name = sys.argv[2] if len(sys.argv) > 2 else "oral"
    families = {
        "oral": {"oral", "deepthroat"},
        "gloryhole": {"gloryhole"},
        "titfuck": {"titfuck"},
        "tease": {"tease", "solo"},
        "fucking": {"fucking"},
        "hotwife": {"hotwife", "blindfold"},
        "edging": {"edging", "handjob"},
        "new": {"anal", "lesbian", "solo", "squirt", "rimming"},
        "gangbang": {"gangbang", "rough", "public"},
    }
    family = families.get(family_name, {family_name})
    rng = random.Random(20261214 + len(family_name))
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    make_overlays()
    total = base.duration(track_src)
    wav = os.path.join(WORK, "track.wav")
    base.run([FF, "-y", "-v", "error", "-i", track_src, "-vn",
              "-ac", "1", "-ar", "22050", wav])
    bpm = base.estimate_bpm(wav)
    beat = 60.0 / bpm
    plan = segment_plan(total, beat, rng)
    print("track %.1fs bpm %.1f segments %d" % (total, bpm, len(plan)),
          flush=True)
    oral, finish = pick_pool(family)
    print(family_name, "pool", len(oral), "finish pool", len(finish), flush=True)
    effects = ["plain", "plain", "circle", "rgb", "zoom", "lips",
               "plain", "zoom"]
    used, seg_paths = {}, []
    for i, (start, dur) in enumerate(plan):
        frac = start / total
        pool = finish if frac > 0.88 else oral
        clip = min(pool, key=lambda c: used.get(c["name"], 0) * 2
                   + rng.random())
        effect = effects[i % len(effects)] if i else "plain"
        flash = i > 0 and rng.random() < 0.55
        seg = None
        for attempt in range(6):
            used[clip["name"]] = used.get(clip["name"], 0) + 1
            offset = base.clip_offset(clip, dur, rng)
            seg = build_segment(i, clip, dur, offset, effect, flash, rng)
            if seg is None:
                seg = build_segment(i, clip, dur, offset, "plain",
                                    False, rng)
            if seg is not None:
                break
            # corrupt/unreadable clip: ban it and pick another
            used[clip["name"]] = 999
            clip = min(pool, key=lambda c: used.get(c["name"], 0) * 2
                       + rng.random())
        if seg is None:
            raise RuntimeError("segment %d failed after retries" % i)
        seg_paths.append(seg)
        if i % 15 == 0:
            print("segment", i, "/", len(plan), clip["name"], effect,
                  "flash" if flash else "", flush=True)
    list_path = os.path.join(WORK, "list.txt")
    with open(list_path, "w") as f:
        for s in seg_paths:
            f.write("file '%s'\n" % s)
    joined = os.path.join(WORK, "joined.mp4")
    base.run([FF, "-y", "-v", "error", "-f", "concat", "-safe", "0",
              "-i", list_path, "-c", "copy", joined])
    # phase captions
    phases = [(0.0, "ROUND ONE"), (0.25, "THE BUILD"),
              (0.5, "NO BREAKS"), (0.72, "FULL SPEED"),
              (0.88, "THE FINISH")]
    draws = []
    for j, (frac, text) in enumerate(phases):
        t0 = frac * total
        t1 = t0 + 6
        draws.append(
            "drawtext=fontfile=%s:text='%s':fontsize=72:fontcolor=white:"
            "borderw=4:bordercolor=black:x=(w-text_w)/2:y=h-150:"
            "enable='between(t,%.2f,%.2f)'" % (FONT, text, t0, t1))
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out_name = "pmv-style-%s-%s.mp4" % (family_name, stamp)
    out_path = os.path.join(OUT_DIR, out_name)
    base.run([FF, "-y", "-v", "error", "-i", joined, "-i", track_src,
              "-filter:v", ",".join(draws),
              "-map", "0:v", "-map", "1:a", "-c:v", "libx264",
              "-preset", "veryfast", "-crf", "20",
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
              "-shortest", out_path])
    print("OUTPUT", out_name, os.path.getsize(out_path),
          round(base.duration(out_path), 1), flush=True)


if __name__ == "__main__":
    main()
