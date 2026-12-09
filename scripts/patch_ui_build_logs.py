#!/usr/bin/env python3
"""Add persistent build logs to the comp-ui server.

Every /build job already streams its output into an in-memory list,
which is gone on restart -- so a failed build leaves nothing to read.
This patch mirrors each job's output to comp-ui/logs/<time>-<job>.log
(keeping the newest LOG_KEEP) and serves them back at /logs and
/logfile?id=<name>; /status?id= now reports the job's log file name.

Guarded: every anchor must appear exactly once, and the patched
source must compile, before anything is written.

Run it against the live file to reproduce the deploy:

    python3 patch_ui_build_logs.py /home/phishy/comp-ui/server.py /tmp/out.py
    diff /home/phishy/comp-ui/server.py /tmp/out.py

The output is written, never installed in place -- check the diff,
back the original up, then copy it over and restart comp-ui.
"""
import sys

src_path, out_path = sys.argv[1], sys.argv[2]
src = open(src_path, encoding="utf-8").read()

EDITS = [
    # 1. log directory, next to the spool dir
    ('''SPOOL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "spool")
''',
     '''SPOOL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "spool")

# Every build's output is mirrored here so a failure can be read after
# the fact: the in-memory job log dies with the process. Newest
# LOG_KEEP logs are kept.
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
LOG_KEEP = 40
'''),

    # 2. log helpers, just before run_build
    ('''def run_build(job_id, chunks, featured=None, pinned=None):''',
     '''def build_log_path(name):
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


def run_build(job_id, chunks, featured=None, pinned=None):'''),

    # 3. open the log and record the command line in it
    ('''    job["log"].append(f"$ {' '.join(cmd)}\\n")
    job["output"] = out_name
    try:''',
     '''    job["log"].append(f"$ {' '.join(cmd)}\\n")
    job["output"] = out_name
    log_name = "%s-%s.log" % (time.strftime("%Y%m%d-%H%M"), job_id)
    job["log_file"] = log_name
    lf = open_build_log(log_name)
    if lf:
        lf.write("$ %s\\n" % " ".join(cmd))
    try:'''),

    # 4. mirror every output line
    ('''        for line in proc.stdout:
            job["log"].append(line)
        proc.wait()
        if proc.returncode != 0:
            job["status"] = "failed"
            job["log"].append(f"build exited {proc.returncode}\\n")
            return''',
     '''        for line in proc.stdout:
            job["log"].append(line)
            if lf:
                lf.write(line)
        proc.wait()
        if proc.returncode != 0:
            job["status"] = "failed"
            job["log"].append(f"build exited {proc.returncode}\\n")
            if lf:
                lf.write(f"build exited {proc.returncode}\\n")
            close_build_log(lf)
            return'''),

    # 5. the built-but-unindexed path also ends the build
    ('''        job["log"].append(
            "built, but Jellyfin hasn't indexed it yet. "
            "Restart Jellyfin and rescan, or open the file in the "
            "Laptop library.\\n")''',
     '''        job["log"].append(
            "built, but Jellyfin hasn't indexed it yet. "
            "Restart Jellyfin and rescan, or open the file in the "
            "Laptop library.\\n")
        _log_tail(job, "built, but not indexed by Jellyfin yet\\n")'''),

    # 6. the generic exception path
    ('''    except Exception as e:
        job["status"] = "failed"
        job["log"].append(f"error: {e}\\n")
        return''',
     '''    except Exception as e:
        job["status"] = "failed"
        job["log"].append(f"error: {e}\\n")
        if lf:
            lf.write(f"error: {e}\\n")
        close_build_log(lf)
        return'''),

    # 6. the Jellyfin tail must go to the log too, and the file has to
    #    close on the way out
    ('''    # Build done. Find the file, then its Jellyfin Id.''',
     '''    if lf:
        lf.write("build finished, exit %d\\n" % proc.returncode)
        close_build_log(lf)
        lf = None
    # Build done. Find the file, then its Jellyfin Id.'''),
]

for old, new in EDITS:
    n = src.count(old)
    assert n == 1, "anchor matched %d times: %r" % (n, old[:60])
    src = src.replace(old, new)

# The Jellyfin tail appends to the log after it was closed above; keep
# those lines going to the file as well.
tail_old = '''    if item_id:
        job["link"] = (f"{JF_URL}/web/index.html#!/details?id={item_id}")
        job["status"] = "done"
        job["log"].append(f"link: {job['link']}\\n")'''
tail_new = '''    if item_id:
        job["link"] = (f"{JF_URL}/web/index.html#!/details?id={item_id}")
        job["status"] = "done"
        job["log"].append(f"link: {job['link']}\\n")
        _log_tail(job, "link: %s\\n" % job["link"])'''
n = src.count(tail_old)
assert n == 1, "tail anchor matched %d times" % n
src = src.replace(tail_old, tail_new)

# Read the stored logs back: /logs lists them, /logfile?id=<name> shows one.
route_old = '''            self._json({"status": job["status"], "log": job["log"],
                        "link": job.get("link"),
                        "output": job.get("output")})
        else:'''
route_new = '''            self._json({"status": job["status"], "log": job["log"],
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
        else:'''
n = src.count(route_old)
assert n == 1, "route anchor matched %d times" % n
src = src.replace(route_old, route_new)

n = src.count('''def recent_comps():''')
assert n == 1, "recent_comps anchor matched %d times" % n
src = src.replace('''def recent_comps():''', '''def _log_tail(job, line):
    """Append a post-build line to the job's log file, if it has one."""
    name = job.get("log_file")
    if not name:
        return
    try:
        with open(build_log_path(name), "a") as f:
            f.write(line)
    except OSError:
        pass


def recent_comps():''')

compile(src, out_path, "exec")
open(out_path, "w", encoding="utf-8", newline="\n").write(src)
print("patched OK: %d bytes -> %s" % (len(src), out_path))
