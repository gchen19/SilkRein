import sys
from kicad_mcp.tools import authoring
tag=sys.argv[1]
r=authoring.render_schematic('rp2040_min.kicad_sch', f'sch_{tag}.png'); print(str(r)[:300])
r=authoring.render_pcb(sys.argv[2] if len(sys.argv)>2 else 'rp2040_min.kicad_pcb', f'pcb_{tag}.png'); print(str(r)[:300])
