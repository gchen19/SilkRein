#!/usr/bin/env bash
# SR-3447 — fit_first_check.py on <tree>, its own packages on PYTHONPATH.
#   run_fit_check.sh <tree> <out.jsonl> [id filter]
set -u
here=$(cd "$(dirname "$0")" && pwd)
tree=$(cd "$1" && pwd); out=$2; shift 2
pp=$tree/kicad_mcp
for d in "$tree"/packages/*/src; do pp=$pp:$d; done
export PYTHONPATH=$pp
cd "$tree/kicad_mcp" && "$tree/kicad_mcp/.venv/bin/python" -W ignore "$here/fit_first_check.py" "$out" "$@" 2>&1 \
  | grep --line-buffered -v -E "UserWarning|^  (return|out\.write|warnings\.warn)"
echo "ALL DONE $out $(uptime)"
