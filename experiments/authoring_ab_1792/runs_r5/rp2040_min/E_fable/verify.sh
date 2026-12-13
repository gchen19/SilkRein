#!/bin/bash
# ERC + DRC (schematic parity, refilled zones) on the current project files.
cd /home/user/SilkRoute/experiments/authoring_ab_1792/runs_r5/rp2040_min/E_fable
PCB=${1:-rp2040_min.kicad_pcb}
kicad-cli sch erc --format json --severity-all --exit-code-violations -o erc.json rp2040_min.kicad_sch >/dev/null 2>&1; echo "erc exit $?"
kicad-cli pcb drc --format json --severity-all --schematic-parity --refill-zones --exit-code-violations -o drc.json "$PCB" >/dev/null 2>&1; echo "drc exit $?"
/home/user/SilkRoute/kicad_mcp/.venv/bin/python - <<'PY'
import json, collections
e=json.load(open("erc.json")); d=json.load(open("drc.json"))
def summ(items):
    c=collections.Counter((v["severity"],v["type"]) for v in items); return dict(c)
ev=[v for s in e.get("sheets",[]) for v in s.get("violations",[])]
print("ERC: errors",sum(1 for v in ev if v["severity"]=="error"),"warnings",sum(1 for v in ev if v["severity"]=="warning"), summ(ev))
dv=d.get("violations",[]); un=d.get("unconnected_items",[]); sp=d.get("schematic_parity",[])
print("DRC: violations",len(dv),"(errors",sum(1 for v in dv if v["severity"]=="error"),") unconnected",len(un),"parity",len(sp))
print("  by type:",summ(dv)); print("  parity:",summ(sp))
PY
