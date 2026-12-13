#!/bin/bash
# usage: run.sh N  (uses draw_N.json)
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/royalblue54l_feather_nrf54l15_sheet
PY=/home/user/SilkRoute/kicad_mcp/.venv/bin/python
$PY mk.py draw_$1.json || exit 1
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp $PY /home/user/SilkRoute/experiments/arm_e_1814/check.py royalblue54l_feather_nrf54l15_sheet.spec.json build --name royalblue54l_feather_nrf54l15_sheet > iter$1.json 2> iter$1.err
echo exit $?
PYTHONPATH=/home/user/SilkRoute/kicad_mcp $PY -c "from kicad_mcp.rendering import render_schematic; render_schematic('build/royalblue54l_feather_nrf54l15_sheet.kicad_sch', 'iter$1.png', crop=True, dpi=120)"
$PY - <<PYEOF
import json
r=json.load(open('iter$1.json'))
print('seconds',r['seconds'],'parity',r['parity'],r['matched'],r['total'],r['extra'],'erc',r['erc_errors'])
l2=r['layer2']
for k,v in l2.items():
    if k in('engaged',): 
        for e in v: print(' ENG',e.get('template'),e.get('anchor_ref'),e.get('owns_refs'))
    elif k=='fell_back_to_generic': print(' generic',v)
    else: print(' ',k,json.dumps(v)[:1500])
PYEOF
