#!/usr/bin/env python3
"""Comp UI -- a tiny web page on Debian to spin random comps.

Serves one page (button + chunks input) and runs make_random.sh in
the background. When the build finishes it scans Jellyfin, looks up
the new item's Id in the Jellyfin DB, and hands back a deep link.
If Jellyfin hasn't indexed the file yet it restarts Jellyfin (the
known fix for the indexing stall) and retries.

Standard library only. Run as the phishy user on Debian.
Port 8097. No login -- Tailscale/LAN only, not public.
"""
import hashlib
import html as html_mod
import json
import math
import random
import mmap
import os
import re
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = 8097
TNG = "/home/phishy/tng-vialle"
POOL = "/home/phishy/random-inputs"
DB = "/home/phishy/jellyfin-native/config/data/jellyfin.db"
JF_URL = "http://debian.tail8977ff.ts.net:8096"
JF_LOCAL = "http://127.0.0.1:8096"
# Library-refresh helper: the scratch copy first, then the durable
# one in the repo clone (/tmp is cleared on reboot).
JF_SCAN_SCRIPTS = [
    "/tmp/trigger_scan.py",
    "/home/phishy/comp-builder-repo/scripts/jellyfin_scan.py",
]
USER_ID = "8622FEA7-EEB2-4DF5-BE61-1DE22F245845"
# Only video/still files belong in the pool.
ALLOWED_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".gif",
                ".jpg", ".jpeg", ".png", ".webp"}
# Filenames that never go into a comp, and never pinnable. Empty by
# default -- mirrors EXCLUDED_NAMES in build_comp.py.
EXCLUDED_NAMES = set()
# Layout -> pin slots (panel names), in build order.
# Roulette wheel: every act category in the pool index. Thin
# categories build their nearest family session.
ROULETTE_CATEGORIES = [
    "cumshot", "oral", "tease", "edging", "titfuck", "fucking",
    "hotwife", "blindfold", "handjob", "facial", "deepthroat",
    "gangbang", "rough", "gloryhole", "rimming", "creampie",
    "squirt", "lesbian", "solo", "anal", "public", "groping",
    "roleplay", "taboo", "milf", "mature", "threesome",
    "massage", "cosplay", "hentai", "footjob", "bondage",
    "shower", "pov", "latina", "ebony", "lingerie", "youngadult",
]
ROULETTE_FAMILY = {
    "cumshot": "oral", "facial": "oral", "deepthroat": "oral",
    "blindfold": "hotwife", "handjob": "edging", "rough": "gangbang",
    "public": "gangbang", "rimming": "new", "creampie": "fucking",
    "squirt": "new", "lesbian": "new", "solo": "new", "anal": "new",
    "groping": "tease", "roleplay": "hotwife", "taboo": "hotwife",
    "milf": "fucking", "mature": "fucking", "massage": "tease",
    "cosplay": "hotwife", "bondage": "gangbang",
    "shower": "fucking", "latina": "fucking", "ebony": "fucking",
    "lingerie": "tease",
}
COMP_UI_DIR = os.path.dirname(os.path.abspath(__file__))
PMV_TRACK = os.path.join(COMP_UI_DIR, "pmv-track.mp4")
PMV_PLAYLIST_ID = "7661706c7e50d4785c84d2aaf93309d7"
PIN_SLOTS = {
    "single": ["only"],
    "double": ["left", "right"],
    "double-h": ["top", "bottom"],
    "triple": ["side", "center"],
    "quad": ["tl", "tr", "bl", "br"],
    "corners": ["video", "center"],
}

# Thumbnail cache: one JPEG frame per pool file and per recent comp, in
# comp-ui/thumbs/, keyed by name+mtime+size so a replaced file gets a
# new frame. Not in git; --make-thumbs fills it ahead of time.
THUMB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "thumbs")
GRID_W = 320
FFMPEG = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/ffmpeg"
FFMPEG_LIB = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/lib"
thumb_lock = threading.Lock()
# /tmp is tmpfs here, so the upload spool lives on the real disk: a
# 2 GiB cap in RAM would be a problem, on disk it is not. Same
# filesystem as POOL, and never listed by pool_files().
SPOOL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "spool")

# Every build's output is mirrored here so a failure can be read after
# the fact: the in-memory job log dies with the process. Newest
# LOG_KEEP logs are kept.
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
LOG_KEEP = 40

# Uploads are spooled to a temp file and written one part at a time, so
# a few hundred MB clip never sits in RAM. Above the biggest pool file.
MAX_UPLOAD = 2 * 1024 * 1024 * 1024
READ_CHUNK = 262144
# Jellyfin indexing, short passes. Restarting Jellyfin is what actually
# makes a new file show up, so do not sit and wait on a scan that is
# never going to land.
JF_PASSES = 12        # passes; every pass after the first starts a restart
JF_POLLS = 3          # DB lookups per pass
JF_GAP = 2.0          # seconds between lookups
JF_UP_WAIT = 40       # seconds to wait for Jellyfin to answer after restart

jobs = {}
jobs_lock = threading.Lock()
# Job state is mirrored to jobs.json (status, output name, link, log file
# name) so a restart does not erase the record of a build. Only the small
# state is saved; the full output is already in LOG_DIR.
JOBS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "jobs.json")
JOBS_KEEP = 30


def save_jobs_locked():
    """Write the newest JOBS_KEEP jobs. Caller must hold jobs_lock."""
    try:
        keep = dict(sorted(jobs.items(), key=lambda kv: int(kv[0]))
                    [-JOBS_KEEP:])
        with open(JOBS_FILE + ".tmp", "w") as f:
            json.dump(keep, f)
        os.replace(JOBS_FILE + ".tmp", JOBS_FILE)
    except (OSError, ValueError):
        pass


def save_jobs():
    with jobs_lock:
        save_jobs_locked()


def load_jobs():
    """Restore job state after a restart. A job still marked running was
    killed mid-build, so it is reported as interrupted instead."""
    try:
        with open(JOBS_FILE) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return
    for job_id, job in saved.items():
        if not isinstance(job, dict):
            continue
        if job.get("status") == "running":
            job["status"] = "interrupted"
            line = ("build interrupted: comp-ui was restarted while this "
                    "build was running\n")
            job.setdefault("log", []).append(line)
            _log_tail(job, "INTERRUPTED: comp-ui restarted mid-build\n")
        job["log"] = job.get("log", [])[-40:]
        jobs[job_id] = job
    if jobs:
        save_jobs_locked()


def safe_pool_name(name):
    """Basename only, no path traversal, allowed extension."""
    base = os.path.basename(name or "")
    if not base or base.startswith("."):
        return None
    if os.path.splitext(base)[1].lower() not in ALLOWED_EXTS:
        return None
    return base


def pool_files():
    idx = pool_index_map()
    out = []
    try:
        # Newest first, so a fresh upload shows at the top of the
        # grid instead of buried alphabetically among every file.
        for f in sorted(os.listdir(POOL),
                        key=lambda f: os.path.getmtime(
                            os.path.join(POOL, f)),
                        reverse=True):
            p = os.path.join(POOL, f)
            if os.path.isfile(p):
                entry = {"name": f,
                         "size": os.path.getsize(p),
                         "mtime": os.path.getmtime(p),
                         # Excluded names are never pinnable.
                         "pinnable": f not in EXCLUDED_NAMES}
                entry.update(idx.get(f, {}))
                out.append(entry)
    except Exception:
        pass
    return out



# ---------------------------------------------------------------- pool index
# What each pool file is (clip/still/gif, length) and what happens in
# it (act tags, intensity 1-5), so a story session can be built along
# an arc -- slow start to intense finish -- instead of picked at
# random. SQLite beside this file. Auto-tagged from filenames on scan;
# Rob's corrections from the UI (source='rob') are never overwritten
# by a rescan. Coverage gaps (thin intensities, missing acts) are
# reported so new clips can be sourced to fill them.
INDEX_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "pool.db")
SPEC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "specs")
FFPROBE = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/ffprobe"
index_lock = threading.Lock()

STILL_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
# Filename keyword -> (act tag, intensity it implies). A file's
# intensity is the highest any matched keyword implies.
ACT_KEYWORDS = [
    ("tease", "tease", 1), ("strip", "tease", 1),
    ("dance", "tease", 1), ("poolside", "tease", 1),
    ("solo", "solo", 1), ("sports-bra", "tease", 2),
    ("blowjob", "oral", 2), ("titfuck", "titfuck", 2),
    ("tit-fuck", "titfuck", 2), ("handjob", "handjob", 2),
    ("groping", "groping", 2), ("theater", "public", 2),
    ("nurse", "roleplay", 2), ("edging", "edging", 3),
    ("deepthroat", "deepthroat", 3), ("throat", "deepthroat", 3),
    ("fucking", "fucking", 3), ("doggystyle", "fucking", 3),
    ("hotwife", "hotwife", 3), ("cuckold", "hotwife", 3),
    ("blindfold", "blindfold", 3), ("taboo", "taboo", 3),
    ("gloryhole", "gloryhole", 3), ("glory-hole", "gloryhole", 3),
    ("rimming", "rimming", 2), ("squirt", "squirt", 3),
    ("anal", "anal", 4), ("lesbian", "lesbian", 3),
    ("public", "public", 3),
    ("milf", "milf", 3), ("mature", "mature", 3),
    ("cougar", "mature", 3), ("threesome", "threesome", 4),
    ("massage", "massage", 2), ("cosplay", "cosplay", 3),
    ("maid", "cosplay", 3), ("hentai", "hentai", 3),
    ("footjob", "footjob", 3), ("bondage", "bondage", 4),
    ("bdsm", "bondage", 4), ("shower", "shower", 3),
    ("pov", "pov", 3), ("latina", "latina", 3),
    ("ebony", "ebony", 3), ("stockings", "lingerie", 2),
    ("lingerie", "lingerie", 2), ("youngadult", "youngadult", 3), ("roleplay", "roleplay", 3),
    ("nurse", "roleplay", 3), ("teacher", "roleplay", 3),
    ("stepdad", "taboo", 3), ("stepmom", "taboo", 3),
    ("gagging", "deepthroat", 4), ("gangbang", "gangbang", 4),
    ("4on1", "gangbang", 4), ("rough", "rough", 4),
    ("cumshot", "cumshot", 5), ("facial", "facial", 5),
    ("creampie", "creampie", 5), ("cum", "cumshot", 4),
    ("load", "cumshot", 4),
]
FINISH_ACTS = {"facial", "cumshot", "creampie"}
CORE_ACTS = ["tease", "oral", "deepthroat", "titfuck", "fucking",
             "gangbang", "facial", "cumshot"]


def auto_tags(name):
    """(acts, intensity) guessed from a filename. Intensity defaults
    to 3 when nothing matches; acts is then empty (untagged)."""
    low = name.lower().replace("_", "-")
    acts, intensity = [], 0
    for kw, act, level in ACT_KEYWORDS:
        if kw in low:
            if act not in acts:
                acts.append(act)
            intensity = max(intensity, level)
    return acts, (intensity or 3)


def probe_file(path):
    """kind/duration/dimensions for one pool file via ffprobe.
    Stills get duration None. Never raises."""
    ext = os.path.splitext(path)[1].lower()
    kind = "still" if ext in STILL_EXTS else (
        "gif" if ext == ".gif" else "clip")
    out = {"kind": kind, "duration": None, "width": None,
           "height": None}
    env = dict(os.environ, LD_LIBRARY_PATH=FFMPEG_LIB)
    try:
        r = subprocess.run(
            [FFPROBE, "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,width,height",
             "-of", "json", path],
            capture_output=True, text=True, timeout=20, env=env)
        data = json.loads(r.stdout or "{}")
        dur = (data.get("format") or {}).get("duration")
        if dur and kind != "still":
            out["duration"] = round(float(dur), 1)
        for s in data.get("streams") or []:
            if s.get("width"):
                out["width"] = s["width"]
                out["height"] = s.get("height")
                break
    except Exception:
        pass
    return out


def _index_conn():
    conn = sqlite3.connect(INDEX_DB)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS pool_index ("
        "name TEXT PRIMARY KEY, kind TEXT, duration REAL, "
        "width INTEGER, height INTEGER, acts TEXT, "
        "intensity INTEGER, source TEXT, size INTEGER, mtime REAL)")
    return conn


def index_pool():
    """Scan the pool into the index. New/changed files are probed and
    auto-tagged; rows Rob corrected keep their acts/intensity. Rows
    for deleted files are dropped. Returns the indexed count."""
    with index_lock:
        conn = _index_conn()
        try:
            rows = {r[0]: r for r in conn.execute(
                "SELECT name, size, mtime, source FROM pool_index")}
            seen = set()
            for f in os.listdir(POOL):
                p = os.path.join(POOL, f)
                if not os.path.isfile(p):
                    continue
                seen.add(f)
                size, mtime = os.path.getsize(p), os.path.getmtime(p)
                old = rows.get(f)
                if old and old[1] == size and abs(old[2] - mtime) < 1:
                    continue
                info = probe_file(p)
                acts, intensity = auto_tags(f)
                if info["kind"] == "still":
                    # A still has no act; filename words like "load"
                    # would only confuse the grid.
                    acts, intensity = [], None
                if old and old[3] in ("rob", "data"):
                    conn.execute(
                        "UPDATE pool_index SET kind=?, duration=?, "
                        "width=?, height=?, size=?, mtime=? "
                        "WHERE name=?",
                        (info["kind"], info["duration"], info["width"],
                         info["height"], size, mtime, f))
                else:
                    conn.execute(
                        "INSERT OR REPLACE INTO pool_index VALUES "
                        "(?,?,?,?,?,?,?,?,?,?)",
                        (f, info["kind"], info["duration"],
                         info["width"], info["height"],
                         ",".join(acts), intensity, "auto",
                         size, mtime))
            for name in rows:
                if name not in seen:
                    conn.execute(
                        "DELETE FROM pool_index WHERE name=?", (name,))
            conn.commit()
            return len(seen)
        finally:
            conn.close()


def pool_index_map():
    """{name: index fields} for merging into /pool. Empty on error."""
    try:
        with index_lock:
            conn = _index_conn()
            try:
                out = {}
                for r in conn.execute(
                        "SELECT name, kind, duration, width, height, "
                        "acts, intensity, source FROM pool_index"):
                    out[r[0]] = {
                        "kind": r[1], "duration": r[2],
                        "width": r[3], "height": r[4],
                        "acts": [a for a in (r[5] or "").split(",")
                                 if a],
                        "intensity": r[6], "tag_source": r[7]}
                return out
            finally:
                conn.close()
    except Exception:
        return {}


def set_tags(name, acts, intensity, source="rob"):
    """A tag correction (Rob's from the UI, or Data's frame-tagging).
    Marked with its source so rescans never overwrite it."""
    acts = [a.strip().lower() for a in acts if a and a.strip()][:8]
    with index_lock:
        conn = _index_conn()
        try:
            cur = conn.execute(
                "UPDATE pool_index SET acts=?, intensity=?, "
                "source=? WHERE name=?",
                (",".join(acts), intensity, source, name))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def coverage():
    """Pool coverage by kind/intensity/act, plus the gaps worth
    sourcing clips for: thin intensity bands, missing core acts,
    untagged clips."""
    idx = pool_index_map()
    clips = [v for v in idx.values() if v["kind"] in ("clip", "gif")]
    by_intensity = {str(i): 0 for i in range(1, 6)}
    by_act, untagged = {}, 0
    for v in clips:
        if v["intensity"] in range(1, 6):
            by_intensity[str(v["intensity"])] += 1
        if not v["acts"]:
            untagged += 1
        for a in v["acts"]:
            by_act[a] = by_act.get(a, 0) + 1
    gaps = []
    for i in range(1, 6):
        n = by_intensity[str(i)]
        if n < 3:
            gaps.append("intensity %d is thin (%d clip%s)"
                        % (i, n, "" if n == 1 else "s"))
    for a in CORE_ACTS:
        if not by_act.get(a):
            gaps.append("no %s clips" % a)
    if untagged:
        gaps.append("%d clip%s untagged (numeric names -- tag them "
                    "in the Pool tab)" % (untagged,
                                          "" if untagged == 1 else "s"))
    return {"clips": len(clips),
            "stills": sum(1 for v in idx.values()
                          if v["kind"] == "still"),
            "by_intensity": by_intensity, "by_act": by_act,
            "untagged": untagged, "gaps": gaps}


# Session arcs: target intensity by position t in [0, 1].
ARCS = {
    "slow-build": lambda t: 1.0 + 4.0 * t,
    "steady": lambda t: 3.0 + 1.0 * t,
    "waves": lambda t: 3.0 + 1.6 * math.sin(
        t * math.pi * 5 - math.pi / 2),
}


def pick_story(names_wanted, arc):
    """Choose clips along the arc: intensity closest to target,
    unused first, no same primary act back-to-back, and the last
    chunk lands on a finish act when the pool has one."""
    idx = pool_index_map()
    cands = [(n, v) for n, v in idx.items()
             if v["kind"] in ("clip", "gif")
             and "other" not in v["acts"]
             and os.path.isfile(os.path.join(POOL, n))]
    if not cands:
        return []
    curve = ARCS.get(arc, ARCS["slow-build"])
    picks, used, prev_act = [], set(), None
    for i in range(names_wanted):
        t = i / max(1, names_wanted - 1)
        target = curve(t)
        last = i == names_wanted - 1

        def score(item):
            name, v = item
            s = abs((v["intensity"] or 3) - target)
            if name in used:
                s += 2.0
            primary = v["acts"][0] if v["acts"] else None
            if primary and primary == prev_act:
                s += 1.5
            if last:
                if FINISH_ACTS & set(v["acts"]):
                    s -= 2.0
                s += abs((v["intensity"] or 3) - 5) * 0.5
            return s + random.random() * 0.3

        name, v = min(cands, key=score)
        picks.append(name)
        used.add(name)
        prev_act = v["acts"][0] if v["acts"] else None
    return picks


def write_story_spec(picks, layout):
    """Timeline spec for build_comp.py. Names with spaces get a
    symlink in the spec dir (the spec parser splits on whitespace).
    Triple centres rotate through the pool stills."""
    os.makedirs(SPEC_DIR, exist_ok=True)
    idx = pool_index_map()
    stills = [n for n, v in idx.items() if v["kind"] == "still"
              and os.path.isfile(os.path.join(POOL, n))]
    random.shuffle(stills)

    def ref(name):
        if " " not in name:
            return name
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)
        link = os.path.join(SPEC_DIR, safe)
        try:
            if os.path.islink(link) or os.path.exists(link):
                os.remove(link)
            os.symlink(os.path.join(POOL, name), link)
        except OSError:
            pass
        return safe

    lines = []
    if layout == "double":
        for i in range(0, len(picks) - 1, 2):
            lines.append("double %s %s"
                         % (ref(picks[i]), ref(picks[i + 1])))
        if len(picks) % 2:
            lines.append("single %s" % ref(picks[-1]))
    elif layout == "triple" and stills:
        for i, name in enumerate(picks):
            lines.append("triple %s %s"
                         % (ref(name), ref(stills[i % len(stills)])))
    else:
        lines = ["single %s" % ref(n) for n in picks]
    spec = os.path.join(
        SPEC_DIR, "story-%s.spec"
        % datetime.now().strftime("%Y%m%d-%H%M%S"))
    with open(spec, "w") as f:
        f.write("# story session, %d chunks, layout %s\n"
                % (len(lines), layout))
        f.write("\n".join(lines) + "\n")
    return spec

def spool_body(handler, limit=MAX_UPLOAD):
    """Stream the request body to a temp file and return (path, bytes).
    The caller deletes the path either way. The body counts as complete
    only when exactly `Content-Length` bytes (or a full chunked stream)
    arrived. Reads in chunks so the upload size does not set RSS."""
    # /tmp on this box is tmpfs, so a spool there is a RAM copy of the
    # upload: 2 GiB of headroom turns into an OOM. Spool on the disk
    # instead, in a folder pool_files() never lists.
    try:
        os.makedirs(SPOOL_DIR, exist_ok=True)
    except OSError:
        pass
    fd, tmp = tempfile.mkstemp(prefix="comp_ui_spool_", dir=SPOOL_DIR)
    total = 0
    try:
        with os.fdopen(fd, "wb") as f:
            te = (handler.headers.get("Transfer-Encoding") or "").lower()
            if "chunked" in te:
                while True:
                    line = handler.rfile.readline(64).strip()
                    if not line:
                        break
                    try:
                        want = int(line.split(b";")[0], 16)
                    except ValueError:
                        return tmp, total
                    if want == 0:
                        break
                    while want > 0:
                        chunk = handler.rfile.read(
                            min(READ_CHUNK, want))
                        if not chunk:
                            return tmp, total
                        f.write(chunk)
                        want -= len(chunk)
                        total += len(chunk)
                        if total > limit:
                            return tmp, total
                    handler.rfile.readline(8)
            else:
                want = int(handler.headers.get("Content-Length", 0) or 0)
                if want > limit:
                    return tmp, total
                while total < want:
                    chunk = handler.rfile.read(
                        min(READ_CHUNK, want - total))
                    if not chunk:
                        return tmp, total
                    f.write(chunk)
                    total += len(chunk)
        return tmp, total
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        return tmp, total


def parse_multipart(path, boundary):
    """Yield (filename, mm, first, last) for each file part of a
    spooled multipart body. The spool is mmapped and callers read byte
    ranges out of it, so a large upload is never held in RAM. Slicing a
    mmap makes a copy and mm.read() returns bytes: nothing exports the
    buffer, so close() cannot hit python3.13's BufferError. Only the
    CRLF in front of the next boundary is trimmed; trimming anything
    else corrupts binary data."""
    delim = b"--" + boundary
    if os.path.getsize(path) == 0:
        return
    with open(path, "rb") as f:
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    try:
        pos = mm.find(delim)
        while pos != -1:
            start = pos + len(delim)
            nxt = mm.find(delim, start)
            if nxt == -1:
                break
            head = mm[start:start + 4096]
            sep = head.find(b"\r\n\r\n")
            if sep != -1:
                m = re.search(rb'filename="([^"]*)"', head[:sep])
                if m:
                    first, last = start + sep + 4, nxt
                    if last - first >= 2 and mm[last - 2:last] == b"\r\n":
                        last -= 2
                    yield (m.group(1).decode("utf-8", "replace"),
                           mm, first, last)
            pos = nxt
    finally:
        mm.close()


def jf_item_id(name):
    """Look up a Jellyfin item Id by filename (read-only copy of DB)."""
    tmp = "/tmp/comp_ui_jf.db"
    try:
        shutil.copy(DB, tmp)
        db = sqlite3.connect(tmp)
        cur = db.cursor()
        cur.execute("SELECT Id FROM BaseItems WHERE Path LIKE ?",
                    ("%" + name, ))
        row = cur.fetchone()
        db.close()
        return row[0] if row else None
    except Exception:
        return None


def trigger_scan(job=None):
    script = None
    for p in JF_SCAN_SCRIPTS:
        if os.path.isfile(p):
            script = p
            break
    if not script:
        if job is not None:
            job["log"].append("no library-refresh helper found\n")
        return
    subprocess.run(["python3", script],
                   capture_output=True, timeout=60)


def jf_up():
    """Is Jellyfin answering? Replaces the blind sleep after a restart."""
    try:
        r = subprocess.run(
            ["curl", "-s", "-m", "3", "-o", "/dev/null", "-w",
             "%{http_code}", JF_LOCAL + "/System/Info/Public"],
            capture_output=True, text=True, timeout=8)
        return r.stdout.strip() == "200"
    except Exception:
        return False


def wait_jf_up(timeout=JF_UP_WAIT):
    """Poll until Jellyfin answers, up to `timeout` seconds."""
    end = time.time() + timeout
    while time.time() < end:
        if jf_up():
            return True
        time.sleep(2)
    return jf_up()


def restart_jellyfin(job=None):
    subprocess.run(["systemctl", "--user", "restart", "jellyfin"],
                   capture_output=True, timeout=60)
    time.sleep(2)
    up = wait_jf_up()
    if job is not None:
        job["log"].append("jellyfin %s\n"
                          % ("is back up" if up else "not answering yet"))
    return up


# Only the comps this box built.
OUT_RE = re.compile(r"random-[0-9]{8}-[0-9]{4}\.mp4$")


def safe_out_name(name):
    base = os.path.basename(name or "")
    return base if OUT_RE.match(base) else None


def thumb_get(base, name, width=GRID_W):
    """Cached JPEG frame for one pool file or recent comp, or None when
    no frame can be pulled. The key covers mtime and size, so a new or
    resized file gets a new frame. Frames are made one at a time: each
    one is an ffmpeg run and a grid asks for dozens at once."""
    safe = safe_pool_name(name) if base == POOL else safe_out_name(name)
    if not safe:
        return None
    path = os.path.join(base, safe)
    if not os.path.isfile(path):
        return None
    try:
        st = os.stat(path)
        key = "%s|%s|%d|%d|%d" % (os.path.basename(base), safe,
                                  st.st_mtime_ns, st.st_size, width)
        dst = os.path.join(THUMB_DIR,
                           hashlib.sha1(key.encode()).hexdigest() + ".jpg")
    except OSError:
        return None
    if os.path.isfile(dst) and os.path.getsize(dst) > 0:
        return dst
    try:
        os.makedirs(THUMB_DIR, exist_ok=True)
    except OSError:
        return None
    # Temp file in the cache folder, never /tmp: /tmp is tmpfs here and
    # os.replace does not cross filesystems. The name does not look like
    # a cache entry, so --make-thumbs pruning leaves it alone.
    fd, tmp = tempfile.mkstemp(prefix=".part-", suffix=".jpg",
                               dir=THUMB_DIR)
    os.close(fd)
    try:
        with thumb_lock:
            if os.path.isfile(dst) and os.path.getsize(dst) > 0:
                return dst
            env = dict(os.environ)
            env["LD_LIBRARY_PATH"] = FFMPEG_LIB
            cmd = [FFMPEG, "-y", "-v", "error"]
            # Stills and GIFs already start on a usable frame.
            if os.path.splitext(safe)[1].lower() in (".mp4", ".mov",
                                                     ".mkv", ".webm"):
                cmd += ["-ss", "2"]
            cmd += ["-i", path, "-frames:v", "1",
                    "-vf", "scale=%d:-2" % width, tmp]
            r = subprocess.run(cmd, capture_output=True, timeout=60,
                               env=env)
            if (r.returncode != 0 or not os.path.isfile(tmp)
                    or os.path.getsize(tmp) == 0):
                return None
            os.replace(tmp, dst)
    except Exception:
        return None
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return dst


def make_thumbs():
    """--make-thumbs: pull every frame once so the first page load is
    quick, then drop cached frames for files that are gone. Safe to
    re-run; frames that already exist are kept."""
    os.makedirs(THUMB_DIR, exist_ok=True)
    live = set()
    have = miss = 0
    for base in (POOL, TNG):
        for f in sorted(os.listdir(base)):
            p = os.path.join(base, f)
            if not os.path.isfile(p):
                continue
            # Only the comps this page built, not other clips.
            if base == TNG and not safe_out_name(f):
                continue
            path = thumb_get(base, f)
            if path:
                live.add(os.path.basename(path))
                have += 1
            else:
                miss += 1
                print("no frame: %s" % f, flush=True)
    # A frame is keyed to the file it came from, so deleting or replacing
    # a file leaves its frame behind. Clear those out, but leave any
    # in-flight ".part-" temp alone.
    gone = 0
    try:
        for f in os.listdir(THUMB_DIR):
            if f.startswith(".part-"):
                continue
            if f.endswith(".jpg") and f not in live:
                os.remove(os.path.join(THUMB_DIR, f))
                gone += 1
    except OSError:
        pass
    # A crash mid-upload can leave a spool file behind; in normal use
    # they never live longer than the request.
    swept = 0
    try:
        for f in os.listdir(SPOOL_DIR):
            p = os.path.join(SPOOL_DIR, f)
            if time.time() - os.path.getmtime(p) > 21600:
                os.remove(p)
                swept += 1
    except OSError:
        pass
    print("thumbs ready: %d in %s (%d files gave no frame, %d stale "
          "frames removed, %d old spool files cleared)"
          % (have, THUMB_DIR, miss, gone, swept), flush=True)


def preview_thumb(name):
    """Return (bytes, mime) for a pool file preview. Images are served
    as-is; videos get a JPEG frame pulled at 2s via Jellyfin ffmpeg."""
    safe = safe_pool_name(name)
    if not safe:
        return None, None
    path = os.path.join(POOL, safe)
    if not os.path.isfile(path):
        return None, None
    ext = os.path.splitext(safe)[1].lower()
    if ext in (".jpg", ".jpeg", ".png", ".webp"):
        mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".png": "image/png", ".webp": "image/webp"}.get(ext)
        with open(path, "rb") as f:
            return f.read(), mime
    if ext == ".gif":
        # Serve the GIF itself; the browser animates it as a preview.
        with open(path, "rb") as f:
            return f.read(), "image/gif"
    # Video: pull a frame at 2s, 320px wide, JPEG.
    ff = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/ffmpeg"
    lib = "/home/phishy/.local/jellyfin/usr/lib/jellyfin-ffmpeg/lib"
    fd, out = tempfile.mkstemp(prefix="comp_ui_preview_",
                               suffix=".jpg", dir="/tmp")
    os.close(fd)
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = lib
    r = subprocess.run(
        [ff, "-y", "-v", "error", "-ss", "2", "-i", path,
         "-frames:v", "1", "-vf", "scale=320:-2", out],
        capture_output=True, timeout=60, env=env)
    try:
        if r.returncode != 0 or not os.path.isfile(out):
            return None, None
        with open(out, "rb") as f:
            return f.read(), "image/jpeg"
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


def build_log_path(name):
    return os.path.join(LOG_DIR, name)


def open_build_log(name):
    """Start a per-build log file, named <time>-<job id>.log. Returns
    None if logging is not possible -- a build must never fail because
    its log could not be written."""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        f = open(build_log_path(name), "w", buffering=1)
        prune_build_logs()
        return f
    except OSError:
        return None


def close_build_log(f):
    if f is None:
        return
    try:
        f.close()
    except OSError:
        pass


def prune_build_logs():
    """Keep only the newest LOG_KEEP build logs."""
    try:
        names = [f for f in os.listdir(LOG_DIR) if f.endswith(".log")]
        stale = sorted(names, key=lambda f: -os.path.getmtime(
            build_log_path(f)))[LOG_KEEP:]
        for f in stale:
            try:
                os.remove(build_log_path(f))
            except OSError:
                pass
    except OSError:
        pass


def cleanup_stale_segments():
    """A build keeps its per-segment mp4 files in <output>_segments while
    it runs and deletes them when it finishes. A build that is killed part
    way through leaves that scratch sitting in the media folder, where
    Jellyfin would index every piece, so drop leftovers here. Only the
    builder writes that name pattern, and a directory that is still being
    written is left alone."""
    try:
        names = os.listdir(TNG)
    except OSError:
        return
    now = time.time()
    for name in names:
        if not name.startswith("random-") or not name.endswith("_segments"):
            continue
        path = os.path.join(TNG, name)
        try:
            if not os.path.isdir(path):
                continue
            if now - os.path.getmtime(path) < 30 * 60:
                continue
            shutil.rmtree(path)
        except OSError:
            pass


def list_build_logs(limit=20):
    """Newest first, for the /logs endpoint."""
    try:
        names = sorted((f for f in os.listdir(LOG_DIR) if f.endswith(".log")),
                       key=lambda f: -os.path.getmtime(build_log_path(f)))
        return [{"name": f,
                 "size": os.path.getsize(build_log_path(f)),
                 "mtime": os.path.getmtime(build_log_path(f))}
                for f in names[:limit]]
    except OSError:
        return []


def run_build(job_id, chunks, featured=None, pinned=None, story=None):
    """Build one random comp, then resolve its Jellyfin link.
    `pinned` is a dict {layout, pin, pin_slot, hold, duration} for
    a pinned-panel build, which calls build_comp.py directly (same
    code path as the CLI) instead of make_random.sh."""
    job = jobs[job_id]
    out_name = "random-" + datetime.now().strftime("%Y%m%d-%H%M") + ".mp4"
    if story:
        out_name = story["out_name"]
        cmd = ["python3", "-u", "/home/phishy/build_comp.py",
               "--spec", story["spec"],
               "--clips-dir", POOL, "--images-dir", POOL,
               "--output", os.path.join(TNG, out_name)]
    elif pinned:
        cmd = ["python3", "-u", "/home/phishy/build_comp.py", "random",
               "--layout", pinned["layout"],
               "--pin", pinned["pin"],
               "--pin-slot", pinned["pin_slot"],
               "--hold", str(pinned["hold"]),
               "--duration", str(pinned["duration"]),
               "--clips-dir", POOL, "--images-dir", POOL,
               "--output", os.path.join(TNG, out_name)]
    else:
        cmd = ["bash", "/home/phishy/make_random.sh", str(chunks)]
        if featured:
            cmd.append(featured)
    job["log"].append(f"$ {' '.join(cmd)}\n")
    job["output"] = out_name
    log_name = "%s-%s.log" % (time.strftime("%Y%m%d-%H%M"), job_id)
    job["log_file"] = log_name
    lf = open_build_log(log_name)
    if lf:
        lf.write("$ %s\n" % " ".join(cmd))
    save_jobs()
    cleanup_stale_segments()
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1)
        for line in proc.stdout:
            job["log"].append(line)
            if lf:
                lf.write(line)
        proc.wait()
        if proc.returncode != 0:
            job["status"] = "failed"
            job["log"].append(f"build exited {proc.returncode}\n")
            if lf:
                lf.write(f"build exited {proc.returncode}\n")
            close_build_log(lf)
            save_jobs()
            return
    except Exception as e:
        job["status"] = "failed"
        job["log"].append(f"error: {e}\n")
        if lf:
            lf.write(f"error: {e}\n")
        close_build_log(lf)
        save_jobs()
        return
    if lf:
        lf.write("build finished, exit %d\n" % proc.returncode)
        close_build_log(lf)
        lf = None
    # Build done. Find the file, then its Jellyfin Id.
    path = os.path.join(TNG, out_name)
    if not os.path.isfile(path) and not pinned and not story:
        # make_random.sh names by minute; fall back to newest random.
        cands = sorted(
            (f for f in os.listdir(TNG)
             if f.startswith("random-") and f.endswith(".mp4")),
            key=lambda f: os.path.getmtime(os.path.join(TNG, f)))
        if cands:
            out_name = cands[-1]
            path = os.path.join(TNG, out_name)
            job["output"] = out_name
    job["log"].append("build done, resolving Jellyfin link...\n")
    item_id = None
    for attempt in range(JF_PASSES):
        if attempt:
            job["log"].append(
                "not indexed yet, restarting Jellyfin (pass %d)...\n"
                % (attempt + 1))
            restart_jellyfin(job)
        else:
            job["log"].append("scanning the Jellyfin library...\n")
            trigger_scan(job)
        for _ in range(JF_POLLS):
            item_id = jf_item_id(out_name)
            if item_id:
                break
            time.sleep(JF_GAP)
        if item_id:
            break
    if item_id:
        job["link"] = (f"{JF_URL}/web/index.html#!/details?id={item_id}")
        job["status"] = "done"
        job["log"].append(f"link: {job['link']}\n")
        _log_tail(job, "link: %s\n" % job["link"])
    else:
        job["status"] = "done_no_link"
        job["log"].append(
            "built, but Jellyfin hasn't indexed it yet. "
            "Restart Jellyfin and rescan, or open the file in the "
            "Laptop library.\n")
        _log_tail(job, "built, but not indexed by Jellyfin yet\n")
    save_jobs()


def _log_tail(job, line):
    """Append a post-build line to the job's log file, if it has one."""
    name = job.get("log_file")
    if not name:
        return
    try:
        with open(build_log_path(name), "a") as f:
            f.write(line)
    except OSError:
        pass


def recent_comps():
    out = []
    try:
        files = sorted(
            (f for f in os.listdir(TNG)
             if (f.startswith(("random-", "story-", "roulette-",
                              "pmv-style-")))
             and f.endswith(".mp4")),
            key=lambda f: os.path.getmtime(os.path.join(TNG, f)),
            reverse=True)[:10]
        for f in files:
            item_id = jf_item_id(f)
            link = (f"{JF_URL}/web/index.html#!/details?id={item_id}"
                    if item_id else None)
            out.append({
                "name": f,
                "size": os.path.getsize(os.path.join(TNG, f)),
                "mtime": os.path.getmtime(os.path.join(TNG, f)),
                "link": link,
            })
    except Exception:
        pass
    return out


def _run_logged(job, cmd, env=None):
    job["log"].append("$ %s\n" % " ".join(cmd))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            bufsize=1, env=env)
    for line in proc.stdout:
        job["log"].append(line)
    proc.wait()
    return proc.returncode



PH_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
         "AppleWebKit/537.36 (KHTML, like Gecko) "
         "Chrome/120.0 Safari/537.36")


def _ph_mp4_url(page):
    idx = page.find('"mediaDefinitions"')
    if idx < 0:
        return None
    try:
        defs, _ = json.JSONDecoder().raw_decode(
            page[page.find("[", idx):])
    except ValueError:
        return None
    cands = [d for d in defs
             if d.get("format") == "mp4" and d.get("videoUrl")]
    cands.sort(key=lambda d: int(d.get("quality", "0") or 0))
    return html_mod.unescape(cands[0]["videoUrl"]) if cands else None


def run_add_url(job_id, viewkey):
    """Download one Pornhub video into the pool by viewkey.

    Same route as the hand-run downloader: fetch the watch page,
    pull the lowest-quality mp4 definition (240p, pool-sized),
    download rate-limited, chop the 4s Pornhub logo intro, name
    the file from the page title so auto-tagging works, rescan.
    """
    job = jobs[job_id]
    ref = "https://www.pornhub.com/view_video.php?viewkey=" + viewkey
    tmpdir = tempfile.mkdtemp(prefix="addurl-")
    try:
        page_path = os.path.join(tmpdir, "page.html")
        cookie = os.path.join(tmpdir, "cookies.txt")
        subprocess.run(["curl", "-s", "-A", PH_UA, "-c", cookie,
                        ref, "-o", page_path], timeout=120)
        with open(page_path, encoding="utf-8", errors="ignore") as f:
            page = f.read()
        gm = _ph_mp4_url(page)
        if not gm:
            raise RuntimeError("no mp4 definition on the page "
                               "(bad viewkey, or Pornhub changed)")
        defs_path = os.path.join(tmpdir, "defs.json")
        subprocess.run(["curl", "-s", "-A", PH_UA, "-b", cookie,
                        "-e", ref, gm, "-o", defs_path], timeout=120)
        mp4 = None
        try:
            with open(defs_path, encoding="utf-8",
                      errors="ignore") as f:
                defs = json.load(f)
            cands = [d for d in defs
                     if d.get("format") == "mp4" and d.get("videoUrl")]
            cands.sort(key=lambda d: int(d.get("quality", "0") or 0))
            if cands:
                mp4 = html_mod.unescape(cands[0]["videoUrl"])
        except (ValueError, OSError):
            pass
        if not mp4:
            mp4 = gm
        m = re.search(r"<title>(.*?)</title>", page, re.S)
        title = html_mod.unescape(m.group(1)).strip() if m else ""
        title = re.sub(r"\s*-\s*Pornhub(\.com)?\s*$", "", title)
        name = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:80]
        if not name:
            name = "pornhub-" + viewkey
        name += ".mp4"
        dest = os.path.join(POOL, name)
        n = 2
        while os.path.exists(dest):
            dest = os.path.join(POOL, "%s-%d.mp4" % (name[:-4], n))
            n += 1
        job["log"].append("downloading %s\n" % os.path.basename(dest))
        raw = os.path.join(tmpdir, "raw.mp4")
        r = subprocess.run(
            ["curl", "-s", "-L", "--limit-rate", "550k", "-A", PH_UA,
             "-b", cookie, "-e", ref, "-o", raw, mp4],
            timeout=3600)
        if r.returncode != 0 or not os.path.isfile(raw) \
                or os.path.getsize(raw) < 100000:
            raise RuntimeError("download failed (curl %d)"
                               % r.returncode)
        ff = FFMPEG
        env = dict(os.environ, LD_LIBRARY_PATH=FFMPEG_LIB)
        tmp_out = os.path.join(POOL, ".addurl-" + os.path.basename(dest))
        r = subprocess.run(
            [ff, "-y", "-v", "error", "-i", raw, "-ss", "4",
             "-c", "copy", "-avoid_negative_ts", "make_zero", tmp_out],
            capture_output=True, text=True, env=env, timeout=600)
        if r.returncode == 0 and os.path.getsize(tmp_out) > 100000:
            os.replace(tmp_out, dest)
        else:
            if os.path.exists(tmp_out):
                os.remove(tmp_out)
            shutil.copyfile(raw, dest)
        job["output"] = os.path.basename(dest)
        job["url"] = "/poolvideo?name=" + urllib.parse.quote(
            os.path.basename(dest))
        job["status"] = "done"
        job["log"].append("added %s (%d bytes)\n"
                          % (os.path.basename(dest),
                             os.path.getsize(dest)))
        threading.Thread(target=index_pool, daemon=True).start()
    except Exception as e:
        job["status"] = "error"
        job["log"].append("add-from-url failed: %s\n" % e)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        save_jobs()


def run_roulette(job_id, category):
    """One-shot roulette video: wheel intro landing on `category`,
    then that family's PMV session, joined into a single file."""
    job = jobs[job_id]
    family = ROULETTE_FAMILY.get(category, category)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out_name = "roulette-%s-%s.mp4" % (category, stamp)
    job["output"] = out_name
    save_jobs()
    env = dict(os.environ, LD_LIBRARY_PATH=FFMPEG_LIB)
    try:
        steps = [
            ["python3", "-u",
             os.path.join(COMP_UI_DIR, "roulette_intro.py"), category],
            ["python3", "-u",
             os.path.join(COMP_UI_DIR, "build_pmv_style.py"),
             PMV_TRACK, family],
        ]
        for cmd in steps:
            if _run_logged(job, cmd, env) != 0:
                job["status"] = "failed"
                job["log"].append("step failed: %s\n" % cmd[2])
                save_jobs()
                return
        cands = sorted(
            (f for f in os.listdir(TNG)
             if f.startswith("pmv-style-%s-" % family)
             and f.endswith(".mp4")),
            key=lambda f: os.path.getmtime(os.path.join(TNG, f)))
        if not cands:
            job["status"] = "failed"
            job["log"].append("family build produced no file\n")
            save_jobs()
            return
        pmv = os.path.join(TNG, cands[-1])
        out_path = os.path.join(TNG, out_name)
        fc = ("[0:v]fps=30,scale=1280:720,setsar=1[v0];"
              "[1:v]fps=30,scale=1280:720,setsar=1[v1];"
              "[v0][0:a][v1][1:a]concat=n=2:v=1:a=1[v][a]")
        rc = _run_logged(job, [
            FFMPEG, "-y", "-v", "error", "-i", "/tmp/roulette-intro.mp4",
            "-i", pmv, "-filter_complex", fc, "-map", "[v]",
            "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-b:a", "160k", out_path], env)
        if rc != 0 or not os.path.isfile(out_path):
            job["status"] = "failed"
            job["log"].append("join failed\n")
            save_jobs()
            return
    except Exception as e:
        job["status"] = "failed"
        job["log"].append("error: %s\n" % e)
        save_jobs()
        return
    job["log"].append("built, resolving Jellyfin link...\n")
    item_id = None
    for attempt in range(JF_PASSES):
        if attempt:
            restart_jellyfin(job)
        else:
            trigger_scan(job)
        for _ in range(JF_POLLS):
            item_id = jf_item_id(out_name)
            if item_id:
                break
            time.sleep(JF_GAP)
        if item_id:
            break
    if item_id:
        job["link"] = "%s/web/index.html#!/details?id=%s" % (JF_URL,
                                                             item_id)
        _append_playlist(job, item_id)
        job["status"] = "done"
    else:
        job["status"] = "done_no_link"
    save_jobs()


def _append_playlist(job, item_id):
    try:
        import urllib.request
        conn = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
        key = conn.execute(
            "SELECT AccessToken FROM ApiKeys LIMIT 1").fetchone()[0]
        conn.close()
        req = urllib.request.Request(
            "%s/Playlists/%s/Items?ids=%s&userId=%s"
            % (JF_LOCAL, PMV_PLAYLIST_ID, item_id, USER_ID),
            data=b"", method="POST",
            headers={"Authorization": 'MediaBrowser Token="%s"' % key,
                     "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()
        job["log"].append("appended to PMV Style Sessions\n")
    except Exception as e:
        job["log"].append("playlist append failed: %s\n" % e)


def existing_roulette(category):
    """A random existing pool clip tagged with this category.
    Build-free mode plays it directly -- no session, no build."""
    idx = pool_index_map()
    cands = [name for name, v in idx.items()
             if category in v["acts"]
             and name.lower().endswith((".mp4", ".mov", ".webm"))
             and os.path.isfile(os.path.join(POOL, name))]
    if not cands:
        return None
    import random as _random
    name = _random.choice(cands)
    return {"output": name, "category": category,
            "url": "/poolvideo?name=" + urllib.parse.quote(name),
            "link": None}


PAGE = r"""<!DOCTYPE html>
<html><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Random Comp</title>
<style>
:root{--bg:#111;--fg:#eee;--mut:#9a9a9a;--line:#333;--acc:#7b2ff7;
--ok:#7f7;--warn:#ff9;--bad:#f77}
*{box-sizing:border-box}
body{font-family:system-ui,sans-serif;background:var(--bg);color:var(--fg);
margin:0 auto;padding:10px 12px 40px;max-width:1100px;
-webkit-text-size-adjust:100%}
h1{font-size:20px;margin:4px 0 10px}
.small{color:var(--mut);font-size:13px}
.tabs{display:flex;gap:6px;position:sticky;top:0;z-index:9;background:var(--bg);
padding:6px 0 8px;border-bottom:1px solid var(--line)}
.tabs button{flex:1;font-size:16px;min-height:46px;padding:10px 6px;
background:#1c1c1c;color:var(--fg);border:1px solid var(--line);border-radius:10px}
.tabs button.on{background:var(--acc);border-color:var(--acc);color:#fff;font-weight:600}
section{display:none;padding-top:12px}
section.on{display:block}
.seg{display:flex;gap:6px;margin-bottom:12px}
.seg button{flex:1;min-height:46px;font-size:15px;background:#1c1c1c;color:var(--fg);
border:1px solid var(--line);border-radius:10px}
.seg button.on{background:var(--acc);border-color:var(--acc);color:#fff;font-weight:600}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:10px 0}
.lbl{min-width:74px;font-size:15px;color:var(--mut)}
.stepper{display:flex;align-items:center;gap:8px}
.stepper button{width:52px;height:48px;font-size:24px;background:#222;color:var(--fg);
border:1px solid var(--line);border-radius:10px}
input,select{font-size:16px;padding:10px;min-height:46px;border-radius:8px;
border:1px solid var(--line);background:#222;color:var(--fg)}
input[type=number]{width:78px;text-align:center}
select{max-width:100%}
button.big{width:100%;min-height:52px;font-size:19px;background:var(--acc);color:#fff;
border:0;border-radius:12px;margin-top:14px}
button.big:disabled{opacity:.45}
button.ghost{min-height:46px;padding:10px 16px;font-size:16px;background:#222;
color:var(--fg);border:1px solid var(--line);border-radius:10px}
.pick{display:flex;align-items:center;gap:8px;min-height:52px}
.pick img{width:86px;height:54px;object-fit:cover;border-radius:8px;
border:2px solid var(--acc);background:#000}
.pick .none{color:var(--mut);font-size:14px}
.log{background:#000;color:#0f0;padding:12px;border-radius:10px;white-space:pre-wrap;
font-family:monospace;font-size:12px;max-height:320px;overflow:auto;margin-top:14px}
.result{margin-top:12px;font-size:16px}
a{color:#8ab4ff}
.poolbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.poolbar input[type=file]{flex:1 1 240px;font-size:14px;padding:8px}
.msg{margin-top:10px;font-size:15px;line-height:1.5}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));
gap:10px;margin-top:12px}
.cell{background:#1a1a1a;border:2px solid var(--line);border-radius:10px;
padding:0;overflow:hidden;text-align:left;color:inherit}
.cell img{display:block;width:100%;height:88px;object-fit:cover;background:#000}
.cell .ph{display:block;width:100%;height:88px;background:#000}
.cell .nm{display:block;font-size:11px;padding:4px 6px 6px;color:var(--mut);
white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cell.sel{border-color:var(--acc)}
.cell.sel .nm{color:var(--fg)}
.cellwrap{position:relative}
.cellwrap .cell{width:100%;height:100%}
.playbtn{position:absolute;top:6px;right:6px;width:40px;height:40px;
border-radius:50%;border:1px solid #fff8;background:#000a;color:#fff;
font-size:17px;line-height:1;cursor:pointer;z-index:2}
.player{position:fixed;inset:0;z-index:40;background:#000e;display:none;
flex-direction:column}
.player.on{display:flex}
.player video,.player img{flex:1;min-height:0;width:100%;object-fit:contain;background:#000}
.playerbar{display:flex;gap:10px;align-items:center;padding:10px 12px;
background:#181818}
.playerbar .nm{flex:1;font-size:14px;overflow:hidden;text-overflow:ellipsis;
white-space:nowrap}
.playerbar button{min-height:44px;padding:0 18px;border-radius:10px;
border:1px solid var(--line);background:#262626;color:var(--fg);font-size:15px}
.list{margin-top:12px;display:flex;flex-direction:column;gap:10px}
.item{display:flex;gap:10px;align-items:center;background:#1a1a1a;
border:1px solid var(--line);border-radius:10px;padding:8px}
.item img{width:120px;height:72px;object-fit:cover;border-radius:8px;background:#000}
.sheet{position:fixed;left:0;right:0;bottom:0;z-index:20;background:#181818;
border-top:1px solid var(--line);padding:12px 12px calc(12px + env(safe-area-inset-bottom));
box-shadow:0 -8px 24px #0009}
.sheethead{display:flex;gap:10px;align-items:center;margin-bottom:10px}
.sheethead img{width:96px;height:60px;object-fit:cover;border-radius:8px;background:#000}
.sheetacts{display:flex;gap:8px;flex-wrap:wrap}
.sheetacts button{flex:1 1 130px;min-height:50px;font-size:16px;border-radius:12px;
border:1px solid var(--line);background:#262626;color:var(--fg)}
.sheetacts button.bad{background:#3a1414;border-color:#5a2020;color:var(--bad)}
.sub{font-size:16px;margin:22px 0 4px}
.cell .meta{display:block;font-size:11px;padding:0 6px 6px;color:var(--mut);
white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tagrow{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.tagrow input[type=text]{flex:1 1 180px;font-size:15px;padding:8px;min-height:44px}
.tagrow select{min-height:44px;padding:8px}
@media (orientation:landscape){
 .grid{grid-template-columns:repeat(auto-fill,minmax(150px,1fr))}
 .cell img,.cell .ph{height:112px}
 .tabs{position:static}
}
</style></head>
<body>
<h1>Random Comp</h1>

<div class="tabs">
  <button id="tab-build" class="on" onclick="show('build')">Build</button>
  <button id="tab-pool" onclick="show('pool')">Pool <span id="poolcount"></span></button>
  <button id="tab-story" onclick="show('story')">Story</button>
  <button id="tab-roulette" onclick="show('roulette')">Roulette</button>
  <button id="tab-recents" onclick="show('recents')">Recents</button>
</div>

<section id="sec-build" class="on">
  <div class="seg">
    <button id="mode-random" class="on" onclick="setMode('random')">Random mix</button>
    <button id="mode-pin" onclick="setMode('pin')">Pin one panel</button>
  </div>

  <div id="randomrows">
    <div class="row">
      <span class="lbl">Chunks</span>
      <div class="stepper">
        <button type="button" onclick="step('chunks',-1)">&minus;</button>
        <input id="chunks" type="number" value="8" min="1" max="20" inputmode="numeric"
 onchange="clamp('chunks',1,20)">
        <button type="button" onclick="step('chunks',1)">+</button>
      </div>
      <span class="small" id="chunkinfo"></span>
    </div>
  </div>

  <div class="row">
    <span class="lbl">Featured</span>
    <div class="pick" id="featpick"></div>
    <span class="small">one pool file weighted into this mix</span>
  </div>

  <div id="pinrows" style="display:none">
    <div class="row">
      <span class="lbl">Layout</span>
      <select id="playout" onchange="fillSlots()">
        <option value="triple" selected>triple</option>
        <option value="double">double</option>
        <option value="quad">quad</option>
        <option value="corners">corners</option>
        <option value="double-h">double-h</option>
        <option value="single">single</option>
      </select>
    </div>
    <div class="row">
      <span class="lbl">Pin slot</span>
      <select id="pinslot"></select>
      <span class="small">which panel the pin holds for the whole comp</span>
    </div>
    <div class="row">
      <span class="lbl">Hold</span>
      <div class="stepper">
        <button type="button" onclick="step('hold',-5)">&minus;</button>
        <input id="hold" type="number" value="15" min="5" max="60" step="5" inputmode="numeric"
 onchange="clamp('hold',5,60)">
        <button type="button" onclick="step('hold',5)">+</button>
      </div>
      <span class="small">seconds each random panel holds</span>
    </div>
    <div class="row">
      <span class="lbl">Total</span>
      <div class="stepper">
        <button type="button" onclick="step('duration',-5)">&minus;</button>
        <input id="duration" type="number" value="120" min="5" max="600" step="5"
 inputmode="numeric" onchange="clamp('duration',5,600)">
        <button type="button" onclick="step('duration',5)">+</button>
      </div>
      <span class="small">seconds, whole comp</span>
    </div>
    <div class="row">
      <span class="lbl">Pin</span>
      <div class="pick" id="pinpick"></div>
      <span class="small">required &mdash; pick it from the Pool tab</span>
    </div>
  </div>

  <button class="big" id="go" onclick="start()">Make a random comp</button>
  <div class="result" id="result"></div>
  <div class="log" id="log" style="display:none"></div>
  <div class="small" style="margin-top:10px">Every build is also saved as a
text log: <a href="/logs" target="_blank">all build logs</a>.</div>
</section>

<section id="sec-pool">
  <div class="poolbar">
    <input type="file" id="files" multiple accept="video/*,image/*,.gif">
    <button class="ghost" id="up" onclick="upload()">Add to pool</button>
  </div>
  <div class="poolbar" style="margin-top:8px">
    <input type="url" id="phurl" placeholder="Paste a Pornhub link&hellip;"
     autocomplete="off" style="flex:1 1 240px;font-size:15px;padding:10px;
     min-height:44px;border-radius:10px;border:1px solid var(--line);
     background:#1a1a1a;color:var(--fg)">
    <button class="ghost" id="addurl" onclick="addUrl()">Add from URL</button>
  </div>
  <div class="msg" id="upmsg"></div>
  <div class="small" style="margin-top:8px">Tap a file for actions.
Thumbnails are made once and cached.</div>
  <div class="grid" id="grid"></div>
</section>

<section id="sec-story">
  <div class="small" id="coverage">Reading the pool index&hellip;</div>

  <h2 class="sub">Automatic session</h2>
  <div class="row">
    <span class="lbl">Length</span>
    <div class="stepper">
      <button type="button" onclick="step('sminutes',-1)">&minus;</button>
      <input id="sminutes" type="number" value="6" min="1" max="30"
 inputmode="numeric" onchange="clamp('sminutes',1,30)">
      <button type="button" onclick="step('sminutes',1)">+</button>
    </div>
    <span class="small">minutes, 15s a chunk</span>
  </div>
  <div class="row">
    <span class="lbl">Arc</span>
    <select id="sarc">
      <option value="slow-build" selected>slow start &rarr; intense finish</option>
      <option value="steady">steady, already warmed up</option>
      <option value="waves">edging waves</option>
    </select>
  </div>
  <div class="row">
    <span class="lbl">Layout</span>
    <select id="slayout">
      <option value="single" selected>single (full screen)</option>
      <option value="double">double (two clips)</option>
      <option value="triple">triple (clip + still centre)</option>
    </select>
  </div>
  <button class="big" id="sgo" onclick="storyStart('auto')">Build the session</button>

  <h2 class="sub">Build it yourself</h2>
  <div class="small">Tap clips below to add them to the session in
order. Each one is a 15s chunk.</div>
  <div class="list" id="session"></div>
  <div class="row">
    <span class="lbl">Layout</span>
    <select id="mlayout">
      <option value="single" selected>single (full screen)</option>
      <option value="double">double (two clips)</option>
      <option value="triple">triple (clip + still centre)</option>
    </select>
    <button class="ghost" type="button" onclick="session=[];renderSession()">Clear</button>
  </div>
  <button class="big" id="mgo" onclick="storyStart('manual')">Build my session</button>
  <div class="grid" id="storygrid"></div>

  <div class="result" id="sresult"></div>
  <div class="log" id="slog" style="display:none"></div>
</section>

<section id="sec-roulette">
  <div class="small">Every category in the pool, one wheel. Spin it --
where it lands is what you get: the wheel, the reveal, then the
session, one video that just plays.</div>
  <div style="text-align:center;margin:12px 0">
    <canvas id="wheel" width="640" height="640"
      style="max-width:92vw;height:auto"></canvas>
  </div>
  <div class="row" style="justify-content:center">
    <label class="small"><input type="checkbox" id="buildfree">
    Build-free: just play an existing clip from that genre</label>
  </div>
  <button class="big" id="spin" onclick="spinWheel()">Spin the wheel</button>
  <div class="result" id="rresult"></div>
  <video id="rplayer" controls autoplay playsinline
    style="display:none;width:100%;margin-top:10px;background:#000"></video>
  <div class="log" id="rlog" style="display:none"></div>
</section>

<section id="sec-recents">
  <div class="small">Newest comps in <code>tng-vialle/</code>. The link
opens the item in Jellyfin.</div>
  <div class="list" id="recents"></div>
</section>

<div class="player" id="player">
  <video id="playervid" controls playsinline style="display:none"></video>
  <img id="playerimg" alt="" style="display:none">
  <div class="playerbar">
    <span class="nm" id="playername"></span>
    <button type="button" onclick="closePlayer()">Close</button>
  </div>
</div>

<div class="sheet" id="sheet" style="display:none">
  <div class="sheethead">
    <img id="sheetimg" alt="">
    <div>
      <div id="sheetname"></div>
      <div class="small" id="sheetmeta"></div>
    </div>
  </div>
  <div class="tagrow">
    <input type="text" id="tagacts" placeholder="acts, comma separated"
 autocomplete="off">
    <select id="tagint">
      <option value="">intensity</option>
      <option value="1">1 tease</option>
      <option value="2">2 warm</option>
      <option value="3">3 building</option>
      <option value="4">4 intense</option>
      <option value="5">5 finish</option>
    </select>
    <button class="ghost" type="button" onclick="saveTags()">Save tags</button>
    <span class="small" id="tagmsg"></span>
  </div>
  <div class="sheetacts">
    <button type="button" onclick="playSel()">&#9654; Play</button>
    <button type="button" onclick="useAs('feat')">Feature it</button>
    <button type="button" onclick="useAs('pin')">Pin it</button>
    <button type="button" class="bad" onclick="removeSel()">Remove</button>
    <button type="button" onclick="closeSheet()">Close</button>
  </div>
</div>

<script>
let pool=[], feat=null, pin=null, mode='random', sel=null, job=null, timer=null;
const PIN_SLOTS={single:['only'],double:['left','right'],
  'double-h':['top','bottom'],triple:['side','center'],
  quad:['tl','tr','bl','br'],corners:['video','center']};
const PIN_DEFAULTS={single:'only',double:'left','double-h':'top',
  triple:'center',quad:'tl',corners:'center'};

function esc(s){
  return String(s).replace(/[&<>"']/g,c=>(
    {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function mb(b){return (b/1048576).toFixed(1)+' MB';}
function byid(id){return document.getElementById(id);}
function thumb(name,mtime){return '/thumb?name='+encodeURIComponent(name)+(mtime?'&v='+Math.round(mtime*1000):'');}

function show(which){
  for(const t of ['build','pool','story','roulette','recents']){
    byid('sec-'+t).classList.toggle('on',t===which);
    byid('tab-'+t).classList.toggle('on',t===which);
  }
  closeSheet();
  if(which==='recents') loadRecents();
  if(which==='story') loadStory();
  if(which==='roulette') drawWheel(wheelRot);
}
function setMode(m){
  mode=m;
  byid('mode-random').classList.toggle('on',m==='random');
  byid('mode-pin').classList.toggle('on',m==='pin');
  byid('pinrows').style.display=m==='pin'?'block':'none';
  byid('randomrows').style.display=m==='random'?'block':'none';
  if(m==='pin') fillSlots();
  if(m==='pin'&&!pin)
    byid('result').textContent='Pick the pin file in the Pool tab first.';
}
function step(id,d){
  const el=byid(id);
  let v=(parseInt(el.value,10)||0)+d;
  el.value=Math.max(+el.min,Math.min(+el.max,v));
  info();
}
function clamp(id,lo,hi){
  const el=byid(id);
  let v=parseInt(el.value,10);
  if(isNaN(v)) v=lo;
  el.value=Math.max(lo,Math.min(hi,v));
  info();
}
function info(){
  byid('chunkinfo').textContent=byid('chunks').value+' chunks = '
    +(byid('chunks').value*15)+'s';
}
function fillSlots(){
  const layout=byid('playout').value, selEl=byid('pinslot'), cur=selEl.value;
  selEl.innerHTML=PIN_SLOTS[layout].map(s=>'<option value="'+s+'">'+s+'</option>')
    .join('');
  if(PIN_SLOTS[layout].includes(cur)) selEl.value=cur;
  else selEl.value=PIN_DEFAULTS[layout];
}

async function loadPool(){
  try{
    const r=await fetch('/pool');
    pool=await r.json();
  }catch(e){ pool=[]; }
  byid('poolcount').textContent='('+pool.length+')';
  renderGrid(); renderPicks(); renderStoryGrid();
}
function renderGrid(){
  byid('grid').innerHTML=pool.map(c=>
    '<div class="cellwrap"><button type="button" class="cell'
    +(sel===c.name?' sel':'')+'" data-name="'+esc(c.name)+'">'
    +'<img loading="lazy" decoding="async" src="'+thumb(c.name,c.mtime)+'" alt="">'
    +'<span class="nm">'+esc(c.name)+'</span>'
    +'<span class="meta">'+dur(c.duration)+' '+pips(c.intensity)
    +(c.acts&&c.acts.length?' '+esc(c.acts.join(', ')):'')
    +'</span></button>'
    +'<button type="button" class="playbtn" data-play="'+esc(c.name)
    +'" aria-label="Play '+esc(c.name)+'">&#9654;</button></div>'
  ).join('')||'<div class="small">pool is empty &mdash; add clips or stills above</div>';
}
function renderPicks(){
  const f=pool.find(c=>c.name===feat);
  byid('featpick').innerHTML=f
    ?'<img src="'+thumb(f.name,f.mtime)+'" alt=""><span class="small">'+esc(f.name)
     +'</span> <button class="ghost" type="button" onclick="clearPick(\'feat\')">clear</button>'
    :'<span class="none">none (fully random) &mdash; pick one in the Pool tab</span>';
  const p=pool.find(c=>c.name===pin);
  byid('pinpick').innerHTML=p
    ?'<img src="'+thumb(p.name,p.mtime)+'" alt=""><span class="small">'+esc(p.name)
     +'</span> <button class="ghost" type="button" onclick="clearPick(\'pin\')">clear</button>'
    :'<span class="none">nothing pinned</span>';
}
function clearPick(kind){
  if(kind==='feat') feat=null; else pin=null;
  renderPicks();
}

byid('grid').addEventListener('click',e=>{
  const pb=e.target.closest('[data-play]');
  if(pb){ playPool(pb.dataset.play); return; }
  const b=e.target.closest('.cell');
  if(!b) return;
  openSheet(b.dataset.name);
});
function playPool(name){
  const c=pool.find(x=>x.name===name)||{};
  const vid=byid('playervid'), img=byid('playerimg');
  byid('playername').textContent=name;
  if(/\.(mp4|mov|webm)$/i.test(name)){
    img.style.display='none'; img.removeAttribute('src');
    vid.style.display='block';
    vid.src='/poolvideo?name='+encodeURIComponent(name);
    vid.play().catch(()=>{});
  }else{
    vid.pause(); vid.removeAttribute('src'); vid.style.display='none';
    img.style.display='block';
    img.src='/poolvideo?name='+encodeURIComponent(name);
  }
  byid('player').classList.add('on');
}
function playSel(){ if(sel) playPool(sel); }
function closePlayer(){
  const vid=byid('playervid');
  vid.pause(); vid.removeAttribute('src'); vid.load();
  byid('playerimg').removeAttribute('src');
  byid('player').classList.remove('on');
}
document.addEventListener('keydown',e=>{
  if(e.key==='Escape') closePlayer();
});
function openSheet(name){
  sel=name;
  const c=pool.find(x=>x.name===name)||{name:name,size:0};
  byid('sheetimg').src=thumb(name,c.mtime);
  byid('sheetname').textContent=name;
  let meta=mb(c.size);
  if(c.kind) meta+=' &middot; '+esc(c.kind);
  if(c.duration) meta+=' &middot; '+dur(c.duration);
  if(c.intensity) meta+=' &middot; '+pips(c.intensity);
  if(c.acts&&c.acts.length) meta+=' &middot; '+esc(c.acts.join(', '));
  if(feat===name) meta+=' &middot; featured';
  if(pin===name) meta+=' &middot; pinned';
  byid('sheetmeta').innerHTML=meta;
  byid('tagacts').value=(c.acts||[]).join(', ');
  byid('tagint').value=c.intensity||'';
  byid('tagmsg').textContent=c.tag_source==='rob'?'your tags'
    :c.tag_source==='data'?'tagged by Data -- correct them here'
    :'auto-tagged -- correct them here';
  byid('sheet').style.display='block';
  renderGrid();
}
function closeSheet(){
  sel=null;
  byid('sheet').style.display='none';
  renderGrid();
}
function useAs(kind){
  if(!sel) return;
  if(kind==='pin'&&!pool.some(c=>c.name===sel&&c.pinnable)){
    byid('sheetmeta').innerHTML='<span style="color:var(--warn)">'
      +'that file is not pinnable</span>';
    return;
  }
  if(kind==='feat') feat=sel; else { pin=sel; setMode('pin'); }
  renderPicks();
  show('build');
}
async function removeSel(){
  if(!sel) return;
  const name=sel;
  if(!confirm('Remove '+name+' from the pool?')) return;
  closeSheet();
  try{
    const r=await fetch('/delete',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name})});
    const j=await r.json();
    if(!r.ok)
      byid('upmsg').innerHTML='<b style="color:var(--bad)">Remove failed: '
        +esc(j.error||r.status)+'</b>';
    if(feat===name) feat=null;
    if(pin===name) pin=null;
  }catch(e){}
  loadPool();
}


async function addUrl(){
  const inp=byid('phurl'), msg=byid('upmsg');
  const url=inp.value.trim();
  if(!url){ msg.textContent='Paste a Pornhub link first.'; return; }
  byid('addurl').disabled=true;
  msg.textContent='Starting download\u2026';
  try{
    const r=await fetch('/addurl',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({url:url})});
    const j=await r.json();
    if(!r.ok){ msg.textContent=j.error||'Could not start.'; return; }
    inp.value='';
    for(;;){
      await new Promise(res=>setTimeout(res,4000));
      const s=await (await fetch('/status?id='+j.id)).json();
      if(s.status==='done'){
        msg.innerHTML='Added <b>'+esc(s.output)+'</b> to the pool.';
        loadPool();
        break;
      }
      if(s.status==='error'){
        msg.textContent='Download failed -- check the link and retry.';
        break;
      }
      msg.textContent='Downloading\u2026 (rate-limited, a few minutes)';
    }
  }catch(e){ msg.textContent='Add from URL failed: '+e; }
  finally{ byid('addurl').disabled=false; }
}
async function upload(){
  const inp=byid('files'), msg=byid('upmsg');
  if(!inp.files.length){
    msg.innerHTML='<b style="color:var(--warn)">Pick files first.</b>'; return;
  }
  const names=[...inp.files].map(f=>f.name);
  const fd=new FormData();
  for(const f of inp.files) fd.append('file',f);
  byid('up').disabled=true;
  msg.innerHTML='Uploading '+names.length+' file(s), '+
    names.map(esc).join(', ')+' &hellip;';
  try{
    const r=await fetch('/upload',{method:'POST',body:fd});
    const j=await r.json();
    if(!r.ok){
      msg.innerHTML='<b style="color:var(--bad)">Upload failed: '
        +esc(j.error||('HTTP '+r.status))+'</b>';
    }else{
      const saved=(j.saved||[]).map(s=>s.name);
      let html=saved.length
        ?'<b style="color:var(--ok)">Added to pool: '+saved.map(esc).join(', ')+'</b>'
        :'<b style="color:var(--bad)">The server saved none of those files.</b> '
         +'<span class="small">Try fewer or smaller files.</span>';
      html+='<br><span class="small">Pool is now '+(j.pool_count||0)+' files.</span>';
      if(j.skipped&&j.skipped.length)
        html+='<br><span style="color:var(--warn)">Skipped (not a video/still): '
          +j.skipped.map(esc).join(', ')+'</span>';
      msg.innerHTML=html;
    }
  }catch(e){
    msg.innerHTML='<b style="color:var(--bad)">Upload failed: '+esc(e)
      +'</b> <span class="small">The connection dropped before the file '
      +'arrived whole. Try one or two files at a time.</span>';
  }
  byid('up').disabled=false;
  inp.value='';
  loadPool();
}

async function loadRecents(){
  let list=[];
  try{
    const r=await fetch('/recents'); list=await r.json();
  }catch(e){}
  byid('recents').innerHTML=list.map(c=>{
    const d=new Date(c.mtime*1000).toLocaleString();
    const label=c.link?'<a href="'+esc(c.link)+'">'+esc(c.name)+'</a>':esc(c.name);
    return '<div class="item"><img loading="lazy" decoding="async" '
      +'src="/outthumb?name='+encodeURIComponent(c.name)+'&v='+Math.round(c.mtime*1000)+'" alt="">'
      +'<div>'+label+'<br><span class="small">'+mb(c.size)+' &middot; '+d
      +(c.link?'':' &middot; not indexed yet')+'</span></div></div>';
  }).join('')||'<div class="small">none yet</div>';
}

async function start(){
  const res=byid('result'), log=byid('log');
  let body;
  if(mode==='pin'){
    if(!pin){ res.textContent='Pick the pin file in the Pool tab first.'; return; }
    body={pinned:true,
      layout:byid('playout').value, pin:pin,
      pin_slot:byid('pinslot').value,
      hold:parseInt(byid('hold').value,10)||15,
      duration:parseInt(byid('duration').value,10)||120};
  }else{
    body={chunks:parseInt(byid('chunks').value,10)||8, featured:feat};
  }
  byid('go').disabled=true;
  res.textContent='Building...';
  log.style.display='block'; log.textContent='';
  try{
    const r=await fetch('/build',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)});
    const j=await r.json();
    if(!r.ok){
      res.textContent='Could not start: '+(j.error||r.status);
      byid('go').disabled=false; return;
    }
    job=j.id;
    clearInterval(timer);
    timer=setInterval(()=>poll('result','log',['go']),2000);
  }catch(e){
    res.textContent='Could not start the build: '+e;
    byid('go').disabled=false;
  }
}
async function poll(resId,logId,btnIds){
  const enable=()=>btnIds.forEach(id=>byid(id).disabled=false);
  let j;
  try{
    const r=await fetch('/status?id='+job); j=await r.json();
    if(j.error){
      clearInterval(timer); enable();
      byid(resId).textContent='This page lost track of the build ('
        +j.error+'). The comp may still be built -- check the Recents '
        'tab, or /logs for the saved build logs.';
      loadRecents(); return;
    }
  }catch(e){ return; }
  const log=byid(logId);
  log.textContent=(j.log||[]).join('');
  log.scrollTop=log.scrollHeight;
  if(j.status==='running') return;
  clearInterval(timer);
  enable();
  const res=byid(resId);
  const saved=j.log_file?' <a href="/logfile?id='
    +encodeURIComponent(j.log_file)+'">saved log</a>':'';
  if(j.status==='done'&&j.link)
    res.innerHTML='Done: <a href="'+esc(j.link)+'">'+esc(j.output)+'</a>';
  else if(j.status==='done_no_link')
    res.innerHTML='Built '+esc(j.output)+' but Jellyfin has not indexed it '
      +'yet. Check the Recents tab in a minute.'+saved;
  else if(j.status==='interrupted')
    res.innerHTML='Build interrupted: the build server restarted while it '
      +'was running. '+esc(j.output||'')+' may be half built. '+saved;
  else
    res.innerHTML='Build failed -- see the log above.'+saved;
  loadRecents();
}


// ---- story sessions ----
let session=[];
function pips(n){
  if(!n) return '';
  return '●'.repeat(n)+'○'.repeat(5-n);
}
function dur(s){
  if(s==null) return '';
  s=Math.round(s);
  return Math.floor(s/60)+':'+String(s%60).padStart(2,'0');
}
async function loadStory(){
  renderSession();
  renderStoryGrid();
  try{
    const r=await fetch('/coverage');
    const c=await r.json();
    const bands=[1,2,3,4,5].map(i=>
      i+': '+(c.by_intensity[i]||0)).join(' &middot; ');
    let html='<b>'+c.clips+' clips</b>, '+c.stills+' stills indexed. '
      +'Intensity '+bands+'.';
    if(c.gaps&&c.gaps.length)
      html+='<br><span style="color:var(--warn)">Gaps: '
        +c.gaps.map(esc).join('; ')
        +'.</span> <span class="small">Ask Data to source clips '
        +'for a gap and they land in the pool tagged.</span>';
    else
      html+='<br><span style="color:var(--ok)">No coverage gaps.</span>';
    byid('coverage').innerHTML=html;
  }catch(e){
    byid('coverage').textContent='Could not read the pool index.';
  }
}
function renderStoryGrid(){
  const clips=pool.filter(c=>c.kind==='clip'||c.kind==='gif');
  byid('storygrid').innerHTML=clips.map(c=>
    '<button type="button" class="cell" data-add="'+esc(c.name)+'">'
    +'<img loading="lazy" decoding="async" src="'+thumb(c.name,c.mtime)+'" alt="">'
    +'<span class="nm">'+esc(c.name)+'</span>'
    +'<span class="meta">'+dur(c.duration)+' '+pips(c.intensity)
    +(c.acts&&c.acts.length?' '+esc(c.acts.join(', ')):'')
    +'</span></button>'
  ).join('')||'<div class="small">no clips indexed yet</div>';
}
function renderSession(){
  byid('session').innerHTML=session.map((name,i)=>{
    const c=pool.find(x=>x.name===name)||{name:name};
    return '<div class="item"><img src="'+thumb(name,c.mtime)+'" alt="">'
      +'<div style="flex:1"><b>'+(i+1)+'.</b> '+esc(name)
      +'<br><span class="small">'+dur(c.duration)+' '+pips(c.intensity)
      +(c.acts&&c.acts.length?' '+esc(c.acts.join(', ')):'')
      +'</span></div>'
      +'<button class="ghost" type="button" onclick="moveItem('+i+',-1)">&uarr;</button>'
      +'<button class="ghost" type="button" onclick="moveItem('+i+',1)">&darr;</button>'
      +'<button class="ghost" type="button" onclick="session.splice('+i+',1);renderSession()">&times;</button>'
      +'</div>';
  }).join('')||'<div class="small">session is empty &mdash; tap clips below</div>';
}
function moveItem(i,d){
  const j=i+d;
  if(j<0||j>=session.length) return;
  [session[i],session[j]]=[session[j],session[i]];
  renderSession();
}
async function storyStart(mode){
  const res=byid('sresult'), log=byid('slog');
  let body;
  if(mode==='manual'){
    if(!session.length){ res.textContent='Add some clips first.'; return; }
    body={mode:'manual', items:session.slice(),
          layout:byid('mlayout').value};
  }else{
    body={mode:'auto',
          minutes:parseInt(byid('sminutes').value,10)||6,
          arc:byid('sarc').value,
          layout:byid('slayout').value};
  }
  byid('sgo').disabled=true; byid('mgo').disabled=true;
  res.textContent='Building the session...';
  log.style.display='block'; log.textContent='';
  try{
    const r=await fetch('/story',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)});
    const j=await r.json();
    if(!r.ok){
      res.textContent='Could not start: '+(j.error||r.status);
      byid('sgo').disabled=false; byid('mgo').disabled=false;
      return;
    }
    job=j.id;
    if(j.picks&&j.picks.length)
      res.innerHTML='Session: '+j.picks.map(esc).join(' &rarr; ')
        +'<br>Building...';
    clearInterval(timer);
    timer=setInterval(()=>poll('sresult','slog',['sgo','mgo']),2000);
  }catch(e){
    res.textContent='Could not start the build: '+e;
    byid('sgo').disabled=false; byid('mgo').disabled=false;
  }
}
async function saveTags(){
  if(!sel) return;
  const acts=byid('tagacts').value.split(',').map(a=>a.trim())
    .filter(Boolean);
  const intensity=parseInt(byid('tagint').value,10)||null;
  try{
    const r=await fetch('/tag',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name:sel, acts:acts,
                           intensity:intensity})});
    const j=await r.json();
    byid('tagmsg').textContent=r.ok
      ?'Saved. Rescans will not overwrite your tags.'
      :'Save failed: '+(j.error||r.status);
    if(r.ok) loadPool();
  }catch(e){
    byid('tagmsg').textContent='Save failed: '+e;
  }
}

byid('storygrid').addEventListener('click',e=>{
  const b=e.target.closest('[data-add]');
  if(!b) return;
  session.push(b.dataset.add);
  renderSession();
});

fillSlots(); info();
loadPool();

// ---- category roulette ----
const CATS=['cumshot','oral','tease','edging','titfuck','fucking',
 'hotwife','blindfold','handjob','facial','deepthroat','gangbang',
 'rough','gloryhole','rimming','creampie','squirt','lesbian','solo',
 'anal','public','groping','roleplay','taboo','milf',
 'mature','threesome','massage','cosplay','hentai','footjob',
 'bondage','shower','pov','latina','ebony','lingerie','youngadult'];
const WCOLORS=['#d6285a','#7828b4','#1e78c8','#14a08c','#e68c1e',
 '#be1e32','#5a3cc8','#1eaa5a'];
let wheelRot=0, spinning=false;
function drawWheel(rot){
  const cv=byid('wheel'); if(!cv) return;
  const ctx=cv.getContext('2d'), cx=320, cy=320, r=300;
  const step=Math.PI*2/CATS.length;
  ctx.clearRect(0,0,640,640);
  for(let i=0;i<CATS.length;i++){
    const a0=rot+i*step-step/2-Math.PI/2, a1=a0+step;
    ctx.beginPath(); ctx.moveTo(cx,cy);
    ctx.arc(cx,cy,r,a0,a1); ctx.closePath();
    ctx.fillStyle=WCOLORS[i%WCOLORS.length]; ctx.fill();
    ctx.strokeStyle='#0f0a19'; ctx.lineWidth=2; ctx.stroke();
    ctx.save(); ctx.translate(cx,cy); ctx.rotate(rot+i*step-Math.PI/2);
    ctx.textAlign='right'; ctx.fillStyle='#fff';
    ctx.font='bold 19px system-ui,sans-serif';
    ctx.shadowColor='#000'; ctx.shadowBlur=3;
    ctx.fillText(CATS[i].toUpperCase(), r-14, 7);
    ctx.restore();
  }
  ctx.beginPath(); ctx.arc(cx,cy,62,0,Math.PI*2);
  ctx.fillStyle='#140c23'; ctx.fill();
  ctx.strokeStyle='#ffd25a'; ctx.lineWidth=4; ctx.stroke();
  ctx.fillStyle='#ffdc78'; ctx.textAlign='center';
  ctx.font='bold 24px system-ui,sans-serif';
  ctx.fillText('SPIN',cx,cy+8);
  ctx.beginPath();
  ctx.moveTo(cx-18,6); ctx.lineTo(cx+18,6); ctx.lineTo(cx,48);
  ctx.closePath(); ctx.fillStyle='#ffd75a'; ctx.fill();
  ctx.strokeStyle='#000'; ctx.lineWidth=2; ctx.stroke();
}
async function spinWheel(){
  if(spinning) return;
  spinning=true; byid('spin').disabled=true;
  byid('rplayer').style.display='none';
  const idx=Math.floor(Math.random()*CATS.length);
  const cat=CATS[idx], step=Math.PI*2/CATS.length;
  const start=wheelRot;
  const target=start - (start%(Math.PI*2)) + Math.PI*2*6 - idx*step;
  const t0=performance.now(), dur=7000;
  byid('rresult').textContent='Spinning...';
  await new Promise(res=>{
    function frame(now){
      const t=Math.min(1,(now-t0)/dur);
      const e=1-Math.pow(1-t,4);
      wheelRot=start+(target-start)*e;
      drawWheel(wheelRot);
      if(t<1) requestAnimationFrame(frame); else res();
    }
    requestAnimationFrame(frame);
  });
  if(byid('buildfree').checked){
    byid('rresult').innerHTML='<b>'+cat.toUpperCase()+'!</b> Picking a clip...';
    try{
      const r=await fetch('/roulette/existing?category='+encodeURIComponent(cat));
      const j=await r.json();
      if(j.error) throw new Error(j.error);
      byid('rresult').innerHTML='<b>'+cat.toUpperCase()+'</b> -- playing '+esc(j.output)+
        (j.link?' <a href="'+j.link+'" target="_blank">Open in Jellyfin</a>':'');
      const v=byid('rplayer');
      v.src=j.url||('/video?name='+encodeURIComponent(j.output));
      v.style.display='block';
      v.play().catch(()=>{});
    }catch(e){
      byid('rresult').textContent=e.message;
    }
    spinning=false; byid('spin').disabled=false;
    return;
  }
  byid('rresult').innerHTML='<b>'+cat.toUpperCase()+'!</b> Building your one-shot video (about 6 minutes)...';
  try{
    const r=await fetch('/roulette',{method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({category:cat})});
    const j=await r.json();
    if(j.error) throw new Error(j.error);
    pollRoulette(j.id,cat);
  }catch(e){
    byid('rresult').textContent='Failed: '+e.message;
    spinning=false; byid('spin').disabled=false;
  }
}
async function pollRoulette(id,cat){
  const log=byid('rlog'); log.style.display='block';
  while(true){
    await new Promise(r=>setTimeout(r,5000));
    let j;
    try{ j=await (await fetch('/status?id='+id)).json(); }
    catch(e){ continue; }
    log.textContent=(j.log||[]).slice(-14).join('');
    log.scrollTop=log.scrollHeight;
    if(j.status==='done'||j.status==='done_no_link'){
      byid('rresult').innerHTML='<b>'+cat.toUpperCase()+'</b> is ready.'+
        (j.link?' <a href="'+j.link+'" target="_blank">Open in Jellyfin</a>':'');
      const v=byid('rplayer');
      v.src='/video?name='+encodeURIComponent(j.output);
      v.style.display='block';
      v.play().catch(()=>{});
      break;
    }
    if(j.status==='failed'){
      byid('rresult').textContent='Build failed -- see the log.';
      break;
    }
  }
  spinning=false; byid('spin').disabled=false;
}
</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    # Every response below declares a Content-Length, so the socket can
    # be reused. The grid asks for a lot of thumbnails at once and one
    # connection each is slow on a phone.
    protocol_version = "HTTP/1.1"
    # A client that stalls mid-upload must not hold a worker forever.
    timeout = 120

    def log_message(self, *a):
        pass

    def _empty(self, code=404):
        """Bodyless response, with the length a keep-alive client
        needs to know the response is over."""
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _bytes(self, data, ctype, cache=None):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if cache:
            self.send_header("Cache-Control", cache)
        self.end_headers()
        self._write_body(data)

    def _write_body(self, body):
        """A browser giving up mid-response is normal, not a bug --
        keep those tracebacks out of the journal."""
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True

    def _read_json(self):
        """A small JSON body, never more than 64 KB."""
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            self.close_connection = True
            return {}
        if n <= 0:
            return {}
        if n > 65536:
            # Not ours. The body stays unread, so end this connection.
            self.close_connection = True
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    def _upload(self):
        """multipart/form-data, streamed to a spool file first. A
        dropped connection is reported instead of leaving a half
        written file in the pool, and a part is only renamed into place
        once it is fully written."""
        ctype = self.headers.get("Content-Type", "")
        m = re.search(r"boundary=([^;]+)", ctype)
        if not m:
            # The body is still on the wire; do not reuse this socket.
            self.close_connection = True
            self._json({"error": "need multipart boundary"}, 400)
            return
        spool, got = spool_body(self)
        if not got or got >= MAX_UPLOAD:
            # A short read can leave bytes unread on the socket.
            self.close_connection = True
            try:
                os.remove(spool)
            except OSError:
                pass
            if got >= MAX_UPLOAD:
                self._json({"error": "too large (%d MB max)"
                            % (MAX_UPLOAD // 1048576)}, 413)
            elif got:
                self._json({"error": "the upload did not finish -- the "
                                     "connection dropped part way "
                                     "through (%d MB received). Try "
                                     "fewer or smaller files."
                            % (got // 1048576)}, 400)
            else:
                self._json({"error": "empty upload"}, 400)
            return
        saved, skipped = [], []
        try:
            for fname, mm, first, last in parse_multipart(
                    spool, m.group(1).strip().encode()):
                name = safe_pool_name(fname)
                if not name:
                    skipped.append(fname)
                    continue
                tmp = os.path.join(POOL, name + ".part")
                dest = os.path.join(POOL, name)
                try:
                    # Explicit bounded copy: read(n) on the mmap gives
                    # bytes (no exported buffer) and the loop enforces
                    # the exact part length.
                    mm.seek(first)
                    remain = last - first
                    with open(tmp, "wb") as f:
                        while remain > 0:
                            buf = mm.read(min(READ_CHUNK, remain))
                            if not buf:
                                break
                            f.write(buf)
                            remain -= len(buf)
                        if remain:
                            raise IOError("short read from spool")
                    os.replace(tmp, dest)
                except Exception:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    skipped.append(fname)
                    continue
                saved.append({"name": name, "size": last - first})
        finally:
            try:
                os.remove(spool)
            except OSError:
                pass
        if not saved and not skipped:
            self._json({"error": "no file part found in the upload"}, 400)
            return
        if saved:
            threading.Thread(target=index_pool, daemon=True).start()
        self._json({"saved": saved, "skipped": skipped,
                    "pool_count": len(pool_files())})

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write_body(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self._write_body(body)
        elif parsed.path in ("/video", "/poolvideo"):
            q = urllib.parse.parse_qs(parsed.query)
            name = os.path.basename(q.get("name", [""])[0])
            base_dir = POOL if parsed.path == "/poolvideo" else TNG
            path = os.path.join(base_dir, name)
            if not name.lower().endswith((".mp4", ".mov", ".webm",
                    ".jpg", ".jpeg", ".png", ".gif", ".webp")) \
                    or not os.path.isfile(path):
                self._empty()
                return
            size = os.path.getsize(path)
            start, end = 0, size - 1
            rng = self.headers.get("Range", "")
            if rng.startswith("bytes="):
                try:
                    a, _, b = rng[6:].partition("-")
                    start = int(a) if a else 0
                    end = int(b) if b else size - 1
                except ValueError:
                    start, end = 0, size - 1
            end = min(end, size - 1)
            self.send_response(206 if rng else 200)
            mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                    ".png": "image/png", ".gif": "image/gif",
                    ".webp": "image/webp"}.get(
                        os.path.splitext(name)[1].lower(), "video/mp4")
            self.send_header("Content-Type", mime)
            self.send_header("Accept-Ranges", "bytes")
            if rng:
                self.send_header("Content-Range",
                                 "bytes %d-%d/%d" % (start, end, size))
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        break
                    left -= len(chunk)
        elif parsed.path == "/roulette/existing":
            q = urllib.parse.parse_qs(parsed.query)
            category = q.get("category", [""])[0]
            if category not in ROULETTE_CATEGORIES:
                self._json({"error": "bad category"}, 400)
                return
            found = existing_roulette(category)
            if not found:
                self._json({"error": "no pool clip tagged %s yet" % category},
                           404)
                return
            self._json(found)
        elif parsed.path == "/recents":
            self._json(recent_comps())
        elif parsed.path == "/pool":
            self._json(pool_files())
        elif parsed.path == "/coverage":
            self._json(coverage())
        elif parsed.path in ("/thumb", "/outthumb"):
            q = urllib.parse.parse_qs(parsed.query)
            base = POOL if parsed.path == "/thumb" else TNG
            path = thumb_get(base, q.get("name", [""])[0])
            if not path:
                self._empty()
                return
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                self._empty()
                return
            self._bytes(data, "image/jpeg", "public, max-age=86400")
        elif parsed.path == "/preview":
            q = urllib.parse.parse_qs(parsed.query)
            name = q.get("name", [None])[0]
            data, mime = preview_thumb(name)
            if data is None:
                self._empty()
                return
            self._bytes(data, mime)
        elif parsed.path == "/status":
            q = urllib.parse.parse_qs(parsed.query)
            job_id = q.get("id", [None])[0]
            with jobs_lock:
                job = jobs.get(job_id)
            if not job:
                self._json({"error": "unknown job"}, 404)
                return
            self._json({"status": job["status"], "log": job["log"],
                        "link": job.get("link"),
                        "output": job.get("output"),
                        "log_file": job.get("log_file")})
        elif parsed.path == "/logs":
            self._json(list_build_logs())
        elif parsed.path == "/logfile":
            q = urllib.parse.parse_qs(parsed.query)
            name = q.get("id", [""])[0]
            if not name.endswith(".log") or os.path.basename(name) != name:
                self._json({"error": "bad name"}, 400)
                return
            try:
                with open(build_log_path(name), encoding="utf-8",
                          errors="replace") as f:
                    self._json({"name": name, "text": f.read()})
            except OSError:
                self._json({"error": "no such log"}, 404)
        else:
            self._empty()

    def _story(self):
        """Build a story session: auto (arc picks the clips) or
        manual (Rob's ordered list). One 15s chunk per pick."""
        data = self._read_json()
        layout = str(data.get("layout", "single"))
        if layout not in ("single", "double", "triple"):
            self._json({"error": "bad layout"}, 400)
            return
        if data.get("mode") == "manual":
            picks = []
            for name in data.get("items") or []:
                safe = safe_pool_name(name)
                if safe and os.path.isfile(os.path.join(POOL, safe)):
                    picks.append(safe)
            picks = picks[:80]
            if not picks:
                self._json({"error": "pick at least one clip"}, 400)
                return
        else:
            try:
                minutes = float(data.get("minutes", 6))
            except (TypeError, ValueError):
                minutes = 6
            minutes = max(1.0, min(30.0, minutes))
            chunks = max(2, int(round(minutes * 4)))
            wanted = chunks * 2 if layout == "double" else chunks
            picks = pick_story(wanted, str(data.get("arc",
                                                     "slow-build")))
            if not picks:
                self._json({"error": "no clips in the index yet -- "
                                     "rescan the pool"}, 400)
                return
        spec = write_story_spec(picks, layout)
        out_name = ("story-"
                    + datetime.now().strftime("%Y%m%d-%H%M") + ".mp4")
        job_id = str(int(time.time() * 1000))
        with jobs_lock:
            jobs[job_id] = {"status": "running", "log": [],
                            "link": None, "output": None,
                            "log_file": None}
            save_jobs_locked()
        t = threading.Thread(
            target=run_build,
            args=(job_id, 0, None, None,
                  {"spec": spec, "out_name": out_name}),
            daemon=True)
        t.start()
        self._json({"id": job_id, "picks": picks,
                    "output": out_name})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/upload":
            self._upload()
            return
        if parsed.path == "/delete":
            data = self._read_json()
            name = safe_pool_name(data.get("name", ""))
            if not name:
                self._json({"error": "bad name"}, 400)
                return
            dest = os.path.join(POOL, name)
            if os.path.isfile(dest):
                os.remove(dest)
                threading.Thread(target=index_pool,
                                 daemon=True).start()
                self._json({"deleted": name,
                            "pool_count": len(pool_files())})
            else:
                self._json({"error": "not found"}, 404)
            return
        if parsed.path == "/tag":
            data = self._read_json()
            name = safe_pool_name(data.get("name", ""))
            if not name:
                self._json({"error": "bad name"}, 400)
                return
            acts = data.get("acts") or []
            if isinstance(acts, str):
                acts = acts.split(",")
            try:
                intensity = int(data.get("intensity"))
            except (TypeError, ValueError):
                intensity = None
            if intensity is not None and not 1 <= intensity <= 5:
                self._json({"error": "intensity must be 1-5"}, 400)
                return
            if set_tags(name, acts, intensity):
                self._json({"tagged": name})
            else:
                self._json({"error": "not in index yet"}, 404)
            return
        if parsed.path == "/addurl":
            data = self._read_json()
            url = str(data.get("url", ""))
            m = re.search(r"viewkey=([A-Za-z0-9]+)", url)
            if not m and re.fullmatch(r"[A-Za-z0-9]{8,20}", url.strip()):
                m = re.match(r"([A-Za-z0-9]+)", url.strip())
            if not m or "pornhub" not in url.lower() and \
                    not re.fullmatch(r"[A-Za-z0-9]{8,20}", url.strip()):
                self._json({"error": "paste a Pornhub video link "
                                     "(view_video.php?viewkey=...)"},
                           400)
                return
            job_id = str(int(time.time() * 1000))
            with jobs_lock:
                jobs[job_id] = {"status": "running", "log": [],
                                "link": None, "output": None,
                                "log_file": None}
                save_jobs_locked()
            threading.Thread(target=run_add_url,
                             args=(job_id, m.group(1)),
                             daemon=True).start()
            self._json({"id": job_id})
            return
        if parsed.path == "/rescan":
            threading.Thread(target=index_pool, daemon=True).start()
            self._json({"rescanning": True})
            return
        if parsed.path == "/story":
            self._story()
            return
        if parsed.path == "/roulette":
            data = self._read_json()
            category = str(data.get("category", ""))
            if category not in ROULETTE_CATEGORIES:
                self._json({"error": "bad category"}, 400)
                return
            job_id = str(int(time.time() * 1000))
            with jobs_lock:
                jobs[job_id] = {"status": "running", "log": [],
                                "link": None, "output": None,
                                "log_file": None}
                save_jobs_locked()
            threading.Thread(target=run_roulette,
                             args=(job_id, category),
                             daemon=True).start()
            self._json({"id": job_id, "category": category})
            return
        if parsed.path != "/build":
            # A body here, if any, is left unread: end this connection.
            self.close_connection = True
            self._empty()
            return
        data = self._read_json()
        pinned = None
        if data.get("pinned"):
            layout = str(data.get("layout", "triple"))
            if layout not in PIN_SLOTS:
                self._json({"error": "bad layout"}, 400)
                return
            pin = safe_pool_name(data.get("pin") or "")
            if (not pin or pin in EXCLUDED_NAMES
                    or not os.path.isfile(os.path.join(POOL, pin))):
                self._json({"error": "bad pin file"}, 400)
                return
            pin_slot = str(data.get("pin_slot", ""))
            if pin_slot not in PIN_SLOTS[layout]:
                self._json({"error": "bad pin slot"}, 400)
                return
            try:
                hold = int(data.get("hold", 15))
                duration = int(data.get("duration", 120))
            except (TypeError, ValueError):
                self._json({"error": "bad hold/duration"}, 400)
                return
            if hold < 5 or hold > 60 or hold % 5 != 0:
                self._json({"error": "hold must be 5-60s in 5s steps"},
                           400)
                return
            if duration < 5 or duration > 600:
                self._json({"error": "duration must be 5-600s"}, 400)
                return
            pinned = {"layout": layout, "pin": pin,
                      "pin_slot": pin_slot, "hold": hold,
                      "duration": duration}
            chunks = 0
        else:
            chunks = int(data.get("chunks", 8))
            chunks = max(1, min(20, chunks))
        featured = safe_pool_name(data.get("featured") or "")
        if featured and not os.path.isfile(os.path.join(POOL, featured)):
            featured = None
        job_id = str(int(time.time() * 1000))
        with jobs_lock:
            jobs[job_id] = {"status": "running", "log": [], "link": None,
                            "output": None, "log_file": None}
            save_jobs_locked()
        t = threading.Thread(target=run_build,
                             args=(job_id, chunks, featured, pinned),
                             daemon=True)
        t.start()
        self._json({"id": job_id})


if __name__ == "__main__":
    if "--make-thumbs" in sys.argv:
        make_thumbs()
        raise SystemExit(0)
    load_jobs()
    cleanup_stale_segments()
    threading.Thread(target=index_pool, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"comp-ui listening on :{PORT}", flush=True)
    srv.serve_forever()
