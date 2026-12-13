import sys
from kicad_mcp.tools import authoring
from PIL import Image
d=sys.argv[1]
rs=getattr(authoring.render_schematic,'fn',authoring.render_schematic)
rs(d+'/rp2040_min.kicad_sch',d+'/sch_hi.png',dpi=260,crop=True)
im=Image.open(d+'/sch_hi.png'); W,H=im.size; print(W,H)
for i,(a,b,c,e) in enumerate([tuple(map(float,s.split(','))) for s in sys.argv[2:]]):
    im.crop((int(a*W),int(b*H),int(c*W),int(e*H))).save(f'{d}/z{i}.png')
