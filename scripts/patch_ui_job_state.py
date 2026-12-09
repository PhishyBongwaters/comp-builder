#!/usr/bin/env python3
"""Keep job state across comp-ui restarts.

A restart mid-build used to erase the job: /status?id= then returned
"unknown job", and the page turned that into "Build failed -- see the
log above" with an empty log, even when the mp4 had already been built.
This mirrors job state (status, output, link, log file name) to
comp-ui/jobs.json, reports a job that was running as "interrupted", and
links the saved build log from the page.

Guarded: every anchor must appear exactly once, and the patched source
must compile, before anything is written. The output is written, never
installed in place -- check the diff, back the original up, then copy it
over and restart comp-ui.
"""
import ast
import sys

SRC = sys.argv[1] if len(sys.argv) > 1 else "/home/phishy/comp-ui/server.py"
DST = sys.argv[2] if len(sys.argv) > 2 else "/tmp/server_jobs.py"

EDITS = [
    # --- job state file + helpers, next to the jobs dict ---
    ('''jobs = {}
jobs_lock = threading.Lock()
''',
     '''jobs = {}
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
                    "build was running\\n")
            job.setdefault("log", []).append(line)
            _log_tail(job, "INTERRUPTED: comp-ui restarted mid-build\\n")
        job["log"] = job.get("log", [])[-40:]
        jobs[job_id] = job
    if jobs:
        save_jobs_locked()
'''),

    # --- a new job is on disk before its thread starts ---
    ('''        with jobs_lock:
            jobs[job_id] = {"status": "running", "log": [], "link": None,
                            "output": None}
''',
     '''        with jobs_lock:
            jobs[job_id] = {"status": "running", "log": [], "link": None,
                            "output": None, "log_file": None}
            save_jobs_locked()
'''),

    # --- the output name and log file are on disk before the build starts,
    #     so an interrupted job still points at its saved log ---
    ('''    lf = open_build_log(log_name)
    if lf:
        lf.write("$ %s\\n" % " ".join(cmd))
''',
     '''    lf = open_build_log(log_name)
    if lf:
        lf.write("$ %s\\n" % " ".join(cmd))
    save_jobs()
    cleanup_stale_segments()
'''),

    # --- build scratch left behind by an interrupted build ---
    ('''def list_build_logs(limit=20):''',
     '''def cleanup_stale_segments():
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


def list_build_logs(limit=20):'''),

    # --- every terminal status is written out too ---
    ('''            job["log"].append(f"build exited {proc.returncode}\\n")
            if lf:
                lf.write(f"build exited {proc.returncode}\\n")
            close_build_log(lf)
            return
''',
     '''            job["log"].append(f"build exited {proc.returncode}\\n")
            if lf:
                lf.write(f"build exited {proc.returncode}\\n")
            close_build_log(lf)
            save_jobs()
            return
'''),

    ('''        job["log"].append(f"error: {e}\\n")
        if lf:
            lf.write(f"error: {e}\\n")
        close_build_log(lf)
        return
''',
     '''        job["log"].append(f"error: {e}\\n")
        if lf:
            lf.write(f"error: {e}\\n")
        close_build_log(lf)
        save_jobs()
        return
'''),

    # end of run_build: covers both "done" and "done_no_link"
    ('''        _log_tail(job, "built, but not indexed by Jellyfin yet\\n")
''',
     '''        _log_tail(job, "built, but not indexed by Jellyfin yet\\n")
    save_jobs()
'''),

    # --- restore state before the first request can be served ---
    ('''    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
''',
     '''    load_jobs()
    cleanup_stale_segments()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
'''),

    # --- page: a pointer to the saved build logs ---
    ('''  <div class="result" id="result"></div>
  <div class="log" id="log" style="display:none"></div>
</section>
''',
     '''  <div class="result" id="result"></div>
  <div class="log" id="log" style="display:none"></div>
  <div class="small" style="margin-top:10px">Every build is also saved as a
text log: <a href="/logs" target="_blank">all build logs</a>.</div>
</section>
'''),

    # --- page: a job the server no longer knows is not a build failure ---
    ('''    const r=await fetch('/status?id='+job); j=await r.json();
  }catch(e){ return; }
''',
     '''    const r=await fetch('/status?id='+job); j=await r.json();
    if(j.error){
      clearInterval(timer); byid('go').disabled=false;
      byid('result').textContent='This page lost track of the build ('
        +j.error+'). The comp may still be built -- check the Recents '
        'tab, or /logs for the saved build logs.';
      loadRecents(); return;
    }
  }catch(e){ return; }
'''),

    # --- page: name the saved log whenever the result is not clean ---
    ('''  if(j.status==='done'&&j.link)
    res.innerHTML='Done: <a href="'+esc(j.link)+'">'+esc(j.output)+'</a>';
  else if(j.status==='done_no_link')
    res.textContent='Built '+j.output+' but Jellyfin has not indexed it yet. '
      +'Check the Recents tab in a minute.';
  else
    res.textContent='Build failed -- see the log above.';
''',
     '''  const saved=j.log_file?' <a href="/logfile?id='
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
'''),
]

src = open(SRC, encoding="utf-8").read()
for old, new in EDITS:
    if new in src:
        print("already applied: %r" % new[:50])
        continue
    n = src.count(old)
    assert n == 1, "anchor matched %d times: %r" % (n, old[:60])
    src = src.replace(old, new)

ast.parse(src)
with open(DST, "w", encoding="utf-8", newline="\n") as f:
    f.write(src)
print("patched OK: %d bytes -> %s" % (len(src), DST))
