#!/usr/bin/env bash
# SR-3260 — replay every case serially (one process at a time, no -n).
#   run_all.sh <label> [case ...]
set -u
here=$(cd "$(dirname "$0")" && pwd)
tree=$(cd "$here/../.." && pwd)
label=$1; shift
cases=${*:-ne555_pwm_tht connector_constrained connector_elicited buck_5v_2a respin_change_request usb_hs_si soc_bringup_straps}
export PYTHONPATH=$tree/kicad_mcp
for c in $cases; do
  "$tree/kicad_mcp/.venv/bin/python" -W ignore "$here/replay.py" "$c" --out "$here/results/$label" 2>&1 \
    | grep --line-buffered -v -E "UserWarning|^  (return|out\.write|warnings\.warn)"
done
echo "ALL DONE $label $(uptime)"
