#!/bin/bash
# usage: run.sh <tag>
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/one_air_max_solar_module_blk2
tag=$1
mkdir -p it/$tag
/home/user/SilkRoute/kicad_mcp/.venv/bin/python mkspec.py it/$tag/spec.json
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python /home/user/SilkRoute/experiments/arm_e_1814/check.py it/$tag/spec.json it/$tag --name one_air_max_solar_module_blk2 > it/$tag/report.json 2> it/$tag/stderr.log
python3 -c "
import json;r=json.load(open('it/$tag/report.json'));l=r['layer2'];print('parity',r['parity'],r['matched'],r['total'],r['extra'],'erc',r['erc_errors'],'s',r['seconds']);print({k:v for k,v in l.items() if k not in ('fell_back_to_generic',)})" 
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "
from kicad_mcp.rendering import render_schematic; render_schematic('it/$tag/one_air_max_solar_module_blk2.kicad_sch', 'it/$tag/one_air_max_solar_module_blk2.png', crop=True, dpi=120)"
