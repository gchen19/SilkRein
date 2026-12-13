import sys,os
from kicad_mcp.tools import authoring
D=os.path.dirname(os.path.abspath(__file__))
src,tag=sys.argv[1],sys.argv[2]
r=authoring.render_pcb(f"{D}/{src}",f"{D}/renders/pcb_{tag}.png",dpi=250,crop=True)
print(r.get("png_path"))
