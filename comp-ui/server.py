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
import os
import re
import sqlite3
import shutil
import subprocess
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


def parse_multipart(body, boundary):
    """Yield (filename, bytes) for each file part. Minimal parser:
    split on the boundary, read Content-Disposition for the filename,
    and take everything after the blank line up to the trailing CRLF."""
    parts = []
    delim = b"--" + boundary
    for chunk in body.split(delim):
        if not chunk or chunk in (b"--", b"--\r\n"):
            continue
        if b"\r\n\r\n" not in chunk:
            continue
        head, data = chunk.split(b"\r\n\r\n", 1)
        # Strip the trailing CRLF before the next boundary.
        if data.endswith(b"\r\n"):
            data = data[:-2]
        if data.endswith(b"--"):
            data = data[:-2]
        m = re.search(rb'filename="([^"]*)"', head)
        if not m:
            continue
        fname = m.group(1).decode("utf-8", "replace")
        parts.append((fname, data))
    return parts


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


def trigger_scan():
    subprocess.run(["python3", "/tmp/trigger_scan.py"],
                   capture_output=True, timeout=60)


def restart_jellyfin():
    subprocess.run(["systemctl", "--user", "restart", "jellyfin"],
                   capture_output=True, timeout=60)
    time.sleep(25)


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
    out = "/tmp/comp_ui_preview.jpg"
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = lib
    r = subprocess.run(
        [ff, "-y", "-v", "error", "-ss", "2", "-i", path,
         "-frames:v", "1", "-vf", "scale=320:-2", out],
        capture_output=True, timeout=60, env=env)
    if r.returncode != 0 or not os.path.isfile(out):
        return None, None
    with open(out, "rb") as f:
        return f.read(), "image/jpeg"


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
    for attempt in range(3):
        trigger_scan()
        for _ in range(18):
            item_id = jf_item_id(out_name)
            if item_id:
                break
            time.sleep(5)
        if item_id:
            break
        job["log"].append("not indexed yet, restarting Jellyfin...\n")
        restart_jellyfin()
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
<p class="small">Builds a random comp from /home/phishy/random-inputs/
(44 files) and drops it in Jellyfin.</p>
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
    let html='<b style="color:#6f6">Added to pool: '+saved.join(', ')+'</b>';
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

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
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
            self.wfile.write(data)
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
            ctype = self.headers.get("Content-Type", "")
            m = re.search(r"boundary=([^;]+)", ctype)
            if not m:
                self._json({"error": "need multipart boundary"}, 400)
                return
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            saved, skipped = [], []
            for fname, data in parse_multipart(
                    body, m.group(1).strip().encode()):
                name = safe_pool_name(fname)
                if not name:
                    skipped.append(fname)
                    continue
                dest = os.path.join(POOL, name)
                with open(dest, "wb") as f:
                    f.write(data)
                saved.append({"name": name, "size": len(data)})
            self._json({"saved": saved, "skipped": skipped,
                        "pool_count": len(pool_files())})
            return
        if parsed.path == "/delete":
            length = int(self.headers.get("Content-Length", 0))
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                data = {}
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
        length = int(self.headers.get("Content-Length", 0))
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            data = {}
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
