"""SR-1463 — the tps546c23 PRE-ROUTE board: build + SW escape + return vias, then DRC.
Splits the shorts into pad-to-pad (footprint, SR-1275's declared land) vs
Track [SW] (the escape stub), because they are different defects."""
import json, sys, tempfile, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
sys.path.insert(0, "."); sys.path.insert(0, "tests")

import kicad_mcp
from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (bind_recipe, generate_return_vias,
                                         generate_sw_escape, library_recipe)
from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file
from kicad_mcp.cli import KiCadCli

NAME = "tps546c23"
ROOT = Path(kicad_mcp.__file__).parent.parent
FX = ROOT / "tests/datasets/hand_authored_references"
for mod in sorted((FX / NAME / "footprints").glob("*.kicad_mod")):
    if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
        e, _ = footprint_to_catalog_entry(parse_kicad_mod := __import__(
            "kicad_mcp.footprints.parse", fromlist=["parse_kicad_mod"]
        ).parse_kicad_mod(mod))
        pcb_writer.FOOTPRINT_CATALOG[mod.stem] = e

spec = json.loads((FX / NAME / "spec.json").read_text())
spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
res = build_project(spec, out, project_name="t", place_board=True,
                    layout_recipes=[NAME], generate_pours=True,
                    pour_power_planes=True, return_vias=True, wide_net_vias=True)
pcb = Path(res["files"]["pcb"])
circ = parse_spec(spec)
bound = bind_recipe(circ, library_recipe(NAME))[0]
cli = KiCadCli()
sw = generate_sw_escape(bound, circ, pcb)
print(f"SW escape stubs: {len(sw)}")
for w in sw:
    print(f"   net={w.net} width={w.width_mm} pts={[(round(x,3), round(y,3)) for x, y in w.points]}")
stamp_fixed_wiring_file(pcb, sw, generate_return_vias(bound, circ, pcb, cli=cli))

rep = cli.drc(pcb, report_path=out / "drc.json", schematic_parity=False,
              rules_from=pcb)
v = rep.report.get("violations", [])
errs = [x for x in v if x.get("severity") == "error"]
print(f"\nDRC errors: {len(errs)}   (total violations {len(v)})")
shorts_pad, shorts_track, other = [], [], []
for x in errs:
    d = x.get("description", "")
    if x["type"] == "shorting_items":
        (shorts_track if "Track" in d else shorts_pad).append(d)
    else:
        other.append(f'{x["type"]}: {d}')
print(f"\nPAD-TO-PAD shorts (footprint / SR-1275 declared land): {len(shorts_pad)}")
for d in shorts_pad: print("   ", d[:110])
print(f"\nTRACK shorts (the SW escape stub): {len(shorts_track)}")
for d in shorts_track: print("   ", d[:110])
print(f"\nother errors: {len(other)}")
for d in other[:8]: print("   ", d[:110])
