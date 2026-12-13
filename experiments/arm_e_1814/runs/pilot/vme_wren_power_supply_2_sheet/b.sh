#!/bin/bash
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/pilot/vme_wren_power_supply_2_sheet
SPEC=${1:-vme_wren_power_supply_2_sheet.spec.json}
OUT=${2:-build}
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python /home/user/SilkRoute/experiments/arm_e_1814/check.py $SPEC $OUT --name vme_wren_power_supply_2_sheet > $OUT.report.json 2> $OUT.err.log
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.rendering import render_schematic; render_schematic('$OUT/vme_wren_power_supply_2_sheet.kicad_sch', '$OUT/vme_wren_power_supply_2_sheet.png', crop=True, dpi=120)" >> $OUT.err.log 2>&1
/home/user/SilkRoute/kicad_mcp/.venv/bin/python - $OUT.report.json <<'PY'
import json,sys
r=json.load(open(sys.argv[1]))
l2=r.pop('layer2')
print(json.dumps({k:v for k,v in r.items()}, indent=None)[:1500])
s=json.dumps(l2)
print('layer2 len', len(s))
print(s[:4000])
PY
