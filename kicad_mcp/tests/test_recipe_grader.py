"""Phase 17 D6 — recipe reproduction grader + the anti-Goodhart acceptance gate.

The grader measures the *gradeable electrical* outcome (hot-loop mounting
inductance, companion proximity, pour presence) on an emitted board — never
visual resemblance. The acceptance gate is relative: a recipe board must BEAT its
own unconstrained build on the loop inductance and pour coverage.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compare_grades, grade_recipe_compliance, library_recipe,
)
from kicad_mcp.authoring.recipes.grader import (
    RecipeGrade, _escape_floor_mm, _loop_area_mm2, _loop_perimeter_mm,
)

FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


def _spec() -> dict:
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    return spec


@pytest.fixture(scope="module")
def graded(tmp_path_factory):
    """Build the recipe board and the unconstrained baseline once; grade both."""
    d = tmp_path_factory.mktemp("d6")
    spec = _spec()
    circ = parse_spec(spec)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    r = build_project(spec, d / "recipe", project_name="bq",
                      place_board=True, layout_recipes=["bq25622"], schematic=False)
    b = build_project(spec, d / "base", project_name="bq", place_board=True,
                      schematic=False)
    gr = grade_recipe_compliance(r["files"]["pcb"], bound, circ)
    gb = grade_recipe_compliance(b["files"]["pcb"], bound, circ)
    return gr, gb


def test_grade_measures_companions_and_loop(graded):
    gr, _ = graded
    assert gr.ic_ref == "U1"
    # every companion with a resolved pin has a pin→cap distance + loop L.
    measured = [c for c in gr.companions if c.pin_to_cap_mm is not None]
    assert measured and all(c.mounting_loop_nh is not None for c in measured)
    # hot-loop companions (VBUS/PMID) contribute to the loop-inductance figure.
    assert gr.hot_loop_inductance_nh > 0
    assert any(c.on_hot_loop for c in gr.companions)


def test_grade_pour_presence(graded):
    gr, _ = graded
    # Route-flow fix 2026-06-16 (design/bq25622_route_flow_findings_2026-06-16.md):
    # PGND plane on In1.Cu + B.Cu. SYS moved from a build-time F.Cu plane (which
    # walled the IC pad ring) to a POST-route local_power_pour island, and SW's
    # pour drops (no SW net on the simplified fixture) → 2 of 2 build-time pours.
    present = {(p.net, p.layer) for p in gr.pours if p.present}
    assert ("GND", "In1.Cu") in present
    assert ("GND", "B.Cu") in present
    assert gr.pours_present == gr.pours_total == 2


def test_baseline_has_no_recipe_pours(graded):
    _, gb = graded
    assert gb.pours_present == 0          # unconstrained build pours nothing


def test_anti_goodhart_recipe_beats_baseline(graded):
    """THE phase acceptance gate: the recipe board must improve the modeled
    electrical outcome vs its own unconstrained build — not resemble a figure.

    SR-1347 — the two arms are NOT like-for-like on the raw loop sum, and reading
    it as if they were said the recipe was 39.8 % WORSE than no recipe at all
    (7.0906 vs 5.0708 nH). The recipe board is stitched — 15 vias, 2 pours — so
    its three hot-loop caps carry MEASURED cap→return-via distances (1.905 /
    3.581 / 3.012 mm). The unconstrained board has no via and no zone anywhere,
    so every one of its caps is charged ``_DEFAULT_CAP_TO_VIA_MM`` = 0.5 mm — a
    return path it does not have. The stitched board pays for its real return
    while the unstitched one is credited with an ideal one.

    On every term placement actually controls the recipe wins, on both trees::

        pin→cap (hot-loop) Σ    8.389 mm   vs  10.564 mm
        hot-loop area           5.910 mm²  vs  16.595 mm²
        like-for-like loop      4.159 nH   vs   5.071 nH   (both @ 0.5 mm)

    so ``beats_baseline`` reads ``placement_inductance_improved`` whenever the
    arms' return provenance differs (``compare_grades``), and this gate asserts
    that quantity rather than the fabricated one.

    Bisect, both arms either side of ``50120170`` (SR-1230, "an un-annotated spec
    snaps its bypass caps instead of packing a grid")::

                        recipe          baseline
        50120170^       7.0906 nH       11.4168 nH
        main            7.0906 nH        5.0708 nH

    The recipe arm never moved — it is identical to four decimals. SR-1230 halved
    the baseline's pin→cap runs, and the fabricated return term did the rest.
    That is why re-recording a threshold would have been the wrong fix: there is
    no threshold here at all, only ``recipe < baseline``.
    """
    gr, gb = graded
    cmp = compare_grades(gr, gb)
    # The comparison is not like-for-like, and the result says so out loud.
    assert cmp.return_path_provenance == ("via", "on_layer"), cmp.to_dict()
    assert not cmp.return_path_comparable
    assert cmp.placement_inductance_improved, (
        f"recipe placement loop L {cmp.hot_loop_placement_inductance_nh[0]} not "
        f"below baseline {cmp.hot_loop_placement_inductance_nh[1]}")
    assert cmp.pours_improved
    assert cmp.beats_baseline, cmp.to_dict()
    assert cmp.placement_inductance_reduction_pct > 0


def test_the_unstitched_baseline_is_not_credited_with_a_return_it_lacks():
    """SR-1347 — the comparability rule, on synthetic grades (no build, ~0 s).

    A stitched recipe and an unstitched baseline are the shape that produced the
    red. The raw sums say the recipe LOSES; the placement-controlled loop says it
    wins, and that is the one the verdict must read. When both arms share a
    provenance the raw sum decides exactly as before — which is what keeps every
    other caller of ``compare_grades`` unchanged.
    """
    def _g(*, raw, place, measured, total, pours=2, source=None):
        # SR-1351 — a grade names HOW each hot-loop return was established:
        # "via" (a real stitch), "on_layer" (measured run back to the IC ground
        # pad on an unstitched board) or "assumed" (neither resolvable).
        src = source or ("via" if measured else "on_layer")
        return RecipeGrade(
            ic_ref="U1", ic_value="X",
            hot_loop_inductance_nh=raw, hot_loop_placement_inductance_nh=place,
            hot_loop_return_measured=measured, hot_loop_return_total=total,
            hot_loop_return_sources={src: total},
            pours_present=pours, pours_total=2)

    # via vs on_layer — the SR-1347 shape, with the real bq25622 numbers.
    stitched = _g(raw=7.0906, place=4.1594, measured=3, total=3)
    bare = _g(raw=5.0708, place=5.0708, measured=0, total=3, pours=0)
    cmp = compare_grades(stitched, bare)
    assert cmp.return_path_provenance == ("via", "on_layer")
    assert not cmp.return_path_comparable
    assert not cmp.inductance_improved          # the raw sum still reports the loss
    assert cmp.placement_inductance_improved    # …and is not what decides
    assert cmp.beats_baseline

    # Both arms stitched ⇒ comparable ⇒ the raw sum decides, as it always did.
    both = compare_grades(stitched, _g(raw=5.0708, place=5.0708,
                                       measured=3, total=3, pours=0))
    assert both.return_path_comparable and not both.beats_baseline

    # And the rule is not a free pass: a recipe that loses on the PLACEMENT loop
    # against an unstitched baseline is still rejected.
    worse = _g(raw=7.0906, place=6.0, measured=3, total=3)
    assert not compare_grades(worse, bare).beats_baseline

    # SR-1351 — "assumed" is its own provenance: neither a via nor a resolvable
    # on-layer run. It must not read as interchangeable with either, or a board
    # the grader could not measure would compare as if it had been measured.
    guessed = _g(raw=5.0708, place=5.0708, measured=0, total=3, pours=0,
                 source="assumed")
    assert guessed.hot_loop_return_provenance == "assumed"
    assert not compare_grades(stitched, guessed).return_path_comparable
    assert compare_grades(bare, guessed).return_path_provenance == (
        "on_layer", "assumed")


def test_grade_serializable(graded):
    gr, _ = graded
    json.dumps(gr.to_dict())             # must be JSON-clean for the MCP surface
    assert gr.summary()["ic"] == "U1"


def test_cap_ordering_needs_two_caps(graded):
    # T2c: the synthetic fixture has a single PMID cap, so no inner/outer pair to
    # order — the grade reports 0/0 (not a violation) and stays serialisable.
    gr, _ = graded
    assert gr.cap_orderings == [] and gr.cap_orderings_total == 0
    assert "cap_orderings_respected" in gr.summary()
    assert "cap_orderings" in gr.to_dict()


# --- T2a: gate on datasheet proximity --------------------------------------

def _grade(*, within, total, loop, pours=0, area=0.0, within_or_floor=None):
    """A minimal RecipeGrade carrying just the fields the gate reads."""
    return RecipeGrade(
        ic_ref="U1", ic_value="X",
        hot_loop_inductance_nh=loop, hot_loop_area_mm2=area,
        companions_within_budget=within, companions_with_budget=total,
        companions_within_budget_or_floor=(within if within_or_floor is None
                                           else within_or_floor),
        pours_present=pours, pours_total=max(pours, 0))


def test_proximity_fraction_reported(graded):
    # The proximity fraction + bar are always reported, flag or not — it is the
    # measured signal the kickoff makes regressible.
    gr, gb = graded
    cmp = compare_grades(gr, gb)
    assert 0.0 <= cmp.proximity_fraction <= 1.0
    assert cmp.proximity_target == 0.8
    # serialisable for the MCP surface.
    d = cmp.to_dict()
    assert "meets_datasheet_proximity" in d and "proximity_fraction" in d


def test_proximity_gate_default_off_ignores_out_of_budget():
    # D1 loophole, documented: a board with EVERY cap out of budget (0/N) still
    # beats its baseline on the relative loop/pour improvement when proximity is
    # not required — exactly the session-7 state the gate must be able to fail.
    recipe = _grade(within=0, total=8, loop=10.0)
    base = _grade(within=0, total=8, loop=12.0)
    cmp = compare_grades(recipe, base)                 # default: relative only
    assert cmp.proximity_fraction == 0.0
    assert cmp.meets_datasheet_proximity is False
    assert cmp.beats_baseline is True                  # relative win still passes


def test_proximity_gate_required_fails_out_of_budget():
    # With require_proximity the same 0/N board is REJECTED — closing D1.
    recipe = _grade(within=0, total=8, loop=10.0)
    base = _grade(within=0, total=8, loop=12.0)
    cmp = compare_grades(recipe, base, require_proximity=True)
    assert cmp.beats_baseline is False


def test_proximity_gate_required_passes_at_target():
    # ≥80 % of budgeted caps within budget clears the bar (7/8 = 0.875).
    recipe = _grade(within=7, total=8, loop=10.0)
    base = _grade(within=0, total=8, loop=12.0)
    cmp = compare_grades(recipe, base, require_proximity=True)
    assert cmp.meets_datasheet_proximity is True
    assert cmp.beats_baseline is True
    # just under the bar (5/8 = 0.625) is rejected when required.
    weak = compare_grades(_grade(within=5, total=8, loop=10.0), base,
                          require_proximity=True)
    assert weak.meets_datasheet_proximity is False
    assert weak.beats_baseline is False


def test_proximity_gate_no_budgeted_companions_is_vacuously_met():
    # A recipe with no max_dist_mm budgets can't fail the proximity bar.
    recipe = _grade(within=0, total=0, loop=10.0)
    base = _grade(within=0, total=0, loop=12.0)
    cmp = compare_grades(recipe, base, require_proximity=True)
    assert cmp.proximity_fraction == 1.0
    assert cmp.beats_baseline is True


# --- T2b: commutation-loop AREA metric -------------------------------------

def test_loop_area_helper_is_actual_area():
    # A unit square (CCW) encloses 1 mm²; perimeter 4 mm.
    sq = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    assert _loop_area_mm2(sq) == 1.0
    assert _loop_perimeter_mm(sq) == 4.0


def test_loop_area_bowtie_does_not_cancel():
    # The anti-Goodhart guard: a self-intersecting ("bowtie") loop — a reversed
    # cap whose power pad sits by the IC ground pin and vice-versa — must NOT
    # cancel to ~0 (which a signed shoelace would, falsely scoring it ideal). The
    # |triangle|-fan sums to a *positive* area, penalising the bad orientation.
    bowtie = [(0.0, 0.0), (1.0, 1.0), (1.0, 0.0), (0.0, 1.0)]
    assert _loop_area_mm2(bowtie) == 1.0          # not 0 — penalised, not rewarded


def test_loop_area_reported(graded):
    # The enclosed loop area is always measured + reported on the comparison.
    gr, gb = graded
    assert gr.hot_loop_area_mm2 > 0 and gb.hot_loop_area_mm2 > 0
    # per hot-loop companion the loop area + perimeter are filled in.
    hot = [c for c in gr.companions if c.on_hot_loop]
    assert hot and all(c.loop_area_mm2 is not None for c in hot)
    cmp = compare_grades(gr, gb)
    d = cmp.to_dict()
    assert "hot_loop_area_mm2" in d and "loop_area_improved" in d
    assert d["hot_loop_area_mm2"][0] == round(gr.hot_loop_area_mm2, 4)


def test_loop_area_gate_default_off_ignores_larger_area():
    # A recipe that wins on loop *inductance* but loses on enclosed *area* still
    # passes by default (relative inductance/pour verdict unchanged) — the area
    # gate must be opt-in so existing callers are byte-identical.
    recipe = _grade(within=0, total=8, loop=10.0, area=50.0)
    base = _grade(within=0, total=8, loop=12.0, area=30.0)
    cmp = compare_grades(recipe, base)
    assert cmp.loop_area_improved is False
    assert cmp.beats_baseline is True             # default: area ignored


def test_loop_area_gate_required_fails_larger_area():
    # With require_loop_area the same board is REJECTED — the deeper gate.
    recipe = _grade(within=0, total=8, loop=10.0, area=50.0)
    base = _grade(within=0, total=8, loop=12.0, area=30.0)
    cmp = compare_grades(recipe, base, require_loop_area=True)
    assert cmp.beats_baseline is False


def test_loop_area_gate_required_passes_when_smaller():
    recipe = _grade(within=0, total=8, loop=10.0, area=12.0)
    base = _grade(within=0, total=8, loop=12.0, area=30.0)
    cmp = compare_grades(recipe, base, require_loop_area=True)
    assert cmp.loop_area_improved is True
    assert cmp.loop_area_reduction_pct == 60.0
    assert cmp.beats_baseline is True


# --- Tier B: floor-aware proximity -----------------------------------------

def test_escape_floor_decomposition():
    # Pin 0.3 mm inside the IC courtyard right edge; cap face pad inset 0.1 mm from
    # its IC-facing courtyard edge → floor = pin_to_edge(0.3) + gap + 0.1.
    ic_center, ic_half = (0.0, 0.0), (1.0, 1.0)
    pin = (0.7, 0.0)                       # 0.3 inside the x=1 edge
    comp_center, comp_half = (3.0, 0.0), (0.5, 0.25)
    facepad = (2.6, 0.0)                   # comp near edge is 2.5; pad inset 0.1
    assert _escape_floor_mm(pin, ic_center, ic_half, comp_half, facepad,
                            comp_center, gap=0.0) == pytest.approx(0.4)
    assert _escape_floor_mm(pin, ic_center, ic_half, comp_half, facepad,
                            comp_center, gap=0.5) == pytest.approx(0.9)


def test_floor_fraction_reported(graded):
    # The floor-aware fraction is always reported next to the raw one.
    gr, gb = graded
    cmp = compare_grades(gr, gb)
    d = cmp.to_dict()
    assert "proximity_or_floor_fraction" in d
    assert "meets_datasheet_proximity_or_floor" in d
    # floor-aware never reads worse than raw (it only *adds* sub-floor budgets).
    assert cmp.proximity_or_floor_fraction >= cmp.proximity_fraction
    # and the within_or_floor count never drops below the raw within count.
    assert (gr.companions_within_budget_or_floor
            >= gr.companions_within_budget)


def test_floor_fraction_lifts_unreachable_budgets():
    # A board with every cap out of *budget* but 6 of 8 floor-limited reads 0.0 raw
    # / 0.75 floor-aware — the honest "doing the best the cap size allows" signal.
    recipe = _grade(within=0, total=8, loop=10.0, within_or_floor=6)
    base = _grade(within=0, total=8, loop=12.0, within_or_floor=0)
    cmp = compare_grades(recipe, base)
    assert cmp.proximity_fraction == 0.0
    assert cmp.proximity_or_floor_fraction == 0.75
    # the raw proximity gate still fails (back-compat); floor-aware is the report.
    assert cmp.meets_datasheet_proximity is False
    assert cmp.meets_datasheet_proximity_or_floor is False     # 0.75 < 0.8 bar
