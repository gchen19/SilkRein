#!/usr/bin/env bash
# #93 corpus A/B (the SR-3463 method) — one variant over the routine emit goldens and/or the SR-3260 panel chains.
#   run.sh <label> <tree> <out_root> [golden_list|-] [panel_list|-]
# The variant comes from the environment (SILKROUTE_93_SKIP_PRIOR=0 or 1; unset = the default, ON). A list is a file of
# fixture / case names, one per line; "all" = every routine fixture / every case; "-" = skip.
# Ends with the line "OL93_DONE <label>".
set -u
label=$1; tree=$2; root=$3; glist=${4:-all}; plist=${5:-all}
HERE=$(cd "$(dirname "$0")" && pwd)
PY=$tree/kicad_mcp/.venv/bin/python
out=$root/$label
mkdir -p "$out/golden" "$out/panel"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=$tree/kicad_mcp
echo "== $label rev=$(git -C "$tree" rev-parse --short=9 HEAD) SKIP_PRIOR=${SILKROUTE_93_SKIP_PRIOR:-} $(date -Is) load $(cut -d' ' -f1-3 /proc/loadavg)"
if [ "$glist" != - ]; then
  if [ "$glist" = all ]; then
    fixtures=$(cd "$HERE" && "$PY" -c "import kicad_mcp; from silkroute.schematic.authoring.sch_gd.verification import golden as g; print('\n'.join(g.list_fixtures()))")
  else fixtures=$(cat "$glist"); fi
  echo "$fixtures" | xargs -P "${GOLDEN_P:-6}" -I{} sh -c "cd '$HERE' && nice -n 10 '$PY' -W ignore golden_one.py {} '$out/golden' > '$out/golden/{}.log' 2>&1; tail -1 '$out/golden/{}.log'"
  echo "== golden done $(date -Is) load $(cut -d' ' -f1-3 /proc/loadavg)"
fi
if [ "$plist" != - ]; then
  if [ "$plist" = all ]; then cases=$(ls "$HERE/../../build_latency_3260/cases" | sed 's/\.json$//')
  else cases=$(cat "$plist"); fi
  echo "$cases" | xargs -P "${PANEL_P:-7}" -I{} sh -c "cd '$HERE' && nice -n 10 '$PY' -W ignore panel_chain.py {} '$out/panel' > '$out/panel/{}.log' 2>&1; grep RESULT '$out/panel/{}.log'"
  echo "== panel done $(date -Is) load $(cut -d' ' -f1-3 /proc/loadavg)"
fi
echo "OL93_DONE $label"
