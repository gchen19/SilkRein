#!/bin/bash
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/cm5_minima_3_pcie_m2_sheet
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/arm_e_1814/check.py cm5_minima_3_pcie_m2_sheet.spec.json build --name cm5_minima_3_pcie_m2_sheet > build.log 2> build.err
echo exit $?
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c \
  "from kicad_mcp.rendering import render_schematic; render_schematic('build/cm5_minima_3_pcie_m2_sheet.kicad_sch', 'build/cm5_minima_3_pcie_m2_sheet.png', crop=True, dpi=120)" > render.log 2>&1
python3 - <<'PY'
import json
r=json.load(open('build.log'))
l2=r.pop('layer2')
print(json.dumps(r,indent=0)[:1500])
s=json.dumps(l2)
print(len(s))
def walk(o,path=''):
    if isinstance(o,dict):
        if o.get('decision') in ('declined','stretched') or 'declin' in json.dumps(o)[:0]:
            print(path, json.dumps(o)[:400])
        for k,v in o.items(): walk(v,path+'/'+k)
    elif isinstance(o,list):
        for i,v in enumerate(o): walk(v,path+f'[{i}]')
walk(l2)
PY
