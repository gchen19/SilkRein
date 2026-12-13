"""zoom.py <run_dir> <name> <x0> <y0> <x1> <y1>  — fractions of the crop render, writes <run_dir>/zoom_<name>.png at 300 dpi."""
import sys, os
from PIL import Image
from kicad_mcp.tools import authoring
run, name = sys.argv[1], sys.argv[2]
fx0, fy0, fx1, fy1 = map(float, sys.argv[3:7])
big = os.path.join(run, "sch_crop300.png")
if not os.path.exists(big):
    authoring.render_schematic(os.path.join(run, "afe4ch.kicad_sch"), big, dpi=300, crop=True)
im = Image.open(big); W, H = im.size
box = (int(fx0*W), int(fy0*H), int(fx1*W), int(fy1*H))
im.crop(box).save(os.path.join(run, f"zoom_{name}.png"))
print(os.path.join(run, f"zoom_{name}.png"), box)
