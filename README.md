# build_comp.py — build your own comps

Builds porn comps out of fixed 15-second chunks. No usage spent on Data
— you run it yourself on Debian.

## The idea: 15-second chunks

Everything is built out of fixed 15-second chunks (change it with
`--chunk`). You never type a duration — you just say how many chunks
of each layout you want. A 15s chunk lines up with the 15s GIF loops
and keeps every layout on the same grid, so cuts land cleanly.

## The file

- Script: `/home/phishy/build_comp.py`
- Run it from anywhere on Debian; it finds ffmpeg itself (Jellyfin's copy).

## Folders it uses

| What | Folder | How it finds it |
|---|---|---|
| Video clips | `/home/phishy/tng-vialle/` | Just give the filename |
| Center images | `/home/phishy/random-inputs/` | Just give the filename |
| Output | `/home/phishy/tng-vialle/` | Unless you give a full path |

You can pass full paths anywhere instead of bare filenames. A bare
filename is looked up in this order, first hit wins:

1. the folder you're in right now
2. next to the spec file (timeline mode)
3. the usual folder for that kind of file (clips → tng-vialle,
   images → random-inputs)
4. the other folder (so a clip sitting in random-inputs, or an image
   sitting in tng-vialle, still works)

Override the usual folders with `--clips-dir` / `--images-dir`.

## Images and videos are interchangeable

It doesn't care if a file is a still image or a video:

- an image in a video slot (`single` / `double` / `double-h` /
  `quad`, or a triple's side) just holds still for the whole chunk
- a video in an image slot (a triple/corners center, or `--centers`)
  has one frame pulled out of it (2s in) and that frame is the still

So you can drop a photo into a quad, or use a clip as a center.

## Random (point at folders, it picks everything)

```bash
python3 build_comp.py random --chunks 8
```

Builds 8 random chunks (120s) out of the usual folders: clips from
`/home/phishy/tng-vialle/`, stills from `/home/phishy/random-inputs/`.
Point at other folders with `--clips-dir` / `--images-dir` — for
example `--clips-dir /home/phishy/random-inputs/` to spin a comp out
of the curated short-clip pool. `--seed N` gives you the same random
comp again. The script prints the layout and files it picked for
each chunk, so you can copy that into a spec file if you want to
re-run it.

| Option | What it does | Default |
|---|---|---|
| `--chunks N` | How many chunks to build | 8 (= 120s) |
| `--chunk SECONDS` | Seconds per chunk | 15 |
| `--clips-dir DIR` | Folder of clips | tng-vialle |
| `--images-dir DIR` | Folder of stills | random-inputs |
| `--output PATH` | Output filename | `random-<date>.mp4` |
| `--seed N` | Random seed — same seed, same comp | — |
| `--featured FILE` | a pool file guaranteed to show up in one chunk | — |

## Three ways to build

### 1. Timeline spec (the flexible one)

You list the chunks in order in a text file, one layout per line, with
an optional repeat count. No buildup, no climax required — arrange
them however you like.

```bash
python3 build_comp.py --spec timeline.txt --output my-comp.mp4
```

Layouts, one chunk per line:

| Layout | Line | What it looks like |
|---|---|---|
| `single` | `single <clip>` | One clip, full screen |
| `double` | `double <left> <right>` | Two clips side by side |
| `double-h` | `double-h <top> <bottom>` | Two clips stacked top/bottom |
| `triple` | `triple <side> <center-img>` | Video mirrored left+right, still in the middle |
| `quad` | `quad <tl> <tr> <bl> <br>` | Four clips, two rows of two |
| `corners` | `corners <video> <img>` | Full video, same still in all 4 corners |

Add `xN` at the end of a line to repeat that chunk N times. Lines
starting with `#` are comments. Blank lines are ignored.

Example spec file (`timeline.txt`):

```
# 3 chunks of doubles (45s), a quad, then triples with a pic each
double clip-a.mp4 clip-b.mp4 x3
quad clip-a.mp4 clip-b.mp4 clip-c.mp4 clip-d.mp4
triple clip-e.mp4 center-1.jpg
triple clip-f.mp4 center-2.jpg
triple clip-g.mp4 center-1.jpg
single clip-b.mp4
```

That spec is 3+1+1+1+1+1 = 8 chunks x 15s = 120s total.

### 2. Synced climax (the shortcut)

A 2-panel buildup, then it switches to 3-panel at the climax, flashing
a still in the center as each side cums.

```bash
python3 build_comp.py \
  --left clip-a.mp4 \
  --right clip-b.mp4 \
  --climax clip-c.mp4 clip-d.mp4 clip-e.mp4 \
  --centers center-1.jpg center-2.jpg \
  --output my-comp.mp4
```

Default: 6 buildup chunks (90s) + one triple per climax clip.
Use `--doubles N` to change the buildup length in chunks.

**Why only some of your pictures get used:** the number of center
images used equals the number of climax clips (one per triple chunk).
If you give 4 pictures but only 2 climax clips, only 2 pictures show
up. To use them all, add more climax clips — or use a timeline spec,
where every `triple` line names its own picture.

### 3. Pinned panel (one file held for the whole comp)

One file stays in one panel for the entire comp while the other panels
keep swapping random files around it.

```bash
python3 build_comp.py random --pin center-1.jpg --duration 180
```

A pinned video loops for the whole comp; a pinned still just holds
static (no zoom). The other panels run on their own clock: each holds
`--hold` seconds and swaps when its own timer runs out, so the
cuts do not all land on the same beat. A clip shorter than the hold
plays once and swaps at its end instead of looping.

| Option | What it does | Default |
|---|---|---|
| `--pin FILE` | the file that stays put (bare name, looked up in the pool folders) | — |
| `--layout LAYOUT` | one layout for the whole comp | triple |
| `--pin-slot SLOT` | which panel holds it — single: only; double: left/right; double-h: top/bottom; triple: side/center; quad: tl/tr/bl/br; corners: video/center | center (triple, corners), left (double), top (double-h), tl (quad), only (single) |
| `--hold SECONDS` | how long each other panel holds, in 5-second steps | 15 |
| `--duration SECONDS` | total length of the comp | 120 |

`--featured` is the weaker version of the same idea: the file is
guaranteed to show up in one chunk, then the comp is random again.
`--featured` and `--pin` cannot be combined.

## Options

| Option | What it does | Default |
|---|---|---|
| `--spec FILE` | Timeline spec file (see above) | — |
| `--chunk SECONDS` | Seconds per chunk | 15 |
| `--left PATH` | Synced climax: buildup clip, left panel | required (no --spec) |
| `--right PATH` | Synced climax: buildup clip, right panel | required (no --spec) |
| `--climax PATH ...` | Synced climax: one or more climax clips, one per triple chunk | required (no --spec) |
| `--centers PATH ...` | Synced climax: images (or videos — one frame is pulled out) for triple centers, alternating | required (no --spec) |
| `--clips-dir DIR` | Folder bare clip filenames are looked up in | `/home/phishy/tng-vialle/` |
| `--images-dir DIR` | Folder bare image filenames are looked up in | `/home/phishy/random-inputs/` |
| `--doubles N` | Synced climax: buildup chunks | 6 (= 90s) |
| `--output PATH` | Output filename | `synced-climax-<date>.mp4` |
| `--rotate SUBSTR` | Center images whose filename contains SUBSTR get rotated 90° clockwise first; repeatable | — |
| `--transpose SUBSTR` | Video clips whose filename contains SUBSTR get rotated; repeatable | — |
| `--keep-segments` | Don't delete the `<output>_segments` workdir after a good build | deletes it |

## Using a GIF as a climax clip

A GIF has no audio, so convert it first. This makes a chunk-length mp4
out of the GIF (it loops) with audio taken from another clip:

```bash
python3 build_comp.py gif --gif my-loop.gif --audio some-clip.mp4 --out my-gif-clip.mp4
```

Then use that mp4 as a `--climax` clip or in a `triple`/`quad` line.
A 15s GIF loop's load lands ~7s in, so put it first to hit a switch.

## How to pick clips

- **Buildup (`--left` / `--right`):** pick clips that DON'T cum in the
  first 90 seconds, or the sync is spoiled. The synced-climax windows
  run 0, 15, 30 ... seconds in order.
- **Climax (`--climax`):** each clip starts at 0 seconds, so its load
  lands a few seconds into its chunk. Short money-shot clips (7–10s)
  work best; if one is shorter than the chunk it loops to fill it.
- **Centers (`--centers` / triple and corners images):** still images,
  upright portrait works best. If one is sideways, pass
  `--rotate <part-of-its-name>` and it gets turned upright first.
  The script crops each still to the panel shape, so nothing squishes.

## After the build

- The script prints `BUILD DONE` with the file and its size, then
  deletes the segments workdir so Jellyfin doesn't index it as junk.
- Jellyfin usually picks the new file up on its own (realtime monitor).
  If it doesn't show up after a minute, trigger a library scan.
- If new files NEVER show up (it happened 2026-12-03 — nothing
  indexed after 12:55 even though scans ran), restart Jellyfin and
  scan again:

```bash
systemctl --user restart jellyfin
```

## Scripts in this repo

- `scripts/make_random.sh [chunks] [featured-file]` — spins a
  random comp out of the pool folder into the output folder, then
  triggers a library scan.
- `scripts/jellyfin_scan.py` — pokes the library scan through
  the Jellyfin API (it reads the API key from a copy of the Jellyfin
  DB). Both `make_random.sh` and `comp-ui/server.py` call
  it as `/tmp/trigger_scan.py`, so keep that copy on the box or
  point them at the one in this repo.

To keep a filename out of comps, add it to `EXCLUDED_NAMES` in
`build_comp.py` and `comp-ui/server.py` — it is empty by
default.

## If a build fails

- `FAIL chunk ...` with an ffmpeg error: the clip it was reading is
  probably unreadable or the wrong format. Check it with ffprobe.
- `ERROR: need at least one center still`: none of the `--centers`
  files could be found or read as an image or a video. Check the
  filenames.
- `WARNING: --centers skipping unreadable: ...`: that file was skipped
  and the build used the rest. If all of them get skipped, the build
  stops with the error above.
- `ERROR spec line N: ...`: the spec file has a bad line — wrong
  layout name, or the wrong number of clips/images for that layout.
  The error tells you the line number.
- `unreadable: ...`: a file couldn't be probed as a video or an
  image. Make sure the filename is right — the script checks the
  folder you're in, next to the spec, then tng-vialle and random-inputs.

