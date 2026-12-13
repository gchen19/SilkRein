import sys
from kicad_mcp.tools import authoring
from PIL import Image
d=sys.argv[1]
r=authoring.render_schematic(d+'/afe4ch.kicad_sch',d+'_hi.png',dpi=300,crop=True)
im=Image.open(d+'_hi.png'); W,H=im.size
for name,box in [("ch1",(0.12,0.08,0.6,0.30)),("u2",(0.55,0.0,1.0,0.45)),("ch4",(0.12,0.68,0.6,1.0)),("j1",(0,0.3,0.45,0.6))]:
    im.crop((int(W*box[0]),int(H*box[1]),int(W*box[2]),int(H*box[3]))).save(f"{d}_{name}.png")
