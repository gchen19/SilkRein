"""SR-1404 — is cap ORIENTATION a lever on the finished recipe grade, corpus-wide?

For every library recipe with a same-name fixture: build the recipe arm, then for
each hot-loop decoupler try each of the three other grid rotations ONE AT A TIME,
re-place the whole board, and read the grader. Reports, per recipe, whether any
single rotation is **strictly dominant** — enclosed hot-loop area down, perimeter
not up, and the 1-D placement inductance not materially worse.

Why a finished-board trial rather than a seed-time objective: the placer's seed is
not the placement. A rotation chosen on the seed quad (what ``_orient_toward``
sees) is then moved by the row packer, the legalizer and the intent refine, and
the ranking inverts — on tps56a37 a seed-optimal pick measured 8.83 and 12.16 mm^2
against a base of 8.11. Only the finished board is evidence.

Uses build_pcb, not build_project: the defect is entirely in the PCB path and the
schematic costs minutes to hours per fixture (see design/pcb_recipe_gates_kickoff
_2026-09-07.md). The PCB arm reproduces the recorded tps56a37 numbers exactly
(recipe 8.1074 / bare 4.9084).

    PYTHONPATH=. .venv/bin/python scripts/probe_1404_orient_census.py [recipe ...]
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")

import kicad_mcp
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb import board_placer as bp
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe,
    grade_recipe_compliance,
    library_recipe,
)
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from kicad_mcp.footprints.parse import parse_kicad_mod

ROOT = Path(kicad_mcp.__file__).parent.parent
LIB = ROOT / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"
FX = ROOT / "tests/datasets/hand_authored_references"
NAMES = sys.argv[1:] or sorted(
    {p.stem for p in LIB.glob("*.json")}
    & {p.name for p in FX.iterdir() if p.is_dir()})

# A placement-inductance regression above this is a TRADE, not a win: the whole
# point of SR-1404 is that the 1-D metrics and the enclosed area disagree, so a
# "fix" that buys area with pin->cap run length is the Goodhart move.
PLC_TOL_PCT = 1.0

# SR-1404 follow-up (2026-09-13): this census was committed BROKEN and had never
# run on ``main``. It passed ``BoardPlacerConfig(loop_aware_orient=True)`` — a
# kwarg that has never existed, so every invocation died in ``_arms`` with
# ``TypeError`` — and it forced rotations by assigning
# ``bp._loop_orient_candidate`` / ``bp._loop_orient_row_upgrade``, two names the
# placer does not define. Those assignments CREATE the attributes rather than
# replacing anything, so nothing reads them: had the TypeError been fixed alone,
# every "trial" would have re-placed the board identically to the base and the
# census would have reported ``none dominant`` for the whole corpus — a
# confident negative from a harness that varied nothing.
#
# The shipped implementation already has the seam this needs:
# ``BoardPlacerConfig.loop_orient_force`` (``{ref: absolute degrees}``), which is
# exactly what ``_loop_orient_search`` sets on its own trial placements, and
# which doubles as the recursion guard (``loop_orient_force is None`` means "not
# inside a trial"). Forcing through it is therefore the same code path the
# shipped lever takes, not a parallel one.
FORCE: dict[str, float] = {}        # ref -> ABSOLUTE degrees (the placer's form)


# A fixture whose land pattern does not live beside it. Without this the recipe
# dies on UnregisteredFootprintError, which is a HARNESS gap and not a recipe
# defect -- the same gap drops bq25622 from scripts/recipe_margin_census.py.
_EXTRA_LANDS = tuple(
    sorted((ROOT / "tests/datasets").glob("phase17_*/footprints.pretty")))


def _placed_rotations(pcb: Path) -> dict[str, float]:
    """``{ref: rotation deg}`` off an emitted board, via the placement parser the
    grader uses — the forced rotations are ABSOLUTE, so the trials have to be
    built from what the baseline actually landed on."""
    from kicad_mcp.authoring.recipes.grader import _parse_footprint_placements
    return {ref: float(pose[2])
            for ref, pose in _parse_footprint_placements(
                Path(pcb).read_text()).items()}


def _register(name: str) -> None:
    dirs = [FX / name / "footprints", *_EXTRA_LANDS]
    for d in dirs:
        for mod in sorted(d.glob("*.kicad_mod")):
            if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
                entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
                pcb_writer.FOOTPRINT_CATALOG[mod.stem] = entry


def _arms(name):
    _register(name)
    spec = json.loads((FX / name / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    circ = parse_spec(spec)
    rec = library_recipe(name)
    bound = bind_recipe(circ, rec)[0]
    comp = compile_recipes(circ, [rec])
    plans = [p for p in (build_intent_plan(b, circ) for b in comp.bound)
             if not p.is_empty()]
    wants_backside = any(getattr(bc, "side", "") == "opposite"
                         for b in (comp.bound or []) for bc in b.companions)

    def _build(pcb, placer):
        build_pcb(circ, pcb, place_board=True, emit_project=False,
                  extra_constraints=(comp.constraints
                                     if comp.constraints.fixed else None),
                  recipe_keepouts=comp.keepout_specs or None,
                  pour_specs=comp.pour_specs or None, placer=placer)

    def grade(force: dict | None = None):
        """Grade one arm. ``force`` is ``{ref: absolute degrees}``; ``{}`` is the
        placer's own un-trialled baseline and ``None`` lets the board's shipped
        opt-in (recipe ``loop_orient_trial``) run its search as it would in
        production."""
        with tempfile.TemporaryDirectory() as td:
            pcb = Path(td) / "x.kicad_pcb"
            placer = (BoardPlacerConfig(
                refine=True, refine_objective="intent", intent_plan=plans,
                intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0,
                backside_opposite=wants_backside, loop_orient_force=force)
                if plans else BoardPlacerConfig(
                    backside_opposite=wants_backside, loop_orient_force=force))
            _build(pcb, placer)
            return grade_recipe_compliance(pcb, bound, circ)

    caps = [bc.ref for bc in bound.companions
            if (getattr(bc, "role", None) or "") in bp._LOOP_ORIENT_ROLES]
    # The rotations the placer's own baseline lands on — forcing is expressed in
    # absolute degrees, so a trial has to be built off these, not off 0.
    with tempfile.TemporaryDirectory() as td:
        pcb = Path(td) / "rot.kicad_pcb"
        _build(pcb, BoardPlacerConfig(
            refine=True, refine_objective="intent", intent_plan=plans,
            intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0,
            backside_opposite=wants_backside, loop_orient_force={})
            if plans else BoardPlacerConfig(
                backside_opposite=wants_backside, loop_orient_force={}))
        base_rots = _placed_rotations(pcb)
    return grade, sorted(set(caps)), base_rots


def _pct(new, base):
    return 0.0 if not base else (base - new) / base * 100.0


out, failed = [], []
for i, name in enumerate(NAMES, 1):
    try:
        grade, caps, base_rots = _arms(name)
        # ``{}`` — the placer's own baseline, the same arm _loop_orient_search
        # measures against. Forcing is relative to THESE rotations.
        base = grade({})
        shipped = grade(None)      # what the board actually ships today
        rows = []
        for ref in caps:
            for k in (1, 2, 3):
                rot = (base_rots.get(ref, 0.0) + 90.0 * k) % 360.0
                g = grade({ref: rot})
                rows.append({
                    "ref": ref, "turns": k, "rot_deg": rot,
                    "area": round(g.hot_loop_area_mm2, 4),
                    "perim": round(g.hot_loop_perimeter_mm, 4),
                    "plc_nh": round(g.hot_loop_placement_inductance_nh, 4),
                })
        b = {"area": round(base.hot_loop_area_mm2, 4),
             "perim": round(base.hot_loop_perimeter_mm, 4),
             "plc_nh": round(base.hot_loop_placement_inductance_nh, 4)}
        sh = {"area": round(shipped.hot_loop_area_mm2, 4),
              "perim": round(shipped.hot_loop_perimeter_mm, 4),
              "plc_nh": round(shipped.hot_loop_placement_inductance_nh, 4)}
        # A trial that reproduces the baseline EXACTLY on all three numbers for
        # every candidate means the force seam is inert — which is how this
        # census used to lie. Say so rather than reporting "none dominant".
        if rows and all(r["area"] == b["area"] and r["perim"] == b["perim"]
                        and r["plc_nh"] == b["plc_nh"] for r in rows):
            raise RuntimeError(
                f"{name}: every forced rotation reproduced the baseline exactly "
                f"({b}) — the loop_orient_force seam is not binding, so 'none "
                f"dominant' would be vacuous")
        dom = [r for r in rows
               if r["area"] < b["area"] - 1e-9
               and r["perim"] <= b["perim"] + 1e-9
               and _pct(r["plc_nh"], b["plc_nh"]) >= -PLC_TOL_PCT]
        dom.sort(key=lambda r: r["area"])
        out.append({"recipe": name, "base": b, "shipped": sh, "caps": caps,
                    "base_rotations": base_rots, "trials": rows,
                    "dominant": dom})
        best = dom[0] if dom else None
        print(f"[{i}/{len(NAMES)}] {name}: {len(caps)} loop caps, {len(rows)} trials — "
              + (f"DOMINANT {best['ref']}+{best['turns']*90}deg "
                 f"area {b['area']}→{best['area']} "
                 f"perim {b['perim']}→{best['perim']} "
                 f"plc {b['plc_nh']}→{best['plc_nh']}" if best else "none dominant"),
              flush=True)
    except Exception as exc:                                   # noqa: BLE001
        failed.append({"recipe": name, "error": f"{type(exc).__name__}: {exc}"})
        print(f"[{i}/{len(NAMES)}] {name}: FAILED {type(exc).__name__}: {exc}",
              flush=True)
        traceback.print_exc()

dest = Path(os.environ.get("CENSUS_OUT", "scratchpad/probe_1404_orient_census.json"))
dest.write_text(json.dumps({"recipes": out, "failed": failed}, indent=1))
n_dom = sum(1 for r in out if r["dominant"])
print(f"\n{len(out)} recipes graded, {len(failed)} failed. "
      f"{n_dom} carry a strictly-dominant single rotation. -> {dest}")
