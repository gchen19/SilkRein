#!/bin/bash
# usage: run.sh NAME  (spec at exp/NAME.spec.json)
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/vme_wren_ddr4_ps_blk1
X=$1
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python /home/user/SilkRoute/experiments/arm_e_1814/check.py exp/$X.spec.json exp/$X --name $X > exp/$X.report.json 2>&1
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.rendering import render_schematic; render_schematic('exp/$X/$X.kicad_sch', 'exp/$X/$X.png', crop=True, dpi=120)" >/dev/null 2>&1
python3 -c "
import json;r=json.load(open('exp/$X.report.json'))
print('$X', r['seconds'], 'parity',r['parity'], r['matched'], r['total'], r['extra'], r['erc_errors'])
l=r['layer2']
print('engaged_nondecoupler',sum(1 for e in l['engaged'] if e.get('template')=='user_pose'), 'decoupler',sum(1 for e in l['engaged'] if e.get('template')=='decoupler'))
for k in l:
  if k!='engaged': print(k, json.dumps(l[k])[:800])
"
