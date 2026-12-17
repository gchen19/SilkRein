#!/usr/bin/env bash
# #93 — gate_attribution.py on a tree, one case, serially; writes <out>/DONE at the end.
#   run_attribution.sh <tree> <out dir> <case>
set -u
here=$(cd "$(dirname "$0")" && pwd)
tree=$(cd "$1" && pwd); out=$2; case=$3
pp=$tree/kicad_mcp
for d in "$tree"/packages/*/src; do pp=$pp:$d; done
export PYTHONPATH=$pp
mkdir -p "$out"
echo "start $(date -Is) load $(cut -d' ' -f1-3 /proc/loadavg) rev $(git -C "$tree" rev-parse --short HEAD)"
"$tree/kicad_mcp/.venv/bin/python" -W ignore "$here/gate_attribution.py" "$case" --out "$out"
echo "exit $? $(date -Is) load $(cut -d' ' -f1-3 /proc/loadavg)"
touch "$out/DONE"
