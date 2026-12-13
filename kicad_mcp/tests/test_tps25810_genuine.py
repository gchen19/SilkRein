"""Phase 17 session 7 — TPS25810 USB-C power switch on the GENUINE part.

The ``tps25810`` recipe (topology + levers) was proven on a SYNTHETIC ``WQFN-20``
stand-in (``test_tps25810_recipe``). This grades it on the **genuine
TPS25810RVCR** — the real ``RVC0020A`` 20-pin + thermal-pad land pattern (the
UltraLibrarian / solar_charger U-part footprint) AND the real ``TPS25810RVCR``
symbol — end-to-end through the production ``build_project`` / datasheet-recipe
path, so the pinmap is exercised against real geometry, not a stand-in.

A power **switch** (internal IN1→OUT), so there is no inductor / no SW node: the
critical loop is the **input bypass cap** (IN1↔GND), not a switch loop (§10.1
"minimize the loop area formed by the bypass-capacitor connection, the IN1 pin,
and the GND pin").

Three slices:

* **A1 — genuine-part validation.** The real symbol + footprint bind the recipe
  with zero unresolved roles (no pin mis-transcription) and emit a DRC
  error-clean board. (3 ``power_pin_not_driven`` ERC errors are expected — the
  real ``power_in`` IN1/IN2/OUT pins fed by a minimal hot-loop sub-circuit with
  no on-sheet supply/PWR_FLAG; the PCB grades are route-free + parity-off.)

* **A2 — ⭐ the headline T5b between-pins on REAL adjacent pins.** The 100-kΩ
  current-set resistor bridges **REF (10) ↔ REF_RTN (9)** — genuinely adjacent
  bottom-edge pins 0.5 mm apart (``test_tps25810_real_footprint`` pins that). The
  between-pins anchor straddles the pair (correctly oriented, body parallel to
  the edge) so its bare commutation span is short; the single-pin anchor leaves
  the second pad pointing away, and free placement scatters the resistor across
  the board. Graded by ``bridge_span_mm``: **between < single-pin < free**.

* **A3 — input-bypass hot loop.** The bulk + decouple input caps anchored near
  IN1 lower the Σ mounting-loop inductance vs the unconstrained build
  (``compare_grades.beats_baseline``).

⚠ **Honest geometry note.** On a ~3 mm package the between-pins resistor cannot
sit at the 0.5 mm pin pitch: it must clear the IC courtyard (which extends past
the pin row) + a routing gap + its own body, so the achieved bridge span is
~3 mm, not the pin pitch. That is still ~2× shorter than the single-pin anchor
and ~7× shorter than free placement — the lever's win is real, just bounded by
courtyard clearance, not the optimistic pin-pitch ideal.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compare_grades, compile_recipes, grade_recipe_compliance,
    library_recipe,
)
from kicad_mcp.authoring.recipes.schema import Companion, LayoutRecipe
from kicad_mcp.cli import KiCadCli
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_DATASET = Path(__file__).parent / "datasets" / "phase17_tps25810"
_FP_FILE = _DATASET / "footprints.pretty" / "RVC0020A.kicad_mod"
_SYM_FILE = _DATASET / "TPS25810RVCR.kicad_sym"   # vendored UltraLibrarian export
_FP = "RVC0020A"
_LIB_ID = "TPS25810RVCR:TPS25810RVCR"


def _extract_symbol_block(text: str, name: str) -> str:
    """Indent-agnostic, paren-balanced extract of ``(symbol "<name>" …)`` — the
    UltraLibrarian export is 2-space-indented, so the tab-keyed stock extractor
    misses it (mirrors ``test_sw_inner_layer``)."""
    start = text.find(f'(symbol "{name}"')
    assert start != -1, f"{name!r} not found in symbol lib"
    depth, i, in_str, esc = 0, start, False, False
    while i < len(text):
        ch = text[i]
        if esc:
            esc = False
        elif ch == "\\" and in_str:
            esc = True
        elif ch == '"':
            in_str = not in_str
        elif not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
        i += 1
    raise AssertionError("unbalanced symbol block")


def _load_real_symbol() -> dict[str, str]:
    block = _extract_symbol_block(_SYM_FILE.read_text(), "TPS25810RVCR")
    block = re.sub(r'\(symbol\s+"TPS25810RVCR"',
                   f'(symbol "{_LIB_ID}"', block, count=1)
    return {_LIB_ID: block}


LIB_SYMBOLS = _load_real_symbol()


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: restore FOOTPRINT_CATALOG/DEFAULT_SYMBOL_FOR_FOOTPRINT[_FP] to
    whatever this process had before this module's tests ran, once they're
    done — this module's own ``_register()`` has no teardown of its own."""
    with seeded_footprints(_FP):
        yield


def _register():
    """Register the real RVC0020A land pattern in the emitter catalog (idempotent).
    Seeds a generic default symbol so the global FOOTPRINT_CATALOG invariant holds;
    every spec here sets the explicit real symbol, so the default is never emitted."""
    if _FP in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FP_FILE))
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG[_FP] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(
        _FP, "Connector_Generic:Conn_01x21")


def _spec() -> dict:
    """The genuine TPS25810 USB-C switch sub-circuit (real symbol + RVC0020A).
    Pins by datasheet: FAULT=1 IN1=2,3 IN2=4 AUX=5 EN=6 CHG=7 CHG_HI=8 REF_RTN=9
    REF=10 CC1=11 GND=12 CC2=13 OUT=14,15 DEBUG=16 AUDIO=17 POL=18 UFP=19 LD_DET=20
    PAD=21 (thermal, GND). 2-layer: a switch needs no inner-plane PDN."""
    return {
        "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
        "parts": [
            {"ref": "U1", "value": "TPS25810RVC", "footprint": _FP, "symbol": _LIB_ID},
            {"ref": "C1", "value": "120uF", "footprint": "1206"},   # IN1 bulk
            {"ref": "C2", "value": "10uF", "footprint": "0805"},    # IN1 decouple
            {"ref": "C3", "value": "10uF", "footprint": "0805"},    # OUT
            {"ref": "R1", "value": "100k", "footprint": "0402"},    # REF current-set
            {"ref": "R2", "value": "100k", "footprint": "0402"},    # FAULT pull-up
        ],
        "nets": [
            {"name": "IN1", "nodes": [["U1", "2"], ["U1", "3"], ["C1", "1"], ["C2", "1"]]},
            {"name": "OUT", "nodes": [["U1", "14"], ["U1", "15"], ["C3", "1"]]},
            {"name": "REF", "nodes": [["U1", "10"], ["R1", "1"]]},
            {"name": "REF_RTN", "nodes": [["U1", "9"], ["R1", "2"]]},
            {"name": "FAULT", "nodes": [["U1", "1"], ["R2", "1"]]},
            {"name": "VPU", "nodes": [["U1", "5"], ["R2", "2"]]},   # pull-up to AUX
            {"name": "GND", "nodes": [["U1", "12"], ["U1", "21"],
                                      ["C1", "2"], ["C2", "2"], ["C3", "2"]]},
        ],
    }


def _bound():
    return bind_recipe(parse_spec(_spec(), strict=True), library_recipe("tps25810"))[0]


def _build(tmp_path, recipe="tps25810") -> Path:
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="t", place_board=True,
                        layout_recipes=[recipe], extra_lib_symbols=LIB_SYMBOLS)
    return Path(res["files"]["pcb"])


def _build_free(tmp_path) -> Path:
    _register()
    res = build_project(_spec(), tmp_path / "free", project_name="t",
                        place_board=True, extra_lib_symbols=LIB_SYMBOLS)
    return Path(res["files"]["pcb"])


def _d1_recipe() -> dict:
    """The bundled recipe with the shipped intent stripped — the D1/side_hint
    baseline. tps25810.json now ships ``intent_ref`` + ``intent_gap_mm`` (the
    routability-tuned datasheet-faithful placement); the D2 between-pins / T1
    pin-local FEATURE tests below need the pre-intent placement, because intent
    overrides those anchors with offset anchors (the same opt-out the tps61235
    wiring used)."""
    import json
    p = (Path(__file__).parent.parent
         / ("../packages/silkroute-layout/src/"
            "silkroute/layout/authoring/recipes/library/tps25810.json"))
    rec = json.loads(p.read_text())
    for k in ("intent_ref", "gold_ref", "intent_gap_mm"):
        rec.pop(k, None)
    return rec


def _single_pin_recipe() -> LayoutRecipe:
    """Same recipe, but the REF current-set resistor anchored to ONE pin (drop
    ``between``) — the fair single-pin baseline for the bridge-span comparison."""
    rec = library_recipe("tps25810")
    companions = [
        Companion(net_role=c.net_role, role=c.role, side=c.side,
                  max_dist_mm=c.max_dist_mm, order=c.order, gnd_stitch=c.gnd_stitch,
                  between=(None if c.net_role == "REF" else c.between))
        for c in rec.companions]
    return LayoutRecipe(
        part_match=rec.part_match, name="tps25810-single-pin", pin_map=rec.pin_map,
        companions=companions, hot_loop=rec.hot_loop, wide_nets=rec.wide_nets,
        keepout=rec.keepout, pours=rec.pours)


# --- A1: genuine-part validation -------------------------------------------


def test_real_part_binds_recipe():
    """The genuine TPS25810RVCR (real symbol + RVC0020A) binds the tps25810 recipe
    with zero unresolved roles — no pin mis-transcription on the real footprint."""
    _register()
    bound = _bound()
    assert bound.ic_ref == "U1" and "TPS25810" in bound.ic_value
    assert not bound.unresolved, [(u.role, u.reason) for u in bound.unresolved]
    assert not bound.warnings, bound.warnings
    assert bound.hot_loop_nets == ["IN1", "GND"]   # the input bypass loop


def test_genuine_build_drc_clean(tmp_path):
    """The real-part board (real RVC0020A land pattern) is DRC error-clean — the
    ~0.3 mm pad gaps of the 0.5 mm-pitch package are handled by the build's rules."""
    pcb = _build(tmp_path)
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


def test_genuine_erc_only_expected_power_pin_warnings(tmp_path):
    """The minimal sub-circuit's only ERC errors are the expected
    ``power_pin_not_driven`` on the real ``power_in`` IN-rail/OUT pins (no on-sheet
    supply/PWR_FLAG) — not a wiring regression."""
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="t", place_board=True,
                        layout_recipes=["tps25810"], extra_lib_symbols=LIB_SYMBOLS)
    erc = KiCadCli().erc(Path(res["files"]["sch"]), report_path=tmp_path / "erc.json")
    viol = [v for s in erc.report.get("sheets", []) for v in s.get("violations", [])]
    errors = [v for v in viol if v.get("severity") == "error"]
    assert {v.get("type") for v in errors} <= {"power_pin_not_driven"}, errors


# --- A2: ⭐ T5b between-pins on the real adjacent REF/REF_RTN pins -----------


def test_between_pins_anchor_straddles_real_adjacent_pins():
    """The REF resistor is anchored BETWEEN REF (10) and REF_RTN (9) — the binder
    resolves the second pin from the authoritative pin_map (REF_RTN→9)."""
    _register()
    r1 = next(c for c in _bound().companions if c.ref == "R1")
    assert r1.ic_pin == "10" and r1.between_pin == "9" and r1.between_net == "REF_RTN"
    comp = compile_recipes(parse_spec(_spec(), strict=True), ["tps25810"])
    assert "R1" in comp.anchored_refs


def test_between_pins_beats_single_pin_and_free(tmp_path):
    """THE A2 acceptance: on the genuine RVC0020A the between-pins anchor's bridge
    span (REF pad→pin + REF_RTN pad→pin) is monotonically shorter than the
    single-pin anchor and far shorter than free placement."""
    _register()
    bound = _bound()
    circ = parse_spec(_spec(), strict=True)
    between = grade_recipe_compliance(_build(tmp_path / "b", _d1_recipe()), bound, circ)
    single = grade_recipe_compliance(
        _build(tmp_path / "s", _single_pin_recipe()), bound, circ)
    free = grade_recipe_compliance(_build_free(tmp_path), bound, circ)

    assert between.bridge_span_mm is not None
    assert single.bridge_span_mm is not None and free.bridge_span_mm is not None
    # monotone: between < single-pin < free
    assert between.bridge_span_mm < single.bridge_span_mm < free.bridge_span_mm, (
        between.bridge_span_mm, single.bridge_span_mm, free.bridge_span_mm)
    # the headline gate: the between-pins anchor strictly shrinks the bare
    # commutation span vs free placement (≥2× shorter; ~7× here).
    cmp = compare_grades(between, free)
    assert cmp.bridge_improved, cmp.to_dict()
    assert between.bridge_span_mm < free.bridge_span_mm / 2.0


# --- A3: input-bypass hot loop ---------------------------------------------
#
# SR-1310 — the two hot-loop floors below are ABSOLUTE on the recipe arm, not a
# percentage against the un-annotated baseline. Recorded from a clean
# `origin/main` build and byte-stable across the whole SR-1230 bisect range
# (`0a3c879e` .. `50120170` and after): 70.3481 nH / 8.1937 mm2. 5 % headroom
# each, so ordinary numeric jitter passes and a loosened cluster does not.
#
# SR-1796 — the inductance floor is on the PLACEMENT half of the loop
# (``hot_loop_placement_inductance_nh``, SR-1347), not the measured sum. The 70.3481
# above was measured to the nearest via of the recipe's GND stitch grid, and on
# this 2-layer board (GND poured on B.Cu only) that grid was 17 vias joining one
# fill to nothing — 17 ``via_dangling`` after refill. SR-1796 stops emitting it, so
# the measured return falls back from ``via`` to ``on_layer`` (the run to the IC's
# own ground pad) and the sum reads 103.9403 nH on a board whose every footprint
# is byte-identical. The cluster did not loosen; the return it was credited with
# was never connected. The placement figure is the same on both sides of SR-1796
# (37.5642 nH) and is the thing this gate exists to hold. 5 % headroom.
#
# SR-1902 — and the MEASURED sum is held too, so the gate cannot pass without a
# return path. The recipe's ``gnd_stitch`` on this single-pour board is now
# realised as a return via on each companion's ground pad (``return_vias=None``,
# the automatic default), so the input caps C1 and C2 each close their loop
# through a via in their own GND pad down to the B.Cu pour: return source
# ``via`` for 2 of 2 hot-loop companions, cap→via 0.0 mm, Σ = 31.1554 nH. That
# is the figure recorded below, with 5 % headroom — measured against the board
# ``build_project(layout_recipes=["tps25810"])`` actually ships, NOT against a
# stitch grid (70.3481, the dangling one) or the bare on-layer run (103.9403,
# what the same board reads with ``return_vias=False``).
#: Ceiling on the RECIPE board's Σ input-bypass mounting-loop inductance under
#: the common idealised return (the part of the loop placement owns).
_RECIPE_HOT_LOOP_PLACEMENT_NH_MAX = 39.45
#: Ceiling on the RECIPE board's MEASURED Σ input-bypass mounting-loop
#: inductance: pin→cap run plus the cap→return-via run to the shipped per-cap
#: return vias (31.1554 nH recorded, 5 % headroom).
_RECIPE_HOT_LOOP_NH_MAX = 32.72
#: Ceiling on the RECIPE board's enclosed input commutation-loop area.
_RECIPE_HOT_LOOP_AREA_MM2_MAX = 8.61


def test_input_hot_loop_beats_baseline(tmp_path):
    """A3: the IN1 bulk + decouple caps anchored near the IN1 pin lower the Σ
    mounting-loop inductance of the input bypass loop vs the unconstrained
    build, and the recipe board's own loop inductance stays under its recorded
    ceiling (SR-1310 — an absolute floor on the recipe arm, not a percentage
    against a baseline that improves on its own)."""
    _register()
    bound = _bound()
    circ = parse_spec(_spec(), strict=True)
    recipe = grade_recipe_compliance(_build(tmp_path / "r"), bound, circ)
    baseline = grade_recipe_compliance(_build_free(tmp_path), bound, circ)
    assert recipe.hot_loop_inductance_nh > 0 and baseline.hot_loop_inductance_nh > 0
    cmp = compare_grades(recipe, baseline)
    assert cmp.inductance_improved, cmp.to_dict()
    assert cmp.beats_baseline, cmp.to_dict()
    # Session-8 T1a/T1b/T1d: the pin-local edge-normal anchor hugs the input caps
    # to the IN1 pin, so the loop inductance drops materially. That is what this
    # gate exists to lock — "a placement regression that loosens the cluster is
    # caught" — and it is a property of the RECIPE arm.
    #
    # ⚠ SR-1310: it used to be spelled `inductance_reduction_pct >= 18.0`, a
    # percentage against the un-annotated baseline, and that is the wrong
    # instrument. Bisected to `50120170` (SR-1230, PR SR-1266), both arms measured
    # either side:
    #
    #   0a3c879e   RECIPE 70.3481 nH   BASELINE 120.5454   ->  41.6 %  PASS
    #   50120170   RECIPE 70.3481 nH   BASELINE  73.0172   ->   3.7 %  FAIL
    #
    # The recipe arm is BYTE-IDENTICAL across the mover. SR-1230 taught an
    # un-annotated spec to snap its bypass caps instead of packing a grid, which
    # improved the BASELINE by 39 %. Nothing about the recipe's placement
    # changed; the comparator did. Any gate of the form "recipe beats an
    # un-annotated baseline by >= X %" collapses the next time the generic
    # placer gets better — it measures the gap, not the cluster.
    #
    # So the floor is now ABSOLUTE on the recipe arm, which is what "the cluster
    # did not loosen" actually means, and cannot be moved by an unrelated
    # improvement to the baseline. Recorded 70.3481 nH; 5 % headroom.
    # The DIRECTION vs the baseline is still asserted above.
    # SR-1796: held on the placement half of the loop — see the constant's note.
    assert (recipe.hot_loop_placement_inductance_nh
            <= _RECIPE_HOT_LOOP_PLACEMENT_NH_MAX), recipe.summary()
    # SR-1902: ... and on the measured sum, which only reads this low when every
    # hot-loop cap has a real return via. Assert the return path itself first,
    # so a board that lost its vias fails on the cause, not on a number.
    assert recipe.hot_loop_return_provenance == "via", recipe.summary()
    assert (recipe.hot_loop_return_measured
            == recipe.hot_loop_return_total == 2), recipe.summary()
    assert recipe.hot_loop_inductance_nh <= _RECIPE_HOT_LOOP_NH_MAX, recipe.summary()


def test_input_hot_loop_area_beats_baseline(tmp_path):
    """Session-9 T2b: the *enclosed* commutation-loop area (IN1 pin → input cap →
    cap GND → IC GND pin, §10.1) — the deeper, orientation-aware anti-Goodhart
    metric, since the 1-D mounting-loop *sum* can shrink while the enclosed loop
    stays large or ill-formed.

    Two things are asserted, and SR-1310 separated them deliberately: an ABSOLUTE
    ceiling on the recipe board's own loop area, and — pinned, not hidden — the
    fact that the generic inferred-decoupling baseline currently beats it
    (SR-1319)."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    recipe = grade_recipe_compliance(_build(tmp_path / "r"), bound, circ)
    baseline = grade_recipe_compliance(_build_free(tmp_path), bound, circ)
    assert recipe.hot_loop_area_mm2 > 0 and baseline.hot_loop_area_mm2 > 0
    cmp = compare_grades(recipe, baseline, require_loop_area=True)
    # The absolute guard: the recipe's own enclosed loop must stay tight. Same
    # SR-1310 reasoning as the inductance gate above — an area *percentage* against
    # the un-annotated baseline measures the gap, not the loop, and SR-1230 moved
    # the baseline 76 % (30.4312 -> 7.2312 mm2) without touching the recipe arm.
    # Recorded 8.1937 mm2; 5 % headroom.
    assert cmp.hot_loop_area_mm2[0] <= _RECIPE_HOT_LOOP_AREA_MM2_MAX, cmp.to_dict()

    # ⚠ SR-1319, MEASURED and resolved — correcting what this test used to say.
    #
    # It previously pinned `not cmp.loop_area_improved` and read that as "the
    # generic snapper packs a tighter input loop than the hand-written recipe".
    # The premise was wrong. Enclosed AREA alone is a degenerate compactness
    # measure: it is not monotone in distance, so a cap placed far away and
    # near-collinear with the IC's power and ground pins encloses a long thin
    # SLIVER whose area is small. Perimeter tells the two apart, and on this
    # board it does:
    #
    #     area       recipe  8.1937   generic  7.2313    <- generic "wins"
    #     perimeter  recipe 24.0068   generic 27.1849    <- and is LONGER
    #
    # Every placement-controlled term says the recipe is better:
    #
    #     bridge span            3.2486 mm  vs  24.927 mm
    #     placement inductance  37.5642 nH  vs  73.0172 nH   (common return)
    #     companions in budget       2 / 5  vs     0 / 5
    #     pours present                  1  vs         0
    #
    # So the recipe does NOT over-constrain the cluster; the gate was missing a
    # second dimension, which is what SR-1319 itself proposed. `compare_grades`
    # now reports perimeter and `loop_compact` (smaller area AND no worse
    # perimeter), and `require_loop_area` gates on compactness so a sliver can
    # no longer pass.
    assert cmp.hot_loop_perimeter_mm[0] < cmp.hot_loop_perimeter_mm[1], cmp.to_dict()
    assert not cmp.loop_compact, (
        "the generic build is now genuinely more compact than the recipe — "
        "area AND perimeter both better. That is a real finding, not a sliver: "
        "re-open the SR-1319 question. " + str(cmp.to_dict()))


def test_pin_local_anchor_improves_proximity(tmp_path):
    """Session-8 T1a/T1b: the recipe board's companions land *closer* to their
    pins than the unconstrained build, and the proximity report (T2a) is wired —
    at least one companion now meets its datasheet budget (the old whole-courtyard
    radial met none). The 1.0 mm REF / tight budgets are bounded by the ~3 mm
    package courtyard, so this asserts the *direction*, not ≥80 %."""
    _register()
    bound = _bound()
    circ = parse_spec(_spec(), strict=True)
    recipe = grade_recipe_compliance(_build(tmp_path / "r", _d1_recipe()), bound, circ)
    baseline = grade_recipe_compliance(_build_free(tmp_path), bound, circ)
    assert recipe.companions_within_budget > baseline.companions_within_budget
    cmp = compare_grades(recipe, baseline)
    # the proximity fraction + bar are reported on the comparison (T2a surface).
    assert 0.0 <= cmp.proximity_fraction <= 1.0
    assert "meets_datasheet_proximity" in cmp.to_dict()
    # per-companion: every anchored cap with a budget is closer than its
    # unconstrained twin (or already tight) — the pin-local pull, measured.
    base_by = {(c.ref, c.net): c for c in baseline.companions}
    for c in recipe.companions:
        if c.pin_to_cap_mm is None or c.max_dist_mm is None:
            continue
        b = base_by.get((c.ref, c.net))
        if b and b.pin_to_cap_mm is not None:
            assert c.pin_to_cap_mm <= b.pin_to_cap_mm + 1e-6, (c.ref, c.pin_to_cap_mm)


def test_floor_aware_proximity_recognizes_subfloor_ref_resistor(tmp_path):
    """Tier B (session-9): the REF current-set resistor's 1.0 mm budget is below the
    0402's package floor on the ~3 mm RVC0020A, and the placer lands it at that
    floor → it is floor-limited (sub-floor budget the placer reached), lifting the
    floor-aware count above the raw within-budget count without hiding any cap the
    placer leaves loose."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    g = grade_recipe_compliance(_build(tmp_path / "r", _d1_recipe()), bound, circ)
    assert g.companions_within_budget_or_floor > g.companions_within_budget
    r1 = next(c for c in g.companions if c.ref == "R1")
    assert r1.proximity_floor_mm is not None and r1.proximity_floor_mm > r1.max_dist_mm
    assert r1.floor_limited is True and r1.within_budget_or_floor is True


def test_cap_ordering_input_bulk_farther(tmp_path):
    """T2c (§10.1): on IN1 the 120 µF bulk (C1) sits FARTHER from the IN1 pin than
    the 10 µF decoupler (C2) — the input bulk+decouple ordering, graded by value."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    g = grade_recipe_compliance(_build(tmp_path / "r"), bound, circ)
    assert g.cap_orderings_total >= 1
    assert g.cap_orderings_respected == g.cap_orderings_total
    in1 = next(o for o in g.cap_orderings if o.net == "IN1")
    assert in1.inner_ref == "C2" and in1.outer_ref == "C1"   # 10 µF inner, 120 µF outer
    assert in1.ordered_ok and in1.outer_mm > in1.inner_mm


# --- S2: the datasheet top layer (BQ Fig-11-2 pattern), generalized ---------


def test_local_power_pours_datasheet_top_layer(tmp_path):
    """Phase 19 S2 — the BQ Fig-11-2 top-layer move generalized to this part: a
    top F.Cu GND flood with a LOCAL power island carved out for each power
    cap+pin cluster (OUT, IN1). The recipe declares ``local_power_pours``; the
    binder resolves the roles to nets; ``local_power_pour_specs`` emits one tight
    F.Cu island per net at priority above the flood (so the flood voids around
    it). No FR route — this 2-layer switch realizes its rails as pours/islands
    (like ``test_genuine_build_drc_clean``); the bar is each island forms ONE
    connected F.Cu zone, DRC-error clean, no fragmentation."""
    import re

    from kicad_mcp.authoring.recipes.hot_loop import local_power_pour_specs
    from kicad_mcp.autorouter.fixed_wiring import stamp_zone_pours_file

    _register()
    circ = parse_spec(_spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps25810"))[0]
    # the recipe's local_power_pours roles resolve to the two power rails
    assert set(bound.local_power_pour_nets) == {"OUT", "IN1"}, \
        bound.local_power_pour_nets

    pcb = _build(tmp_path)
    gm = re.search(r'\(gr_rect\s*\(start ([-\d.]+) ([-\d.]+)\)'
                   r'\s*\(end ([-\d.]+) ([-\d.]+)\)', pcb.read_text())
    bx0, by0, bx1, by1 = (float(gm.group(i)) for i in range(1, 5))
    power_nets = list(bound.local_power_pour_nets)
    pours = [
        {"net": "GND", "layer": "F.Cu", "island_removal_mode": 0, "priority": 0,
         "outline": [(bx0 + 0.3, by0 + 0.3), (bx1 - 0.3, by0 + 0.3),
                     (bx1 - 0.3, by1 - 0.3), (bx0 + 0.3, by1 - 0.3)]},
    ] + local_power_pour_specs(circ, pcb, power_nets)
    assert {p["net"] for p in pours} >= {"OUT", "IN1"}, \
        f"local power pours not generated: {[p['net'] for p in pours]}"

    cli = KiCadCli()
    stamp_zone_pours_file(pcb, pours)
    cli.refill_zones(pcb)
    rep = cli.drc(pcb, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    descs = [it.get("description", "") for u in rep.get("unconnected_items", []) or []
             for it in u.get("items", [])]
    for net in ("OUT", "IN1"):
        assert not any(f"Zone [{net}]" in d for d in descs), \
            f"{net} local pour fragmented: {descs}"
    assert [v for v in rep.get("violations", [])
            if v.get("severity") == "error"] == []
    # both power islands are present, connected, on F.Cu
    zone_nets = set()
    for blk in pcb.read_text().split("(zone")[1:]:
        if '(layer "F.Cu")' in blk[:200]:
            m = re.search(r'\(net(?:_name)? "([^"]+)"', blk[:200])
            if m:
                zone_nets.add(m.group(1))
    assert {"OUT", "IN1"} <= zone_nets, zone_nets


# --- SR-1796 / SR-1902: the recipe's gnd_stitch on a single-pour board -----------

def _via_dangling_and_errors(pcb: Path, tmp_path: Path) -> tuple[int, list]:
    cli = KiCadCli()
    cli.refill_zones(pcb)
    drc = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    vs = drc.report.get("violations", [])
    return (sum(1 for v in vs if v["type"] == "via_dangling"),
            [v["type"] for v in vs if v.get("severity") == "error"])


def test_recipe_stitch_grid_is_not_laid_on_a_single_gnd_pour(tmp_path):
    """This recipe pours GND on B.Cu only and asks for ``gnd_stitch``. The grid
    that realised it joined one fill to nothing — 17 vias, 17 ``via_dangling``
    after refill — and is not laid (SR-1796). With ``return_vias=False`` nothing
    replaces it, and the build says so three ways: the ``stitching`` report, a
    warning, and the recipe report naming the realisation that does work here."""
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="t", place_board=True,
                        layout_recipes=["tps25810"], extra_lib_symbols=LIB_SYMBOLS,
                        return_vias=False)
    pcb = Path(res["files"]["pcb"])
    assert not re.search(r"\n\t\(via\n", pcb.read_text())
    st = res["stitching"]
    assert st["pour_layers"] == ["B.Cu"] and st["vias"] == 0
    assert st["skipped_not_joining_two_pours"] == st["candidates"] > 0
    assert any("GND stitching" in w for w in res["warnings"])
    assert "return_vias=True" in res["layout_recipes"]["gnd_stitch_unrealized"]
    assert "gnd_stitch_realized_as" not in res["layout_recipes"]
    assert _via_dangling_and_errors(pcb, tmp_path)[0] == 0


def test_recipe_gnd_stitch_becomes_return_vias_on_a_single_gnd_pour(tmp_path):
    """SR-1902 — the default (``return_vias=None``): the grid still is not laid,
    and the recipe's ``gnd_stitch`` is realised as one return via on each of its
    three companions' ground pads (C1, C2, C3). Each joins its pad to the B.Cu
    pour, so none dangles and DRC has no errors; the recipe report says which
    realisation was used and no longer reports the ask as unrealised."""
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="t", place_board=True,
                        layout_recipes=["tps25810"], extra_lib_symbols=LIB_SYMBOLS)
    pcb = Path(res["files"]["pcb"])
    assert res["stitching"]["vias"] == 0
    lr = res["layout_recipes"]
    assert lr["gnd_stitch_realized_as"] == "return_vias"
    assert lr["return_vias_stamped"] == 3
    assert "gnd_stitch_unrealized" not in lr
    grade = grade_recipe_compliance(pcb, _bound(), parse_spec(_spec(), strict=True))
    assert {c.ref: c.cap_to_via_source for c in grade.companions
            if c.on_hot_loop} == {"C1": "via", "C2": "via"}
    dangling, errors = _via_dangling_and_errors(pcb, tmp_path)
    assert dangling == 0 and errors == []
