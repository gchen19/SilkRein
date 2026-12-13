#!/bin/bash
# variant.sh NAME draw_variant.json -> builds into var/NAME without touching the main spec
set -e
D=/home/user/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_mcu_touch_display_gdey0213b74_t11_blk0
cd $D; mkdir -p var/$1
python3 - "$1" "$2" <<'PY'
import json,sys
s=json.load(open("solar_charger_mcu_touch_display_gdey0213b74_t11_blk0.spec.json"))
d=json.load(open(sys.argv[2]))
s["draw"]=d["draw"]
for p in s["parts"]:
    p.pop("role",None)
    if p["ref"] in d.get("roles",{}): p["role"]=d["roles"][p["ref"]]
json.dump(s,open(f"var/{sys.argv[1]}/spec.json","w"),indent=1)
PY
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/arm_e_1814/check.py var/$1/spec.json var/$1 --name $1 > var/$1/check.json 2>var/$1/err.log
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c \
  "from kicad_mcp.rendering import render_schematic; render_schematic('var/$1/$1.kicad_sch', 'var/$1/$1.png', crop=True, dpi=120)" >/dev/null 2>&1
python3 -c "
import json;r=json.load(open('var/$1/check.json'));print('$1',{k:r[k] for k in ('parity','matched','total','extra','erc_errors')})"
