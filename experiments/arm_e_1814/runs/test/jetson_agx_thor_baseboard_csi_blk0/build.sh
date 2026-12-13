#!/bin/bash
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/jetson_agx_thor_baseboard_csi_blk0
/home/user/SilkRoute/kicad_mcp/.venv/bin/python edit_spec.py $1 || exit 1
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/arm_e_1814/check.py jetson_agx_thor_baseboard_csi_blk0.spec.json build --name jetson_agx_thor_baseboard_csi_blk0 > build.log 2> build.err
echo exit $?
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c \
  "from kicad_mcp.rendering import render_schematic; render_schematic('build/jetson_agx_thor_baseboard_csi_blk0.kicad_sch', 'build/jetson_agx_thor_baseboard_csi_blk0.png', crop=True, dpi=120)" > /dev/null 2>&1
/home/user/SilkRoute/kicad_mcp/.venv/bin/python - <<'PY'
import json
r=json.load(open('build.log'))
print({k:r[k] for k in r if k not in ('layer2',)})
def walk(o,path=''):
    if isinstance(o,dict):
        if o.get('decision') or o.get('component')=='user_pose':
            print(path, json.dumps(o)[:400])
        for k,v in o.items(): walk(v,path+'/'+k)
    elif isinstance(o,list):
        for i,v in enumerate(o): walk(v,path+f'[{i}]')
walk(r.get('layer2'))
PY
