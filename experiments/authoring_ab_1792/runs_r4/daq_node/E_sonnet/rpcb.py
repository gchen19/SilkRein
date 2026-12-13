import sys
from kicad_mcp.tools import authoring
src=sys.argv[1] if len(sys.argv)>1 else 'daq_node.kicad_pcb'
out=sys.argv[2] if len(sys.argv)>2 else 'renders/pcb.png'
dpi=int(sys.argv[3]) if len(sys.argv)>3 else 200
print(authoring.render_pcb(src,out,dpi=dpi,crop=True))
