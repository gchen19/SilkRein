#!/bin/bash
# build + render helper (fixture-local). usage: ./run.sh
cd "$(dirname "$0")"
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python /home/user/SilkRoute/experiments/arm_e_1814/check.py cm5_minima_3_usb_sheet.spec.json build --name cm5_minima_3_usb_sheet > build/check.json 2> build/check.err
/home/user/SilkRoute/kicad_mcp/.venv/bin/python - <<'PY'
import json
txt=open('build/check.json').read(); i=txt.find('{'); r=json.loads(txt[i:])
print({k:r[k] for k in ('seconds','parity','total','matched','extra','erc_errors')})
for e in r['layer2']['engaged']: print('ENG',e['anchor_ref'],e['owns_refs'],e['owns_nets'])
print('fallback',r['layer2']['fell_back_to_generic'])
PY
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.rendering import render_schematic; render_schematic('build/cm5_minima_3_usb_sheet.kicad_sch', 'build/cm5_minima_3_usb_sheet.png', crop=True, dpi=120)"
