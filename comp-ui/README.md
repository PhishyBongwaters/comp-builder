# comp-ui — web page to spin random comps

A tiny web UI (Python standard library only, no dependencies) that
sits on the same box as `build_comp.py` and Jellyfin. It lets you
spin a random comp from your phone or browser without asking Data
or SSHing in.

## What it does

- **Make a random comp** — pick a chunk count (8 = 120s), hit the
  button. It runs `make_random.sh` in the background, shows the
  build log live, and hands you the Jellyfin link when it's done.
  If Jellyfin stalls on indexing (it does, often), the page restarts
  Jellyfin and retries until the link resolves.
- **Recent randoms** — the last 10 `random-*.mp4` files with their
  Jellyfin links.
- **Random sources** — the pool (`/home/phishy/random-inputs/`).
  Upload clips or stills straight from the page, see what's in the
  pool, and remove files you don't want anymore. Only video/still
  files are accepted; names listed in
  `EXCLUDED_NAMES` are skipped.
- **Featured (optional)** — pick one pool file (or upload one) and
  it is guaranteed to show up in that build, in one chunk — a
  favored weight for that build only, not a permanent pin. Picking
  from the pool shows a preview first (a still for images, a frame
  for videos). A video shows up as a clip, a still as a center (or
  a clip if the layout has no center slot).
- **Pinned (optional)** — pick one pool file to hold in one panel
  for the whole build, plus the layout, which panel holds it, how
  long the other panels hold (`--hold`, seconds) and the total
  length (`--duration`, seconds). A pinned video loops for the
  whole build; a pinned still just holds static. The other panels
  keep swapping on their own timers, so their cuts do not all land
  together.
- **Build logs** — every build's full output is also written to
  `comp-ui/logs/<time>-<job id>.log` (newest 40 kept), so a failed
  build can still be read after the page is closed or the service
  restarts. `GET /logs` lists them, `GET /logfile?id=<name>` returns
  one, and `/status?id=<job>` reports the log file name.
- **Job state** — the newest 30 jobs (status, output name, Jellyfin
  link, log file name) are mirrored to `comp-ui/jobs.json`, so a
  restart of the service does not erase the record of a build. A job
  that was still running when the service restarted comes back as
  `interrupted`, with a link to the log it had already written, rather
  than vanishing. Any `<output>_segments/` scratch that build left in
  the media folder is deleted at startup and before the next build, so
  half-built pieces never reach the Jellyfin library.

## Run it

On the Debian box (the one running Jellyfin):

```bash
mkdir -p ~/comp-ui
cp server.py ~/comp-ui/
cp comp-ui.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now comp-ui.service
```

Then open `http://debian.tail8977ff.ts.net:8097/` (or the box's LAN
address on port 8097).

## Notes

- Port **8097**. Jellyfin is on 8096.
- No login. It's reachable only on Tailscale/LAN, not public.
  Don't expose the port to the internet.
- It runs as your user, so it can only touch files you own.
- Uploads are capped by file type (mp4/mov/mkv/webm/gif/jpg/png/
  webp) and by basename — no path traversal.
- Build logs go in `comp-ui/logs/` (not in git, `LOG_KEEP` files
  kept). `/logfile?id=` checks the name the same way: basename only,
  `.log` only. `comp-ui/jobs.json` is the job index and is not in git
  either.
