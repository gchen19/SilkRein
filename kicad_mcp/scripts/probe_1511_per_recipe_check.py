"""SR-1511 — does the PER-RECIPE opt-in reproduce the trial's wins with the
board-wide flag OFF, and do the recipes that did NOT opt in stay untouched?

The shipped decision is a per-recipe opt-in (default-ON breaks tps25810's pinned
>= 1.0 side-fidelity floor). This is the gate on that: for every library recipe,
build with NO `loop_orient_trial` anywhere in the config and check the emitted
board's hot-loop area against the expected arm —

  * a recipe that opts in  -> must equal the TRIAL-ON area;
  * a recipe that does not -> must equal the TRIAL-OFF area, byte for byte.

Expectations come from scratchpad/probe_1511_default_on.json, written by
scripts/probe_1511_default_on.py; run that first. 21/21 at the time of SR-1511.
"""
import json, sys, tempfile, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
import kicad_mcp
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.pcb_writer import parse_spec, build_pcb
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.authoring.recipes import bind_recipe, grade_recipe_compliance, library_recipe
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan

ROOT = Path(kicad_mcp.__file__).parent.parent
FX = ROOT / "tests/datasets/hand_authored_references"
EXTRA = tuple(sorted((ROOT / "tests/datasets").glob("phase17_*/footprints.pretty")))
OPTED = {"lt8640", "lt8640s", "mcu_decoupling_congestion", "tps56a37", "tps546c25"}
BASE = json.load(open("scratchpad/probe_1511_default_on.json"))["recipes"]
EXP = {r["recipe"]: r for r in BASE}

for name in (sys.argv[1:] or sorted(EXP)):
    for d in (FX / name / "footprints", *EXTRA):
        for m in sorted(d.glob("*.kicad_mod")):
            if m.stem not in pcb_writer.FOOTPRINT_CATALOG:
                e, _ = footprint_to_catalog_entry(parse_kicad_mod(m))
                pcb_writer.FOOTPRINT_CATALOG[m.stem] = e
    spec = json.loads((FX / name / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    circ = parse_spec(spec); rec = library_recipe(name)
    bound = bind_recipe(circ, rec)[0]; comp = compile_recipes(circ, [rec])
    plans = [p for p in (build_intent_plan(b, circ) for b in comp.bound) if not p.is_empty()]
    bs = any(getattr(bc, "side", "") == "opposite"
             for b in (comp.bound or []) for bc in b.companions)
    kw = (dict(refine=True, refine_objective="intent", intent_plan=plans,
               intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0,
               backside_opposite=bs)          # NOTE: no loop_orient_trial here
          if plans else dict(backside_opposite=bs))
    with tempfile.TemporaryDirectory() as td:
        pcb = Path(td) / "x.kicad_pcb"
        build_pcb(circ, pcb, place_board=True, emit_project=False,
                  extra_constraints=comp.constraints if comp.constraints.fixed else None,
                  recipe_keepouts=comp.keepout_specs or None,
                  pour_specs=comp.pour_specs or None, placer=BoardPlacerConfig(**kw))
        area = round(grade_recipe_compliance(pcb, bound, circ).hot_loop_area_mm2, 4)
    want = EXP[name]["on"]["area"] if name in OPTED else EXP[name]["off"]["area"]
    tag = "OPTED-IN " if name in OPTED else "untouched"
    ok = abs(area - want) < 1e-9
    print(f"{name:<28} {tag} area={area:<10} expect={want:<10} {'OK' if ok else '*** MISMATCH'}")
