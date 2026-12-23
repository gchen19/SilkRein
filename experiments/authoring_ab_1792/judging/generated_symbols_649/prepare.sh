#!/bin/bash
# #649 — build, render and compose the blind pairs. No API call. About half an hour on 4 cores.
# usage: prepare.sh <base_tree> <head_tree> <work_dir>
#   git worktree add --detach <base_tree> 829c4329    # main before #623
#   git worktree add --detach <head_tree> bca17305    # its merge
# env: PY = a Python with the project installed (default: this checkout's .venv); JOBS = builds at once (4)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../../../.." && pwd); H=$HERE/../../harness
export HERE PY=${PY:-$ROOT/.venv/bin/python}
BASE=$(cd "$1" && pwd); HEAD=$(cd "$2" && pwd); mkdir -p "$3"; W=$(cd "$3" && pwd); export BASE HEAD W
one() {   # one <side> <slug>: that side's sources come first on the path
  local tree=$BASE path; [ "$1" = head ] && tree=$HEAD
  path=$tree/kicad_mcp; for d in "$tree"/packages/*/src; do path=$d:$path; done
  mkdir -p "$W/$1" "$W/sch/$1"
  PYTHONPATH=$path nice "$PY" "$HERE/build_sheets.py" "$W/$1" "$2" > "$W/$1.$2.log" 2>&1 || { echo "FAILED $1 $2"; return 1; }
  cp "$W/$1/projects/$2/$2.kicad_sch" "$W/sch/$1/"
}
export -f one
for slug in $("$PY" "$HERE/build_sheets.py" --list); do echo "base $slug"; echo "head $slug"; done |
  xargs -P "${JOBS:-4}" -L 1 bash -c 'one "$0" "$1"'
for side in base head; do "$PY" "$H/render_sheets.py" "$W/png/$side" "$W/sch/$side"; done
"$PY" "$HERE/changed_pairs.py" "$W/png"
"$PY" "$H/compose_pairs.py" "$W/pairs" --modality schematic --controls 4 --seed 649 \
  base="$W/png/changed/base" head="$W/png/changed/head"
