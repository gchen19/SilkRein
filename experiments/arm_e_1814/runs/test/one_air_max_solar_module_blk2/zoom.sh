#!/bin/bash
# zoom.sh tag x0 y0 x1 y1 (fractions)  -> it/tag/zoom.png
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/one_air_max_solar_module_blk2
tag=$1
[ -f it/$tag/hi.png ] || PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "
from kicad_mcp.rendering import render_schematic; render_schematic('it/$tag/one_air_max_solar_module_blk2.kicad_sch', 'it/$tag/hi.png', crop=True, dpi=300)" >/dev/null
/home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "
from PIL import Image
im=Image.open('it/$tag/hi.png'); W,H=im.size
b=(int($2*W),int($3*H),int($4*W),int($5*H)); im.crop(b).save('it/$tag/zoom.png'); print(W,H,b)"
