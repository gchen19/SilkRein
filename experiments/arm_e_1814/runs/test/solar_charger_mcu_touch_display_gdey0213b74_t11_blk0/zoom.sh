#!/bin/bash
# zoom.sh x y w h (pixels at dpi 240 of cropped image)
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_mcu_touch_display_gdey0213b74_t11_blk0
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c "
from kicad_mcp.rendering import render_schematic; render_schematic('build/solar_charger_mcu_touch_display_gdey0213b74_t11_blk0.kicad_sch', 'build/zoom.png', crop=True, dpi=240, crop_bbox=($1,$2,$3,$4))" >/dev/null
