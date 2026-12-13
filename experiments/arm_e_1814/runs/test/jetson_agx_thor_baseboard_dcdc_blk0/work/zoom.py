import sys
from PIL import Image
from kicad_mcp.rendering import render_schematic
N='jetson_agx_thor_baseboard_dcdc_blk0'
render_schematic(f'build/{N}.kicad_sch', 'work/hi.png', crop=True, dpi=300)
im=Image.open('work/hi.png'); W,H=im.size; print(W,H)
# args: fx0 fy0 fx1 fy1 out
fx0,fy0,fx1,fy1=map(float,sys.argv[1:5])
im.crop((int(fx0*W),int(fy0*H),int(fx1*W),int(fy1*H))).save(sys.argv[5])
