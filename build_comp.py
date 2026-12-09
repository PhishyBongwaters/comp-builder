#!/usr/bin/env python3
"""build_comp.py -- build your own comps on Debian.

v14 (2026-12-06): a pinned still HOLDS static for the whole comp --
no zoompan, no pin_zoom.mp4 pre-render. (v13 pre-rendered a pinned
still center into a full-duration slow-zoom track; that zoom was
never in the spec and was the bottleneck.)

No usage spent on me: you swap the clips and images yourself and run it.

THE IDEA: 15-SECOND CHUNKS
  Everything is built out of fixed 15-second chunks (change it with
  --chunk). You never type a duration -- you just say how many chunks
  of each layout you want. A 15s chunk lines up with the 15s GIF loops
  and keeps every layout on the same grid, so cuts land cleanly.

THREE WAYS TO BUILD
  1. Synced climax (the original): a 2-panel buildup, then it switches
     to 3-panel at the climax, flashing a still in the center as each
     side cums. Use --left/--right/--climax/--centers.
  2. Timeline spec (the flexible one): you list the chunks in order in
     a text file, one layout per line, with an optional repeat count.
     No buildup, no climax required -- arrange them however you like.
     Use --spec.
  3. Random: point it at folders and it picks random layouts and
     random files for as many chunks as you ask for.
     Use: build_comp.py random --chunks 8

WHERE IT LOOKS (bare filenames -- just the name, no folders)
  A bare filename is looked up in this order, first hit wins:
    1. the folder you're in right now
    2. next to the spec file (timeline mode)
    3. the usual folder for that kind of file:
       clips -> /home/phishy/tng-vialle/
       images -> /home/phishy/random-inputs/
    4. the other folder (so a clip sitting in random-inputs, or an
       image sitting in tng-vialle, still works)
  So you can keep your files wherever you like -- next to the spec,
  in the usual folders, or pass a full path. Output goes to
  /home/phishy/tng-vialle/ unless you give a full path.
  Override the usual folders with --clips-dir / --images-dir.

IMAGES AND VIDEOS ARE INTERCHANGEABLE
  It doesn't care if a file is a still image or a video:
    - an image in a video slot (single/double/double-h/quad, or a
      triple's side) just holds still for the whole chunk
    - in a timeline spec or synced climax, a video in an image slot
      (a triple/corners center, or --centers) has one frame pulled
      out of it (2s in) and that frame is the still
    - in random mode, a video picked for the center PLAYS in the
      middle (or in the corners) -- the roll decides, it could be
      three stills, three videos, or a mix
  So you can drop a still into a quad, or use a clip as a center.

LAYOUTS (timeline spec, one chunk per line)
  single <clip>                  one clip, full screen
  double <left> <right>          two clips side by side
  double-h <top> <bottom>        two clips stacked top/bottom
  triple <side> <center>         video mirrored left+right, center in middle
  quad <tl> <tr> <bl> <br>       four clips, two rows of two
  corners <video> <center>       full video, same center in all 4 corners
  Add xN at the end of a line to repeat that chunk N times.
  Lines starting with # are comments. Blank lines are ignored.

RANDOM (point at folders, it picks everything)
  python3 build_comp.py random --chunks 8
  That builds 8 random chunks (120s) out of the usual folders:
  clips from /home/phishy/tng-vialle/, stills from
  /home/phishy/random-inputs/. Point at other folders with
  --clips-dir / --images-dir. Use --seed N to get the same random
  comp again, and --featured FILE to guarantee one pool file
  (image or video) shows up in a single chunk -- a favored weight
  for that build only, not a permanent pin. The script prints the
  layout it picked for each chunk,
  so you can copy that into a spec file if you want to re-run it.
  The curated short-clip pool lives in /home/phishy/random-inputs/
  -- drop new clips and stills in there and point --clips-dir and
  --images-dir at it to spin a comp out of just that pool.

PINNED PANEL (one layout, one panel pinned for the whole comp)
  python3 build_comp.py random --layout triple --pin my-girl.mp4 \
      --pin-slot center --hold 10 --duration 60
  One layout for the whole comp, one panel pinned, the rest random:
    - --layout picks the panels: single, double, double-h, triple,
      quad, corners (default triple when --pin is given).
    - --pin names one pool file (image or video) that stays in one
      panel for the ENTIRE comp. A video loops for the whole comp;
      a still holds. Names in EXCLUDED_NAMES can never be
      pinned.
    - --pin-slot picks which panel holds the pin: single: only;
      double: left/right; double-h: top/bottom; triple: side/center;
      quad: tl/tr/bl/br; corners: video/center. Defaults: center
      (triple/corners), left (double), top (double-h), tl (quad),
      only (single).
    - --hold is how long each random panel holds before swapping,
      in 5-second steps (5, 10, 15, 20, ...). A random clip longer
      than the hold is trimmed to the hold (from a random offset);
      a clip shorter than the hold plays once, whole, and swaps at
      its end instead of looping to fill the time. Stills hold for
      the hold time. Panels swap independently -- the comp is built
      out of segments between swap times, not fixed 15s chunks.
    - --duration is the total comp length in seconds (default 120).
  --featured and --pin are mutually exclusive (the pin is stronger).
  --chunks is ignored in pinned mode; --duration governs instead.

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
import random
import re
import shutil
import subprocess
import sys
from datetime import datetime

DEFAULT_CHUNK = 15  # seconds per chunk

CLIPS_DIR = "/home/phishy/tng-vialle"
IMAGES_DIR = "/home/phishy/random-inputs"
JF_FFMPEG_DIR = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
# Filenames that never go into a comp, including a random one.
# Empty by default: add bare filenames here to have the randomizer
# skip them and refuse them as a --pin.
EXCLUDED_NAMES = set()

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
    4. the other folder (so a clip in random-inputs, or an image in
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
        # Pinned stills hold static (v14): set True on the pin Clip
        # in cmd_random_pinned; every other still keeps the old
        # slow-zoom center behaviour.
        self.static_hold = False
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
        A still image is looped for the whole chunk. (-stream_loop,
        not -loop, and no -framerate: both are image2-demuxer-only,
        and a GIF uses the gif demuxer, which rejects them. The
        filter chain's fps=30 sets the rate instead.)"""
        if self.is_image:
            return ["-stream_loop", "-1",
                    "-t", str(chunk), "-i", self.path]
        args = []
        # Float dust (a 6.041667s clip in a 6.042s segment) must not
        # trigger a loop -- only loop when meaningfully shorter.
        if self.dur < chunk - 0.05:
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


def static_center_filter(chunk, rotate=False):
    """Same framing as image_center_filter at zoom=1 (full still,
    aspect-filled to the 428x720 center panel), but static -- no
    zoompan. For a pinned still center (v14): the still is fed
    straight into each segment as a looped image input, so there is
    no pre-render and segments start rendering immediately."""
    rot = "transpose=1," if rotate else ""
    return (
        f"{rot}scale=428:720:force_original_aspect_ratio=increase,"
        "crop=428:720:(iw-ow)/2:(ih-oh)/2,fps=30,"
        "format=yuv420p,settb=AVTB"
    )


def audio_filter(clip, chunk):
    if clip.has_audio:
        return (f"[0:a]aresample=48000,atrim=0:{chunk},"
                f"asetpts=PTS-STARTPTS[aout]")
    # Keep the chunk's decimals here. A pinned-mode segment can be
    # shorter than a second, and an integer trim turns that into
    # atrim=0:0: the silence is trimmed to nothing, the aac encoder
    # hits EOF before its first packet and fails with -22 ("Could not
    # open encoder before EOF"), and ffmpeg writes an empty segment.
    return ("anullsrc=r=48000:cl=stereo,atrim=0:%g,"
            "asetpts=PTS-STARTPTS[aout]" % chunk)


def build_unit(out_dir, n, layout, clips, center, chunk, transpose,
               rotate_center=False, starts=None, center_start=None):
    """Render one chunk of `chunk` seconds. `clips` is a list of Clip
    objects in layout order; `center` is a Clip (triple/corners) or
    None. A still center is looped with a slow zoom -- except a
    pinned still (center.static_hold, v14), which holds static.
    A video center plays, cropped to the panel. `starts` (optional) is a list of
    explicit start offsets, one per clip, used by pinned mode where
    segments have variable lengths and panels swap at different
    times; when omitted each clip steps through its own window as
    before. `center_start` is the same for the center."""
    out = os.path.join(out_dir, f"seg_{n:02d}.mp4")
    if starts is None:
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
        if center_start is not None:
            c_start = center_start
        else:
            c_start = center.next_start(d) if center else 0.0
        if center.is_image:
            # Still center: loop it with a slow zoom -- unless it is
            # the pinned still, which HOLDS static (v14). The looped
            # image input is identical either way; only the filter
            # differs, so there is no pre-render and no zoompan.
            center_inputs = (["-loop", "1", "-framerate", "30",
                              "-t", str(d), "-i", center.path])
            if center.static_hold:
                center_fc = (f"[1:v]{static_center_filter(d, rotate_center)}"
                             f"[m];")
            else:
                center_fc = f"[1:v]{image_center_filter(d, rotate_center)}[m];"
        else:
            # Video center: it plays, cropped to the middle panel.
            center_inputs = center.input_args(c_start, d)
            center_fc = (f"[1:v]{panel_filter(center, 428, 720)}[m];")
        fc = (
            f"[0:v]{panel_filter(side, 426, 720, yoff_top=top)}[l];"
            f"{center_fc}"
            f"[0:v]{panel_filter(side, 426, 720, yoff_top=top)},hflip[r];"
            f"[l][m][r]hstack=inputs=3[vout];{audio_filter(side, d)}")
        inputs = side.input_args(starts[0], d) + center_inputs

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
        # Full video with the center small in all four corners.
        # A still center is scaled and overlaid; a video center
        # plays in each corner.
        if center_start is not None:
            c_start = center_start
        else:
            c_start = center.next_start(d) if center else 0.0
        if center.is_image:
            center_inputs = (["-loop", "1", "-framerate", "30",
                              "-t", str(d), "-i", center.path])
            # A still is the same frame every time, so one stream
            # feeds all four overlays fine.
            center_fc = (
                f"[1:v]scale=240:135:force_original_aspect_ratio=increase,"
                f"crop=240:135:(iw-ow)/2:(ih-oh)/2,format=yuv420p[img];")
            quadrants = ""
            overlays = (
                f"[base][img]overlay=10:10[t1];"
                f"[t1][img]overlay=W-w-10:10[t2];"
                f"[t2][img]overlay=10:H-h-10[t3];"
                f"[t3][img]overlay=W-w-10:H-h-10,format=yuv420p[vout];")
        else:
            center_inputs = center.input_args(c_start, d)
            # Split the center into 4 copies, one per overlay. A
            # single stream fed to 4 overlays desyncs -- each
            # overlay pulls frames independently, so only the first
            # corner gets the center and the rest show the base
            # video (or a stale frame).
            center_fc = (f"[1:v]{panel_filter(center, 240, 135)},"
                         f"split=4[img1][img2][img3][img4];")
            # The serial overlay chain re-times the 3rd/4th
            # overlays one frame late (bottom corners lag top by
            # exactly one frame). Overlay each corner onto its own
            # quadrant of the base in parallel instead, then
            # reassemble with xstack.
            quadrants = (
                "[base]split=4[b1][b2][b3][b4];"
                "[b1]crop=640:360:0:0[qtl];"
                "[b2]crop=640:360:640:0[qtr];"
                "[b3]crop=640:360:0:360[qbl];"
                "[b4]crop=640:360:640:360[qbr];")
            overlays = (
                f"[qtl][img1]overlay=10:10[otl];"
                f"[qtr][img2]overlay=390:10[otr];"
                f"[qbl][img3]overlay=10:215[obl];"
                f"[qbr][img4]overlay=390:215[obr];"
                f"[otl][otr][obl][obr]xstack=inputs=4:"
                f"layout=0_0|640_0|0_360|640_360,format=yuv420p[vout];")
        fc = (
            f"[0:v]{panel_filter(v, 1280, 720, yoff_top=top)}[base];"
            f"{center_fc}"
            f"{quadrants}"
            f"{overlays}"
            f"{audio_filter(v, d)}")
        inputs = v.input_args(starts[0], d) + center_inputs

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
    """Grab one still frame out of a video (for use as a center image).
    Forces yuvj420p: a GIF (or other odd source) can hand the mjpeg
    encoder a non-full-range format it rejects. Fails loudly if the
    frame file doesn't appear -- a seek past the end of a short
    clip writes nothing but still exits 0, which used to surface
    later as a missing-file error in the chunk build."""
    run([FFMPEG, "-y", "-v", "error", "-ss", str(t), "-i", video_path,
         "-frames:v", "1", "-pix_fmt", "yuvj420p", "-q:v", "3", out_path],
        f"frame <- {os.path.basename(video_path)}")
    if not os.path.exists(out_path):
        print(f"ERROR: no frame written from {video_path} at {t}s "
              f"(clip may be shorter than the seek)",
              file=sys.stderr)
        sys.exit(1)


def render_image_clip(image_path, out_path, chunk):
    """Render a still image (or GIF) into a chunk-length mp4 on its
    own. Done in isolation -- feeding a looped image straight into a
    multi-input filter graph stalls on timestamp sync (the loop
    resets timestamps and hstack/vstack wait forever). A rendered
    mp4 is a normal video, so the graph stays happy. The scale
    forces even dimensions: libx264/yuv420p rejects odd widths
    (a 257x283 GIF dies with 'width not divisible by 2'). Split by
    type: a JPG/PNG still uses -loop 1 (the image2 demuxer loop);
    -stream_loop on a single still stalls forever (a 425x715 JPG
    burned 7+ min of CPU and wrote 48 bytes). A GIF uses
    -stream_loop, because the gif demuxer rejects -loop 1 and
    -framerate outright."""
    is_gif = os.path.splitext(image_path)[1].lower() == ".gif"
    if is_gif:
        pre = ["-stream_loop", "-1", "-t", str(chunk), "-i", image_path]
    else:
        pre = ["-loop", "1", "-framerate", "30", "-t", str(chunk),
               "-i", image_path]
    run([FFMPEG, "-y", "-v", "error"] + pre +
        ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
         "-c:v", "libx264", "-crf", "20", "-preset", "medium",
         "-pix_fmt", "yuv420p", "-r", "30", "-an", out_path],
        f"img -> {os.path.basename(out_path)}")


def render_loop_track(video_path, total, out_path):
    """Render a video looped to `total` seconds, video + audio.
    For a pinned video panel: it has to play continuously for the
    whole comp, so loop it once up front instead of relying on
    per-segment -stream_loop seeks (a loop restart would jump back
    to the file's start, not to the segment's offset). The result
    is a normal clip of exactly `total` seconds, so each segment
    just seeks to its elapsed time."""
    info = probe_video(video_path)
    has_audio = bool(info and info[3])
    cmd = [FFMPEG, "-y", "-v", "error",
           "-stream_loop", "-1", "-i", video_path, "-map", "0:v"]
    if has_audio:
        cmd += ["-map", "0:a"]
    cmd += ["-c:v", "libx264", "-crf", "20", "-preset", "medium",
            "-pix_fmt", "yuv420p", "-r", "30"]
    if has_audio:
        cmd += ["-c:a", "aac", "-b:a", "128k"]
    cmd += ["-t", str(total), out_path]
    run(cmd, f"pin loop -> {os.path.basename(out_path)}")


def build_timeline(out_abs, workdir, units, args):
    os.makedirs(workdir, exist_ok=True)
    # Normalize every center to a Clip object.
    # A Clip center (random mode) is whatever the roll picked: a
    # still stays a still, a video plays, and a GIF is pre-rendered
    # to a chunk-length mp4 so it plays too (a GIF fed straight
    # into the filter graph stalls, and -loop 1 is rejected by the
    # gif demuxer).
    # A string center (spec/synced mode) keeps the old behavior:
    # a GIF or video center has one frame pulled out and used as
    # the still. The frame file keeps the source's stem so that
    # --rotate SUBSTR still matches the original filename.
    frame_cache = {}
    img_cache = {}
    for u in units:
        c = u.get("center")
        if not c:
            continue
        if isinstance(c, Clip):
            if (c.is_image and
                    os.path.splitext(c.path)[1].lower() == ".gif"):
                key = (c.path, u["dur"])
                if key not in img_cache:
                    stem = os.path.splitext(c.name)[0]
                    rendered = os.path.join(
                        workdir, f"img_{stem}_{int(u['dur'])}s.mp4")
                    render_image_clip(c.path, rendered, u["dur"])
                    img_cache[key] = rendered
                new_clip = Clip(img_cache[key], [])
                new_clip.transpose = c.transpose
                # Keep the pinned-static flag (a pinned GIF center
                # holds static too, v14) and the original name.
                new_clip.static_hold = c.static_hold
                new_clip.name = c.name
                u["center"] = new_clip
                # The rendered clip is exactly this segment long and
                # starts at 0 -- seeking into it with a pinned-mode
                # start offset would run past its end.
                if u.get("center_start") is not None:
                    u["center_start"] = 0.0
            continue
        # String center (spec/synced mode).
        if os.path.splitext(c)[1].lower() == ".gif":
            if c not in frame_cache:
                stem = os.path.splitext(os.path.basename(c))[0]
                frame = os.path.join(workdir, f"frame_{stem}.jpg")
                info = probe_video(c)
                t = 7.0
                if info and info[0] > 0:
                    t = min(7.0, max(0.0, info[0] - 0.1))
                extract_frame(c, frame, t)
                frame_cache[c] = frame
            u["center"] = Clip(frame_cache[c], args.transpose)
        elif not is_image(c):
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
            u["center"] = Clip(frame_cache[c], args.transpose)
        else:
            u["center"] = Clip(c, args.transpose)
    # An image in a video slot: pre-render it to a chunk-length mp4
    # first (see render_image_clip -- a looped image fed straight
    # into the filter graph stalls). One render per image per chunk
    # length, reused by every chunk that names it.
    for u in units:
        for i, c in enumerate(u["clips"]):
            if c.is_image:
                key = (c.path, u["dur"])
                if key not in img_cache:
                    stem = os.path.splitext(c.name)[0]
                    rendered = os.path.join(
                        workdir, f"img_{stem}_{int(u['dur'])}s.mp4")
                    render_image_clip(c.path, rendered, u["dur"])
                    img_cache[key] = rendered
                new_clip = Clip(img_cache[key], [])
                # Keep the original's rotation flag (the rendered
                # filename doesn't carry the --transpose substring).
                new_clip.transpose = c.transpose
                u["clips"][i] = new_clip
                # The rendered clip is exactly this segment long and
                # starts at 0 -- a still is identical at every
                # offset, so any pinned-mode start offset for it is
                # meaningless, and seeking into it would run past
                # its end and kill the segment's video.
                if u.get("starts") is not None:
                    u["starts"][i] = 0.0
    total = 0.0
    for n, u in enumerate(units, 1):
        rotate = False
        if u["center"]:
            rotate = any(s in u["center"].name
                         for s in args.rotate)
        build_unit(workdir, n, u["layout"], u["clips"], u["center"],
                   u["dur"], args.transpose, rotate_center=rotate,
                   starts=u.get("starts"),
                   center_start=u.get("center_start"))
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


def list_files(folder, exts):
    """All files in a folder with one of these extensions, sorted.
    Names listed in EXCLUDED_NAMES are skipped."""
    out = []
    if not os.path.isdir(folder):
        return out
    for name in sorted(os.listdir(folder)):
        if name in EXCLUDED_NAMES:
            continue
        if os.path.splitext(name)[1].lower() in exts:
            out.append(os.path.join(folder, name))
    return out


def pick(pool, n):
    """Pick n different files when the pool is big enough; with
    replacement when it isn't."""
    if len(pool) >= n:
        return random.sample(pool, n)
    return random.choices(pool, k=n)


def cmd_random(args):
    """Point at folders, build a random comp of N chunks."""
    if args.pin:
        cmd_random_pinned(args)
        return
    clips_dir = args.clips_dir or CLIPS_DIR
    images_dir = args.images_dir or IMAGES_DIR
    if args.seed is not None:
        random.seed(args.seed)
    videos = list_files(clips_dir, VIDEO_EXTS)
    # A still image in the clips folder is still usable as a video
    # slot (it holds still for the chunk), so include it too.
    videos += list_files(clips_dir, IMAGE_EXTS)
    images = list_files(images_dir, IMAGE_EXTS)
    # A video in the images folder can be a center (one frame is
    # pulled out of it), so include it too.
    images += list_files(images_dir, VIDEO_EXTS)
    if not videos:
        print(f"ERROR: no video or image files in {clips_dir}",
              file=sys.stderr)
        sys.exit(1)
    # Layouts and how often they show up. Triple/corners need an
    # image for the center, so they drop out if there are no images.
    weights = {"single": 1, "double": 3, "double-h": 1,
               "triple": 3, "quad": 2, "corners": 1}
    layouts = []
    for layout, w in weights.items():
        n_clips, n_imgs = LAYOUTS[layout]
        if n_imgs and not images:
            continue
        if n_clips > len(videos) and len(videos) < 1:
            continue
        layouts += [layout] * w
    chunk = args.chunk
    units = []
    print(f"random: {len(videos)} video(s) from {clips_dir}, "
          f"{len(images)} image(s) from {images_dir}, "
          f"{args.chunks} chunks x {chunk:g}s", flush=True)
    # --featured: one pool file guaranteed to appear in a single
    # randomly-chosen chunk (a favored weight, not a permanent pin).
    feat_path = None
    feat_is_video = False
    feat_idx = None
    if args.featured:
        feat_path = resolve(args.featured, clips_dir,
                            other_folder=images_dir)
        if not os.path.isfile(feat_path):
            print(f"ERROR: featured file not found: {args.featured}",
                  file=sys.stderr)
            sys.exit(1)
        feat_is_video = (os.path.splitext(feat_path)[1].lower()
                         in VIDEO_EXTS)
        feat_idx = random.randrange(args.chunks)
        print(f"  featured: {os.path.basename(feat_path)} "
              f"-> chunk {feat_idx + 1:02d}", flush=True)
    for n in range(1, args.chunks + 1):
        layout = random.choice(layouts)
        n_clips, n_imgs = LAYOUTS[layout]
        clip_paths = pick(videos, n_clips)
        clips = []
        is_feat_chunk = (feat_idx is not None and n - 1 == feat_idx)
        if is_feat_chunk and feat_is_video:
            # Featured video takes the first clip slot, so it is
            # guaranteed on screen in this chunk.
            clip_paths[0] = feat_path
        for p in clip_paths:
            try:
                clips.append(Clip(p, args.transpose))
            except ValueError as e:
                print(f"ERROR random chunk {n}: {e}", file=sys.stderr)
                sys.exit(1)
        center = None
        if n_imgs:
            if is_feat_chunk and not feat_is_video:
                # Featured still is the center of this chunk.
                try:
                    center = Clip(feat_path, args.transpose)
                except ValueError as e:
                    print(f"ERROR random chunk {n}: {e}", file=sys.stderr)
                    sys.exit(1)
            else:
                # The center is whatever the roll picks -- a still, a
                # GIF, or a video. No forcing it to be a still. Pick
                # from the full pool (videos + images), but never the
                # same file as a clip in this chunk -- that's how you
                # get all five panels showing the same girl. If every
                # file is already a clip in this chunk, fall back to
                # the full pool.
                used = {os.path.basename(c.path) for c in clips}
                pool = [p for p in videos + images
                        if os.path.basename(p) not in used]
                pool = sorted(set(pool))
                pick_path = random.choice(pool if pool else videos + images)
                try:
                    center = Clip(pick_path, args.transpose)
                except ValueError as e:
                    print(f"ERROR random chunk {n}: {e}", file=sys.stderr)
                    sys.exit(1)
        elif is_feat_chunk and not feat_is_video:
            # Featured still, but this layout has no center slot --
            # put it in the first clip slot instead (holds still).
            try:
                clips[0] = Clip(feat_path, args.transpose)
            except ValueError as e:
                print(f"ERROR random chunk {n}: {e}", file=sys.stderr)
                sys.exit(1)
        units.append({"layout": layout, "clips": clips,
                      "center": center, "dur": chunk, "line": n})
        names = [os.path.basename(c.path) for c in clips]
        if center:
            names.append(os.path.basename(center.path))
        print(f"  chunk {n:02d} {layout}: {' | '.join(names)}",
              flush=True)
    out_name = args.output
    if not out_name:
        out_name = ("random-" + datetime.now().strftime("%Y%m%d-%H%M")
                    + ".mp4")
    out_abs = (os.path.abspath(out_name) if os.path.sep in out_name
               else os.path.join(clips_dir, out_name))
    workdir = os.path.splitext(out_abs)[0] + "_segments"
    build_timeline(out_abs, workdir, units, args)


# layout -> list of (slot name, kind) in build order. kind "clip"
# is a clips[] entry, kind "center" is the center. Used by pinned
# mode to name the panel the pin sits in.
PIN_SLOTS = {
    "single": [("only", "clip")],
    "double": [("left", "clip"), ("right", "clip")],
    "double-h": [("top", "clip"), ("bottom", "clip")],
    "triple": [("side", "clip"), ("center", "center")],
    "quad": [("tl", "clip"), ("tr", "clip"),
             ("bl", "clip"), ("br", "clip")],
    "corners": [("video", "clip"), ("center", "center")],
}

# Default pin slot per layout, when --pin-slot is not given.
PIN_SLOT_DEFAULTS = {
    "single": "only",
    "double": "left",
    "double-h": "top",
    "triple": "center",
    "quad": "tl",
    "corners": "center",
}


def plan_pinned(layout, pin_idx, pin_clip, pool, hold, duration, rng,
                clip_cache):
    """Plan a pinned comp as a list of segment units.

    `pin_clip` is the Clip for the pinned panel (a loop track for a
    pinned video, or the still itself for a pinned still -- a center
    still holds static, v14 -- in a clip slot or as the center).
    `pool` is the
    list of paths random panels draw from (pin and EXCLUDED_NAMES
    already removed). `clip_cache` maps path -> Clip, so each pool
    file is probed once.

    Each non-pinned slot gets its own schedule of (start, path,
    offset, play): a clip longer than the hold is trimmed to the
    hold from a random offset; a clip shorter than the hold plays
    once, whole, and swaps at its end; a still holds for the hold.
    Segments are the intervals between all swap times, so panels
    swap independently and a segment is never longer than any
    panel's remaining play time -- which is what makes the
    no-looping rule hold: no panel's clip is ever shorter than the
    segment it plays in. Returns the units list (with explicit
    `starts` / `center_start` per segment) and the event count.
    """
    slots = PIN_SLOTS[layout]
    # One schedule per non-pinned slot: list of (t0, path, offset, play).
    schedules = {}
    for idx, (name, _kind) in enumerate(slots):
        if idx == pin_idx:
            continue
        sched = []
        t = 0.0
        prev = None
        while t < duration - 1e-6:
            # Never pick the pin, the slot's previous clip, or a clip
            # another slot is showing at this moment.
            busy = set()
            for other in schedules.values():
                for (s0, p, _o, play) in other:
                    if s0 <= t < s0 + play:
                        busy.add(os.path.basename(p))
            cands = [p for p in pool
                     if os.path.basename(p) != prev
                     and os.path.basename(p) not in busy]
            if not cands:
                cands = [p for p in pool
                         if os.path.basename(p) != prev] or pool
            # A clip shorter than ~1s would splinter the comp into
            # tiny segments; skip those and pick again (bounded).
            chosen = None
            for _try in range(20):
                p = rng.choice(cands)
                c = clip_cache[p]
                play = hold if c.is_image else c.dur
                if c.is_image or play >= 1.0:
                    chosen = p
                    break
            if chosen is None:
                chosen = rng.choice(cands)
            c = clip_cache[chosen]
            if c.is_image:
                offset, play = 0.0, hold
            elif c.dur <= hold:
                offset, play = 0.0, c.dur
            else:
                offset = rng.uniform(0.0, c.dur - hold)
                play = hold
            # Round to milliseconds HERE, at creation: segment
            # boundaries are built from these times, and a boundary
            # that lands even 0.0003s before a clip's true start
            # makes the segment lookup fall back to the expiring
            # clip (which then loops to fill the segment).
            t = round(t, 3)
            play = round(play, 3)
            sched.append((t, chosen, offset, play))
            prev = os.path.basename(chosen)
            t = round(t + play, 3)
        schedules[idx] = sched
    # Segment boundaries: every swap time, plus 0 and the end.
    events = {0.0, float(duration)}
    for sched in schedules.values():
        for (t0, _p, _o, play) in sched:
            events.add(round(t0, 3))
            events.add(round(min(duration, t0 + play), 3))
    events = sorted(e for e in events if 0.0 <= e <= duration)
    units = []
    for si in range(len(events) - 1):
        t0, t1 = events[si], events[si + 1]
        seg = t1 - t0
        if seg < 0.05:
            continue
        clips = []
        starts = []
        center = None
        center_start = None
        for idx, (_name, kind) in enumerate(slots):
            if idx == pin_idx:
                if kind == "center":
                    center = pin_clip
                    center_start = t0
                else:
                    clips.append(pin_clip)
                    starts.append(t0 if not pin_clip.is_image else 0.0)
                continue
            sched = schedules[idx]
            entry = None
            for e in sched:
                if e[0] <= t0 + 1e-6:
                    entry = e
                else:
                    break
            if entry is None:
                entry = sched[0]
            (_s0, path, offset, _play) = entry
            c = clip_cache[path]
            start = offset + (t0 - _s0)
            if kind == "center":
                center = c
                center_start = start
            else:
                clips.append(c)
                starts.append(start)
        units.append({"layout": layout, "clips": clips,
                      "center": center, "dur": seg, "line": si + 1,
                      "starts": starts, "center_start": center_start})
    return units, len(events) - 1


def cmd_random_pinned(args):
    """Pinned mode: one layout, one panel pinned for the whole comp,
    the other panels random and swapping on their own clocks."""
    clips_dir = args.clips_dir or CLIPS_DIR
    images_dir = args.images_dir or IMAGES_DIR
    if args.seed is not None:
        random.seed(args.seed)
    rng = random
    layout = args.layout or "triple"
    if layout not in LAYOUTS:
        print(f"ERROR: --layout must be one of "
              f"{', '.join(sorted(LAYOUTS))}, got '{layout}'",
              file=sys.stderr)
        sys.exit(1)
    slots = PIN_SLOTS[layout]
    slot_names = [s[0] for s in slots]
    pin_slot = args.pin_slot or PIN_SLOT_DEFAULTS[layout]
    if pin_slot not in slot_names:
        print(f"ERROR: --pin-slot for layout '{layout}' must be one "
              f"of {', '.join(slot_names)}, got '{pin_slot}'",
              file=sys.stderr)
        sys.exit(1)
    pin_idx = slot_names.index(pin_slot)
    hold = args.hold
    if hold <= 0 or abs(hold % 5) > 1e-9:
        print(f"ERROR: --hold must be a multiple of 5 seconds "
              f"(5, 10, 15, ...), got {hold:g}", file=sys.stderr)
        sys.exit(1)
    duration = args.duration
    if duration <= 0:
        print(f"ERROR: --duration must be > 0, got {duration:g}",
              file=sys.stderr)
        sys.exit(1)
    if args.featured:
        print("ERROR: --featured and --pin are mutually exclusive "
              "(the pin is stronger -- drop --featured)",
              file=sys.stderr)
        sys.exit(1)
    pin_path = resolve(args.pin, clips_dir, other_folder=images_dir)
    if not os.path.isfile(pin_path):
        print(f"ERROR: pin file not found: {args.pin}", file=sys.stderr)
        sys.exit(1)
    if os.path.basename(pin_path) in EXCLUDED_NAMES:
        print(f"ERROR: {os.path.basename(pin_path)} is excluded -- it "
              f"can never be pinned", file=sys.stderr)
        sys.exit(1)
    videos = list_files(clips_dir, VIDEO_EXTS)
    videos += list_files(clips_dir, IMAGE_EXTS)
    images = list_files(images_dir, IMAGE_EXTS)
    images += list_files(images_dir, VIDEO_EXTS)
    by_name = {}
    for p in videos + images:
        by_name.setdefault(os.path.basename(p), p)
    pool = sorted(by_name.values(),
                  key=lambda p: os.path.basename(p))
    pool = [p for p in pool
            if os.path.basename(p) != os.path.basename(pin_path)]
    if not pool:
        print(f"ERROR: no other pool files to randomize "
              f"(only the pin in {clips_dir} / {images_dir})",
              file=sys.stderr)
        sys.exit(1)
    print(f"pinned: layout {layout}, pin "
          f"{os.path.basename(pin_path)} -> slot {pin_slot}, "
          f"hold {hold:g}s, total {duration:g}s, "
          f"{len(pool)} file(s) in the random pool", flush=True)
    out_name = args.output
    if not out_name:
        out_name = ("random-" + datetime.now().strftime("%Y%m%d-%H%M")
                    + ".mp4")
    out_abs = (os.path.abspath(out_name) if os.path.sep in out_name
               else os.path.join(clips_dir, out_name))
    workdir = os.path.splitext(out_abs)[0] + "_segments"
    os.makedirs(workdir, exist_ok=True)
    # Prepare the pinned panel once, for the whole comp.
    pin_kind = slots[pin_idx][1]
    pin_is_image = (os.path.splitext(pin_path)[1].lower() in IMAGE_EXTS)
    if not pin_is_image:
        # Pinned video: loop it to the full duration up front.
        track = os.path.join(workdir, "pin_loop.mp4")
        render_loop_track(pin_path, duration, track)
        pin_clip = Clip(track, args.transpose)
        pin_clip.name = os.path.basename(pin_path)
    elif pin_kind == "center":
        # Pinned still center: HOLDS static (v14). No zoompan, no
        # pin_zoom.mp4 pre-render -- the still is fed straight into
        # each segment as a looped image input, and build_unit
        # renders it with the static center filter (static_hold).
        # Segment rendering starts immediately.
        pin_clip = Clip(pin_path, args.transpose)
        pin_clip.static_hold = True
    else:
        # Pinned still in a clip slot: holds still, rendered per
        # segment by build_timeline as usual.
        pin_clip = Clip(pin_path, args.transpose)
    clip_cache = {}
    for p in pool:
        try:
            clip_cache[p] = Clip(p, args.transpose)
        except ValueError as e:
            print(f"WARNING: skipping unreadable pool file: {e}",
                  file=sys.stderr)
    pool = [p for p in pool if p in clip_cache]
    units, n_events = plan_pinned(layout, pin_idx, pin_clip, pool,
                                  hold, duration, rng, clip_cache)
    print(f"  {len(units)} segments "
          f"({min(u['dur'] for u in units):g}s-"
          f"{max(u['dur'] for u in units):g}s each)", flush=True)
    for n, u in enumerate(units, 1):
        names = [os.path.basename(c.path) for c in u["clips"]]
        if u["center"]:
            names.append(os.path.basename(u["center"].path))
        print(f"  seg {n:02d} {u['dur']:g}s: {' | '.join(names)}",
              flush=True)
    build_timeline(out_abs, workdir, units, args)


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
    sub.add_parser("random",
                   help="build a random comp from folders of clips/images")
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
                         "(default: /home/phishy/random-inputs)")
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

    rand_ap = sub.choices.get("random")
    if rand_ap is not None:
        rand_ap.add_argument("--chunks", type=int, default=8,
                             help="how many chunks to build (default 8)")
        rand_ap.add_argument("--chunk", type=float, default=DEFAULT_CHUNK,
                             help="seconds per chunk (default 15)")
        rand_ap.add_argument("--clips-dir", metavar="DIR", default=None,
                             help="folder of clips (default: tng-vialle)")
        rand_ap.add_argument("--images-dir", metavar="DIR", default=None,
                             help="folder of stills (default: random-inputs)")
        rand_ap.add_argument("--output", metavar="PATH",
                             help="output file (default: random-<date>.mp4)")
        rand_ap.add_argument("--seed", type=int, default=None,
                             help="random seed -- same seed, same comp")
        rand_ap.add_argument("--featured", metavar="FILE", default=None,
                             help="a pool file (image or video) that is "
                                  "guaranteed to appear in one chunk -- a "
                                  "favored weight, not a permanent pin. "
                                  "Bare filename, looked up in the pool "
                                  "folders.")
        rand_ap.add_argument("--layout", metavar="LAYOUT", default=None,
                             help="pinned mode: one layout for the whole "
                                  "comp (single/double/double-h/triple/"
                                  "quad/corners). Default triple when "
                                  "--pin is given.")
        rand_ap.add_argument("--pin", metavar="FILE", default=None,
                             help="pinned mode: one pool file (image or "
                                  "video) that stays in one panel for the "
                                  "whole comp. A video loops; a still "
                                  "holds. Excluded names can never be "
                                  "pinned.")
        rand_ap.add_argument("--pin-slot", metavar="SLOT", default=None,
                             help="pinned mode: which panel the pin sits "
                                  "in (single: only; double: left/right; "
                                  "double-h: top/bottom; triple: "
                                  "side/center; quad: tl/tr/bl/br; "
                                  "corners: video/center). Defaults: "
                                  "center (triple/corners), left "
                                  "(double), top (double-h), tl (quad), "
                                  "only (single).")
        rand_ap.add_argument("--hold", type=float, default=15,
                             help="pinned mode: seconds each random "
                                  "panel holds before swapping, in "
                                  "5-second steps (default 15). A clip "
                                  "shorter than the hold plays once and "
                                  "swaps at its end instead of looping.")
        rand_ap.add_argument("--duration", type=float, default=120,
                             help="pinned mode: total comp length in "
                                  "seconds (default 120).")
        rand_ap.add_argument("--transpose", action="append", metavar="SUBSTR",
                             default=[],
                             help="video sources whose filename contains "
                                  "SUBSTR are rotated; repeatable")
        rand_ap.add_argument("--rotate", action="append", metavar="SUBSTR",
                             default=[],
                             help="center images whose filename contains "
                                  "SUBSTR are rotated 90 deg clockwise "
                                  "first; repeatable")
        rand_ap.add_argument("--keep-segments", action="store_true",
                             help="don't delete the <output>_segments "
                                  "workdir")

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
    if args.mode == "random":
        cmd_random(args)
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
