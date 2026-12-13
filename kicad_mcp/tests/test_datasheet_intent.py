"""Phase 19 R1/R2 — the datasheet-intent compliance rubric + discrimination gate.

``score_datasheet_intent`` grades a layout by COMPLIANCE with the datasheet's
written guidelines (loop area, proximity, side-of-IC, isolation, opposite-side),
NOT by resemblance to the example figure. These tests pin the three properties
the design's definition-of-done asks for, on the hand-authored bq25622 GOLD board
(design/datasheet_intent_rubric_R1_status_2026-06-17.md):

  * **pose-insensitivity** — the placement score is a function of *relative* pad
    positions, so ballooning the Edge.Cuts outline and translating the whole
    board leave it bit-identical;
  * **discrimination** — gold > scrambled (companions flung off their pins) by
    the placement aggregate (the direct test of the hypothesis);
  * **two tiers** — a board with no copper reports the copper-tier checks N/A,
    not failed; the gold itself is full copper ground truth (its F.Cu/inner
    pours + name-form vias parse), so its copper tier scores real margins.

Plus a couple of unit checks on the ramp and the net-structural proximity τ (R5).
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_bq25622_genuine as bq             # noqa: E402
import test_tps25810_genuine as tps25810      # noqa: E402
import test_sw_inner_layer as tps61235        # noqa: E402

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.recipes import (  # noqa: E402
    bind_recipe, library_recipe, score_datasheet_intent,
)
from kicad_mcp.authoring.recipes.datasheet_intent import (  # noqa: E402
    IntentThresholds, _ramp_high, _ramp_low,
)
from tests.conftest import seeded_footprints

_DATASETS = Path(__file__).parent / "datasets/hand_authored_references"
GOLD_BQ = _DATASETS / "bq25622/good_placement.kicad_pcb"
GOLDEN_BQ = {"C1": "N", "C2": "N", "C3": "NW", "C6": "W", "C4": "E", "C5": "E",
             "L1": "E", "C7": "S", "C8": "under"}
GOLDEN_T25 = {"C1": "W", "C2": "W", "C3": "E", "R1": "S", "R2": "N"}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: this module calls ``bq._register()`` / ``tps25810._register()`` /
    ``tps61235._register()`` / ``lt3045._register()`` directly in its own test
    bodies — each of those helpers seeds ``FOOTPRINT_CATALOG`` with no teardown
    of its own — so THIS module is a mutation site for all four keys too, on
    top of (and independent from) each helper module's own module-scoped
    teardown for its own tests."""
    with seeded_footprints("WQFN-HR18__RYK_TEX", "RVC0020A", "RWL0009A",
                            "LT3045_DFN10"):
        yield


# --- harness ----------------------------------------------------------------

def _bq():
    bq._register()
    circ = parse_spec(bq._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    return circ, bound


def _rewrite_positions(text: str, transform) -> str:
    """Apply ``transform(ref, x, y, rot) -> (x, y, rot)`` to each footprint's own
    header ``(at …)`` — the same first-(at) the scorer reads."""
    parts = text.split("(footprint ")
    out = [parts[0]]
    for blk in parts[1:]:
        rm = re.search(r'\(property "Reference" "([^"]+)"', blk)
        am = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", blk)
        if rm and am:
            x, y = float(am.group(1)), float(am.group(2))
            rot = float(am.group(3) or 0.0)
            nx, ny, nrot = transform(rm.group(1), x, y, rot)
            rep = (f"(at {nx} {ny} {nrot})"
                   if am.group(3) is not None or nrot != 0.0
                   else f"(at {nx} {ny})")
            blk = blk[:am.start()] + rep + blk[am.end():]
        out.append("(footprint " + blk)
    return "".join(out)


def _ic_xy(text: str) -> tuple[float, float]:
    for blk in text.split("(footprint ")[1:]:
        if re.search(r'\(property "Reference" "U1"', blk):
            m = re.search(r"\(at ([-\d.]+) ([-\d.]+)", blk)
            return float(m.group(1)), float(m.group(2))
    raise AssertionError("U1 not found")


# SR-1144: the loop height is now DERIVED from the graded board's stackup + ground
# pours. SR-1178 then fixed the bq25622 hand gold, which declared In1.Cu but left it
# entirely empty (no zone, no track, no pad) though its own recipe pours PGND
# there: it now carries the In1.Cu PGND plane and its return derives to In1.Cu at
# 0.100 mm — see
# ``test_gold_realises_the_datasheet_layer_roles_and_returns_on_the_prepreg``.
#
# The tests below are about PLACEMENT quality and the shape of the physical
# budget, not about which layer the gold poured, so they pin the historical fixed
# height to hold that variable still. The derivation itself is asserted by the
# dedicated tests further down.
_PINNED_PLANE_DEPTH_MM = 0.2


def _score(pcb: Path, bound, circ, plane_depth_mm=_PINNED_PLANE_DEPTH_MM):
    return score_datasheet_intent(pcb, bound, circ, side_map=GOLDEN_BQ,
                                  part="bq25622",
                                  plane_depth_mm=plane_depth_mm)


# --- ramp + threshold unit checks -------------------------------------------

def test_ramp_low_and_high():
    assert _ramp_low(5, 10, 20) == 1.0          # at/below good
    assert _ramp_low(20, 10, 20) == 0.0         # at bad
    assert _ramp_low(15, 10, 20) == 0.5         # midpoint
    assert _ramp_high(20, 10, 0) == 1.0
    assert _ramp_high(0, 10, 0) == 0.0
    assert _ramp_high(5, 10, 0) == 0.5


# --- the gold board, per item ------------------------------------------------

def test_gold_scores_and_tiers():
    circ, bound = _bq()
    s = _score(GOLD_BQ, bound, circ)
    # placement tier present + healthy; the gold is a real (good) hand placement.
    # (≥0.70, not ≥0.80: the loop check now grades the hot loop's FIRST-PRINCIPLES
    # mounting inductance against the physical overshoot budget, not the old gold-
    # floor area band — honestly, the gold loop is WITHIN budget but not at the
    # good edge, so its loop margin is ~0.64 rather than the band's 1.0. See the
    # loop assertion below; the drop is a true physics reading, not a regression.)
    assert s.placement_score is not None and s.placement_score >= 0.70, s.summary()
    # the hot loop is graded by first-principles mounting inductance (VIN/edge from
    # the recipe electricals). The gold loop is WITHIN the physical overshoot budget
    # (L_loop ≤ ring_fraction·VIN·t_edge/I × 3) → satisfied, but it is NOT at the
    # full-credit edge (the gold's caps sit ~2-4 mm off their pins, real copper),
    # so the honest margin is ∈ (0.5, 1.0), not 1.0. The check is the inductance
    # one (nH), not the area band.
    loop = next(c for c in s.checks if c.archetype == "loop")
    assert loop.applicable and loop.label == "hot-loop mounting inductance", loop.line()
    assert loop.unit == "nH" and loop.satisfied, loop.line()
    assert 0.5 < loop.margin < 1.0, loop.line()    # within budget, not at the good edge
    # the budget is first-principles: L_max = ring_fraction·VIN·t_edge / I_loop.
    # VIN=5 V, t_edge=5 ns, ring=0.25, I_loop=3.2 A → L_max ≈ 1.95 nH; the measured
    # L_loop sits below 3× that (the ramp's zero) since it is satisfied.
    assert abs(loop.threshold - 1.95) < 0.05, loop.line()
    assert loop.measured <= loop.threshold * 3.0, loop.line()
    # the gold is full copper ground truth: its F.Cu/inner pours + name-form vias
    # parse, so the copper tier scores real margins (NOT N/A). The hand author
    # poured every high-current pin (VBUS/PMID/BAT/SW/SYS) + vias'd SW down — the
    # datasheet strategy — so the copper tier is essentially perfect.
    assert s.has_copper is True
    copper = [c for c in s.checks if c.tier == "copper"]
    assert copper and all(c.applicable for c in copper), s.summary()
    assert s.copper_score is not None and s.copper_score >= 0.9, s.summary()
    # every current-bearing power net is realised by a pour (the datasheet move).
    cond = [c for c in copper if c.archetype == "conductor"]
    assert cond and all(c.satisfied and c.margin == 1.0 for c in cond), \
        [c.line() for c in cond]
    # SW is vias'd down to its inner layer (the §11.1 pt5 stitch) — counted now.
    vstitch = next(c for c in copper if c.archetype == "via_stitch")
    assert vstitch.applicable and vstitch.satisfied and vstitch.measured >= 2, \
        vstitch.line()


# --- R5: the first-principles loop inductance budget -------------------------

def test_loop_inductance_budget_is_first_principles():
    """The loop τ IS the physical overshoot budget L_max = ring_fraction·VIN·
    t_edge / I_loop — derived from the datasheet's own VIN/edge/current, not a
    gold-calibrated area band. Pin (a) the threshold equals that closed form for
    the bound electricals, (b) it tracks VIN/edge/ring linearly and I_loop
    inversely (a real evaluation, not a constant), and (c) the gold loop is within
    the 3×-budget ramp (satisfied)."""
    import dataclasses
    from kicad_mcp.authoring.recipes.schema import Electricals
    circ, bound = _bq()

    def loop(elec):
        b = dataclasses.replace(bound, electricals=elec)
        # plane depth pinned (see _PINNED_PLANE_DEPTH_MM): this test is about the
        # BUDGET's closed form, so the loop height must not vary with the gold's
        # pours (SR-1144).
        s = score_datasheet_intent(GOLD_BQ, b, circ, side_map=GOLDEN_BQ,
                                   part="bq25622",
                                   plane_depth_mm=_PINNED_PLANE_DEPTH_MM)
        return next(c for c in s.checks if c.archetype == "loop")

    # I_loop = max hot-loop wide-net current = VBUS/PMID = 3.2 A on this recipe.
    i_loop = 3.2
    base = Electricals(vin_v=5.0, switch_edge_ns=5.0, ring_fraction=0.25)
    c = loop(base)
    assert c.label == "hot-loop mounting inductance" and c.unit == "nH"
    expect_l_max_nh = base.ring_fraction * base.vin_v * (base.switch_edge_ns * 1e-9) \
        / i_loop * 1e9
    assert abs(c.threshold - round(expect_l_max_nh, 2)) < 1e-6, c.line()
    assert c.satisfied and c.measured <= c.threshold * 3.0   # within the ramp

    # the budget tracks its inputs: doubling VIN doubles L_max (more overshoot
    # headroom), doubling the FET edge doubles it (slower di/dt), and doubling
    # I_loop is the current term — but I_loop is fixed by the recipe's wide_nets,
    # so exercise VIN + edge + ring (the electricals' own knobs).
    assert loop(dataclasses.replace(base, vin_v=10.0)).threshold > c.threshold
    assert loop(dataclasses.replace(base, switch_edge_ns=10.0)).threshold > c.threshold
    assert loop(dataclasses.replace(base, ring_fraction=0.5)).threshold > c.threshold
    # the measured L_loop is geometry-only (a function of the placed quad), so it
    # is INVARIANT to the electricals — only the threshold moves.
    assert loop(dataclasses.replace(base, vin_v=10.0)).measured == c.measured


def test_loop_falls_back_to_area_band_without_electricals():
    """A recipe with no switching electricals (or no hot-loop current) grades the
    loop by the AREA band — byte-unchanged for recipes that don't opt in. Stripping
    the electricals reverts the gold to the area check at full credit (12.3 mm²
    ≤ 15 mm² good edge)."""
    import dataclasses
    circ, bound = _bq()
    bare = dataclasses.replace(bound, electricals=None)
    s = score_datasheet_intent(GOLD_BQ, bare, circ, side_map=GOLDEN_BQ,
                               part="bq25622")
    loop = next(c for c in s.checks if c.archetype == "loop")
    assert loop.label == "hot-loop commutation area" and loop.unit == "mm²"
    assert loop.applicable and loop.satisfied and loop.margin == 1.0, loop.line()
    assert loop.threshold == 15.0          # the gold-floor good edge (fallback band)


def test_pose_insensitivity_outline_and_translation():
    """The placement score reads only relative pad positions, so a bigger
    Edge.Cuts outline and a whole-board translation leave it bit-identical."""
    circ, bound = _bq()
    base = _score(GOLD_BQ, bound, circ).placement_score
    text = GOLD_BQ.read_text()

    # (a) balloon the outline (footprints unmoved): inject a far Edge.Cuts rect.
    enlarged = text.rstrip()
    assert enlarged.endswith(")")
    enlarged = (enlarged[:-1]
                + '\n  (gr_rect (start -60 -60) (end 420 420)'
                  ' (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))\n)')
    p1 = GOLD_BQ.parent / "_t_edge.kicad_pcb"
    p1.write_text(enlarged)
    try:
        assert _score(p1, bound, circ).placement_score == base
    finally:
        p1.unlink()

    # (b) translate the whole board (+37, -22): every pad shifts equally.
    shifted = _rewrite_positions(
        text, lambda r, x, y, rot: (round(x + 37.0, 4), round(y - 22.0, 4), rot))
    p2 = GOLD_BQ.parent / "_t_shift.kicad_pcb"
    p2.write_text(shifted)
    try:
        assert abs(_score(p2, bound, circ).placement_score - base) < 1e-9
    finally:
        p2.unlink()


def test_discrimination_gold_beats_scrambled():
    """The hypothesis test: the rubric ranks the gold above a scrambled board.
    The scramble is DETERMINISTIC (fixed per-ref ring angle) — no PYTHONHASHSEED
    dependence — so this gates reproducibly."""
    circ, bound = _bq()
    gold = _score(GOLD_BQ, bound, circ).placement_score

    text = GOLD_BQ.read_text()
    icx, icy = _ic_xy(text)
    comp_refs = [c.ref for c in bound.companions]
    order = {r: i for i, r in enumerate(sorted(set(comp_refs)))}

    def scatter(ref, x, y, rot):
        if ref not in order:
            return (x, y, rot)                  # IC + non-companions stay put
        ang = math.radians(order[ref] * 47.0)   # fixed, reproducible spread
        return (round(icx + 18.0 * math.cos(ang), 4),
                round(icy + 18.0 * math.sin(ang), 4), rot)

    p = GOLD_BQ.parent / "_t_scram.kicad_pcb"
    p.write_text(_rewrite_positions(text, scatter))
    try:
        scrambled = _score(p, bound, circ).placement_score
    finally:
        p.unlink()
    assert gold > scrambled + 0.2, (gold, scrambled)


def test_net_structural_proximity_is_geometry_derived():
    """R5: the proximity target is net-structural AND geometry-derived — the chain
    step is one CAP BODY (``2·max(courtyard_half_extents(cap))``) and the keepout
    victim's relax is the keepout's own clearance (``isolation_good_mm``), NOT the
    old gold-tuned ``prox_chain_step_mm``/``prox_isolation_relax_mm`` constants.
    This pins the three properties of the new derivation."""
    from types import SimpleNamespace
    from kicad_mcp.authoring.pcb.footprint_geom import courtyard_half_extents
    circ, bound = _bq()

    def prox(th):
        s = score_datasheet_intent(GOLD_BQ, bound, circ, side_map=GOLDEN_BQ,
                                   thresholds=th, part="bq25622")
        return next(c for c in s.checks if c.archetype == "proximity").margin

    # (1) the old gold-tuned chain/iso knobs are now FALLBACKS — with the cap
    #     geometry available they are ignored, so toggling them leaves the gold's
    #     proximity margin bit-identical (the inverse of the old behaviour).
    base = prox(IntentThresholds())
    assert prox(IntentThresholds(prox_chain_step_mm=0.0,
                                 prox_isolation_relax_mm=0.0)) == base
    assert prox(IntentThresholds(prox_chain_step_mm=9.0,
                                 prox_isolation_relax_mm=9.0)) == base

    # (2) the keepout victim's relax IS the keepout clearance: raising
    #     ``isolation_good_mm`` loosens the I2C pull-ups' (victim) target, so the
    #     proximity margin rises (never falls).
    assert prox(IntentThresholds(isolation_good_mm=6.0)) > \
           prox(IntentThresholds(isolation_good_mm=0.0))

    # (3) the chain step scales with the cap's courtyard — a larger package chains
    #     out farther. ``2·max(courtyard_half_extents)`` is a pure geometry fact.
    fp_of = {p.ref: p.footprint for p in circ.parts}
    def cap_body(ref):
        hw, hh = courtyard_half_extents(
            SimpleNamespace(footprint=fp_of[ref], rotation_deg=0))
        return 2.0 * max(hw, hh)
    # the bq gold's PMID chain has an 0805 (C1) and a larger 1206 (C2); the bigger
    # package yields a strictly bigger chain step.
    assert cap_body("C2") > cap_body("C1") > 0.0


# --- generalisation: the rubric runs on another part with zero new code ------

# --- R3: copper tier + the SW-inner over-reach audit -------------------------

def test_bq25622_sw_inner_is_text_backed():
    """bq25622's SW inner_layer carries a datasheet TEXT source (§11.1 pt5) → it
    is graded, not flagged as an over-reach. The gold board has zones, so the
    copper tier is applicable."""
    circ, bound = _bq()
    s = _score(GOLD_BQ, bound, circ)
    assert s.summary()["over_reach"] == []
    layer = [c for c in s.checks if c.tier == "copper" and c.archetype == "layer"]
    assert layer and not layer[0].over_reach
    assert layer[0].quote                       # the §11.1 pt5 text source


def test_tps61235_sw_inner_is_overreach():
    """tps61235's 4-layer SW inner_layer is figure-only (no text_source) → the
    rubric flags it as an over-reach and excludes it from the score (closes the
    scoping-doc Slice 5 over-reach). Recipe-level, so it fires on the gold board
    without a build."""
    tps61235._register()
    circ = parse_spec(tps61235._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235"))[0]
    gold = _DATASETS / "tps61235/good_placement.kicad_pcb"
    if not gold.exists():
        pytest.skip("tps61235 gold board absent")
    s = score_datasheet_intent(gold, bound, circ, part="tps61235")
    ovr = [c for c in s.checks if c.over_reach]
    assert ovr and any("inner-layer" in c.label for c in ovr), s.summary()
    # an over-reach is excluded from the aggregate (applicable=False)
    assert all(not c.applicable for c in ovr)


def test_tps61235_2layer_drops_sw_inner_no_overreach():
    """The corrected 2-layer recipe sets SW inner_layer=false, so there is no
    inner-layer claim to flag — the control for the over-reach audit."""
    tps61235._register()
    circ = parse_spec(tps61235._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235_2layer"))[0]
    assert not [(w, n) for (w, n) in bound.wide_nets if w.inner_layer]


# --- R5: the conditional ("required UNLESS placed away") predicate engine -----

def test_conditional_exemption_holds_on_gold():
    """bq25622 §11.1 pt7 — a separate analog-GND plane is NOT required if the
    analog parts are placed away from the power-stage caps. On the gold board the
    I2C pull-ups sit ~5.8 mm from the nearest power cap (≥ 2 mm), so the
    antecedent holds → the requirement is N/A by exemption (satisfied), and the
    rubric does not fault the (deliberate) omission."""
    import json
    circ, bound = _bq()
    s = _score(GOLD_BQ, bound, circ)
    cond = [c for c in s.checks if c.archetype == "conditional"]
    assert cond, "conditional check missing"
    assert cond[0].satisfied and cond[0].margin == 1.0, cond[0].line()
    assert "exemption" in cond[0].detail


def test_conditional_engine_evaluates_antecedent():
    """The predicate is a real evaluation, not a constant: raise the separation
    bar above the achieved clearance and the requirement flips to ACTIVE."""
    import json
    from kicad_mcp.authoring.recipes import bind_recipe, load_recipe
    src = json.loads(
        (Path(__file__).parents[1] /
         ("../packages/silkroute-layout/src/"
          "silkroute/layout/authoring/recipes/library/bq25622.json")).read_text())
    # achieved clearance is ~5.8 mm; a 2 mm bar exempts, a 9 mm bar does not.
    src["conditional"]["min_clearance_mm"] = 9.0
    bq._register()
    circ = parse_spec(bq._spec(), strict=True)
    bound = bind_recipe(circ, load_recipe(src))[0]
    s = score_datasheet_intent(GOLD_BQ, bound, circ, side_map=GOLDEN_BQ,
                               part="bq25622")
    cond = [c for c in s.checks if c.archetype == "conditional"][0]
    assert not cond.satisfied and "REQUIRED" in cond.detail, cond.line()


def test_generalises_to_tps25810():
    tps25810._register()
    circ = parse_spec(tps25810._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps25810"))[0]
    gold = _DATASETS / "tps25810/good_placement.kicad_pcb"
    if not gold.exists():
        pytest.skip("tps25810 gold board absent")
    s = score_datasheet_intent(gold, bound, circ, side_map=GOLDEN_T25,
                               part="tps25810")
    assert s.placement_score is not None and s.placement_score >= 0.6, s.summary()


# --- compactness: the de-saturation term (P0 placement-quality metric gap) ----
#
# The loop, proximity, and isolation terms all saturate at full credit once a
# layout clears the datasheet budgets, so the metric stopped discriminating among
# in-budget layouts ("good enough" == "as tight as physically possible"). The
# compactness check grades the SAME companions against their irreducible courtyard
# floor, so credit keeps falling as parts drift off the floor — the gradient an
# optimiser needs. See design/nogold_placement_routing_rescope_2026-06-24.md.

def test_compactness_check_emitted_and_floor_relative():
    """The compactness check exists, is applicable on a part with companions, and
    is floor-relative (its threshold is the per-companion courtyard floor, so a
    layout off the floor scores < 1.0 even while every budget is met)."""
    circ, bound = _bq()
    s = _score(GOLD_BQ, bound, circ)
    cm = next(c for c in s.checks if c.archetype == "compactness")
    assert cm.applicable and cm.tier == "placement", cm.line()
    assert cm.weight == 1.5 and 0.0 < cm.margin <= 1.0, cm.line()


def test_compactness_discriminates_tight_from_loose():
    """Pushing the companions radially off their pins lowers BOTH the compactness
    margin AND the placement aggregate, monotonically — the discrimination the
    saturated budget terms could not provide. This is the direct test of the
    metric fix: loose layouts now score below tight ones."""
    circ, bound = _bq()
    base = _score(GOLD_BQ, bound, circ)
    cm0 = next(c for c in base.checks if c.archetype == "compactness").margin

    text = GOLD_BQ.read_text()
    icx, icy = _ic_xy(text)
    comp = {c.ref for c in bound.companions}

    def push(ref, x, y, rot, by):
        if ref not in comp:
            return (x, y, rot)
        d = math.hypot(x - icx, y - icy) or 1.0
        return (round(x + by * (x - icx) / d, 4),
                round(y + by * (y - icy) / d, 4), rot)

    prev_cm, prev_sc = cm0, base.placement_score
    for by in (1.5, 3.0):
        p = GOLD_BQ.parent / f"_t_compact_{by}.kicad_pcb"
        p.write_text(_rewrite_positions(
            text, lambda r, x, y, rot, by=by: push(r, x, y, rot, by)))
        try:
            s = _score(p, bound, circ)
            cm = next(c for c in s.checks if c.archetype == "compactness").margin
        finally:
            p.unlink()
        assert cm < prev_cm, (by, cm, prev_cm)            # floor-relative gradient
        prev_cm = cm
    # and the aggregate strictly drops over the full push (no longer saturated).
    assert prev_sc is not None and s.placement_score < prev_sc - 1e-9, \
        (s.placement_score, prev_sc)


def test_objective_mirrors_compactness_term():
    """The in-memory placement objective carries the same compactness term as the
    scorer (so the placer climbs what the metric grades): the plan resolves a
    compactness entry per budgeted companion, and a candidate with the companions
    flung out scores strictly below the as-placed one."""
    from kicad_mcp.authoring.pcb.intent_objective import (
        build_intent_plan, intent_placement_score)
    circ, bound = _bq()
    plan = build_intent_plan(bound, circ)
    assert plan.compacts and len(plan.compacts) == len(plan.proximities)
    assert plan.w_compact == 1.5

    # world pad map straight from the gold; then a loosened copy (companions × 2
    # off the IC) must score lower via the compactness contribution.
    text = GOLD_BQ.read_text()
    pads = {}
    from kicad_mcp import sexpr
    from kicad_mcp.analysis.pdn import _parse_pads
    for (r, n), p in _parse_pads(sexpr.load(GOLD_BQ)).items():
        pads[(r, str(n))] = p.world_at
    positions = {}
    for blk in text.split("(footprint ")[1:]:
        rm = re.search(r'\(property "Reference" "([^"]+)"', blk)
        am = re.search(r"\(at ([-\d.]+) ([-\d.]+)", blk)
        if rm and am:
            positions[rm.group(1)] = (float(am.group(1)), float(am.group(2)))
    tight = intent_placement_score(pads, positions, plan)
    icx, icy = positions[plan.ic_ref]
    loose = {k: ((v[0] + 2.0 * (v[0] - icx), v[1] + 2.0 * (v[1] - icy))
                 if k[0] != plan.ic_ref else v) for k, v in pads.items()}
    assert intent_placement_score(loose, positions, plan) < tight


# --- Slice A: conductor sizing (trace width >= IPC-2221 width(I_load)) --------
#
# The conductor-sizing archetype grades a power net's routed trace against the
# FIRST-PRINCIPLES width τ = trace_min_width_mm(I), I sourced from the datasheet
# electricals TEXT (WideNet.current_a). These tests pin (a) the full-credit /
# margin behaviour on a board with a known-width stamped segment, (b) the N/A
# verdict on a placement-only board (no copper), and (c) that the threshold IS
# trace_min_width_mm — tying the τ to physics, not a calibrated gold value.

def _strip_net_segments(text: str, net_name: str) -> str:
    """Drop the gold board's own ``(net "NAME")`` segments so an injected one is
    the sole — hence the measured — width on that net."""
    out = [text.split("(segment", 1)[0]]
    for blk in text.split("(segment")[1:]:
        head = blk[:500]
        if re.search(rf'\(net "{re.escape(net_name)}"\)', head):
            continue                                 # drop this segment block
        out.append("(segment" + blk)
    return "".join(out)


def _strip_net_zones(text: str, net_name: str) -> str:
    """Remove ``net_name``'s copper pour zones (balanced-paren) so the net is
    *tracked only* — the conductor check's pour-aware credit otherwise short-
    circuits the body-width grading (the gold pours every power net, so without
    this a stamped track would be ignored in favour of the pour)."""
    out = []
    i = 0
    while True:
        j = text.find("(zone", i)
        if j == -1:
            out.append(text[i:])
            break
        out.append(text[i:j])
        depth, k = 0, j
        while k < len(text):                          # match this (zone …)'s close
            if text[k] == "(":
                depth += 1
            elif text[k] == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        block = text[j:k + 1]
        head = block.split("(polygon")[0][:1000]
        named = (re.search(rf'\(net "{re.escape(net_name)}"\)', head)
                 or re.search(rf'\(net_name "{re.escape(net_name)}"\)', head))
        if not named:
            out.append(block)                         # keep other nets' pours
        i = k + 1
    return "".join(out)


def _strip_all_blocks(text: str, tag: str) -> str:
    """Remove every top-level ``(tag …)`` s-expr (balanced-paren) — used to make a
    deliberately copper-free board (strip zones + segments + vias)."""
    out, i, needle = [], 0, f"({tag}"
    while True:
        j = text.find(needle, i)
        if j == -1:
            out.append(text[i:])
            break
        out.append(text[i:j])
        depth, k = 0, j
        while k < len(text):
            if text[k] == "(":
                depth += 1
            elif text[k] == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        i = k + 1
    return "".join(out)


def _stamp_segment(text: str, net_name: str, width_mm: float,
                   layer: str = "F.Cu") -> str:
    """Make ``net_name`` a *tracked-only* net carrying a single ``(segment …)`` of
    ``width_mm`` — strip its own segments AND pour zones (so the pour-aware credit
    doesn't pre-empt the body-width grading), then inject the one segment plus a
    parsable GND ``(zone …)`` so has_copper stays True. Deterministic measured
    width (the sole segment)."""
    text = _strip_net_segments(text, net_name)
    text = _strip_net_zones(text, net_name)
    seg = (f'  (segment (start 100 100) (end 110 100) '
           f'(width {width_mm}) (layer "{layer}") (net "{net_name}"))')
    zone = ('  (zone\n    (net 1)\n    (net_name "GND")\n'
            '    (layer "In1.Cu")\n  )')
    return text.rstrip()[:-1] + "\n" + seg + "\n" + zone + "\n)\n"


def test_conductor_sizing_full_credit_on_wide_stamped_segment(tmp_path):
    """A current-bearing wide net stamped at >= the IPC-2221 width scores the
    conductor check at full credit; the same net stamped at half the width scores
    zero — the ramp boundaries. Deterministic (constructed board, no router)."""
    from kicad_mcp.analysis.pdn import trace_min_width_mm
    circ, bound = _bq()
    # VBUS carries 3.2 A (IVBUS) on this recipe; required external width:
    req = trace_min_width_mm(3.2, external=True)
    base = GOLD_BQ.read_text()

    def conductor(width):
        # _stamp_segment also injects a numeric-form via so has_copper flips True
        # (the scorer's name-form parsers otherwise read the gold as placement-only).
        text = _stamp_segment(base, "VBUS", width)
        p = GOLD_BQ.parent / "_t_cond.kicad_pcb"
        p.write_text(text)
        try:
            s = _score(p, bound, circ)
        finally:
            p.unlink()
        return next(c for c in s.checks
                    if c.archetype == "conductor" and "VBUS" in c.nets)

    wide = conductor(round(req + 0.5, 3))
    assert wide.applicable and wide.satisfied, wide.line()
    assert wide.margin == 1.0, wide.line()
    assert abs(wide.threshold - round(req, 3)) < 1e-6, wide.line()

    narrow = conductor(round(req * 0.5, 3))      # at the ramp's zero boundary
    assert narrow.applicable and not narrow.satisfied, narrow.line()
    assert narrow.margin == 0.0, narrow.line()


def test_conductor_credits_gold_pours():
    """The datasheet realises high-current distribution as copper POURS, not wide
    tracks — the bq25622 gold pours every power pin (VBUS/PMID/BAT/SW) as an F.Cu
    island. The pour-aware conductor check credits each as realised-by-pour."""
    circ, bound = _bq()
    s = _score(GOLD_BQ, bound, circ)
    assert s.has_copper is True
    cond = [c for c in s.checks if c.archetype == "conductor"]
    # one per current-bearing wide net (VBUS/PMID/SW/BAT; SYS unbound → none).
    assert {tuple(c.nets) for c in cond} == {("VBUS",), ("PMID",),
                                             ("SW",), ("BAT",)}, [c.nets for c in cond]
    assert all(c.applicable and c.satisfied and c.margin == 1.0 for c in cond), \
        [c.line() for c in cond]
    assert all(c.tier == "copper" and c.weight == 2.0 for c in cond)
    assert all("pour" in c.detail for c in cond), [c.line() for c in cond]


def test_conductor_na_on_copperless_board():
    """A board with NO copper (zones+vias stripped) → every conductor check is
    N/A — never failing a placement-only board for power copper it doesn't carry
    (the two-tier contract; here exercised on a deliberately copper-free board)."""
    circ, bound = _bq()
    text = GOLD_BQ.read_text()
    for tag in ("zone", "segment", "via"):            # remove all copper
        text = _strip_all_blocks(text, tag)
    p = GOLD_BQ.parent / "_t_bare.kicad_pcb"
    p.write_text(text)
    try:
        s = _score(p, bound, circ)
    finally:
        p.unlink()
    assert s.has_copper is False
    cond = [c for c in s.checks if c.archetype == "conductor"]
    assert cond and all(not c.applicable for c in cond), [c.line() for c in cond]


def test_conductor_required_width_is_first_principles_tau():
    """The conductor τ IS trace_min_width_mm(current) — first-principles physics,
    not a gold-calibrated value. Stamp a wide segment so the check is applicable,
    then assert the reported threshold equals the IPC inverse for the bound
    current and the segment's (outer) layer class."""
    from kicad_mcp.analysis.pdn import trace_min_width_mm
    circ, bound = _bq()
    # bind currents straight off the resolved recipe (provenance lives in JSON).
    cur = {n: w.current_a for (w, n) in bound.wide_nets if w.current_a is not None}
    assert cur == {"VBUS": 3.2, "PMID": 3.2, "SW": 3.5, "BAT": 3.5}, cur

    base = GOLD_BQ.read_text()
    text = _stamp_segment(base, "SW", 2.0)          # >= req, F.Cu (outer)
    p = GOLD_BQ.parent / "_t_tau.kicad_pcb"
    p.write_text(text)
    try:
        s = _score(p, bound, circ)
    finally:
        p.unlink()
    sw = next(c for c in s.checks
              if c.archetype == "conductor" and "SW" in c.nets)
    assert sw.applicable, sw.line()
    expect = trace_min_width_mm(3.5, external=True)  # SW @3.5 A, outer F.Cu
    assert abs(sw.threshold - round(expect, 3)) < 1e-6, (sw.threshold, expect)
    assert sw.measured == 2.0 and sw.satisfied, sw.line()


def test_conductor_inner_layer_needs_wider_trace():
    """An inner-layer (In*.Cu) segment is graded against the INNER IPC curve,
    which demands a wider trace for the same current than the outer curve — the
    external/internal layer-class choice is load-bearing and documented."""
    from kicad_mcp.analysis.pdn import trace_min_width_mm
    circ, bound = _bq()
    base = GOLD_BQ.read_text()
    text = _stamp_segment(base, "SW", 2.0, layer="In2.Cu")
    p = GOLD_BQ.parent / "_t_inner.kicad_pcb"
    p.write_text(text)
    try:
        s = _score(p, bound, circ)
    finally:
        p.unlink()
    sw = next(c for c in s.checks
              if c.archetype == "conductor" and "SW" in c.nets)
    inner_req = trace_min_width_mm(3.5, external=False)
    assert abs(sw.threshold - round(inner_req, 3)) < 1e-6, (sw.threshold, inner_req)
    assert inner_req > trace_min_width_mm(3.5, external=True)  # inner needs more


def test_conductor_check_absent_without_current_binding():
    """A recipe whose wide_nets carry no ``current_a`` emits NO conductor check —
    byte-unchanged default for recipes that don't opt in (tps25810 has none)."""
    tps25810._register()
    circ = parse_spec(tps25810._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps25810"))[0]
    assert all(w.current_a is None for (w, _n) in bound.wide_nets)
    gold = _DATASETS / "tps25810/good_placement.kicad_pcb"
    if not gold.exists():
        pytest.skip("tps25810 gold board absent")
    s = score_datasheet_intent(gold, bound, circ, side_map=GOLDEN_T25,
                               part="tps25810")
    assert not [c for c in s.checks if c.archetype == "conductor"]


# --- guard ring (Phase 19 b) — the precision-LDO SET shield primitive --------

def _build_lt3045(tmp_path):
    import lt3045_build as lt3045
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
    from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan
    lt3045._register()
    circ = parse_spec(lt3045._spec(), strict=True)
    recipe = library_recipe("lt3045")
    bound = bind_recipe(circ, recipe)[0]
    plan = build_intent_plan(bound, circ, side_map=None)
    cfg = BoardPlacerConfig(refine=True, refine_objective="intent", intent_plan=plan)
    res = build_project(lt3045._spec(), tmp_path / "p", project_name="lt3045",
                        place_board=True, layout_recipes=[recipe], placer=cfg)
    return Path(res["files"]["pcb"]), bound, circ


def test_guard_ring_primitive_parses_and_resolves():
    """The guard_ring field parses into a GuardRing and its roles are bound."""
    from kicad_mcp.authoring.recipes.schema import GuardRing
    r = library_recipe("lt3045")
    assert isinstance(r.guard_ring, GuardRing)
    assert r.guard_ring.net == "VOUT" and r.guard_ring.encircle == "SET"
    assert r.guard_ring.both_sides is True
    # roles_referenced exposes the guard-ring roles so the binder resolves them
    assert {"VOUT", "SET"} <= r.roles_referenced()


def test_guard_ring_check_emitted_and_graded(tmp_path):
    """A recipe with a guard_ring emits a placement-tier guard_ring check; it is
    distinct from the keepout/isolation archetype and is pose-robust."""
    pcb, bound, circ = _build_lt3045(tmp_path)
    s = score_datasheet_intent(pcb, bound, circ)
    gr = [c for c in s.checks if c.archetype == "guard_ring"]
    assert len(gr) == 1, "exactly one guard_ring check expected"
    c = gr[0]
    assert c.applicable and c.tier == "placement"
    assert c.nets == ["VOUT", "SET"]          # guard, protected
    assert 0.0 <= c.margin <= 1.0
    assert "encircling the SET pin" in c.quote  # verbatim datasheet provenance


def test_guard_ring_absent_without_primitive(tmp_path):
    """Recipes with no guard_ring emit NO guard_ring check — additive/byte-safe
    for every existing recipe (bq25622 has none)."""
    bq._register()
    circ = parse_spec(bq._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    assert library_recipe("bq25622").guard_ring is None
    if not GOLD_BQ.exists():
        pytest.skip("bq gold board absent")
    s = score_datasheet_intent(GOLD_BQ, bound, circ, side_map=GOLDEN_BQ, part="bq25622")
    assert not [c for c in s.checks if c.archetype == "guard_ring"]


# --- SR-1144: the loop height comes from the board, not a hard-coded 0.2 mm -----
#
# ``mounting_loop_inductance``'s plane depth used to be pinned at 0.2 mm — "the
# F.Cu → In1.Cu prepreg of a typical 4-layer". On a 2-layer board the commutation
# loop closes through B.Cu at the full board thickness, so that constant
# understated the mounting inductance by ~8x (measured: 7.76x on the tps61235
# gold — ΣL 17.55 nH → 136.11 nH at w = 0.30 mm). It is also wrong on a 4-layer
# board whose first inner copper carries no ground pour.

_TWO_LAYER_BCU_DEPTH_MM = 1.53     # F.Cu → B.Cu dielectric of the 2-layer stack
_FOUR_LAYER_IN1_DEPTH_MM = 0.10    # F.Cu → In1.Cu prepreg of the 4-layer stack


def _return_plane(pcb: Path):
    from kicad_mcp.authoring.recipes.grader import board_return_plane
    return board_return_plane(pcb)


def test_resolve_return_plane_prefers_a_ground_poured_layer():
    """Unit: the return closes on the nearest GROUND-POURED layer below the
    signal layer — not merely the next copper down."""
    from kicad_mcp.analysis.ac_pdn import resolve_return_plane

    class L:
        def __init__(self, name, kind, t):
            self.name, self.kind, self.thickness_mm = name, kind, t

    stack = [L("F.Cu", "copper", 0.035), L("d1", "dielectric", 0.1),
             L("In1.Cu", "copper", 0.035), L("d2", "dielectric", 1.24),
             L("In2.Cu", "copper", 0.035), L("d3", "dielectric", 0.1),
             L("B.Cu", "copper", 0.035)]

    # In1.Cu poured → the shallow prepreg is the loop height.
    rp = resolve_return_plane(stack, {"In1.Cu", "B.Cu"})
    assert rp.layer == "In1.Cu" and rp.ground_pour and rp.derived
    assert abs(rp.depth_mm - 0.1) < 1e-9

    # In1.Cu NOT poured → the return drops to the next ground layer, and the
    # depth accumulates the intervening copper as well as the dielectrics.
    rp = resolve_return_plane(stack, {"In2.Cu"})
    assert rp.layer == "In2.Cu" and rp.ground_pour
    assert abs(rp.depth_mm - (0.1 + 0.035 + 1.24)) < 1e-9

    # No ground pour anywhere below → nearest copper, flagged as NOT a pour.
    rp = resolve_return_plane(stack, set())
    assert rp.layer == "In1.Cu" and rp.derived and not rp.ground_pour
    assert "NO ground pour" in rp.provenance

    # A same-layer (coplanar) pour is never the answer: it would read as zero
    # loop height and therefore zero inductance.
    rp = resolve_return_plane(stack, {"F.Cu"})
    assert rp.layer != "F.Cu" and rp.depth_mm > 0.0


def test_resolve_return_plane_falls_back_explicitly_without_a_stackup():
    """A board with no stackup still yields a number, but it is stamped as an
    assumption — a fallback must never masquerade as a measurement."""
    from kicad_mcp.analysis.ac_pdn import resolve_return_plane
    rp = resolve_return_plane([], set())
    assert rp.derived is False and rp.ground_pour is False and rp.layer is None
    assert "assumed" in rp.provenance and rp.depth_mm > 0.0


def test_two_layer_gold_return_plane_is_bcu_not_an_inner_prepreg():
    """SR-1144's close condition, part 1: on a 2-layer board the plane depth comes
    from the emitted stackup and lands on B.Cu at the full board thickness."""
    for name in ("tps61235", "tps25810"):
        pcb = _DATASETS / name / "good_placement.kicad_pcb"
        if not pcb.exists():
            pytest.skip(f"{name} gold absent")
        rp = _return_plane(pcb)
        assert rp.derived and rp.ground_pour, rp.provenance
        assert rp.layer == "B.Cu", f"{name}: {rp.provenance}"
        assert abs(rp.depth_mm - _TWO_LAYER_BCU_DEPTH_MM) < 1e-6, rp.provenance
        # and it is emphatically not the old constant
        assert rp.depth_mm > 5 * _PINNED_PLANE_DEPTH_MM


def test_two_layer_recipe_with_electricals_grades_against_the_bcu_depth():
    """SR-1144's close condition, part 2 (the one the issue names).

    A 2-layer recipe that gains ``electricals`` must grade its hot loop against
    the **B.Cu** return depth. tps61235 ships no electricals today (it grades on
    the area band), so this binds them onto the bound recipe as a FIXTURE — no
    corpus recipe changes, no shipped verdict moves — and checks that the ΣL the
    inductance regime reports is the one computed at the B.Cu depth, ~8x the
    value the old hard-coded 0.2 mm produced.
    """
    import dataclasses

    from kicad_mcp.analysis.ac_pdn import mounting_loop_inductance
    from kicad_mcp.authoring.recipes.schema import Electricals

    tps61235._register()
    pcb = _DATASETS / "tps61235/good_placement.kicad_pcb"
    if not pcb.exists():
        pytest.skip("tps61235 gold absent")
    circ = parse_spec(tps61235._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235_2layer"))[0]
    assert bound.electricals is None, "fixture premise: ships no electricals"

    # Bind electricals AND a hot-loop current (the inductance regime needs both).
    i_loop = 1.0
    wide = [(dataclasses.replace(w, current_a=i_loop), n)
            for w, n in bound.wide_nets]
    b = dataclasses.replace(
        bound,
        electricals=Electricals(vin_v=3.6, switch_edge_ns=5.0,
                                ring_fraction=0.25),
        wide_nets=wide)

    def sigma(depth):
        s = score_datasheet_intent(pcb, b, circ, part="tps61235",
                                   plane_depth_mm=depth)
        c = next(x for x in s.checks if x.archetype == "loop")
        assert c.applicable and c.unit == "nH", c.line()
        return c

    derived = sigma(None)            # the shipped path: derive from the board
    old = sigma(_PINNED_PLANE_DEPTH_MM)

    # The derived reading equals the closed form at the B.Cu depth, and the old
    # constant understated it by ~8x (the defect this issue names).
    assert derived.measured > old.measured
    ratio = derived.measured / old.measured
    assert 7.0 < ratio < 9.0, f"expected ~8x, got {ratio:.2f}x"
    assert abs(ratio - _TWO_LAYER_BCU_DEPTH_MM / _PINNED_PLANE_DEPTH_MM) < 0.5

    # The detail line names the layer and the depth it was derived from, so a
    # reader can audit the number rather than trust it.
    assert "B.Cu" in derived.detail and "1.530mm" in derived.detail, derived.detail
    assert "ground pour" in derived.detail, derived.detail

    # Sanity: the reported ΣL really is mounting_loop_inductance at that height —
    # scaling the height scales the horizontal term linearly.
    assert mounting_loop_inductance(2.0, 1.0, plane_depth_mm=1.53) > \
        7 * mounting_loop_inductance(2.0, 1.0, plane_depth_mm=0.2)


def test_gold_realises_the_datasheet_layer_roles_and_returns_on_the_prepreg():
    """SR-1178: the bq25622 4-layer hand gold carries the In1.Cu PGND plane its own
    recipe declares, so its return derives to In1.Cu at the 0.100 mm prepreg.

    It used to pour NOTHING on In1.Cu — no zone, no track, no pad — which put the
    derived return on In2.Cu 1.375 mm down and read the gold's own loop at
    24.67 nH against a 4.06 nH budget (declared in ``_LOOP_BUDGET_KNOWN_UNMET``).
    The root cause was an off-by-one between the datasheet's layer NUMBERS and
    KiCad's layer NAMES: SLUSEG2D Fig 11-2 is "Top Layer + All-PGND **Internal
    Layer 2**" and Fig 11-3 is "**Inner Layer 3**: AGND/SW pours". Counting Top
    as layer 1, the all-PGND plane is board layer 2 = KiCad ``In1.Cu`` and the SW
    pour is board layer 3 = KiCad ``In2.Cu`` — exactly what the recipe's ``pours``
    say. The gold instead name-matched the digit, collapsing both onto ``In2.Cu``
    and leaving the layer directly under F.Cu bare.

    So this asserts the datasheet's layer ROLES, not merely "some ground exists":
    In1.Cu is the all-ground plane and In2.Cu carries the SW pour. Getting either
    wrong reproduces the SR-1178 defect.
    """
    from kicad_mcp.authoring.recipes.grader import _zones, ground_pour_layers
    if not GOLD_BQ.exists():
        pytest.skip("bq gold board absent")
    text = GOLD_BQ.read_text()
    poured = ground_pour_layers(text)
    assert "In1.Cu" in poured, (
        "the gold lost its In1.Cu PGND plane — that is the SR-1178 defect: the "
        f"datasheet's all-PGND Internal Layer 2 is KiCad In1.Cu. poured={sorted(poured)}")
    # Fig 11-3: board layer 3 (KiCad In2.Cu) is the SW pour the inductor vias down
    # to (§11.1 pt5). Its presence is what makes the In1/In2 role split meaningful.
    assert ("SW", "In2.Cu") in _zones(text), (
        f"the gold lost its In2.Cu SW pour: {sorted(_zones(text))}")

    rp = _return_plane(GOLD_BQ)
    assert rp.derived and rp.ground_pour
    assert rp.layer == "In1.Cu", rp.provenance
    assert abs(rp.depth_mm - _FOUR_LAYER_IN1_DEPTH_MM) < 1e-6, rp.provenance


def test_four_layer_gold_with_a_poured_in1_returns_on_the_prepreg():
    """The counterpart: lmr33630's gold DOES pour GND on In1.Cu, so its loop
    height is the 0.100 mm prepreg — half the old 0.2 mm constant, and derived
    rather than assumed."""
    pcb = _DATASETS / "lmr33630/good_placement.kicad_pcb"
    if not pcb.exists():
        pytest.skip("lmr33630 gold absent")
    rp = _return_plane(pcb)
    assert rp.derived and rp.ground_pour and rp.layer == "In1.Cu", rp.provenance
    assert abs(rp.depth_mm - _FOUR_LAYER_IN1_DEPTH_MM) < 1e-6, rp.provenance
