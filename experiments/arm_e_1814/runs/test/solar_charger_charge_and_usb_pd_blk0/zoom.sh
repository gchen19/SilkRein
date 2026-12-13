#!/bin/bash
# zoom.sh outdir  -> renders at 250dpi and splits into 4 quadrant crops
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_charge_and_usb_pd_blk0
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "
from kicad_mcp.rendering import render_schematic; render_schematic('$1/solar_charger_charge_and_usb_pd_blk0.kicad_sch', '$1/hi.png', crop=True, dpi=250)
from PIL import Image
im=Image.open('$1/hi.png'); W,H=im.size; print(W,H)
for i,(x0,y0) in enumerate([(0,0),(W//2,0),(0,H//2),(W//2,H//2)]):
    im.crop((max(0,x0-100),max(0,y0-100),min(W,x0+W//2+100),min(H,y0+H//2+100))).save('$1/q%d.png'%i)
" 2>&1 | tail -1
