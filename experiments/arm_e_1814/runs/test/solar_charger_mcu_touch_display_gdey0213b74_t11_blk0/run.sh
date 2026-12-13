#!/bin/bash
# usage: run.sh  -> applies draw.json to spec, builds, renders, summarises
set -e
D=/home/user/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_mcu_touch_display_gdey0213b74_t11_blk0
N=solar_charger_mcu_touch_display_gdey0213b74_t11_blk0
cd $D
python3 - <<'PY'
import json
N="solar_charger_mcu_touch_display_gdey0213b74_t11_blk0"
s=json.load(open(N+".spec.json"))
d=json.load(open("draw.json"))
s["draw"]=d["draw"]
for p in s["parts"]:
    p.pop("role",None)
    if p["ref"] in d.get("roles",{}): p["role"]=d["roles"][p["ref"]]
json.dump(s,open(N+".spec.json","w"),indent=1)
PY
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/arm_e_1814/check.py $N.spec.json build --name $N > build/check.json 2> build/err.log || { echo BUILD FAILED; tail -20 build/err.log; exit 1; }
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c \
  "from kicad_mcp.rendering import render_schematic; render_schematic('build/$N.kicad_sch', 'build/$N.png', crop=True, dpi=120)" >/dev/null 2>&1
python3 - <<'PY'
import json
r=json.load(open("build/check.json"))
print({k:r[k] for k in ("seconds","parity","total","matched","extra","erc_errors")})
l2=r["layer2"]
for k,v in l2.items():
    if k in ("engaged",):
        for e in v: print(" engaged", e.get("template"), e.get("anchor_ref"), e.get("owns_refs"))
    else: print(k, json.dumps(v)[:3000])
PY
