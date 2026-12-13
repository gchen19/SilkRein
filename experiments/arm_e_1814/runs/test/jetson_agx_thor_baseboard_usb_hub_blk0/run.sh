#!/bin/bash
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/jetson_agx_thor_baseboard_usb_hub_blk0
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python /home/user/SilkRoute/experiments/arm_e_1814/check.py jetson_agx_thor_baseboard_usb_hub_blk0.spec.json build --name jetson_agx_thor_baseboard_usb_hub_blk0 2>build.err > build.json
echo "rc=$?"
python3 -c "
import json; r=json.load(open('build.json')); l2=r.pop('layer2'); print(json.dumps(r))
for k,v in l2.items():
  if k=='engaged': print('engaged', [(e['template'],e['anchor_ref']) for e in v])
  else: print(k, json.dumps(v)[:3000])
"
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.rendering import render_schematic; render_schematic('build/jetson_agx_thor_baseboard_usb_hub_blk0.kicad_sch', 'build/jetson_agx_thor_baseboard_usb_hub_blk0.png', crop=True, dpi=120)" >/dev/null 2>&1
