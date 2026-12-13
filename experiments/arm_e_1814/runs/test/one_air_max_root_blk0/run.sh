#!/bin/bash
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/one_air_max_root_blk0
/home/user/SilkRoute/kicad_mcp/.venv/bin/python mkspec.py || exit 1
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/arm_e_1814/check.py one_air_max_root_blk0.spec.json build --name one_air_max_root_blk0 > build.json 2> build.err
echo "exit $?"
N=$(cat iter 2>/dev/null || echo 0); N=$((N+1)); echo $N > iter
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "
from kicad_mcp.rendering import render_schematic; render_schematic('build/one_air_max_root_blk0.kicad_sch', 'build/one_air_max_root_blk0.png', crop=True, dpi=120)"
/home/user/SilkRoute/kicad_mcp/.venv/bin/python - <<'PY'
import json
r=json.load(open('build.json'))
print({k:r[k] for k in ('seconds','parity','total','matched','extra','erc_errors')})
l=r['layer2'] or {}
for k,v in l.items():
    if k in ('engaged',): 
        for e in v: print('ENG', e.get('template'), e.get('anchor_ref'), e.get('owns_refs'))
    else: print(k, json.dumps(v)[:1500])
PY
