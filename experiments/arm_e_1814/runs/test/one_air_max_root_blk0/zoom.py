import sys
from PIL import Image
PY=None
from kicad_mcp.rendering import render_schematic
render_schematic('build/one_air_max_root_blk0.kicad_sch', 'build/hi.png', crop=True, dpi=240)
im=Image.open('build/hi.png'); print(im.size)
W,H=im.size
# args: fractions x0 y0 x1 y1 name
for spec in sys.argv[1:]:
    n,a,b,c,d=spec.split(':')
    im.crop((int(float(a)*W),int(float(b)*H),int(float(c)*W),int(float(d)*H))).save(f'build/z_{n}.png')
