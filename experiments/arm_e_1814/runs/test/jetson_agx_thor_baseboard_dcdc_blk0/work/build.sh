#!/bin/bash
# usage: build.sh <iter>
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/jetson_agx_thor_baseboard_dcdc_blk0
N=jetson_agx_thor_baseboard_dcdc_blk0
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/arm_e_1814/check.py $N.spec.json build --name $N > work/it$1.json 2> work/it$1.err
echo "exit $?"
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c \
  "from kicad_mcp.rendering import render_schematic; render_schematic('build/$N.kicad_sch', 'build/$N.png', crop=True, dpi=120)" >/dev/null 2>&1
cp build/$N.png work/it$1.png; cp $N.spec.json work/it$1.spec.json
/home/user/SilkRoute/kicad_mcp/.venv/bin/python - <<PY
import json
r=json.load(open('work/it$1.json'))
print({k:r[k] for k in ('seconds','parity','total','matched','extra','erc_errors')})
l2=r['layer2']
for k,v in l2.items():
    if k in ('engaged',): 
        print('engaged', [ (e.get('template'), e.get('anchor_ref')) for e in v])
    elif k=='fell_back_to_generic': print(k, v)
    elif isinstance(v,(list,dict)): print(k, json.dumps(v)[:3000])
    else: print(k, v)
PY
