#!/bin/bash
cd "$(dirname "$0")"
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.rendering import render_schematic; render_schematic('build/solar_charger_charge_and_usb_pd_blk1.kicad_sch', '$1_big.png', crop=True, dpi=300)" 2>&1 | tail -2
/home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "
from PIL import Image
im=Image.open('$1_big.png'); print(im.size); w,h=im.size
im.crop((0,0,w//2+50,h)).save('$1_left.png'); im.crop((w//2-100,0,w,h)).save('$1_right.png')"
