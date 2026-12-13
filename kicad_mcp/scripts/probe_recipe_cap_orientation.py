"""SR-1404 — is the recipe placing its decouplers REVERSED?

Public-API only: build both arms, read pad world positions off the emitted
board, and for every cap on the hot loop ask which of its pads faces the IC's
ground pin. Also reports the grader's area/compact verdict.
"""
import json, math, sys, tempfile, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
sys.path.insert(0, "."); sys.path.insert(0, "tests")

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (bind_recipe, compare_grades,
                                         grade_recipe_compliance, library_recipe)
from kicad_mcp.analysis.pdn import _parse_pcb

NAME = "tps56a37"
import kicad_mcp
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.footprints.parse import parse_kicad_mod
ROOT = Path(kicad_mcp.__file__).parent.parent
FX = ROOT / "tests/datasets/hand_authored_references"
for mod in sorted((FX / NAME / "footprints").glob("*.kicad_mod")):
    if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
        e, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
        pcb_writer.FOOTPRINT_CATALOG[mod.stem] = e
spec = json.loads((FX / NAME / "spec.json").read_text())
spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})

def pads_of(pcb):
    d = _parse_pcb(Path(pcb))
    names = d["net_names"]
    out = {}
    for (ref, num), pad in d["pads"].items():          # {(ref, pad_no): _Pad}
        out.setdefault(ref, []).append(
            (num, pad.world_at, names.get(pad.net_id, "")))
    return out

def report(tag, pcb, bound, circ):
    g = grade_recipe_compliance(Path(pcb), bound, circ)
    pads = pads_of(pcb)
    ic = None
    for ref, ps in pads.items():
        if len(ps) > 6:
            ic = (ref, ps); break
    gnd_pins = [(n, xy) for (n, xy, net) in (ic[1] if ic else []) if net and "GND" in net.upper()]
    print(f"\n===== {tag}   hot_area={g.hot_loop_area_mm2:.4f}  perim={g.hot_loop_perimeter_mm:.4f}")
    if ic: print(f"      IC={ic[0]}  ground pins: {len(gnd_pins)}")
    for ref, ps in sorted(pads.items()):
        if len(ps) != 2 or not ref or not ref.startswith("C"):
            continue
        nets = {n: (xy, net) for (n, xy, net) in ps}
        gp = [k for k, (xy, net) in nets.items() if net and "GND" in net.upper()]
        pp = [k for k in nets if k not in gp]
        if not gp or not pp or not gnd_pins:
            continue
        gxy, pxy = nets[gp[0]][0], nets[pp[0]][0]
        icg = min(gnd_pins, key=lambda t: math.dist(t[1], gxy))[1]
        dg, dp = math.dist(gxy, icg), math.dist(pxy, icg)
        print(f"      {ref:4s} gnd_pad->ICgnd {dg:6.3f}   pwr_pad->ICgnd {dp:6.3f}   "
              f"{'REVERSED' if dp < dg else 'ok'}")
    return g

with tempfile.TemporaryDirectory() as td:
    d = Path(td)
    circ = parse_spec(spec)
    bound = bind_recipe(circ, library_recipe(NAME))[0]
    r = build_project(spec, d/"r", project_name="p", place_board=True, layout_recipes=[NAME])["files"]["pcb"]
    b = build_project(spec, d/"b", project_name="p", place_board=True)["files"]["pcb"]
    gr = report("RECIPE", r, bound, circ)
    gb = report("BARE", b, bound, circ)
    c = compare_grades(gr, gb, require_loop_area=True)
    print(f"\nloop_area {c.hot_loop_area_mm2}  improved={c.loop_area_improved}  "
          f"red={c.loop_area_reduction_pct}%  beats_baseline={c.beats_baseline}")
