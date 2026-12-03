#!/usr/bin/env python3
"""build_comp.py -- build your own comps on Debian.

No usage spent on me: you swap the clips and images yourself and run it.

THE IDEA: 15-SECOND CHUNKS
  Everything is built out of fixed 15-second chunks (change it with
  --chunk). You never type a duration -- you just say how many chunks
  of each layout you want. A 15s chunk lines up with the 15s GIF loops
  and keeps every layout on the same grid, so cuts land cleanly.

TWO WAYS TO BUILD
  1. Synced climax (the original): a 2-panel buildup, then it switches
     to 3-panel at the climax, flashing a still in the center as each
     side cums. Use --left/--right/--climax/--centers.
  2. Timeline spec (the flexible one): you list the chunks in order in
     a text file, one layout per line, with an optional repeat count.
     No buildup, no climax required -- arrange them however you like.
     Use --spec.

WHERE IT LOOKS (bare filenames -- just the name, no folders)
  A bare filename is looked up in this order, first hit wins:
    1. the folder you're in right now
    2. next to the spec file (timeline mode)
    3. the usual folder for that kind of file:
       clips -> /home/phishy/tng-vialle/
       images -> /home/phishy/comp-inputs/
    4. the other folder (so a clip sitting in comp-inputs, or an
       image sitting in tng-vialle, still works)
  So you can keep your files wherever you like -- next to the spec,
  in the usual folders, or pass a full path. Output goes to
  /home/phishy/tng-vialle/ unless you give a full path.
  Override the usual folders with --clips-dir / --images-dir.

IMAGES AND VIDEOS ARE INTERCHANGEABLE
  It doesn't care if a file is a still image or a video:
    - an image in a video slot (single/double/double-h/quad, or a
      triple's side) just holds still for the whole chunk
    - a video in an image slot (a triple/corners center, or
      --centers) has one frame pulled out of it (2s in) and that
      frame is the still
  So you can drop a photo into a quad, or use a clip as a center.

LAYOUTS (timeline spec, one chunk per line)
  single <clip>                  one clip, full screen
  double <left> <right>          two clips side by side
  double-h <top> <bottom>        two clips stacked top/bottom
  triple <side> <center-img>     video mirrored left+right, still in middle
  quad <tl> <tr> <bl> <br>       four clips, two rows of two
  corners <video> <img>          full video, same still in all 4 corners
  Add xN at the end of a line to repeat that chunk N times.
  Lines starting with # are comments. Blank lines are ignored.

EXAMPLE SPEC FILE (timeline.txt)
  # 3 chunks of doubles (45s), a quad, then triples with a pic each
  double sports-bra-titfuck-cumshot.mp4 titfuck-cumshots-perfect.mp4 x3
  quad cum2-gianna-cum-tits.mp4 cum2-nickey-cum-tits.mp4 cum2-huge-cumshot.mp4 cum2-pb-cumshots.mp4
  triple sports-bra-cumshot-gif.mp4 comp-butterfly-load.jpg
  triple cum2-nickey-cum-tits.mp4 comp-tablet-load.jpg
  triple cum2-huge-cumshot.mp4 comp-butterfly-load.jpg
  single titfuck-cumshots-perfect.mp4

  Build it with:
    python3 build_comp.py --spec timeline.txt --output my-comp.mp4

  That spec is 3+1+1+1+1+1 = 8 chunks x 15s = 120s total.

SYNCED CLIMAX (the shortcut, same as before)
  python3 build_comp.py \
    --left sports-bra-titfuck-cumshot.mp4 \
    --right titfuck-cumshots-perfect.mp4 \
    --climax sports-bra-cumshot-gif.mp4 cum2-nickey-cum-tits.mp4 cum2-huge-cumshot.mp4 \
    --centers comp-butterfly-load.jpg comp-tablet-load.jpg \
    --output my-comp.mp4
  Default: 6 buildup chunks (90s) + one triple per climax clip.
  Use --doubles N to change the buildup length in chunks.
  The number of center images used equals the number of climax clips
  (one per triple chunk). To use more pictures, add more climax clips
  -- or use a timeline spec, where every triple line names its own pic.

GIF AS A CLIMAX CLIP
  A GIF has no audio, so convert it first. This makes a 15-second mp4
  out of the GIF (it loops) with audio taken from another clip:
    python3 build_comp.py gif --gif my-loop.gif --audio some-clip.mp4 --out my-gif-clip.mp4
  Then use that mp4 as a --climax clip or in a triple/quad line.
  A 15s GIF loop's load lands ~7s in, so put it first to hit a switch.

TIPS
  - Buildup clips: pick ones that DON'T cum in the first 90s, or the
    sync is spoiled. The synced-climax windows run 0,15,30...s in order.
  - Climax clips: each one starts at 0s, so its load lands a few
    seconds into its chunk. Short money-shot clips (7-10s) work best;
    if one is shorter than the chunk it loops to fill it.
  - Center images: upright portrait works best. If one is sideways,
    pass --rotate <part-of-its-name> and it gets turned upright first.
    The script crops each still to the panel shape, so nothing squishes.
  - The segments workdir is deleted automatically after a good build,
    so Jellyfin doesn't index it. Use --keep-segments to keep it.
  - After the build, trigger a Jellyfin scan (or wait -- the realtime
    monitor usually picks it up). If a new file never shows up,
    restart Jellyfin and scan again:
      systemctl --user restart jellyfin
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime

DEFAULT_CHUNK = 15  # seconds per chunk

CLIPS_DIR = "/home/phishy/tng-vialle"
IMAGES_DIR = "/home/phishy/comp-inputs"
JF_FFMPEG_DIR = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

# layout -> (number of clip args, number of image args)
LAYOUTS = {
    "single": (1, 0),
    "double": (2, 0),
    "double-h": (2, 0),
    "triple": (1, 1),
    "quad": (4, 0),
    "corners": (1, 1),
}


# --- ffmpeg setup: use the system one if present, else Jellyfin's ---
def _setup_ffmpeg():
    ff = shutil.which("ffmpeg")
    fp = shutil.which("ffprobe")
    if ff and fp:
        return ff, fp
    jf_ff = os.path.join(JF_FFMPEG_DIR, "ffmpeg")
    jf_fp = os.path.join(JF_FFMPEG_DIR, "ffprobe")
    if os.path.isfile(jf_ff) and os.path.isfile(jf_fp):
        os.environ["LD_LIBRARY_PATH"] = os.path.join(JF_FFMPEG_DIR, "lib")
        return jf_ff, jf_fp
    return "ffmpeg", "ffprobe"


FFMPEG, FFPROBE = _setup_ffmpeg()


def resolve(name, folder, spec_dir=None, other_folder=None):
    """Find a bare filename. Checks in order:
    1. the name as given (full/relative path, or a file in the cwd)
    2. next to the spec file (spec mode)
    3. the usual folder for this kind of file (clips or images)
    4. the other folder (so a clip in comp-inputs, or an image in
       tng-vialle, still works)
    Returns the first path that exists. If none exists, returns the
    usual-folder path so the error message shows where it looked."""
    if os.path.sep in name:
        return name
    if os.path.isfile(name):
        return name
    candidates = []
    if spec_dir:
        candidates.append(os.path.join(spec_dir, name))
    candidates.append(os.path.join(folder, name))
    if other_folder:
        candidates.append(os.path.join(other_folder, name))
    for c in candidates:
        if os.path.isfile(c):
            return c
    return candidates[1] if len(candidates) > 1 else candidates[0]


def ffprobe(path, entries):
    cmd = [FFPROBE, "-v", "error", "-show_entries", entries,
           "-of", "csv=p=0", path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def probe_video(path):
    """Return (duration, width, height, has_audio) or None if unreadable."""
    out = ffprobe(path, "format=duration")
    if not out:
        return None
    try:
        dur = float(out.split(",")[0])
    except ValueError:
        return None
    dims = ffprobe(path, "stream=width,height")
    w = h = 0
    if dims:
        parts = dims.split(",")
        try:
            w, h = int(parts[0]), int(parts[1])
        except (ValueError, IndexError):
            pass
    audio = ffprobe(path, "stream=codec_type")
    has_audio = "audio" in audio
    return dur, w, h, has_audio


def is_image(path):
    if os.path.splitext(path)[1].lower() in IMAGE_EXTS:
        return True
    return probe_video(path) is None and os.path.isfile(path)


def warn(msg):
    print(f"WARNING: {msg}", file=sys.stderr, flush=True)


def run(cmd, label):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"FAIL {label}\n{r.stderr[-2000:]}", file=sys.stderr, flush=True)
        sys.exit(1)
    print(f"ok {label}", flush=True)


class Clip:
    def __init__(self, path, transpose):
        self.path = path
        self.name = os.path.basename(path)
        self.transpose = any(s in self.name for s in transpose)
        if os.path.splitext(path)[1].lower() in IMAGE_EXTS:
            # A still image in a video slot: it fills the whole chunk
            # as a frozen frame. No audio, no stepping through it.
            self.is_image = True
            dims = ffprobe(path, "stream=width,height")
            self.w = self.h = 0
            if dims:
                parts = dims.split(",")
                try:
                    self.w, self.h = int(parts[0]), int(parts[1])
                except (ValueError, IndexError):
                    pass
            self.dur = float("inf")
            self.has_audio = False
            self.cursor = 0.0
            return
        self.is_image = False
        info = probe_video(path)
        if info is None:
            raise ValueError(f"unreadable: {path}")
        self.dur, self.w, self.h, self.has_audio = info
        self.cursor = 0.0

    def next_start(self, chunk):
        """Step the window through the clip; wrap when near the end.
        A still image has no window to step."""
        if self.is_image:
            return 0.0
        if self.dur <= chunk:
            return 0.0
        start = self.cursor
        # Step a little past one chunk so windows never repeat a timestamp.
        self.cursor += chunk + 3.0
        if self.cursor > self.dur - chunk:
            self.cursor = 0.0
        return start

    def input_args(self, start, chunk):
        """-ss/-t input args; loop the clip if it's shorter than the chunk.
        A still image is looped for the whole chunk."""
        if self.is_image:
            return ["-loop", "1", "-framerate", "30",
                    "-t", str(chunk), "-i", self.path]
        args = []
        if self.dur < chunk:
            args += ["-stream_loop", "-1"]
        args += ["-ss", str(start), "-t", str(chunk), "-i", self.path]
        return args


def panel_filter(clip, w, h, yoff_top=False):
    parts = []
    if clip.transpose:
        parts.append("transpose=2")
    y = "0" if yoff_top else "(ih-oh)/2"
    parts.append(
        f"scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h}:(iw-ow)/2:{y},fps=30,format=yuv420p,settb=AVTB"
    )
    return ",".join(parts)


def image_center_filter(chunk, rotate=False):
    rot = "transpose=1," if rotate else ""
    frames = int(chunk * 30)
    return (
        f"{rot}scale=856:1440:force_original_aspect_ratio=increase,"
        "zoompan=z='min(zoom+0.0012,1.35)':x='iw/2-(iw/zoom/2)':"
        f"y='ih/2-(ih/zoom/2)':d={frames}:s=428x720:fps=30,"
        "format=yuv420p,settb=AVTB"
    )


def audio_filter(clip, chunk):
    if clip.has_audio:
        return (f"[0:a]aresample=48000,atrim=0:{chunk},"
                f"asetpts=PTS-STARTPTS[aout]")
    return ("anullsrc=r=48000:cl=stereo,atrim=0:%d,"
            "asetpts=PTS-STARTPTS[aout]" % chunk)


def build_unit(out_dir, n, layout, clips, center, chunk, transpose,
               rotate_center=False):
    """Render one chunk of `chunk` seconds. `clips` is a list of Clip
    objects in layout order; `center` is an image path (triple/corners)
    or None."""
    out = os.path.join(out_dir, f"seg_{n:02d}.mp4")
    starts = [c.next_start(chunk) for c in clips]
    top = "notable" in clips[0].name.lower()
    d = chunk

    if layout == "single":
        c = clips[0]
        fc = (f"[0:v]{panel_filter(c, 1280, 720, yoff_top=top)}[vout];"
              f"{audio_filter(c, d)}")
        inputs = c.input_args(starts[0], d)

    elif layout == "double":
        l, r_ = clips
        fc = (
            f"[0:v]{panel_filter(l, 640, 720, yoff_top=top)}[l];"
            f"[1:v]{panel_filter(r_, 640, 720)}[r];"
            f"[l][r]hstack=inputs=2[vout];{audio_filter(l, d)}")
        inputs = (l.input_args(starts[0], d) +
                  r_.input_args(starts[1], d))

    elif layout == "double-h":
        t, b = clips
        fc = (
            f"[0:v]{panel_filter(t, 1280, 360, yoff_top=top)}[t];"
            f"[1:v]{panel_filter(b, 1280, 360)}[b];"
            f"[t][b]vstack=inputs=2[vout];{audio_filter(t, d)}")
        inputs = (t.input_args(starts[0], d) +
                  b.input_args(starts[1], d))

    elif layout == "triple":
        side = clips[0]
        fc = (
            f"[0:v]{panel_filter(side, 426, 720, yoff_top=top)}[l];"
            f"[1:v]{image_center_filter(d, rotate_center)}[m];"
            f"[0:v]{panel_filter(side, 426, 720, yoff_top=top)},hflip[r];"
            f"[l][m][r]hstack=inputs=3[vout];{audio_filter(side, d)}")
        inputs = (side.input_args(starts[0], d) +
                  ["-loop", "1", "-framerate", "30", "-t", str(d),
                   "-i", center])

    elif layout == "quad":
        tl, tr, bl, br = clips
        fc = (
            f"[0:v]{panel_filter(tl, 640, 360, yoff_top=top)}[tl];"
            f"[1:v]{panel_filter(tr, 640, 360)}[tr];"
            f"[2:v]{panel_filter(bl, 640, 360)}[bl];"
            f"[3:v]{panel_filter(br, 640, 360)}[br];"
            f"[tl][tr]hstack=inputs=2[top];"
            f"[bl][br]hstack=inputs=2[bot];"
            f"[top][bot]vstack=inputs=2[vout];{audio_filter(tl, d)}")
        inputs = []
        for c, s in zip(clips, starts):
            inputs += c.input_args(s, d)

    elif layout == "corners":
        v = clips[0]
        # Full video with the still small in all four corners.
        fc = (
            f"[0:v]{panel_filter(v, 1280, 720, yoff_top=top)}[base];"
            f"[1:v]scale=240:135:force_original_aspect_ratio=increase,"
            f"crop=240:135:(iw-ow)/2:(ih-oh)/2,format=yuv420p[img];"
            f"[base][img]overlay=10:10[t1];"
            f"[t1][img]overlay=W-w-10:10[t2];"
            f"[t2][img]overlay=10:H-h-10[t3];"
            f"[t3][img]overlay=W-w-10:H-h-10,format=yuv420p[vout];"
            f"{audio_filter(v, d)}")
        inputs = (v.input_args(starts[0], d) +
                  ["-loop", "1", "-framerate", "30", "-t", str(d),
                   "-i", center])

    else:
        raise ValueError(f"unknown layout: {layout}")

    cmd = ([FFMPEG, "-y", "-v", "error"] + inputs +
           ["-filter_complex", fc,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-crf", "20", "-preset", "medium",
            "-c:a", "aac", "-b:a", "128k", "-t", str(d), out])
    run(cmd, f"chunk {n:02d} {layout} {d:g}s")


def parse_spec(path, transpose, chunk):
    """Parse a timeline spec file into a list of chunk dicts.
    Each line is one chunk; a trailing xN repeats it N times."""
    units = []
    with open(path) as f:
        for lineno, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            layout = parts[0].lower()
            if layout not in LAYOUTS:
                print(f"ERROR spec line {lineno}: unknown layout "
                      f"'{layout}' (use: {', '.join(sorted(LAYOUTS))})",
                      file=sys.stderr)
                sys.exit(1)
            n_clips, n_imgs = LAYOUTS[layout]
            args = parts[1:]
            # Optional trailing repeat count: xN
            repeat = 1
            if args and re.fullmatch(r"x\d+", args[-1]):
                repeat = int(args[-1][1:])
                args = args[:-1]
            if len(args) != n_clips + n_imgs:
                print(f"ERROR spec line {lineno}: '{layout}' needs "
                      f"{n_clips} clip(s) and {n_imgs} image(s), "
                      f"got {len(args)}: {line}", file=sys.stderr)
                sys.exit(1)
            clip_paths = [resolve(a, CLIPS_DIR,
                                  spec_dir=os.path.dirname(
                                      os.path.abspath(path)),
                                  other_folder=IMAGES_DIR)
                          for a in args[:n_clips]]
            img_paths = [resolve(a, IMAGES_DIR,
                                 spec_dir=os.path.dirname(
                                     os.path.abspath(path)),
                                 other_folder=CLIPS_DIR)
                         for a in args[n_clips:]]
            clips = []
            for p in clip_paths:
                try:
                    clips.append(Clip(p, transpose))
                except ValueError as e:
                    print(f"ERROR spec line {lineno}: {e}",
                          file=sys.stderr)
                    sys.exit(1)
            center = None
            if img_paths:
                center = img_paths[0]
                # A center can be a still image, or a video (one frame
                # is pulled out of it in build_timeline).
                if not (os.path.isfile(center)
                        and (is_image(center)
                             or probe_video(center) is not None)):
                    print(f"ERROR spec line {lineno}: not an image or "
                          f"video: {center}", file=sys.stderr)
                    sys.exit(1)
            for _ in range(repeat):
                units.append({"layout": layout, "clips": clips,
                              "center": center, "dur": chunk,
                              "line": lineno})
    if not units:
        print("ERROR: spec file has no chunks", file=sys.stderr)
        sys.exit(1)
    return units


def extract_frame(video_path, out_path, t=2.0):
    """Grab one still frame out of a video (for use as a center image)."""
    run([FFMPEG, "-y", "-v", "error", "-ss", str(t), "-i", video_path,
         "-frames:v", "1", "-q:v", "3", out_path],
        f"frame <- {os.path.basename(video_path)}")


def build_timeline(out_abs, workdir, units, args):
    os.makedirs(workdir, exist_ok=True)
    # A video in a center slot: pull one frame out of it and use that
    # as the still. One frame per source video, reused by every chunk
    # that names it. The frame file keeps the source's stem so that
    # --rotate SUBSTR still matches the original filename.
    frame_cache = {}
    for u in units:
        c = u.get("center")
        if c and not is_image(c):
            if c not in frame_cache:
                stem = os.path.splitext(os.path.basename(c))[0]
                frame = os.path.join(workdir, f"frame_{stem}.jpg")
                # Frame from a couple of seconds in; fall back to 0
                # if the clip is very short.
                info = probe_video(c)
                t = 2.0
                if info and info[0] < 3.0:
                    t = 0.0
                extract_frame(c, frame, t)
                frame_cache[c] = frame
            u["center"] = frame_cache[c]
    total = 0.0
    for n, u in enumerate(units, 1):
        rotate = False
        if u["center"]:
            rotate = any(s in os.path.basename(u["center"])
                         for s in args.rotate)
        build_unit(workdir, n, u["layout"], u["clips"], u["center"],
                   u["dur"], args.transpose, rotate_center=rotate)
        total += u["dur"]
    lst = os.path.join(workdir, "list.txt")
    with open(lst, "w") as f:
        for n in range(1, len(units) + 1):
            f.write(f"file 'seg_{n:02d}.mp4'\n")
    run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0",
         "-i", lst, "-c", "copy", out_abs], f"concat -> {out_abs}")
    print(f"BUILD DONE {out_abs} {os.path.getsize(out_abs)} bytes")
    print(f"length: {total:g}s ({len(units)} chunks)")
    if not args.keep_segments:
        shutil.rmtree(workdir, ignore_errors=True)
        print("segments cleaned up")
    print("Now scan Jellyfin (or wait for the monitor) and it will show up.")


def cmd_gif(args):
    """Convert a GIF into a chunk-length mp4 with audio from another clip."""
    chunk = args.chunk
    gif = resolve(args.gif, IMAGES_DIR, other_folder=CLIPS_DIR)
    audio_src = resolve(args.audio, CLIPS_DIR, other_folder=IMAGES_DIR)
    out = args.out if os.path.sep in args.out else os.path.join(CLIPS_DIR, args.out)
    if not os.path.isfile(gif):
        print(f"ERROR: no such GIF: {gif}", file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(audio_src):
        print(f"ERROR: no such audio source: {audio_src}", file=sys.stderr)
        sys.exit(1)
    info = probe_video(gif)
    print(f"gif: {os.path.basename(gif)}"
          + (f" ({info[0]:.1f}s)" if info else ""))
    cmd = [FFMPEG, "-y", "-v", "error",
           "-i", gif, "-ss", "0", "-t", str(chunk), "-i", audio_src,
           "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-crf", "20", "-preset", "medium",
           "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "128k", "-t", str(chunk), out]
    run(cmd, f"gif -> {os.path.basename(out)}")
    print(f"GIF CLIP DONE {out} {os.path.getsize(out)} bytes")
    print("Use it as a --climax clip or in a triple/quad line. Its load")
    print("lands ~7s in, so put it first to hit right at a switch.")


def cmd_build(args):
    """Synced-climax shortcut: doubles buildup, then one triple per
    climax clip with alternating center stills."""
    chunk = args.chunk
    left = Clip(resolve(args.left, CLIPS_DIR, other_folder=IMAGES_DIR),
                args.transpose)
    right = Clip(resolve(args.right, CLIPS_DIR, other_folder=IMAGES_DIR),
                 args.transpose)
    print(f"left: {left.name} ({left.dur:.1f}s)")
    print(f"right: {right.name} ({right.dur:.1f}s)")
    climax = []
    for p in args.climax:
        c = Clip(resolve(p, CLIPS_DIR, other_folder=IMAGES_DIR),
                 args.transpose)
        climax.append(c)
        print(f"climax: {c.name} ({c.dur:.1f}s)")
    centers = []
    for c in args.centers:
        p = resolve(c, IMAGES_DIR, other_folder=CLIPS_DIR)
        # A center can be a still image, or a video (one frame is
        # pulled out of it in build_timeline).
        if os.path.isfile(p) and (is_image(p)
                                  or probe_video(p) is not None):
            centers.append(p)
        else:
            warn(f"--centers skipping unreadable: {c}")
    if not centers:
        print("ERROR: need at least one center still", file=sys.stderr)
        sys.exit(1)
    print(f"centers: {len(centers)} center(s), alternating per triple")
    print(f"note: {len(climax)} triple chunk(s), so "
          f"{min(len(centers), len(climax))} of {len(centers)} "
          f"center image(s) will be used -- add more climax clips "
          f"(or use --spec) to use the rest")

    out_abs = output_path(args.output)
    workdir = os.path.splitext(out_abs)[0] + "_segments"
    n_doubles = args.doubles
    units = []
    for n in range(1, n_doubles + 1):
        # Sequential chunk windows so the buildup runs with no
        # cumshot before the switch.
        left.cursor = (n - 1) * float(chunk)
        right.cursor = (n - 1) * float(chunk)
        units.append({"layout": "double", "clips": [left, right],
                      "center": None, "dur": chunk, "line": n})
    for ci, c in enumerate(climax):
        units.append({"layout": "triple", "clips": [c],
                      "center": centers[ci % len(centers)],
                      "dur": chunk, "line": n_doubles + ci + 1})
    build_timeline(out_abs, workdir, units, args)


def output_path(name):
    if name:
        out_name = name
    else:
        out_name = "synced-climax-" + datetime.now().strftime("%Y%m%d-%H%M") + ".mp4"
    return (os.path.abspath(out_name) if os.path.sep in out_name
            else os.path.join(CLIPS_DIR, out_name))


def main():
    ap = argparse.ArgumentParser(
        description="Build your own comps out of 15-second chunks. "
                    "Two modes: synced climax "
                    "(--left/--right/--climax/--centers) or a timeline "
                    "spec file (--spec). Run 'build_comp.py gif --help' "
                    "for the GIF converter.")
    sub = ap.add_subparsers(dest="mode")
    sub.add_parser("gif", help="convert a GIF into a chunk-length clip")
    ap.set_defaults(mode="build")
    ap.add_argument("--spec", metavar="FILE",
                    help="timeline spec file: one chunk per line "
                         "(single/double/double-h/triple/quad/corners), "
                         "optional xN at the end repeats the chunk N times")
    ap.add_argument("--chunk", type=float, default=DEFAULT_CHUNK,
                    help="seconds per chunk (default 15)")
    ap.add_argument("--clips-dir", metavar="DIR", default=None,
                    help="folder bare clip filenames are looked up in "
                         "(default: /home/phishy/tng-vialle)")
    ap.add_argument("--images-dir", metavar="DIR", default=None,
                    help="folder bare image filenames are looked up in "
                         "(default: /home/phishy/comp-inputs)")
    ap.add_argument("--left", metavar="PATH",
                    help="synced climax: buildup clip, left panel")
    ap.add_argument("--right", metavar="PATH",
                    help="synced climax: buildup clip, right panel")
    ap.add_argument("--climax", nargs="+", metavar="PATH",
                    help="synced climax: one or more climax clips, "
                         "one per triple chunk")
    ap.add_argument("--centers", nargs="+", metavar="PATH",
                    help="synced climax: images (or videos -- one frame "
                         "is pulled out) for triple centers, alternating")
    ap.add_argument("--doubles", type=int, default=6,
                    help="synced climax: buildup chunks (default 6 = 90s)")
    ap.add_argument("--output", metavar="PATH",
                    help="output file (default: synced-climax-<date>.mp4)")
    ap.add_argument("--transpose", action="append", metavar="SUBSTR",
                    default=[],
                    help="video sources whose filename contains SUBSTR are "
                         "rotated; repeatable")
    ap.add_argument("--rotate", action="append", metavar="SUBSTR",
                    default=[],
                    help="center images whose filename contains SUBSTR are "
                         "rotated 90 deg clockwise first; repeatable")
    ap.add_argument("--keep-segments", action="store_true",
                    help="don't delete the <output>_segments workdir")

    gif_ap = sub.choices.get("gif")
    if gif_ap is not None:
        gif_ap.add_argument("--gif", required=True, metavar="PATH",
                            help="the GIF to convert")
        gif_ap.add_argument("--audio", required=True, metavar="PATH",
                            help="clip to take 10s of audio from")
        gif_ap.add_argument("--out", required=True, metavar="PATH",
                            help="output mp4 (goes to tng-vialle if bare)")
        gif_ap.add_argument("--chunk", type=float, default=DEFAULT_CHUNK,
                            help="seconds of output (default 15)")

    args = ap.parse_args()
    # Let --clips-dir / --images-dir override the usual folders.
    global CLIPS_DIR, IMAGES_DIR
    if getattr(args, "clips_dir", None):
        CLIPS_DIR = args.clips_dir
    if getattr(args, "images_dir", None):
        IMAGES_DIR = args.images_dir
    if args.mode == "gif":
        cmd_gif(args)
        return
    if args.spec:
        units = parse_spec(args.spec, args.transpose, args.chunk)
        out_abs = output_path(args.output)
        workdir = os.path.splitext(out_abs)[0] + "_segments"
        print(f"spec: {len(units)} chunks, "
              f"{sum(u['dur'] for u in units):g}s total")
        build_timeline(out_abs, workdir, units, args)
        return
    for req, name in ((args.left, "--left"), (args.right, "--right"),
                      (args.climax, "--climax"),
                      (args.centers, "--centers")):
        if not req:
            print(f"ERROR: {name} is required for a synced-climax build "
                  f"(or use --spec for a timeline)", file=sys.stderr)
            sys.exit(1)
    cmd_build(args)


if __name__ == "__main__":
    main()
