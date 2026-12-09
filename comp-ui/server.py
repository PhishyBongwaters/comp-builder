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
import json
import mmap
import os
import re
import sqlite3
import shutil
import subprocess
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
PIN_SLOTS = {
    "single": ["only"],
    "double": ["left", "right"],
    "double-h": ["top", "bottom"],
    "triple": ["side", "center"],
    "quad": ["tl", "tr", "bl", "br"],
    "corners": ["video", "center"],
}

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


def safe_pool_name(name):
    """Basename only, no path traversal, allowed extension."""
    base = os.path.basename(name or "")
    if not base or base.startswith("."):
        return None
    if os.path.splitext(base)[1].lower() not in ALLOWED_EXTS:
        return None
    return base


def pool_files():
    out = []
    try:
        for f in sorted(os.listdir(POOL)):
            p = os.path.join(POOL, f)
            if os.path.isfile(p):
                out.append({"name": f,
                            "size": os.path.getsize(p),
                            "mtime": os.path.getmtime(p),
                            # Excluded names are never pinnable.
                            "pinnable": f not in EXCLUDED_NAMES})
    except Exception:
        pass
    return out


def spool_body(handler, limit=MAX_UPLOAD):
    """Stream the request body to a temp file and return (path, bytes).
    The caller deletes the path either way. The body counts as complete
    only when exactly `Content-Length` bytes (or a full chunked stream)
    arrived. Reads in chunks so the upload size does not set RSS."""
    fd, tmp = tempfile.mkstemp(prefix="comp_ui_spool_", dir="/tmp")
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


def run_build(job_id, chunks, featured=None, pinned=None):
    """Build one random comp, then resolve its Jellyfin link.
    `pinned` is a dict {layout, pin, pin_slot, hold, duration} for
    a pinned-panel build, which calls build_comp.py directly (same
    code path as the CLI) instead of make_random.sh."""
    job = jobs[job_id]
    out_name = "random-" + datetime.now().strftime("%Y%m%d-%H%M") + ".mp4"
    if pinned:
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
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1)
        for line in proc.stdout:
            job["log"].append(line)
        proc.wait()
        if proc.returncode != 0:
            job["status"] = "failed"
            job["log"].append(f"build exited {proc.returncode}\n")
            return
    except Exception as e:
        job["status"] = "failed"
        job["log"].append(f"error: {e}\n")
        return
    # Build done. Find the file, then its Jellyfin Id.
    path = os.path.join(TNG, out_name)
    if not os.path.isfile(path):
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
    else:
        job["status"] = "done_no_link"
        job["log"].append(
            "built, but Jellyfin hasn't indexed it yet. "
            "Restart Jellyfin and rescan, or open the file in the "
            "Laptop library.\n")


def recent_comps():
    out = []
    try:
        files = sorted(
            (f for f in os.listdir(TNG)
             if f.startswith("random-") and f.endswith(".mp4")),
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


PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport"
content="width=device-width, initial-scale=1">
<title>Random Comp</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#eee;
max-width:640px;margin:0 auto;padding:20px}
h1{font-size:22px}
button{font-size:18px;padding:12px 24px;background:#7b2ff7;color:#fff;
border:0;border-radius:8px;cursor:pointer}
button:disabled{opacity:.5}
input{font-size:16px;padding:8px;width:70px;border-radius:6px;
border:1px solid #555;background:#222;color:#eee}
#log{background:#000;color:#0f0;padding:12px;border-radius:8px;
white-space:pre-wrap;font-family:monospace;font-size:13px;
max-height:300px;overflow:auto;margin-top:16px}
a{color:#8ab4ff}
ul{padding-left:20px}
li{margin:6px 0}
.small{color:#999;font-size:13px}
</style></head>
<body>
<h1>Random Comp</h1>
<p class="small">Builds a random comp from the pool (count below) and drops it in Jellyfin.</p>
<label>Chunks <input id="chunks" type="number" value="8" min="1" max="20"></label>
<span class="small">8 chunks = 120s</span><br><br>
<label>Featured (optional) — one pool file guaranteed to show up
in this build, a favored weight, not a pin:</label><br>
<select id="featured" onchange="showPreview()" style="font-size:15px;
padding:8px;max-width:100%;background:#222;color:#eee;border:1px solid #555;
border-radius:6px">
<option value="">(none — fully random)</option>
</select>
<div id="featprev" style="margin-top:8px"></div>
<span class="small">or upload one to feature:</span>
<input type="file" id="featfile" accept="video/*,image/*,.gif"
onchange="uploadFeatured()" style="margin-top:4px"><br><br>
<hr style="border-color:#333">
<label><input type="checkbox" id="usepin" onchange="togglePin()"
style="width:auto"> Pin one panel</label>
<span class="small"> — one layout, one panel pinned for the whole
comp, the rest random and swapping on their own clocks.</span>
<div id="pinbox" style="display:none;margin-top:8px">
<label>Layout
<select id="playout" onchange="updatePinSlots()" style="font-size:15px;
padding:8px;background:#222;color:#eee;border:1px solid #555;
border-radius:6px">
<option value="triple" selected>triple</option>
<option value="double">double</option>
<option value="quad">quad</option>
<option value="corners">corners</option>
<option value="double-h">double-h</option>
<option value="single">single</option>
</select></label><br><br>
<label>Pin — one pool file, stays in its panel the whole comp
(a video loops, a still holds):</label><br>
<select id="pinfile" onchange="showPinPreview()" style="font-size:15px;
padding:8px;max-width:100%;background:#222;color:#eee;border:1px solid #555;
border-radius:6px">
<option value="">(pick a pool file)</option>
</select>
<div id="pinprev" style="margin-top:8px"></div>
<label>Pin slot
<select id="pinslot" style="font-size:15px;padding:8px;
background:#222;color:#eee;border:1px solid #555;border-radius:6px">
</select></label>
<span class="small">which panel the pin sits in</span><br><br>
<label>Hold <input id="hold" type="number" value="15" min="5" max="60"
step="5"></label>
<span class="small">seconds each random panel holds before swapping
(5s steps). A clip shorter than the hold plays once and swaps at
its end — nothing loops to fill the time.</span><br><br>
<label>Total <input id="duration" type="number" value="120" min="5"
max="600" step="5"></label>
<span class="small">seconds, whole comp</span><br>
</div><br>
<button id="go" onclick="start()">Make a random comp</button>
<div id="result" style="margin-top:16px"></div>
<div id="log" style="display:none"></div>
<h2 style="font-size:16px;margin-top:28px">Recent randoms</h2>
<ul id="recents"></ul>
<h2 style="font-size:16px;margin-top:28px">Random sources
<span class="small" id="poolcount"></span></h2>
<p class="small">Files in /home/phishy/random-inputs/ — this is the pool
the randomizer picks from. Add clips or stills.</p>
<input type="file" id="files" multiple
accept="video/*,image/*,.gif" style="margin-bottom:8px"><br>
<button id="up" onclick="upload()">Add to pool</button>
<div id="upmsg" style="margin-top:10px;font-size:15px"></div>
<ul id="pool"></ul>
<script>
let job=null, timer=null;
const PIN_SLOTS={single:['only'],double:['left','right'],
  'double-h':['top','bottom'],triple:['side','center'],
  quad:['tl','tr','bl','br'],corners:['video','center']};
const PIN_DEFAULTS={single:'only',double:'left','double-h':'top',
  triple:'center',quad:'tl',corners:'center'};
function togglePin(){
  const on=document.getElementById('usepin').checked;
  document.getElementById('pinbox').style.display=on?'block':'none';
  document.getElementById('chunks').disabled=on;
  if(on) updatePinSlots();
}
function updatePinSlots(){
  const layout=document.getElementById('playout').value;
  const sel=document.getElementById('pinslot');
  const cur=sel.value;
  sel.innerHTML=PIN_SLOTS[layout].map(s=>
    '<option value="'+s+'">'+s+'</option>').join('');
  if(PIN_SLOTS[layout].includes(cur)) sel.value=cur;
  else sel.value=PIN_DEFAULTS[layout];
}
function showPinPreview(){
  const name=document.getElementById('pinfile').value;
  const box=document.getElementById('pinprev');
  if(!name){ box.innerHTML=''; return; }
  box.innerHTML='<img src="/preview?name='+encodeURIComponent(name)+'" '
    +'style="max-width:320px;max-height:240px;border-radius:8px" '
    +'alt="preview of '+name+'"><br><span class="small">Pinned: '+name+'</span>';
}
async function loadRecents(){
  const r=await fetch('/recents'); const list=await r.json();
  document.getElementById('recents').innerHTML=list.map(c=>{
    const mb=(c.size/1048576).toFixed(1);
    const d=new Date(c.mtime*1000).toLocaleString();
    return '<li>'+(c.link?'<a href="'+c.link+'">'+c.name+'</a>':c.name)
      +' <span class="small">'+mb+' MB &middot; '+d+'</span></li>';
  }).join('')||'<li class="small">none yet</li>';
}
async function loadPool(){
  const r=await fetch('/pool'); const list=await r.json();
  document.getElementById('poolcount').textContent='('+list.length+' files)';
  document.getElementById('pool').innerHTML=list.map(c=>{
    const mb=(c.size/1048576).toFixed(1);
    return '<li>'+c.name+' <span class="small">'+mb+' MB</span> '
      +'<button class="rm" data-name="'+encodeURIComponent(c.name)+'" '
      +'style="font-size:12px;padding:2px 8px">remove</button></li>';
  }).join('')||'<li class="small">pool is empty</li>';
  // Rebuild the featured dropdown, keeping the current pick.
  const sel=document.getElementById('featured');
  const cur=sel.value;
  sel.innerHTML='<option value="">(none — fully random)</option>'
    +list.map(c=>'<option value="'+c.name.replace(/"/g,'&quot;')+'">'
      +c.name+'</option>').join('');
  if(list.some(c=>c.name===cur)) sel.value=cur;
  else { sel.value=''; showPreview(); }
  // Rebuild the pin dropdown (excluded names are never pinnable),
  // keeping the current pick.
  const pin=document.getElementById('pinfile');
  const pincur=pin.value;
  pin.innerHTML='<option value="">(pick a pool file)</option>'
    +list.filter(c=>c.pinnable).map(c=>
      '<option value="'+c.name.replace(/"/g,'&quot;')+'">'
      +c.name+'</option>').join('');
  if(list.some(c=>c.name===pincur&&c.pinnable)) pin.value=pincur;
  else { pin.value=''; showPinPreview(); }
}
function showPreview(){
  const name=document.getElementById('featured').value;
  const box=document.getElementById('featprev');
  if(!name){ box.innerHTML=''; return; }
  box.innerHTML='<img src="/preview?name='+encodeURIComponent(name)+'" '
    +'style="max-width:320px;max-height:240px;border-radius:8px" '
    +'alt="preview of '+name+'"><br><span class="small">Featuring: '+name+'</span>';
}
async function uploadFeatured(){
  const inp=document.getElementById('featfile');
  if(!inp.files.length) return;
  const f=inp.files[0];
  const fd=new FormData();
  fd.append('file',f);
  const msg=document.getElementById('upmsg');
  const r=await fetch('/upload',{method:'POST',body:fd});
  const j=await r.json();
  if(r.ok && j.saved && j.saved.length){
    await loadPool();
    document.getElementById('featured').value=j.saved[0].name;
    showPreview();
    msg.innerHTML='<b style="color:#6f6">Uploaded and set as featured: '
      +j.saved[0].name+'</b>';
  } else {
    msg.innerHTML='<b style="color:#f66">Upload failed: '
      +(j.error||'not a video/still')+'</b>';
  }
  inp.value='';
}
document.getElementById('pool').addEventListener('click',e=>{
  const b=e.target.closest('button.rm');
  if(!b) return;
  removeFile(decodeURIComponent(b.dataset.name));
});
async function upload(){
  const inp=document.getElementById('files');
  const msg=document.getElementById('upmsg');
  if(!inp.files.length){msg.innerHTML='<b style="color:#ff9">Pick files first.</b>';return;}
  const names=[...inp.files].map(f=>f.name);
  const fd=new FormData();
  for(const f of inp.files) fd.append('file',f);
  document.getElementById('up').disabled=true;
  msg.innerHTML='Uploading '+names.length+' file(s)...';
  try{
    const r=await fetch('/upload',{method:'POST',body:fd});
    const j=await r.json();
    document.getElementById('up').disabled=false;
    if(!r.ok){msg.innerHTML='<b style="color:#f66">Upload failed: '+(j.error||r.status)+'</b>';return;}
    const saved=(j.saved||[]).map(s=>s.name);
    const total=j.pool_count;
    let html=saved.length
      ?'<b style="color:#6f6">Added to pool: '+saved.join(', ')+'</b>'
      :'<b style="color:#f66">The server saved none of those files.</b> '
      +'<span class="small">Try fewer or smaller files.</span>';
    html+='<br><span class="small">Pool is now '+total+' files.</span>';
    if(j.skipped&&j.skipped.length){
      html+='<br><span style="color:#ff9">Skipped (not a video/still): '+j.skipped.join(', ')+'</span>';
    }
    msg.innerHTML=html;
  }catch(e){
    document.getElementById('up').disabled=false;
    msg.innerHTML='<b style="color:#f66">Upload failed: '+e+'</b>';
  }
  inp.value='';
  loadPool();
}
async function removeFile(name){
  if(!confirm('Remove '+name+' from the pool?')) return;
  await fetch('/delete',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name})});
  loadPool();
}
async function start(){
  const pinned=document.getElementById('usepin').checked;
  let body;
  if(pinned){
    const pin=document.getElementById('pinfile').value;
    if(!pin){
      document.getElementById('result').textContent=
        'Pick a pool file to pin first.';
      return;
    }
    body={pinned:true,
      layout:document.getElementById('playout').value,
      pin:pin,
      pin_slot:document.getElementById('pinslot').value,
      hold:parseInt(document.getElementById('hold').value)||15,
      duration:parseInt(document.getElementById('duration').value)||120};
  } else {
    const n=document.getElementById('chunks').value||8;
    const feat=document.getElementById('featured').value||null;
    body={chunks:parseInt(n), featured:feat};
  }
  document.getElementById('go').disabled=true;
  document.getElementById('result').textContent='Building...';
  const log=document.getElementById('log');
  log.style.display='block'; log.textContent='';
  const r=await fetch('/build',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body)});
  const j=await r.json(); job=j.id;
  timer=setInterval(poll,2000);
}
async function poll(){
  const r=await fetch('/status?id='+job); const j=await r.json();
  const log=document.getElementById('log');
  log.textContent=j.log.join('');
  log.scrollTop=log.scrollHeight;
  if(j.status==='running') return;
  clearInterval(timer);
  document.getElementById('go').disabled=false;
  const res=document.getElementById('result');
  if(j.status==='done'&&j.link){
    res.innerHTML='Done: <a href="'+j.link+'">'+j.output+'</a>';
  } else if(j.status==='done_no_link'){
    res.textContent='Built '+j.output+' but Jellyfin has not indexed it yet. Try again in a minute.';
  } else {
    res.textContent='Build failed -- see log.';
  }
  loadRecents();
  loadPool();
}
loadRecents();
loadPool();
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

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
            return {}
        if n <= 0 or n > 65536:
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
            self._json({"error": "need multipart boundary"}, 400)
            return
        spool, got = spool_body(self)
        if not got or got >= MAX_UPLOAD:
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
        self._json({"saved": saved, "skipped": skipped,
                    "pool_count": len(pool_files())})

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self._write_body(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self._write_body(body)
        elif parsed.path == "/recents":
            self._json(recent_comps())
        elif parsed.path == "/pool":
            self._json(pool_files())
        elif parsed.path == "/preview":
            q = urllib.parse.parse_qs(parsed.query)
            name = q.get("name", [None])[0]
            data, mime = preview_thumb(name)
            if data is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self._write_body(data)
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
                        "output": job.get("output")})
        else:
            self.send_response(404)
            self.end_headers()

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
                self._json({"deleted": name,
                            "pool_count": len(pool_files())})
            else:
                self._json({"error": "not found"}, 404)
            return
        if parsed.path != "/build":
            self.send_response(404)
            self.end_headers()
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
                            "output": None}
        t = threading.Thread(target=run_build,
                             args=(job_id, chunks, featured, pinned),
                             daemon=True)
        t.start()
        self._json({"id": job_id})


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"comp-ui listening on :{PORT}", flush=True)
    srv.serve_forever()
