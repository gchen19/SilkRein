import sys
from kicad_mcp.rendering import render_schematic
render_schematic('build/royalblue54l_feather_nrf54l15_sheet.kicad_sch', 'big.png', crop=True, dpi=250)
from PIL import Image; im=Image.open('big.png'); w,h=im.size
im.crop((int(w*0.5),int(h*0.15),w,int(h*0.62))).save('z_tr.png')
im.crop((int(w*0.45),int(h*0.52),w,int(h*0.85))).save('z_br.png')
im.crop((0,0,int(w*0.5),int(h*0.45))).save('z_tl.png')
im.crop((0,int(h*0.6),int(w*0.6),h)).save('z_bl.png')
