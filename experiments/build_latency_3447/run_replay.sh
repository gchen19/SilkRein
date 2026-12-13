#!/usr/bin/env bash
# SR-3447 — re-run the SR-3260 replay (experiments/build_latency_3260/replay.py, unchanged)
# on a given tree, serially: one process at a time, no -n.
#   run_replay.sh <tree> <out dir> [case ...]
# The tree's packages/*/src go on PYTHONPATH because the shared venv's editable
# install points at the main checkout, not at <tree>.
set -u
here=$(cd "$(dirname "$0")" && pwd)
tree=$(cd "$1" && pwd); out=$2; shift 2
cases=${*:-ne555_pwm_tht connector_constrained connector_elicited buck_5v_2a respin_change_request usb_hs_si soc_bringup_straps}
pp=$tree/kicad_mcp
for d in "$tree"/packages/*/src; do pp=$pp:$d; done
export PYTHONPATH=$pp
mkdir -p "$out"
for c in $cases; do
  "$tree/kicad_mcp/.venv/bin/python" -W ignore "$tree/experiments/build_latency_3260/replay.py" "$c" --out "$out" 2>&1 \
    | grep --line-buffered -v -E "UserWarning|^  (return|out\.write|warnings\.warn)"
done
echo "ALL DONE $out $(uptime)"
