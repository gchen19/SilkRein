#!/bin/bash
# build + render; usage: ./run.sh <iter>
cd /home/user/SilkRoute/experiments/arm_e_1814/runs/test/video_modul_sheet
timeout 1200 env PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python \
  /home/user/SilkRoute/experiments/arm_e_1814/check.py video_modul_sheet.spec.json build --name video_modul_sheet > build/check_$1.json 2> build/check_$1.err
echo "exit $?"
PYTHONPATH=/home/user/SilkRoute/kicad_mcp /home/user/SilkRoute/kicad_mcp/.venv/bin/python -c \
  "from kicad_mcp.rendering import render_schematic; render_schematic('build/video_modul_sheet.kicad_sch', 'build/video_modul_sheet.png', crop=True, dpi=120)"
cp build/video_modul_sheet.png build/iter_$1.png
