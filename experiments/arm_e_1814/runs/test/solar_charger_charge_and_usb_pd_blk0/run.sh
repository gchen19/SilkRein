#!/bin/bash
# usage: run.sh draw.json outdir
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_charge_and_usb_pd_blk0
/home/user/SilkRoute/kicad_mcp/.venv/bin/python apply_draw.py $1
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  diagwrap.py $2.diag /home/user/SilkRoute/experiments/arm_e_1814/check.py solar_charger_charge_and_usb_pd_blk0.spec.json $2 --name solar_charger_charge_and_usb_pd_blk0 > $2.log 2>&1
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c \
  "from kicad_mcp.rendering import render_schematic; render_schematic('$2/solar_charger_charge_and_usb_pd_blk0.kicad_sch', '$2/solar_charger_charge_and_usb_pd_blk0.png', crop=True, dpi=120)" >/dev/null 2>&1
/home/user/SilkRoute/kicad_mcp/.venv/bin/python - $2.log <<'PY'
import json,sys,re
t=open(sys.argv[1]).read()
i=t.rfind('\n{\n')
r=json.loads(t[i+1:])
print({k:r[k] for k in ('seconds','parity','total','matched','extra','erc_errors','missing_examples')})
l2=r['layer2'] or {}
for k,v in l2.items():
    if k in ('engaged',):
        for e in v: print(' ENG', e.get('template'), e.get('anchor_ref'), e.get('owns_refs'), e.get('owns_nets'))
    elif k=='fell_back_to_generic': print(' FB', v)
    else: print(' ', k, json.dumps(v)[:3000])
PY
echo '--- diag (non-posed)'; awk -F'|' '{last[$2]=$0} END{for(k in last) print last[k]}' $2.diag | grep -v '|posed|' | cut -c1-500
