#!/usr/bin/env bash
# #93 — base then skip_prior, one after the other, on one tree. Base runs every
# routine golden and every SR-3260 panel chain; the variant re-runs only the
# goldens / chains where base ran at least one open-lanes trial (the switch acts
# only inside the trial loop). Writes <root>/DONE at the end.
#   chain.sh <tree> <root>
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
tree=$(cd "$1" && pwd); root=$2
mkdir -p "$root"
env -u SILKROUTE_93_SKIP_PRIOR "$HERE/run.sh" base "$tree" "$root" all all
"$tree/kicad_mcp/.venv/bin/python" - "$root" <<'PY'
import glob, json, os, sys
root = sys.argv[1]
g = sorted(json.load(open(p))["fixture"] for p in glob.glob(f"{root}/base/golden/*.json")
           if json.load(open(p))["trace"])
c = sorted(json.load(open(p))["case"] for p in glob.glob(f"{root}/base/panel/*.json")
           if any(b["trace"] for b in json.load(open(p))["builds"]))
open(f"{root}/golden_list", "w").write("\n".join(g) + "\n")
open(f"{root}/panel_list", "w").write("\n".join(c) + "\n")
print("variant lists:", len(g), "goldens", g, len(c), "chains", c)
PY
SILKROUTE_93_SKIP_PRIOR=1 "$HERE/run.sh" skip_prior "$tree" "$root" "$root/golden_list" "$root/panel_list"
cd "$HERE" && PYTHONPATH=$tree/kicad_mcp "$tree/kicad_mcp/.venv/bin/python" compare.py "$root" base skip_prior \
  --json "$root/compare.json" --md "$root/compare.md"
touch "$root/DONE"
