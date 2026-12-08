#!/bin/bash
# make_random.sh -- spin out a random comp from the random-inputs pool.
# Usage: bash /home/phishy/make_random.sh [chunks] [featured-file]
#   chunks defaults to 8 (120s). featured-file is an optional pool
#   filename that is guaranteed to appear in one chunk (a favored
#   weight for this build only, not a permanent pin).
#   Output goes to tng-vialle as random-<date>.mp4, then Jellyfin
#   is scanned so it shows up.
set -e
CHUNKS="${1:-8}"
FEATURED="${2:-}"
OUT="/home/phishy/tng-vialle/random-$(date +%Y%m%d-%H%M).mp4"
cd /home/phishy
ARGS=(random --chunks "$CHUNKS"
  --clips-dir /home/phishy/random-inputs/
  --images-dir /home/phishy/random-inputs/
  --output "$OUT")
if [ -n "$FEATURED" ]; then
  ARGS+=(--featured "$FEATURED")
fi
python3 -u build_comp.py "${ARGS[@]}"
python3 /tmp/trigger_scan.py
echo "DONE $OUT"
