#!/bin/bash
# usage: run.sh outdir
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/one_air_max_root_blk2
OUT=${1:-build}
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python /home/user/SilkRoute/experiments/arm_e_1814/check.py one_air_max_root_blk2.spec.json $OUT --name one_air_max_root_blk2 > $OUT.log 2>&1
echo exit $?
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.rendering import render_schematic; render_schematic('$OUT/one_air_max_root_blk2.kicad_sch', '$OUT/one_air_max_root_blk2.png', crop=True, dpi=120)"
python3 - $OUT.log <<'PY'
import json,sys,re
t=open(sys.argv[1]).read()
i=t.find('{\n "sch"')
d=json.loads(t[i:])
print({k:d[k] for k in d if k not in ('layer2',)})
l2=d.get('layer2') or {}
for k,v in l2.items():
    if k in ('emissions','fell_back_to_generic'): continue
    print(k, json.dumps(v)[:3000])
PY
