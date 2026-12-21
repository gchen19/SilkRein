"""Phase 17 T5 — between-pins (pad-pair-targeted) relative anchors.

The datasheet places a bridging cap *between two pins* (the output cap straddling
VOUT and PGND, the input cap between VIN and PGND) so its commutation loop is the
bare pin-to-pin gap. D2 only anchored a cap *near one* pin — its return pad then
points away from the second pin (a long bridge). A companion's ``between`` role
(schema) resolves to the second IC pin + the companion's pad on that net (binder),
compiles to a ``relative_pin2`` / ``face_pad2`` anchor (compiler), and the placer
centres the cap at the pins' midpoint, pushed perpendicular off the shared edge,
oriented so each pad faces its pin. ``grade_recipe_compliance`` measures the
**bridge span** (pin→pad + pad2→pin2) — the gradeable metric the lever minimises.

Graded on the **real TPS61235PRWLR part** (real symbol + RWL0009A footprint). On
the genuine datasheet pinout VIN (pin 3, mid-left) and PGND (pin 1, top-left) are
**diagonal neighbours**, not edge-adjacent. A part whose two functional pins are
*truly* edge-adjacent (TPS25810 VOUT/PGND, kickoff C4) is the cleaner textbook
showcase. Default-off byte-identical: a recipe without ``between`` is the
single-pin anchor.

⚠ **SR-851 — the span comparison is RETIRED on this fixture, on measurement.**
This module used to assert that ``between`` beats the single-pin anchor on total
bridge span. It does not, and the reason is geometry, not a regression in either
path. RWL0009A is a 0.4 mm-pitch VQFN-HR: pin 1 and pin 3 are ``D`` = **1.270 mm**
apart, while C1's own pads are ``L`` = **1.650 mm** apart, so ``L > D`` — the cap
is *wider than the pin pair it is asked to straddle*. Worse, the pin midpoint
``(-1.025, -0.148)`` lies **inside** U1's courtyard (half-extents 1.520 × 1.450),
so a cap centred on it would sit on top of the package; its centre must stand off
≥ 2.795 mm from the IC centre, i.e. **1.770 mm past the midpoint**. The ideal
straddle span ``|D − L|`` = 0.380 mm is therefore unreachable, and the placer's
balanced 2.83/2.83 pose is the best *legal* one.

Measured on main@e89eb16f — ``between`` loses on **every** loop objective the
grader computes, not just the sum, so swapping the objective (the obvious remedy)
loses harder rather than fixing it:

===================== ========= ======== ==============
objective              between   single   verdict
===================== ========= ======== ==============
``bridge_span_mm``       5.658    5.121   single wins
``loop_area_mm2``        2.386    1.063   single wins (2.2×)
``loop_perimeter_mm``    9.906    8.381   single wins
``mounting_loop_nh``     2.828    1.715   single wins
--------------------- --------- -------- --------------
``second_pad_to_pin``    2.829    3.621   **between**
leg imbalance            0.000    2.121   **between**
worst leg                2.829    3.621   **between**
===================== ========= ======== ==============

✅ **SR-890 — the product fix SR-851 deferred: the placer now DECLINES this bridge.**
Because the pose above loses on every loop objective, the placer no longer commits
to it. Before building the bridged pose it asks whether the cap can straddle at all
(``L > D`` / midpoint under the package) and, when it can't, measures the bridged
pose against the single-pin seed it would fall back to. On tps61235 the bridge loses
both terms (span 5.658 vs 5.121 mm, quad area 4.121 vs 1.961 mm² at seed stage), so
it is declined, **reported** (``report["between_pins_notes"]`` + a ``UserWarning``,
the ``_resolve_pad_shorts`` mechanism from SR-850), and the anchor falls back to the
single-pin path — which drops this fixture's C1 to loop area **1.063 mm²** (was
2.386) and mounting inductance **1.715 nH** (was 2.828), i.e. exactly the
single-pin numbers, since the fallback build is byte-identical to it.

⚠ The two predicates SR-890 sketched are **necessary but not sufficient** — measured,
both hold on the fixtures where the bridge *wins* (tps25810 R1: L = 1.060 > D =
0.500; lm2662 C1: midpoint inside the courtyard), so declining on geometry alone
would have killed the lever on precisely the boards it earns its keep on. Geometry
only opens the question; the seed-vs-seed loop comparison answers it.

⭐ The **feasible** showcase is now exercised here too, on the shipped
``tps25810`` library recipe: R1 bridges REF (pin 10) ↔ REF_RTN (pin 9) — the
genuinely edge-adjacent 0.5 mm-pitch WQFN pair the C4 kickoff meant (the "VOUT/PGND"
naming above predates the recipe and never matched it). There the bridge is kept and
SR-851's retired span comparison is **restored**: 3.249 vs 4.325 mm, a 25 % win.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compare_grades, compile_recipes, grade_recipe_compliance,
    load_recipe,
)

# Reuse the real TPS61235PRWLR part (real symbol + RWL0009A footprint) from T2.
from .test_sw_inner_layer import LIB_SYMBOLS, _register, _spec
from tests.conftest import seeded_footprints


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """Restore the RWL0009A catalog entry ``_register()`` seeds once this
    module is done, so it cannot leak into later tests in the same worker
    (#445: it moved the switcher keep-out corpus hash)."""
    with seeded_footprints("RWL0009A"):
        yield


_PIN_MAP = {"VIN": "3", "SW": "2", "VOUT": "9", "PGND": "1", "AGND": "5",
            "FB": "6", "CC": "4", "EN": "7", "INACT": "8"}


def _recipe(*, between: bool) -> dict:
    """A minimal recipe anchoring the VIN decap (C1) — between VIN/PGND or near VIN."""
    comp = {"net_role": "VIN", "role": "decouple", "max_dist_mm": 1.5, "gnd_stitch": True}
    if between:
        comp["between"] = "PGND"
    return {"name": "t5", "part_match": {"value_regex": "TPS6123[56]"},
            "pin_map": _PIN_MAP, "companions": [comp]}


def _circ():
    _register()
    return parse_spec(_spec(), strict=True)


def _bound(between: bool):
    return bind_recipe(_circ(), load_recipe(_recipe(between=between)))[0]


def _build(tmp_path, *, between):
    _register()
    return Path(build_project(
        _spec(), tmp_path, project_name="tps", place_board=True,
        layout_recipes=[_recipe(between=between)], layout_recipes_hard=True,
        extra_lib_symbols=LIB_SYMBOLS)["files"]["pcb"])


def _decline_notes(spec, recipe, *, lib_symbols=None, strict=True) -> list[str]:
    """SR-890 — the placer's declined-bridge notes for ``spec`` under ``recipe``.

    Reads the placer REPORT rather than sniffing coordinates: the decline has to be
    legible to the caller (the ``_resolve_pad_shorts`` contract from SR-850), so the
    tests below assert on the same channel an agent would read."""
    circ = parse_spec(spec, strict=strict)
    comp = compile_recipes(circ, [recipe], hard_anchors=True)
    return list(place_board(circ, constraints=comp.constraints)
                .report.get("between_pins_notes", []))


# --- the FEASIBLE showcase: TPS25810 REF (10) <-> REF_RTN (9) ---------------
# Two genuinely edge-adjacent pins on the WQFN's bottom edge, with the shipped
# library recipe — the fixture SR-890 asks the lever to demonstrably WIN on, and
# where SR-851's retired span comparison is restored.

_TPS25810_DIR = Path(__file__).parent / "datasets/hand_authored_references/tps25810"
_RECIPE_LIB = (Path(__file__).parent.parent
               / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library")


def _t25_spec() -> dict:
    from . import test_tps25810_genuine as t25
    t25._register()
    return json.loads((_TPS25810_DIR / "spec.json").read_text())


def _t25_recipe(*, between: bool) -> dict:
    rec = json.loads((_RECIPE_LIB / "tps25810.json").read_text())
    if not between:                      # the single-pin control
        rec = copy.deepcopy(rec)
        for c in rec.get("companions", []):
            c.pop("between", None)
    return rec


def _t25_build(tmp_path, *, between):
    from . import test_tps25810_genuine as t25
    spec = _t25_spec()
    return Path(build_project(
        spec, tmp_path, project_name="tps25810", place_board=True,
        layout_recipes=[_t25_recipe(between=between)],
        extra_lib_symbols=getattr(t25, "LIB_SYMBOLS", None))["files"]["pcb"])


def _t25_bound():
    return bind_recipe(parse_spec(_t25_spec(), strict=True),
                       load_recipe(_t25_recipe(between=True)))[0]


# --- resolution: schema → binder → compiler --------------------------------


def test_binder_resolves_between_to_second_pin_and_net():
    c1 = next(b for b in _bound(between=True).companions if b.ref == "C1")
    assert c1.ic_pin == "3"                 # VIN pin
    assert c1.between_pin == "1"            # PGND pin (pin_map authoritative)
    assert c1.between_net == "GND"          # PGND role → the merged GND net


def test_no_between_is_single_pin_anchor():
    c1 = next(b for b in _bound(between=False).companions if b.ref == "C1")
    assert c1.between_pin is None and c1.between_net is None


def test_compiler_emits_between_constraint():
    comp = compile_recipes(_circ(), [_recipe(between=True)])
    c = comp.constraints.fixed["C1"]
    assert c.relative_pin == "3" and c.relative_pin2 == "1"
    assert c.face_pad and c.face_pad2 and c.face_pad != c.face_pad2
    # without between → no second pin
    comp2 = compile_recipes(_circ(), [_recipe(between=False)])
    assert comp2.constraints.fixed["C1"].relative_pin2 is None


# --- the gradeable win: bridge span -----------------------------------------


def test_bridge_is_geometrically_unreachable_on_this_package():
    """SR-851 premise guard: on RWL0009A the cap physically CANNOT straddle VIN/PGND.

    Two independent blockers, both measured off the real footprints:

    1. ``L > D`` — C1's pad-to-pad span (1.650 mm) exceeds the pin-1↔pin-3 distance
       (1.270 mm), so no pose lands a pad on each pin.
    2. The pin midpoint lies *inside* U1's courtyard, so a cap centred on it would
       sit on top of the package and must stand off instead.

    This is why the total-span comparison is retired here (see the module
    docstring). If a future change re-targets this module at a part whose two
    functional pins are genuinely edge-adjacent and outside the body — TPS25810
    VOUT/PGND — this test fails, which is the signal to restore
    ``assert cb.bridge_span_mm < cs.bridge_span_mm``.
    """
    from kicad_mcp.authoring.pcb import footprint_geom as geom

    by = {p.ref: p for p in _circ().parts}
    u1, c1 = by["U1"], by["C1"]
    u = geom.pad_world_positions(u1, at=(0.0, 0.0), rot_deg=0.0)
    c = geom.pad_world_positions(c1, at=(0.0, 0.0), rot_deg=0.0)
    D = math.dist(u["1"], u["3"])          # PGND ↔ VIN
    L = math.dist(c["1"], c["2"])          # the cap's own pads
    assert L > D, (f"the cap now fits between the pins (L={L:.3f} D={D:.3f}) — the "
                   f"span comparison is reachable again; restore it")
    uhw, uhh = geom.courtyard_half_extents(u1, clearance_mm=0.0)
    mid = ((u["1"][0] + u["3"][0]) / 2.0, (u["1"][1] + u["3"][1]) / 2.0)
    assert abs(mid[0]) <= uhw and abs(mid[1]) <= uhh, (
        "the VIN/PGND midpoint is no longer under the package — the cap can "
        "straddle the pins; restore the span comparison")


def test_infeasible_bridge_is_declined_and_reported():
    """SR-890 — the placer DECLINES the bridge it cannot straddle, out loud.

    The decline is asserted on the report channel an agent actually reads
    (``report["between_pins_notes"]``), not inferred from coordinates: a silent
    trade is the defect SR-850 named, so "it quietly did the other thing" must not
    pass this test. The note has to name the companion, the pin pair, and the
    measured loss, because that is what makes the decline reviewable.

    The single-pin control is the sabotage check in the other direction: with no
    ``between`` in the recipe there is no bridge to decline, so an
    unconditionally-firing predicate (or one that reports on every anchor) reds
    here."""
    _register()
    notes = _decline_notes(_spec(), _recipe(between=True))
    assert len(notes) == 1, f"expected exactly one declined bridge, got {notes}"
    note = notes[0]
    assert "DECLINED between_pins for C1" in note
    assert "pins 3/1" in note                    # VIN / PGND, the requested pair
    assert "L=1.650 mm > D=1.270 mm" in note     # the geometric blocker, measured
    assert "single-pin anchor" in note           # ... and where it fell back to
    assert _decline_notes(_spec(), _recipe(between=False)) == []


def test_declined_bridge_falls_back_to_the_single_pin_anchor(tmp_path):
    """SR-890 — the fallback is the *existing* single-pin path, not a third pose.

    The strongest statement of that: with the bridge declined, the ``between``
    build is byte-identical to the ``between``-free build. (Before SR-890 they
    differed — that difference was the +124 % loop area.)

    Also pins the second half of the reporting contract: the full build path
    (where nobody reads the placer report) still surfaces the decline as a
    ``UserWarning``, the way the pad-short guard surfaces an unresolvable short."""
    with pytest.warns(UserWarning, match="DECLINED between_pins for C1"):
        b = _build(tmp_path / "b", between=True)
    s = _build(tmp_path / "s", between=False)
    assert b.read_text() == s.read_text()


def test_declined_bridge_no_longer_regresses_any_loop_metric(tmp_path):
    """SR-890 definition-of-done 2, measured on this fixture: with the decline in
    place ``between_pins`` is no worse than the single-pin anchor on **any** loop
    quantity the grader computes.

    The pre-SR-890 numbers this replaces (module docstring): span 5.658 vs 5.121,
    loop area 2.386 vs 1.063 (+124 %), mounting inductance 2.828 vs 1.715 (+65 %).
    Absolute floors pin the *achieved* values so a future drift in either build
    still reds rather than silently re-tying."""
    bound = _bound(between=True)
    circ = _circ()
    g_between = grade_recipe_compliance(_build(tmp_path / "b", between=True), bound, circ)
    g_single = grade_recipe_compliance(_build(tmp_path / "s", between=False), bound, circ)
    cb = next(c for c in g_between.companions if c.ref == "C1")
    cs = next(c for c in g_single.companions if c.ref == "C1")
    for field in ("bridge_span_mm", "loop_area_mm2", "loop_perimeter_mm",
                  "mounting_loop_nh", "pin_to_cap_mm", "second_pad_to_pin_mm"):
        vb, vs = getattr(cb, field), getattr(cs, field)
        assert vb is not None and vs is not None, field
        assert vb <= vs + 1e-6, f"{field} regressed under between_pins: {vb} > {vs}"
    assert cb.loop_area_mm2 <= 1.2       # was 2.386 with the forced bridge
    # SR-1351 re-recorded 1.9 -> 2.3. This fixture emits NO vias and NO zones, so
    # the cap->return distance used to be the 0.5 mm `_DEFAULT_CAP_TO_VIA_MM`
    # assumption and is now MEASURED as the on-layer run back to the IC's ground
    # pad: 3.6208 mm, lifting the achieved loop 1.79 -> 2.1507 nH. Nothing about
    # the placement moved -- both arms are identical to four decimals, which is
    # what the vb <= vs loop above asserts. Corroboration that the new term is
    # the right one: 3.6208 mm is exactly this companion's independently
    # computed `second_pad_to_pin_mm`, i.e. the cap's ground pad really is
    # bridging to the IC ground pin the model routes it to.
    assert cb.mounting_loop_nh <= 2.3    # measured 2.1507 (was 2.828 pre-SR-890)
    assert not compare_grades(g_between, g_single).bridge_improved


def test_between_pins_beats_free_placement(tmp_path):
    """Against the unconstrained build, the bridge collapses from the board-spanning
    free placement to a few mm.

    Still holds after SR-890: on this fixture the bridge is declined, so what beats
    free placement here is the single-pin fallback — the point being that a
    declined lever leaves the anchor working, not unplaced."""
    bound = _bound(between=True)
    circ = _circ()
    g_between = grade_recipe_compliance(_build(tmp_path / "b", between=True), bound, circ)
    g_free = grade_recipe_compliance(
        # SR-1349: the control is the SHIPPED default — this used to pin
        # `infer_decouples=False`, the pre-SR-1230 cascade, a board no user receives.
        # The bridge span is a pure placement distance (pin→pad + pad2→pin2), so it
        # is unaffected by the return-path fallback that distorted the loop sums.
        Path(build_project(_spec(), tmp_path / "free", project_name="tps",
                           place_board=True,
                           extra_lib_symbols=LIB_SYMBOLS)["files"]["pcb"]),
        bound, circ)
    cmp = compare_grades(g_between, g_free)
    assert cmp.bridge_improved
    # SR-1349 — measured against the SHIPPED control (inferred decoupling ON), the
    # anchored placement's bridge span is 5.1208 vs 7.0291 mm: **27 % shorter, not
    # the "≥2× shorter" this asserted against the retired `infer_decouples=False`
    # cascade.** The anchor still wins, but most of the old margin was the control
    # being bad, not the anchor being good — SR-1230's netlist-inferred snapping
    # recovers most of it with no part-specific knowledge. Whether the anchor still
    # earns its complexity at 27 % is a product question, filed separately; this
    # gate's job is only to prove a DECLINED lever still leaves the anchor working.
    assert cmp.bridge_span_mm[0] < 0.80 * cmp.bridge_span_mm[1], cmp.to_dict()


# --- the FEASIBLE case: the lever still bridges, and still wins --------------


def test_feasible_bridge_is_taken_not_declined():
    """SR-890 sabotage check, positive direction: the predicate must NOT fire where
    the bridge earns its keep.

    tps25810 R1 trips **both** of SR-890's sketched geometric blockers — its 0402
    pads are L = 1.060 mm apart across a D = 0.500 mm pin pair, and the REF/REF_RTN
    midpoint is inside U1's courtyard — so a geometry-only predicate would decline
    it. It is kept, because the measurement that gates the decline says the bridge
    wins here. If this reds, the predicate has over-declined and the lever is dead
    on its own showcase."""
    assert _decline_notes(_t25_spec(), _t25_recipe(between=True)) == []


def test_between_pins_beats_single_pin_on_bridge_span_tps25810(tmp_path):
    """SR-851's retired span comparison, RESTORED on the fixture it always wanted
    (SR-890 definition-of-done 4).

    TPS25810 REF (pin 10) ↔ REF_RTN (pin 9) are adjacent on the WQFN's bottom edge
    — the datasheet asks for the routing between them to be as short as possible —
    so here the bridge does what the lever promises: R1 lands balanced on the pair
    (1.624/1.624 mm) instead of one pin with its far pad pointing away
    (1.590/2.735 mm). Measured 3.249 vs 4.325 mm, a 25 % win."""
    circ = parse_spec(_t25_spec(), strict=True)
    bound = _t25_bound()
    g_between = grade_recipe_compliance(_t25_build(tmp_path / "b", between=True),
                                        bound, circ)
    g_single = grade_recipe_compliance(_t25_build(tmp_path / "s", between=False),
                                       bound, circ)
    cb = next(c for c in g_between.companions if c.ref == "R1")
    cs = next(c for c in g_single.companions if c.ref == "R1")
    assert cb.second_pad_to_pin_mm < cs.second_pad_to_pin_mm
    assert cb.bridge_span_mm < cs.bridge_span_mm          # the restored claim
    assert compare_grades(g_between, g_single).bridge_improved
    # absolute floors on the achieved bridge, so drift reds rather than re-ties
    assert cb.bridge_span_mm <= 3.6
    assert max(cb.pin_to_cap_mm, cb.second_pad_to_pin_mm) <= 2.0


# --- default-off byte-identical ---------------------------------------------


def test_between_default_off_byte_identical(tmp_path):
    """A recipe without ``between`` builds exactly as before the T5 lever.

    ⚠ SR-890 re-sited the second half. It used to assert the ``between`` build
    *differs* on tps61235 — but that bridge is now declined as infeasible, so the
    two builds are identical there and the assertion would have asserted nothing
    (it would have passed for the wrong reason had it been flipped, and reds as
    written). The "the lever actually changes the board" claim moves to tps25810,
    where the bridge is feasible and taken."""
    a = _build(tmp_path / "a", between=False)
    b = _build(tmp_path / "b", between=False)
    assert a.read_text() == b.read_text()
    # ... and on a fixture where the bridge IS feasible, the lever moves the part
    assert (_t25_build(tmp_path / "t25b", between=True).read_text()
            != _t25_build(tmp_path / "t25s", between=False).read_text())


# --- _orient_between geometry ------------------------------------------------


def test_orient_between_aligns_pad_axis_with_pin_axis():
    """The rotation aligns the cap's face_pad→face_pad2 axis with the pin pair, in
    KiCad's y-down frame (so each pad lands toward its pin, not y-mirrored)."""
    from kicad_mcp.authoring.pcb import footprint_geom as geom
    from kicad_mcp.authoring.pcb.board_placer import _orient_between

    circ = _circ()
    c1 = next(p for p in circ.parts if p.ref == "C1")
    # pins on a vertical edge: p1 above p2 (world) → axis points down
    p1, p2 = (10.0, 0.0), (10.0, 4.0)
    rot = _orient_between(c1, "1", "2", p1, p2)
    world = geom.pad_world_positions(c1, at=(0.0, 0.0), rot_deg=rot)
    # pad 1 (face_pad) sits on the p1 side, pad 2 on the p2 side of the axis
    assert world["2"][1] > world["1"][1]            # pad2 below pad1, matching p2/p1
