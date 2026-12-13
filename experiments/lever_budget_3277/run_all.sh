#!/usr/bin/env bash
# SR-3277 — replay every case serially (one process at a time) on <tree>.
#   run_all.sh <tree> <label> [case ...]
set -u
here=$(cd "$(dirname "$0")" && pwd)
tree=$1; label=$2; shift 2
cases=${*:-usb_hs_si ne555_pwm_tht connector_constrained respin_change_request soc_bringup_straps connector_elicited buck_5v_2a}
export PYTHONPATH=$tree/kicad_mcp
for c in $cases; do
  "$tree/kicad_mcp/.venv/bin/python" -W ignore "$here/replay_budget.py" "$c" --out "$here/results/$label" 2>&1 \
    | grep --line-buffered -v -E "UserWarning|^  (return|out\.write|warnings\.warn)"
done
echo "ALL DONE $label $(uptime)"
