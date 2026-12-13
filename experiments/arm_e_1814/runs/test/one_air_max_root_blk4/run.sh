#!/bin/bash
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/one_air_max_root_blk4
/home/user/SilkRoute/kicad_mcp/.venv/bin/python mk.py "$1" || exit 1
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/arm_e_1814/check.py one_air_max_root_blk4.spec.json build --name one_air_max_root_blk4 > build/check.json 2> build/check.err
echo "exit $?"
/home/user/SilkRoute/kicad_mcp/.venv/bin/python - <<'PY'
import json
r=json.load(open('build/check.json'))
print({k:r[k] for k in ('seconds','parity','total','matched','extra','missing_examples','erc_errors')})
l=r['layer2']
for k,v in l.items():
    if k in ('engaged',):
        for e in v: print('ENG',e.get('template'),e.get('anchor_ref'),e.get('owns_refs'),e.get('owns_nets'))
    elif k=='fell_back_to_generic': print('generic',v)
    else: print(k, json.dumps(v)[:3000])
PY
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.rendering import render_schematic; render_schematic('build/one_air_max_root_blk4.kicad_sch', 'build/one_air_max_root_blk4.png', crop=True, dpi=120)"
