#!/usr/bin/env bash
# SR-2925 — route arms one after another. Usage (from kicad_mcp/):
#   queue.sh WORK fx:arm:timeout ...   arm = <engine>[+fan_vip|+fan]
# route.py exits 3 while another Freerouting is live; the queue waits and retries.
set -u
WORK=$1; shift
D=$(dirname "$0")
for job in "$@"; do
  IFS=: read -r fx arm to <<<"$job"
  while :; do
    echo "[$(date +%H:%M:%S)] start $fx $arm load=$(cut -d' ' -f1 /proc/loadavg)"
    PYTHONPATH=$PWD ${PY:-.venv/bin/python} "$D/route.py" "$WORK" "$fx" "$arm" "$to" >"$WORK/log_${fx}_${arm}.txt" 2>&1
    rc=$?; echo "[$(date +%H:%M:%S)] done $fx $arm rc=$rc"
    [ "$rc" = 3 ] || break; sleep 60
  done
done
echo QUEUE DONE
