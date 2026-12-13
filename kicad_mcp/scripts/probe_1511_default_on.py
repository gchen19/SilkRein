"""SR-1511 — what would `loop_orient_trial` default-ON cost the GOLD corpus?

SR-1404 shipped the trial opt-in and proved it buys a lot of enclosed hot-loop
area (9 of 21 recipes improve, 0 regress on the loop metrics). That is not
enough to make it the default: an earlier attempt at the same defect moved parts
off their datasheet edges (`C1: want N got NE`, bq25622 side-fidelity floor
0.93 -> 0.875), which the loop metrics cannot see.

So this measures, per recipe, BOTH arms on the metrics the gold corpus grades:

  * side fidelity   -- does each companion land on the IC side the datasheet
                       figure puts it on (grade_side_fidelity)
  * placement fidelity -- proximity slack + side (grade_placement_fidelity)
  * hot-loop area / perimeter / placement inductance (the trial's own objective)
  * wall-clock cost of the placement, both arms (the trial is 1 + 3N placements)

A rotation that buys loop area by walking a companion off its datasheet edge is
a TRADE, and the decision needs it priced.

    PYTHONPATH=. .venv/bin/python scripts/probe_1511_default_on.py [recipe ...]
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import traceback
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")

import kicad_mcp
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe,
    grade_placement_fidelity,
    grade_recipe_compliance,
    grade_side_fidelity,
    library_recipe,
)
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from kicad_mcp.footprints.parse import parse_kicad_mod

ROOT = Path(kicad_mcp.__file__).parent.parent
LIB = ROOT / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"
FX = ROOT / "tests/datasets/hand_authored_references"
EXTRA = tuple(sorted((ROOT / "tests/datasets").glob("phase17_*/footprints.pretty")))
NAMES = sys.argv[1:] or sorted(
    {p.stem for p in LIB.glob("*.json")}
    & {p.name for p in FX.iterdir() if p.is_dir()})


def _register(name: str) -> None:
    for d in (FX / name / "footprints", *EXTRA):
        for mod in sorted(d.glob("*.kicad_mod")):
            if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
                entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
                pcb_writer.FOOTPRINT_CATALOG[mod.stem] = entry


def _arm(circ, comp, plans, backside, bound, trial):
    kw = (dict(refine=True, refine_objective="intent", intent_plan=plans,
               intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0,
               backside_opposite=backside, loop_orient_trial=trial)
          if plans else dict(backside_opposite=backside, loop_orient_trial=trial))
    with tempfile.TemporaryDirectory() as td:
        pcb = Path(td) / "x.kicad_pcb"
        t0 = time.perf_counter()
        build_pcb(circ, pcb, place_board=True, emit_project=False,
                  extra_constraints=(comp.constraints
                                     if comp.constraints.fixed else None),
                  recipe_keepouts=comp.keepout_specs or None,
                  pour_specs=comp.pour_specs or None,
                  placer=BoardPlacerConfig(**kw))
        secs = time.perf_counter() - t0
        g = grade_recipe_compliance(pcb, bound, circ)
        sf = grade_side_fidelity(pcb, bound)
        pf = grade_placement_fidelity(pcb, bound, circ)
        return {
            "area": round(g.hot_loop_area_mm2, 4),
            "perim": round(g.hot_loop_perimeter_mm, 4),
            "plc_nh": round(g.hot_loop_placement_inductance_nh, 4),
            # ``agreement`` is score/max_score — the normalised ratio the gold
            # gates pin as a FLOOR, and the exact figure SR-1404's earlier attempt
            # regressed (bq25622 0.93 -> 0.875). ``score`` alone is a raw count
            # and moves with the companion count, so it is not comparable.
            "side_agreement": (None if sf.agreement is None
                               else round(sf.agreement, 4)),
            "side_score": [round(sf.score, 3), round(sf.max_score, 3)],
            # PlacementFidelity has no single score: the reducible looseness is
            # the mean proximity slack (lower is tighter).
            "mean_slack_mm": (None if pf.mean_slack_mm is None
                              else round(pf.mean_slack_mm, 4)),
            "n_floor_limited": pf.n_floor_limited,
            "secs": round(secs, 3),
        }


out, failed = [], []
for i, name in enumerate(NAMES, 1):
    try:
        _register(name)
        spec = json.loads((FX / name / "spec.json").read_text())
        spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
        circ = parse_spec(spec)
        rec = library_recipe(name)
        bound = bind_recipe(circ, rec)[0]
        comp = compile_recipes(circ, [rec])
        plans = [p for p in (build_intent_plan(b, circ) for b in comp.bound)
                 if not p.is_empty()]
        backside = any(getattr(bc, "side", "") == "opposite"
                       for b in (comp.bound or []) for bc in b.companions)
        off = _arm(circ, comp, plans, backside, bound, False)
        on = _arm(circ, comp, plans, backside, bound, True)
        moved = abs(off["area"] - on["area"]) > 1e-9
        out.append({"recipe": name, "off": off, "on": on, "moved": moved})
        print(f"[{i}/{len(NAMES)}] {name}: "
              f"{'MOVED' if moved else 'same '}  "
              f"area {off['area']}→{on['area']}  "
              f"side {off['side_agreement']}→{on['side_agreement']}  "
              f"slack {off['mean_slack_mm']}→{on['mean_slack_mm']}  "
              f"secs {off['secs']}→{on['secs']}", flush=True)
    except Exception as exc:                                   # noqa: BLE001
        failed.append({"recipe": name, "error": f"{type(exc).__name__}: {exc}"})
        print(f"[{i}/{len(NAMES)}] {name}: FAILED {type(exc).__name__}: {exc}",
              flush=True)
        traceback.print_exc()

dest = Path(os.environ.get("CENSUS_OUT", "scratchpad/probe_1511_default_on.json"))
dest.write_text(json.dumps({"recipes": out, "failed": failed}, indent=1))
mv = [r for r in out if r["moved"]]
# Materiality floors. A raw `!=` on a geometric quantity reports noise as a
# regression: on tps56a37 the trial moves mean slack by 0.0041 mm on a 1.95 mm
# base (0.2 %), which is nothing like the failure this decision is looking for
# (SR-1404's earlier attempt walked companions onto the wrong IC edge and dropped
# side agreement 0.93 -> 0.875). Side agreement is the metric the gold gates pin
# as a floor, so it gets the tight threshold; slack is a soft quality measure.
_SIDE_TOL = 1e-4          # a real octant change moves this by >= 1/n_companions
_SLACK_TOL_PCT = 2.0      # relative, so it scales with the board


def _worse(on, off, key, tol=1e-9):
    a, b = on.get(key), off.get(key)
    return a is not None and b is not None and a < b - tol


def _looser(on, off):
    a, b = on.get("mean_slack_mm"), off.get("mean_slack_mm")
    if a is None or b is None or b <= 0:
        return False
    return (a - b) / b * 100.0 > _SLACK_TOL_PCT


regress = [r["recipe"] for r in mv
           if _worse(r["on"], r["off"], "side_agreement", _SIDE_TOL)
           or _looser(r["on"], r["off"])]
near = [(r["recipe"],
         round(r["on"]["side_agreement"] - r["off"]["side_agreement"], 4)
         if r["on"]["side_agreement"] is not None else None,
         round((r["on"]["mean_slack_mm"] - r["off"]["mean_slack_mm"])
               / r["off"]["mean_slack_mm"] * 100.0, 2)
         if r["off"].get("mean_slack_mm") else None)
        for r in mv]
tot_off = sum(r["off"]["secs"] for r in out)
tot_on = sum(r["on"]["secs"] for r in out)
print(f"\n{len(out)} graded, {len(failed)} failed, {len(mv)} moved.")
print(f"FIDELITY REGRESSIONS among moved boards "
      f"(side >{_SIDE_TOL}, slack >{_SLACK_TOL_PCT} %): {regress or 'none'}")
print("per-moved-board deltas (side_agreement, slack %):")
for n, ds, dl in near:
    print(f"   {n:<28} side {ds:+.4f}   slack {dl:+.2f} %"
          if ds is not None and dl is not None else f"   {n:<28} {ds} {dl}")
print(f"cost: {tot_off:.1f}s off -> {tot_on:.1f}s on  ({tot_on/tot_off:.2f}x)  -> {dest}")
