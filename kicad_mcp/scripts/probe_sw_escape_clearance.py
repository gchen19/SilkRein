"""SR-1463 fast loop — score the SW escape stub against an EXISTING board.

The recipe build costs ~1 h on tps546c23 (sch_gd lever selection), which is a
useless iteration loop for a geometry bug in the PCB path. This takes a board
that already exists, regenerates only the escape, and reports every other-net
IC pad the stub's segments actually cross. Seconds, not an hour.
"""
import json, math, sys, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
sys.path.insert(0, "."); sys.path.insert(0, "tests")

import kicad_mcp
from kicad_mcp import sexpr
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, generate_sw_escape, library_recipe
from kicad_mcp.analysis.pdn import _parse_pcb
from kicad_mcp.footprints.parse import parse_kicad_mod

NAME = "tps546c23"
ROOT = Path(kicad_mcp.__file__).parent.parent
FX = ROOT / "tests/datasets/hand_authored_references" / NAME
for mod in sorted((FX / "footprints").glob("*.kicad_mod")):
    if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
        e, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
        pcb_writer.FOOTPRINT_CATALOG[mod.stem] = e

pcb = Path(sys.argv[1] if len(sys.argv) > 1 else FX / "good_placement_wip.kicad_pcb")
spec = json.loads((FX / "spec.json").read_text())
circ = parse_spec(spec)
bound = bind_recipe(circ, library_recipe(NAME))[0]

sw = generate_sw_escape(bound, circ, pcb)
print(f"board: {pcb.name}")
print(f"SW escape stubs: {len(sw)}")
if not sw:
    raise SystemExit("no escape generated")

d = _parse_pcb(pcb)
names = d["net_names"]
pads = d["pads"]
ic = bound.ic_ref
sw_net = sw[0].net
W = sw[0].width_mm

def seg_pad_hit(p1, p2, c, half, clear):
    """Does the segment (width W) come within `clear` of an axis-aligned pad?"""
    hx, hy = half[0] + W / 2 + clear, half[1] + W / 2 + clear
    # sample the segment densely — exact enough at 0.01 mm for a report
    n = max(2, int(math.dist(p1, p2) / 0.01))
    for i in range(n + 1):
        t = i / n
        x = p1[0] + (p2[0] - p1[0]) * t
        y = p1[1] + (p2[1] - p1[1]) * t
        if abs(x - c[0]) <= hx and abs(y - c[1]) <= hy:
            return True
    return False

for w in sw:
    print(f"  net={w.net} w={w.width_mm} pts={[(round(x,3), round(y,3)) for x, y in w.points]}")
    for (ref, num), pad in pads.items():
        if ref != ic:
            continue
        pnet = names.get(pad.net_id, "")
        if pnet == sw_net:
            continue
        size = getattr(pad, "size_mm", None) or (0.25, 0.6)
        half = (size[0] / 2, size[1] / 2)
        for a, b in zip(w.points[:-1], w.points[1:]):
            if seg_pad_hit(a, b, pad.world_at, half, 0.0):
                print(f"     ✗ SHORTS pad {num} [{pnet}] @ "
                      f"({pad.world_at[0]:.3f}, {pad.world_at[1]:.3f}) size={size}")
                break
