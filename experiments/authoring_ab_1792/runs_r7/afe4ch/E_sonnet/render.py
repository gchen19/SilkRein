import sys, os
from kicad_mcp.tools import authoring
D = os.path.dirname(os.path.abspath(__file__))
tag = sys.argv[1]
os.makedirs(f"{D}/renders", exist_ok=True)
r = authoring.render_schematic(f"{D}/afe4ch.kicad_sch", f"{D}/renders/sch_{tag}.png", dpi=200, crop=True)
print(r.get("png_path"), r.get("pages"))
