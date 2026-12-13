"""SR-1511 — does `loop_orient_trial` break the PINNED side-fidelity floors?

Only three floors exist (test_side_fidelity.py): bq25622 >= 0.93,
tps61235 >= 0.92, tps25810 >= 1.0. Scored with the TESTS' OWN golden side maps,
which is what makes these comparable to the pinned numbers (the corpus probe
uses no side_map, so its absolutes are not).

⚠ This drives `build_pcb`, while the gate drives `build_project`. On tps25810
the OFF arm reproduces the pinned value exactly (1.0 = 5.0/5.0) so the
comparison is sound there; on bq25622/tps61235 it does NOT reproduce the gate's
board (0.8125/0.8571 vs floors of 0.93/0.92) and those rows say nothing about
the gate's verdict — but neither of those boards MOVES, so the trial cannot
change them either way.
"""
import json
import sys
import tempfile
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, "."); sys.path.insert(0, "tests")
from test_side_fidelity import GOLDEN_BQ, GOLDEN_T6, GOLDEN_T25

import kicad_mcp
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, grade_side_fidelity, library_recipe
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from kicad_mcp.footprints.parse import parse_kicad_mod

ROOT = Path(kicad_mcp.__file__).parent.parent
FX = ROOT / "tests/datasets/hand_authored_references"
EXTRA = tuple(sorted((ROOT / "tests/datasets").glob("phase17_*/footprints.pretty")))
CASES = [("bq25622", GOLDEN_BQ, 0.93), ("tps61235", GOLDEN_T6, 0.92),
         ("tps25810", GOLDEN_T25, 1.0)]

for name, gmap, floor in CASES:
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
    res = {}
    for trial in (False, True):
        kw = (dict(refine=True, refine_objective="intent", intent_plan=plans,
                   intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0,
                   backside_opposite=bs, loop_orient_trial=trial)
              if plans else dict(backside_opposite=bs, loop_orient_trial=trial))
        with tempfile.TemporaryDirectory() as td:
            pcb = Path(td) / "x.kicad_pcb"
            build_pcb(circ, pcb, place_board=True, emit_project=False,
                      extra_constraints=comp.constraints if comp.constraints.fixed else None,
                      recipe_keepouts=comp.keepout_specs or None,
                      pour_specs=comp.pour_specs or None,
                      placer=BoardPlacerConfig(**kw))
            sf = grade_side_fidelity(pcb, bound, side_map=gmap)
            res[trial] = (sf.agreement, sf.score, sf.max_score)
    (a_off, s_off, m_off), (a_on, s_on, m_on) = res[False], res[True]
    v_off = "PASS" if a_off is not None and a_off >= floor else "FAIL"
    v_on = "PASS" if a_on is not None and a_on >= floor else "FAIL"
    print(f"{name:<12} floor>={floor:<5} OFF {a_off} [{s_off}/{m_off}] {v_off}   "
          f"ON {a_on} [{s_on}/{m_on}] {v_on}"
          f"{'   <== BREAKS' if v_off == 'PASS' and v_on == 'FAIL' else ''}")
