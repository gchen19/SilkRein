"""SR-1511 — does the loop-orientation trial cost ROUTABILITY on the boards it moves?

The loop metrics and the geometry axes (slack/side) are all route-free. SR-65 and
`design/side_hint_reliability_gate_2026-07-17.md` are the standing warning that a
placement-score win can be **FR-negative**: `strip_unreliable_side_hints` raised
the intent score on two boards and made Freerouting strictly worse, because the
junk-hinted edges were accidentally opening escape corridors.

So this asks the placement-bound question directly, on the 9 boards the trial
actually moves. KRT `diagnose_routability` classifies each net that cannot
escape as **placement-bound** (a pad boxed in by its neighbours — only the
placer can fix it) vs congestion; `n_placement_bound` is the figure of merit.
Read-only, ~1-2 s a board, no Freerouting process and so no collision with
another session's router (the 2026-06-28 rule).

⚠ Probed at 0.20 mm, the FR-equivalent clearance, NOT the board's Default rule:
KRT's grid router under-blocks fine-pitch corridors at 0.15 mm and calls them
routable, disagreeing with FR (Phase 19 S1). That is `grade_placement_fidelity`'s
own default and this script does not override it.

⚠ KRT gates are version-dependent ([[krt_gates_are_version_dependent]]); the
ARMS here are compared within one install, so the deltas are valid even though
the absolute counts would move on a different KRT.

⚠ **A verdict is per BOARD, not per recipe (SR-1562).** The first cut of this
script measured each recipe as its own ``spec.json`` declares the board — one
point — and reported "placement-bound 0 -> 0" with nothing saying which board
that was. The gates do not build that board; they build *variants* of it, and
SR-1557 is what that cost: ``mcu_decoupling_congestion`` measured 0 -> 0 clean on
its default and shipped opted-in, while
``test_route_feedback.py::test_fan_across_pins_congested_mcu_probes_at_the_boards_own_rules``
builds a **2-layer 15x15 economy** variant where the extra rotation re-boxes
``+3V3`` — regressing SR-1050. A guard whose coverage is narrower than the claim
it licenses is the failure mode, not the missing guard.

So every arm is now measured on each of :data:`BOARD_VARIANTS`, every verdict
line names the board it was measured on, and a recipe is licensed to opt in
only when **no measured variant regresses**. ``--variants`` narrows the sweep
when you only want one point back.

    PYTHONPATH=. .venv/bin/python scripts/probe_1511_routability.py [recipe ...]
    PYTHONPATH=. .venv/bin/python scripts/probe_1511_routability.py \
        --variants default,2L-tight lt8640 tps56a37

Measured 2026-09-12 over the five recipes the opt-in decision covers
(``n_placement_bound`` off -> on; KRT 0.18.2, the core this box resolves):

    recipe                     default  2L     2L-tight  4L     6L
    lt8640                     0->0     0->0   0->0      0->0   0->0
    lt8640s                    0->0     0->0   0->0      0->0   0->0
    tps546c25                  6->6     6->6   6->6      6->6   6->6
    tps56a37                   0->0     0->0   0->0      0->0   0->0
    mcu_decoupling_congestion  0->0     0->0   **0->1**  0->0   0->0

The four shipped opt-ins (lt8640, lt8640s, tps546c25, tps56a37) are clean on
every variant, so SR-1511's licence holds for them on more than the one board it
was granted on. ``mcu_decoupling_congestion`` regresses on exactly one variant —
the tight 2-layer board — which is SR-1557, and which the one-point probe could
not see. Its opt-in is already removed; this is the measurement that would have
withheld it in the first place.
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
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe,
    grade_placement_fidelity,
    library_recipe,
)
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from kicad_mcp.footprints.parse import parse_kicad_mod

ROOT = Path(kicad_mcp.__file__).parent.parent
FX = ROOT / "tests/datasets/hand_authored_references"
EXTRA = tuple(sorted((ROOT / "tests/datasets").glob("phase17_*/footprints.pretty")))

# The boards scripts/probe_1511_default_on.py measured as MOVED. Only a board
# whose placement changed can change its routability.
MOVED = ["adp5052", "lt8640", "lt8640s", "mcu_decoupling_congestion",
         "tps25810", "tps546c25", "tps56a37", "tps65263", "tps7h4012"]

# The economy rules test_route_feedback's congestion board carries. Spelled out
# rather than inherited so "2L-tight" is the SAME board shape for every recipe,
# including the ones whose spec declares no design_rules at all.
_ECONOMY_RULES = {"default_track_width_mm": 0.3, "default_clearance_mm": 0.25,
                  "min_track_width_mm": 0.2, "min_clearance_mm": 0.2}

# SR-1562 — the board variants the gates actually build, as overrides merged onto
# whatever the recipe's spec declares. ``None`` = the recipe's own declaration,
# which is the single point SR-1511 measured.
#
#   default   the recipe's spec.json as written           (SR-1511's only point)
#   2L        two copper layers, generic profile          test_1326_placement_report
#   2L-tight  2L + a 15x15 outline + economy rules        test_route_feedback (SR-1557)
#   4L        four copper layers                          test_orientation, most recipes
#   6L        six copper layers                           test_bq25622_genuine
#
# "default" is NOT a substitute for "4L": the corpus declares both 4-layer and
# 2-layer defaults (mcu_decoupling_congestion is 2-layer), so leaving 4L implicit
# would give that recipe no 4-layer point at all. test_route_feedback also builds
# a 30x30 2-layer board; "2L" stands in for the roomy 2-layer point and
# "2L-tight" for the constrained one, which is where SR-1557 actually appeared.
BOARD_VARIANTS: dict = {
    "default": None,
    "2L": {"layers": 2, "fab_profile": "generic_2layer"},
    "2L-tight": {"layers": 2, "fab_profile": "generic_2layer",
                 "size_mm": [15, 15], "design_rules": dict(_ECONOMY_RULES)},
    "4L": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
    "6L": {"layers": 6, "fab_profile": "jlcpcb_6layer"},
}

def parse_args(argv: list) -> tuple:
    """``(names, variants)`` from the command line. ``--variants a,b`` narrows
    the sweep; everything else is a recipe name."""
    argv = list(argv)
    want = list(BOARD_VARIANTS)
    if "--variants" in argv:
        i = argv.index("--variants")
        want = [v.strip() for v in argv[i + 1].split(",") if v.strip()]
        unknown = [v for v in want if v not in BOARD_VARIANTS]
        if unknown:
            raise SystemExit(
                f"unknown variant(s) {unknown}; known: {list(BOARD_VARIANTS)}")
        del argv[i:i + 2]
    return (argv or MOVED), {k: BOARD_VARIANTS[k] for k in want}


def _board_for(spec: dict, override) -> dict:
    """The board declaration this variant measures, merged onto the spec's own.

    Returned (not just applied) so every verdict line can NAME the board it was
    measured on — SR-1511's write-up asserted "placement-bound 0 -> 0" with no
    indication that it was one board out of several, and that is what made a
    one-point measurement readable as board-independent."""
    board = dict(spec.get("board") or {"layers": 4,
                                       "fab_profile": "jlcpcb_4layer"})
    if override:
        board.update(override)
    return board


def _board_label(board: dict) -> str:
    size = board.get("size_mm")
    return (f"{board.get('layers', '?')}L"
            + (f" {size[0]}x{size[1]}" if size else " auto")
            + f" {board.get('fab_profile', 'no-profile')}"
            + (" economy" if board.get("design_rules") else ""))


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
        build_pcb(circ, pcb, place_board=True, emit_project=False,
                  extra_constraints=(comp.constraints
                                     if comp.constraints.fixed else None),
                  recipe_keepouts=comp.keepout_specs or None,
                  pour_specs=comp.pour_specs or None,
                  placer=BoardPlacerConfig(**kw))
        pf = grade_placement_fidelity(pcb, bound, circ, routability=True)
        rb = pf.routability
        return {
            "available": bool(rb and rb.available),
            "n_placement_bound": (rb.n_placement_bound if rb else None),
            "n_failed": (rb.n_failed if rb else None),
            "placement_bound": (list(rb.placement_bound)[:8] if rb else []),
            "probe_clearance_mm": (rb.probe_clearance_mm if rb else None),
        }


def verdicts(measurements: list, failed: list, variants: dict) -> dict:
    """Per-recipe licence from a variant sweep. **The verdict is the WORST of
    the measured variants.**

    SR-1562: a lever that is a clean win on the recipe's default board and a
    regression on a 2-layer economy one is not a clean win — it is SR-1557, where
    ``mcu_decoupling_congestion`` shipped opted-in on a ``0 -> 0`` measured on a
    board the gate never builds. A recipe is ``clean`` only when every variant
    in the sweep produced a verdict and none of them regressed; a variant that
    threw, or one KRT could not grade, leaves the recipe ``unmeasured`` — which
    is *not licensed*, because an absent measurement is not a passing one."""
    graded = [r for r in measurements if r["off"]["available"]]
    per_recipe: dict = {}
    for r in graded:
        d = r["on"]["n_placement_bound"] - r["off"]["n_placement_bound"]
        per_recipe.setdefault(r["recipe"], []).append((r["variant"], d))
    unmeasured: dict = {}
    for r in measurements:
        if not r["off"]["available"]:
            unmeasured.setdefault(r["recipe"], []).append(r["variant"])
    for f in failed:
        unmeasured.setdefault(f["recipe"], []).append(f["variant"])

    worse = {n: [v for v, d in ds if d > 0] for n, ds in per_recipe.items()}
    worse = {n: v for n, v in worse.items() if v}
    better = {n: [v for v, d in ds if d < 0] for n, ds in per_recipe.items()}
    better = {n: v for n, v in better.items() if v}
    clean = sorted(n for n, ds in per_recipe.items()
                   if n not in worse and n not in unmeasured
                   and len(ds) == len(variants))
    return {"worse": worse, "better": better, "clean": clean,
            "unmeasured": unmeasured, "n_graded": len(graded)}


def main(argv: list) -> None:
    names, variants = parse_args(argv)
    out, failed = [], []
    print(f"sweeping {len(names)} recipe(s) x {len(variants)} board variant(s): "
          f"{', '.join(variants)}\n", flush=True)
    for i, name in enumerate(names, 1):
        for vname, override in variants.items():
            tag = f"[{i}/{len(names)}] {name} @{vname}"
            try:
                _register(name)
                spec = json.loads((FX / name / "spec.json").read_text())
                board = _board_for(spec, override)
                spec["board"] = board
                label = _board_label(board)
                circ = parse_spec(spec)
                rec = library_recipe(name)
                bound = bind_recipe(circ, rec)[0]
                comp = compile_recipes(circ, [rec])
                plans = [pl for pl in (build_intent_plan(b, circ)
                                       for b in comp.bound)
                         if not pl.is_empty()]
                backside = any(getattr(bc, "side", "") == "opposite"
                               for b in (comp.bound or []) for bc in b.companions)
                off = _arm(circ, comp, plans, backside, bound, False)
                on = _arm(circ, comp, plans, backside, bound, True)
                out.append({"recipe": name, "variant": vname, "board": board,
                            "board_label": label, "off": off, "on": on})
                if not off["available"]:
                    print(f"{tag}: KRT UNAVAILABLE — no verdict   [{label}]",
                          flush=True)
                    continue
                d = on["n_placement_bound"] - off["n_placement_bound"]
                print(f"{tag}: placement_bound "
                      f"{off['n_placement_bound']}→{on['n_placement_bound']} "
                      f"({d:+d})   failed {off['n_failed']}→{on['n_failed']}"
                      f"   [{label}]", flush=True)
            except Exception as exc:                           # noqa: BLE001
                failed.append({"recipe": name, "variant": vname,
                               "error": f"{type(exc).__name__}: {exc}"})
                print(f"{tag}: FAILED {type(exc).__name__}: {exc}", flush=True)
                traceback.print_exc()

    dest = Path(os.environ.get("CENSUS_OUT",
                               "scratchpad/probe_1511_routability.json"))
    dest.write_text(json.dumps({"variants": variants, "measurements": out,
                                "failed": failed}, indent=1))
    v = verdicts(out, failed, variants)
    print(f"\n{v['n_graded']} measurement(s) graded with KRT over "
          f"{len(variants)} variant(s), {len(failed)} build(s) failed.")
    print(f"placement-bound WORSE on some variant: {v['worse'] or 'none'}")
    print(f"placement-bound BETTER on some variant: {v['better'] or 'none'}")
    print("clean on EVERY measured variant (licensed to opt in): "
          f"{v['clean'] or 'none'}")
    if v["unmeasured"]:
        print("⚠ NOT measured on every variant, so NOT licensed: "
              f"{v['unmeasured']}")
    print(f"-> {dest}")


if __name__ == "__main__":
    main(sys.argv[1:])
