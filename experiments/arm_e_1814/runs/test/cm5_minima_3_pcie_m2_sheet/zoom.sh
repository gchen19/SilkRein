#!/bin/bash
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/cm5_minima_3_pcie_m2_sheet
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "
from kicad_mcp.rendering import render_schematic; render_schematic('build/cm5_minima_3_pcie_m2_sheet.kicad_sch', 'hi.png', crop=True, dpi=250)" >/dev/null 2>&1
python3 -c "
import sys
from PIL import Image
im=Image.open('hi.png'); w,h=im.size; print(w,h)
boxes=[b.split(',') for b in sys.argv[1:]]
for i,b in enumerate(boxes):
    x0,y0,x1,y1=map(float,b)
    im.crop((int(w*x0),int(h*y0),int(w*x1),int(h*y1))).save(f'crop{i+1}.png')
" "$@"
