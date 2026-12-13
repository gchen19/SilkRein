#!/bin/bash
# E_fable: ERC / DRC(parity, refill) / renders on the final project in this directory.
set -u
cd "$(dirname "$0")"
export PYTHONPATH=/home/user/SilkRoute/kicad_mcp
P=/home/user/SilkRoute/kicad_mcp/.venv/bin/python
tail -3 final_route.log
kicad-cli sch erc --format json -o erc.json --severity-all afe4ch.kicad_sch >/dev/null 2>&1
kicad-cli pcb drc --format json -o drc.json --schematic-parity --refill-zones --severity-all afe4ch.kicad_pcb >/dev/null 2>&1
python3 - <<'PY'
import json, collections
e = json.load(open("erc.json")); c = collections.Counter()
for s in e["sheets"]:
    for v in s["violations"]: c[(v["severity"], v["type"])] += 1
print("ERC:", dict(c) or "0 violations")
d = json.load(open("drc.json"))
c = collections.Counter((v["severity"], v["type"]) for v in d["violations"])
print("DRC:", dict(c)); print("errors:", sum(1 for v in d["violations"] if v["severity"] == "error"),
      "unconnected:", len(d["unconnected_items"]), "parity:", len(d["schematic_parity"]))
PY
$P -c "
from kicad_mcp.tools import authoring
print(authoring.render_schematic('afe4ch.kicad_sch', 'renders/schematic_full.png', dpi=110)['pages'])
print(authoring.render_schematic('afe4ch.kicad_sch', 'renders/schematic.png', dpi=200, crop=True)['png_path'])
r = authoring.render_pcb('afe4ch.kicad_pcb', 'renders/pcb.png', dpi=300, crop=True, per_layer=True); print(r['png_path'], r['layers'])
"
cmp afe4ch.kicad_sch scratch/v5/afe4ch.kicad_sch && echo "schematic byte-identical to v5" || echo "schematic DIFFERS from v5"
$P crtyd.py afe4ch.kicad_pcb | tail -2
