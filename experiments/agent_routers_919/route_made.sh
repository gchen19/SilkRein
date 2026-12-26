#!/bin/bash
# Route a board with one of the agent-written routers, then let KiCad judge it.
# Run it from the root of the checkout, after reproduce.py has built that board once:
#
#   bash experiments/agent_routers_919/route_made.sh rs485 rs485_node          # 890 seconds, one processor core
#   bash experiments/agent_routers_919/route_made.sh bga100_a rp2040_min 300     # any router, any board, any time
set -e
here=$(cd "$(dirname "$0")" && pwd); router=$1; board=$2; seconds=${3:-890}
out=runs/made/$board.$router; mkdir -p "$out"
for kind in kicad_pcb kicad_pro kicad_dru; do
  cp "runs/work/$board/pre.$kind" "$out/bare.$kind"      # placed, no tracks
  cp "runs/work/$board/pre.$kind" "$out/routed.$kind"    # same design rules for the check
done
rm "$out/routed.kicad_pcb"
"$here/routers/$router/route" "$out/bare.kicad_pcb" "$out/routed.kicad_pcb" "$seconds" > "$out/router.log" 2>&1
kicad-cli pcb drc --refill-zones --severity-all --format json -o "$out/drc.json" "$out/routed.kicad_pcb" > /dev/null
python3 - "$out" <<'PY'
import json, re, sys
out = sys.argv[1]
drc = json.load(open(f"{out}/drc.json"))
board = open(f"{out}/routed.kicad_pcb").read()
errors = sum(v["severity"] == "error" for v in drc["violations"])
vias = len(re.findall(r"\(via\b(?!\w)", board))
print(f"{len(drc['unconnected_items'])} open, {errors} errors, {vias} vias: {out}/routed.kicad_pcb")
PY
