#!/usr/bin/env bash
# SR-2549 — run bench arms one after another. Usage (from kicad_mcp/):
#   PYTHONPATH=$PWD ../experiments/bga_baseline_2549/run_queue.sh WORK "fixture:arm:timeout[:name[:pre-board]]"
#   (for arm "fanout", name is the escape method) ...
# One router at a time: the arms run serially, and an arm that uses Freerouting
# waits (bench.py exits 3) while any other Freerouting job is live on the box.
set -u
WORK=$1; shift
B="$(dirname "$0")/bench.py"
# BENCH_NICE=10 to yield to other work; unset = normal priority, so a budget in
# seconds means roughly the same thing on a loaded box.
NICE=(env); [ -n "${BENCH_NICE:-}" ] && NICE=(nice -n "$BENCH_NICE")
for job in "$@"; do
  IFS=: read -r fx arm to name pre <<<"$job"
  extra=(); [ -n "${name:-}" ] && [ "$arm" != fanout ] && extra+=(--name "$name")
  [ -n "${pre:-}" ] && extra+=(--pre "$pre")
  while :; do
    echo "[$(date +%H:%M:%S)] start $fx $arm timeout=$to load=$(cut -d' ' -f1 /proc/loadavg)"
    if [ "$arm" = fanout ]; then
      "${NICE[@]}" .venv/bin/python "$B" fanout "$fx" --method "${name:-auto}" --timeout "$to" \
        --work "$WORK" >"$WORK/log_${fx}_fanout_${name:-auto}.txt" 2>&1
    else
      "${NICE[@]}" .venv/bin/python "$B" route "$fx" --arm "$arm" --timeout "$to" \
        --work "$WORK" "${extra[@]}" >"$WORK/log_${fx}_${name:-$arm}.txt" 2>&1
    fi
    rc=$?
    echo "[$(date +%H:%M:%S)] done  $fx $arm rc=$rc"
    [ "$rc" = 3 ] || break
    sleep 60
  done
done
echo "[$(date +%H:%M:%S)] QUEUE DONE"
