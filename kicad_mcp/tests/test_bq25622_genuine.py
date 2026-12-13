"""Phase 17 session 7 — BQ25622 buck-boost charger on the GENUINE part.

The ``bq25622`` recipe is the most complete in the library (input hot loop + SW
inner-layer + PGND plane stack + SW↔I2C keep-out + boot cap) and the
**least-tested**: it had only ever run on the simplified ``bq25622_charger``
fixture, whose synthetic footprint **omits the SW / BAT / BTST nets** — so its
most important levers (the SW switch-node handling + the keep-out) were never
exercised. This grades the full recipe on the **genuine BQ25622RYKR** — the real
``WQFN-HR-18`` ~2.8×2.3 mm, 0.4 mm-pitch land pattern (L-shaped corner pads) +
the real UltraLibrarian symbol — with a complete, electrically-valid hot-loop
sub-circuit wiring the real pins.

Slices:

* **B0/B1 — genuine-part validation (tiny-package de-risk).** The real
  symbol+footprint bind the recipe with **zero unresolved** roles — SW(16) /
  BAT(8) / BTST(1) now resolve (the gap the fixture couldn't test) — and emit a
  **DRC error-clean** board on the 0.4 mm-pitch package.
* **B2 — input hot loop.** §11 point 1 (CPMID closest to PMID): the PMID/VBUS
  input bypass caps lower Σ ``hot_loop_inductance_nh`` vs the unconstrained build.
* **B3 — SW dropped to a second inner layer.** §11 point 5: the SW node poured
  as an F.Cu+In2.Cu island pair spreads current (``spreading_ratio`` ≫ 1,
  ``beats_unconstrained``). The DRC-filtered wide-net via stitches the layers
  (honest: 1 of 2 candidate vias lands DRC-clean on this tiny package).
* **B4 — PGND plane stack.** §11.1: PGND poured on In1.Cu + B.Cu (the multi-layer
  ground concept, not a single-layer slot — T5a is N/A here, session 6), and the
  SW island sits over an adjacent reference plane. (Route-flow fix 2026-06-16:
  PGND In2.Cu → In1.Cu so In2.Cu carries the SW plane, matching the golden stack.)
* **B5 — ⭐ SW↔I2C keep-out, recipe-threaded.** §11 point 8 (route SDA/SCL away
  from SW). The recipe's explicit ``keepout: SW vs [SDA, SCL]`` is now threaded
  into the build (the generic switcher detector's sensitive set omits a digital
  I2C bus, so the recipe previously emitted *no* keep-out). The emitted
  ``.kicad_dru`` bars SDA/SCL tracks from the SW loop zone, and ``kicad-cli drc``
  **enforces** it: a clean board passes; an SDA track in the zone is flagged.

⚠ **Honest notes.**
* The grades are route-free reads of the placed board (``schematic_parity=False``),
  as the recipe path intends. The genuine BQ25622 symbol's two adjacent I2C pins
  (SDA=12, SCL=13) trip a schematic-emission label-merge in the legible-placement
  engine — a **schematic-only** ERC artifact (the PCB netlist comes from the spec
  and keeps SDA/SCL separate, verified). So this test does not assert ERC
  cleanliness; the PCB is correct.
* Reference-plane *continuity* (``analyze_reference_plane_continuity``) walks
  **routed** segments; on the unrouted recipe board it has nothing to fail
  (coverage None). The route-free B4 deliverable is the plane-stack **presence** +
  the island sitting over an adjacent reference — full continuity needs a routed
  board (the freerouting tail, research-grade, per session 5/E3 findings).
"""
from __future__ import annotations

import copy
import math
import re
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads, analyze_pdn
from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compare_grades, compile_recipes, generate_hot_loop_escape_wiring,
    generate_inner_links, generate_return_vias, generate_thermal_via_field,
    generate_wide_net_vias, grade_pour_compliance, grade_recipe_compliance,
    grade_strategic_completeness, library_recipe,
)
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
from kicad_mcp.autorouter.dsn import find_kicad_python
from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file
from kicad_mcp.cli import KiCadCli
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_DATASET = Path(__file__).parent / "datasets" / "phase17_bq25622"
_FP_FILE = _DATASET / "footprints.pretty" / "WQFN-HR18__RYK_TEX.kicad_mod"
_SYM_FILE = _DATASET / "BQ25622RYKR.kicad_sym"     # vendored UltraLibrarian export
_FP = "WQFN-HR18__RYK_TEX"
_LIB_ID = "BQ25622RYKR:BQ25622RYKR"


def _extract_symbol_block(text: str, name: str) -> str:
    """Paren-balanced extract of ``(symbol "<name>" …)`` (the UL export's outer
    symbol, not a nested ``<name>_0_1`` unit)."""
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
    block = _extract_symbol_block(_SYM_FILE.read_text(), "BQ25622RYKR")
    block = re.sub(r'\(symbol\s+"BQ25622RYKR"', f'(symbol "{_LIB_ID}"', block, count=1)
    return {_LIB_ID: block}


LIB_SYMBOLS = _load_real_symbol()


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: restore FOOTPRINT_CATALOG/DEFAULT_SYMBOL_FOR_FOOTPRINT[_FP] once
    this module's tests are done — ``_register()`` below has no teardown."""
    with seeded_footprints(_FP):
        yield


def _register():
    if _FP in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FP_FILE))
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG[_FP] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(
        _FP, "Connector_Generic:Conn_01x18")


def _spec() -> dict:
    """Complete BQ25622 buck-boost hot-loop sub-circuit on the real WQFN-HR-18.
    Pins: BTST=1 REGN=2 PG=3 ILIM=4 TS_BIAS=5 TS=6 QON=7 BAT=8 SYS=9 STAT=10
    INT=11 SDA=12 SCL=13 CE=14 GND=15 SW=16 PMID=17 VBUS=18 — 4-layer."""
    return {
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
        "parts": [
            {"ref": "U1", "value": "BQ25622RYKR", "footprint": _FP, "symbol": _LIB_ID},
            {"ref": "L1", "value": "2.2uH", "footprint": "1206"},     # SW -> SYS
            {"ref": "C1", "value": "10uF", "footprint": "0805"},      # PMID decouple
            {"ref": "C2", "value": "22uF", "footprint": "1206"},      # PMID bulk
            {"ref": "C3", "value": "1uF", "footprint": "0603"},       # VBUS decouple
            {"ref": "C4", "value": "10uF", "footprint": "0805"},      # SYS output
            {"ref": "C5", "value": "22uF", "footprint": "1206"},      # SYS output 2
            {"ref": "C6", "value": "1uF", "footprint": "0603"},       # REGN
            {"ref": "C7", "value": "10uF", "footprint": "0805"},      # BAT
            {"ref": "C8", "value": "100nF", "footprint": "0402"},     # BTST boot
            {"ref": "R1", "value": "10k", "footprint": "0402"},       # SDA pull-up
            {"ref": "R2", "value": "10k", "footprint": "0402"},       # SCL pull-up
        ],
        "nets": [
            {"name": "VBUS", "nodes": [["U1", "18"], ["C3", "1"]]},
            {"name": "PMID", "nodes": [["U1", "17"], ["C1", "1"], ["C2", "1"]]},
            {"name": "SW", "nodes": [["U1", "16"], ["L1", "1"], ["C8", "1"]]},
            {"name": "BTST", "nodes": [["U1", "1"], ["C8", "2"]]},
            {"name": "SYS", "nodes": [["U1", "9"], ["L1", "2"], ["C4", "1"], ["C5", "1"]]},
            {"name": "REGN", "nodes": [["U1", "2"], ["C6", "1"]]},
            {"name": "BAT", "nodes": [["U1", "8"], ["C7", "1"]]},
            {"name": "SDA", "nodes": [["U1", "12"], ["R1", "1"]]},
            {"name": "SCL", "nodes": [["U1", "13"], ["R2", "1"]]},
            {"name": "VPULL", "nodes": [["R1", "2"], ["R2", "2"]]},
            {"name": "GND", "nodes": [["U1", "15"],
                                      ["C1", "2"], ["C2", "2"], ["C3", "2"],
                                      ["C4", "2"], ["C5", "2"], ["C6", "2"], ["C7", "2"]]},
        ],
    }


def _bound():
    return bind_recipe(parse_spec(_spec(), strict=True), library_recipe("bq25622"))[0]


def _build(tmp_path, recipes=("bq25622",), place_intent=True) -> Path:
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=list(recipes), place_intent=place_intent,
                        extra_lib_symbols=LIB_SYMBOLS)
    return Path(res["files"]["pcb"])


#: SR-1349 — the recipe board's own input hot loop, under one common return
#: (`hot_loop_placement_inductance_nh`). Measured 4.5235 nH; bounded ABSOLUTELY
#: so no improvement to the CONTROL can move it (SR-1323's shape, SR-1343's family).
_MAX_HOT_LOOP_NH = 5.2
#: Likewise the enclosed commutation-loop area. Measured 14.5162 mm2.
_MAX_HOT_LOOP_AREA_MM2 = 16.5


def _build_free(tmp_path) -> Path:
    """The unconstrained control — the board a user receives with NO recipe.

    SR-1349: this used to pin ``infer_decouples=False``, i.e. the pre-SR-1230 cascade,
    which is a board nobody gets. The anti-Goodhart gate exists to ask "does the
    recipe improve on the *unconstrained build*", so pinning it to a superseded
    default could only lock in the wrong answer — and it hid that the raw loop sum
    read 16 % WORSE against the shipped control.

    That pin was defensible only while the comparison itself was dishonest: the
    recipe board is stitched (17 vias, 5 zones) so its cap→return-via distances are
    MEASURED, while the bare board has none and was charged the 0.5 mm
    ``_DEFAULT_CAP_TO_VIA_MM`` assumption. SR-1347 / PR SR-1350 fixed that — the arms
    now report ``return_path_comparable=False`` and the verdict reads the
    placement-controlled loop. Against the shipped control the recipe wins by
    35.2 % on that loop and 36.9 % on area, so the control can be honest now.
    """
    _register()
    res = build_project(_spec(), tmp_path / "free", project_name="bq",
                        place_board=True, extra_lib_symbols=LIB_SYMBOLS)
    return Path(res["files"]["pcb"])


def _d1_recipe():
    """bq25622 with the shipped intent stripped — the pre-intent side_hint/D1
    placement (the inductor anchors to the SW pin, not its datasheet direction).
    bq25622 now ships ``intent_ref`` + ``intent_gap_mm`` (route-flow fix
    2026-06-16); tests that compare against the side_hint anchoring baseline must
    opt out of intent, which overrides those anchors (the tps25810/tps61235 opt-out)."""
    from dataclasses import replace
    return replace(library_recipe("bq25622"), intent_ref=None, intent_gap_mm=None)


# --- B0/B1: genuine-part validation + tiny-package de-risk ------------------


def test_real_part_binds_complete_recipe():
    """The genuine BQ25622RYKR binds the full recipe with ZERO unresolved roles —
    SW/BAT/BTST now resolve (the gap the synthetic fixture couldn't exercise)."""
    _register()
    bound = _bound()
    assert bound.ic_ref == "U1" and bound.ic_value == "BQ25622RYKR"
    assert not bound.unresolved, [(u.role, u.reason) for u in bound.unresolved]
    assert not bound.warnings, bound.warnings
    assert bound.keepout_nets == ("SW", ["SDA", "SCL"])
    # the hot loop + SW companion now resolve on the genuine part
    by = {c.net_role: c.ic_pin for c in bound.companions}
    assert by["SW"] == "16" and by["BTST"] == "1" and by["BAT"] == "8"


def test_genuine_build_drc_clean(tmp_path):
    """The tiny 0.4 mm-pitch WQFN-HR-18 board (real land pattern, L-shaped corner
    pads, plane stack + SW island + keep-out) emits DRC error-clean."""
    pcb = _build(tmp_path)
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


def test_board_outline_is_compact(tmp_path):
    """Session-8: the recipe pulls *every* companion into the IC cluster — the I2C
    pull-ups (SDA/SCL companions) and the BTST boot cap (near-side fallback) no
    longer float free, so the board is a compact ~21×23 mm ring rather than the
    ~25×37 mm sprawl with R1/R2/C8 flung to default grid slots."""
    pcb = _build(tmp_path)
    m = re.search(r"gr_rect\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)",
                  pcb.read_text())
    x0, y0, x1, y1 = (float(v) for v in m.groups())
    assert (x1 - x0) < 28.0 and (y1 - y0) < 28.0, (x1 - x0, y1 - y0)


# --- B2: input hot loop -----------------------------------------------------


def test_input_hot_loop_beats_baseline(tmp_path):
    """B2 (§11 point 1): the PMID/VBUS input bypass caps anchored near the IC lower
    the Σ mounting-loop inductance of the input hot loop vs the unconstrained build."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    recipe = grade_recipe_compliance(_build(tmp_path / "r"), bound, circ)
    baseline = grade_recipe_compliance(_build_free(tmp_path), bound, circ)
    assert recipe.hot_loop_inductance_nh > 0 and baseline.hot_loop_inductance_nh > 0
    cmp = compare_grades(recipe, baseline)
    assert cmp.beats_baseline, cmp.to_dict()
    # SR-1349 — the control is now the SHIPPED default, so the two arms differ in how
    # their return path was established (recipe stitched + measured, bare board on
    # the 0.5 mm fallback). `compare_grades` says so, and the raw sum is NOT the
    # comparable quantity: it reads -16.0 % here purely because the bare board is
    # credited with a return it does not have.
    assert cmp.return_path_provenance == ("via", "on_layer"), cmp.to_dict()
    assert not cmp.return_path_comparable
    # What placement controls, against the board users actually get:
    #     placement loop  4.5235 vs 6.9789 nH   (+35.2 %)
    #     loop area      14.5162 vs 22.9965 mm2 (+36.9 %)
    # (against the retired pinned control it was 4.5235 vs 13.1513, +65.6 %.)
    assert cmp.placement_inductance_improved, cmp.to_dict()
    assert cmp.placement_inductance_reduction_pct >= 25.0, cmp.to_dict()
    # …and an ABSOLUTE bound on the arm under test, which no improvement to the
    # control can move (SR-1323; the ratio above is the part that eventually rots).
    assert cmp.hot_loop_placement_inductance_nh[0] <= _MAX_HOT_LOOP_NH, cmp.to_dict()


def test_input_hot_loop_area_beats_baseline(tmp_path):
    """B2 / session-9 T2b: the *enclosed* commutation-loop area of the PMID/VBUS
    input bypass loop (pin → cap → cap-GND → IC-GND, §11 pt 1) shrinks far more
    than the 1-D mounting-loop sum (~−66 % here vs ~−30 % L) — the deeper,
    orientation-aware anti-Goodhart metric, gated the opt-in way."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    recipe = grade_recipe_compliance(_build(tmp_path / "r"), bound, circ)
    baseline = grade_recipe_compliance(_build_free(tmp_path), bound, circ)
    assert recipe.hot_loop_area_mm2 > 0 and baseline.hot_loop_area_mm2 > 0
    cmp = compare_grades(recipe, baseline, require_loop_area=True)
    assert cmp.loop_area_improved, cmp.to_dict()
    assert cmp.beats_baseline, cmp.to_dict()
    # SR-1349 — re-recorded for the SHIPPED control (was >= 35.0 against the pinned
    # pre-SR-1230 cascade, where the gap was 56.1 %). Loop AREA needs no return via,
    # so unlike the inductance sum it was never distorted by the fallback — it is
    # the same measurement, against a stronger control: 14.5162 vs 22.9965 mm2.
    assert cmp.loop_area_reduction_pct >= 30.0, cmp.to_dict()
    assert cmp.hot_loop_area_mm2[0] <= _MAX_HOT_LOOP_AREA_MM2, cmp.to_dict()


def test_pin_local_anchor_tightens_cluster(tmp_path):
    """Session-8 T1a/T1b: on the tiny WQFN-HR-18 the 1.0 mm decap budgets are
    physically unreachable for the spec's 0805/1206 caps (the courtyard floor is
    ~1.8-2.1 mm — an honest geometry bound, not a placer limit), so
    ``companions_within_budget`` stays 0/8. The win is that every cap is pulled
    *far* tighter to its pin: the aggregate pin→cap run collapses vs the
    unconstrained build (a robust, legalizer-noise-tolerant signal)."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    recipe = grade_recipe_compliance(_build(tmp_path / "r"), bound, circ)
    baseline = grade_recipe_compliance(_build_free(tmp_path), bound, circ)

    def _agg(g):
        return sum(c.pin_to_cap_mm for c in g.companions
                   if c.pin_to_cap_mm is not None and c.max_dist_mm is not None)
    recipe_agg, base_agg = _agg(recipe), _agg(baseline)
    assert recipe_agg < 0.6 * base_agg, (recipe_agg, base_agg)
    # the T2a proximity report is wired even though the bar isn't met here.
    cmp = compare_grades(recipe, baseline)
    assert cmp.proximity_fraction == 0.0          # honest: budgets unreachable
    assert cmp.meets_datasheet_proximity is False


def test_floor_aware_proximity_recognizes_subfloor_budgets(tmp_path):
    """Tier B (session-9): BQ's 1.0 mm decap budgets are physically below the
    cap-size floor on the 2.5 mm WQFN-HR-18, so raw ``within_budget`` reads 0/N —
    geometry, not a placer miss. The floor-aware count recognises the order-0
    decaps the placer packs *at* their physical floor (sub-floor budget AND landed
    tight) so the board stops reading as an all-out-of-budget failure. ANTI-GOODHART:
    a sub-floor budget alone does NOT excuse a cap — the placer must also land it at
    the floor, so the bulk/secondary caps it lanes far stay genuine misses."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    g = grade_recipe_compliance(_build(tmp_path / "r"), bound, circ)

    # raw: nothing within budget; floor-aware: strictly more (the at-floor decaps).
    assert g.companions_within_budget == 0
    assert g.companions_within_budget_or_floor > g.companions_within_budget

    by = {c.ref: c for c in g.companions}
    # the PMID order-0 decouple is the canonical floor-limited case: its 1.0 mm
    # budget sits below the package floor, and the placer landed it at that floor.
    c1 = by["C1"]
    assert c1.proximity_floor_mm is not None and c1.proximity_floor_mm > c1.max_dist_mm
    assert c1.floor_limited is True and c1.within_budget_or_floor is True
    # a cap the placer LANES far (the PMID bulk C2: same sub-floor 1.0 mm budget but
    # landed ~3 mm out, well past its floor) is NOT excused — a genuine placement gap.
    c2 = by["C2"]
    assert c2.max_dist_mm < c2.proximity_floor_mm        # budget also sub-floor
    assert c2.pin_to_cap_mm > c2.proximity_floor_mm + 1.0
    assert c2.floor_limited is False and c2.within_budget_or_floor is False

    cmp = compare_grades(g, grade_recipe_compliance(_build_free(tmp_path), bound, circ))
    assert cmp.proximity_or_floor_fraction > cmp.proximity_fraction


def test_cap_ordering_bulk_farther_than_decouple(tmp_path):
    """T2c (§11 pt 1): on PMID the bulk reservoir (C2, 22 µF) sits FARTHER from the
    pin than the inner decoupler (C1, 10 µF) — the datasheet's inner-cap-closest
    ordering, graded by capacitance (the binder's role fan-out can't tell them
    apart, but the value can)."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    g = grade_recipe_compliance(_build(tmp_path / "r"), bound, circ)
    assert g.cap_orderings_total >= 1
    assert g.cap_orderings_respected == g.cap_orderings_total
    pmid = next(o for o in g.cap_orderings if o.net == "PMID")
    assert pmid.inner_ref == "C1" and pmid.outer_ref == "C2"   # 10 µF inner, 22 µF outer
    assert pmid.ordered_ok and pmid.outer_mm > pmid.inner_mm


# --- #2: golden-zones placement — inductor-with-SYS-caps (§11 pt 5) -----------


def test_golden_recipe_places_inductor_with_sys_caps(tmp_path):
    """#2 / §11 pt 5: the ``bq25622_golden`` recipe anchors the inductor into the
    SYS-cap cluster (net_role SYS), so its SYS-side pad lands ADJACENT to the SYS
    output caps (~2.5 mm) instead of ~9 mm away when anchored to the SW pin. Graded
    by ``inductor_to_output_mm``. The rest of the recipe (input hot loop, pours,
    keep-out) is unchanged and the board stays DRC error-clean. The default
    ``bq25622`` recipe is untouched (other tests guard its placement)."""
    _register()
    circ = parse_spec(_spec(), strict=True)
    bg = bind_recipe(circ, library_recipe("bq25622_golden"))[0]
    bd = _bound()
    # the golden inductor anchors by the SYS pin (9), not the SW pin
    ind = next(c for c in bg.companions if c.role == "inductor")
    assert ind.net_role == "SYS" and ind.ic_pin == "9"
    assert not bg.unresolved, [(u.role, u.reason) for u in bg.unresolved]

    # Isolate the net_role=SYS anchoring strategy: build BOTH arms on the HPWL
    # cascade (place_intent=False). Intent placement is now the default and would
    # pull L1 toward its datasheet direction in both arms, masking the difference.
    golden = _build(tmp_path / "g", recipes=("bq25622_golden",), place_intent=False)
    # Compare against the D1/side_hint default (inductor anchored to the SW pin).
    default = _build(tmp_path / "d", recipes=(_d1_recipe(),), place_intent=False)
    gg = grade_recipe_compliance(golden, bg, circ)
    gd = grade_recipe_compliance(default, bd, circ)

    assert gd.inductor_to_output_mm is not None and gg.inductor_to_output_mm is not None
    # the golden recipe brings the inductor far closer to the SYS caps (≥2× here).
    assert gg.inductor_to_output_mm < gd.inductor_to_output_mm / 2.0, (
        gg.inductor_to_output_mm, gd.inductor_to_output_mm)
    cmp = compare_grades(gg, gd)
    assert cmp.inductor_adjacency_improved, cmp.to_dict()

    # the golden board is still DRC error-clean (the inductor joins the SYS lane)
    report = KiCadCli().drc(golden, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errs = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errs == [], errs
    # and the input hot loop still wins — the inductor move didn't disturb PMID.
    # SR-1349: against the shipped control, on the comparable quantity (the golden
    # board is stitched, the bare one is not) — 3.9626 vs 6.9789 nH, +43.2 %.
    free = grade_recipe_compliance(_build_free(tmp_path), bg, circ)
    assert compare_grades(gg, free).placement_inductance_improved


# --- #2b: BTST boot cap on the BACK side (§11 pt 6) ---------------------------


def _c8_footprint_block(pcb: Path) -> str:
    """The paren-balanced ``(footprint …)`` block for C8 (the BTST boot cap)."""
    t = pcb.read_text()
    for m in re.finditer(r"\(footprint ", t):
        depth, i = 0, m.start()
        while i < len(t):
            if t[i] == "(":
                depth += 1
            elif t[i] == ")":
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        blk = t[m.start():i]
        if '(property "Reference" "C8"' in blk:
            return blk
    raise AssertionError("C8 footprint not found")


def test_btst_cap_backside_is_recipe_default(tmp_path):
    """§11 pt 6: a recipe that declares the BTST boot cap ``side='opposite'`` now
    places it on the BACK by DEFAULT (the datasheet move — the gold places C8 on
    B.Cu). The backside path is DRC-clean + routing-capstone-proven, so the build
    honors the recipe's intent without an explicit flag."""
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622_golden"], extra_lib_symbols=LIB_SYMBOLS)
    blk = _c8_footprint_block(Path(res["files"]["pcb"]))
    assert '(layer "B.Cu")' in blk and '"B.Cu" "B.Mask" "B.Paste"' in blk


def test_btst_cap_backside_explicit_off_forces_front(tmp_path):
    """The caller keeps control: an explicit ``BoardPlacerConfig(backside_opposite
    =False)`` overrides the recipe default and keeps the boot cap on the FRONT."""
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622_golden"], extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=False))
    blk = _c8_footprint_block(Path(res["files"]["pcb"]))
    assert '(layer "F.Cu")' in blk and '"F.Cu" "F.Paste" "F.Mask"' in blk


def test_btst_cap_emits_on_back_layer(tmp_path):
    """§11 pt 6: with ``backside_opposite`` ON, the BTST boot cap lands on B.Cu with
    its pads on the back copper/mask/paste and mirrored silk — KiCad's flip
    representation — and the board is DRC error-clean."""
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622_golden"], extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=True))
    pcb = Path(res["files"]["pcb"])
    blk = _c8_footprint_block(pcb)
    assert '(layer "B.Cu")' in blk
    assert '"B.Cu" "B.Mask" "B.Paste"' in blk          # back copper/mask/paste pads
    assert "(justify mirror)" in blk                    # back-side text mirrored
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errs = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errs == [], errs
    # no back-side text DRC warning either
    assert not any(v.get("type") == "nonmirrored_text_on_back_layer"
                   for v in report.report["violations"])


@pytest.mark.freerouting
# SR-2117: the SR-307 xfail is dropped on Freerouting 2.5.0. SR-2319: NOT flaky — deterministic
# per configuration. 16/16 serial passes across PYTHONHASHSEED 0/1/7/42 and box loads
# 4-67 (6 @ b738034a, 10 @ d1836262), every run the same routed copper from the same
# stamped pre-route board. The "3 of 4" in SR-2319 mixed two unshipped SR-2117 bench arms.
def test_fidelity_board_wires_up(tmp_path):
    """⭐ The capstone (E1 — faithful 4-LAYER baseline): the full datasheet-fidelity
    board — golden recipe (inductor-with-SYS §11 pt 5, the 4-layer PGND/SW pour
    stack, BTST cap on the BACK §11 pt 6) on the datasheet's own **4-layer** stack
    (Top / In1 PGND plane / In2 SW+sig / B PGND) — ROUTES DRC-error-clean with the
    upstream-refusal unconnected floor held (see the floor comment below). No
    layer crutch (the genuine BQ25622 layout is 4-layer) and **no
    F.Cu-strip hack** (the golden recipe no longer floods SYS on F.Cu, so the top
    layer is free for routing)."""
    _require_route()
    _register()
    spec = _spec()                                   # the genuine 4-layer spec
    assert spec["board"]["layers"] == 4
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622_golden"))[0]
    cli = KiCadCli()

    res = build_project(spec, tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622_golden"], extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=True))
    pcb = Path(res["files"]["pcb"])
    assert '(layer "B.Cu")' in _c8_footprint_block(pcb)   # BTST cap on the back
    # PGND planes on the datasheet's Internal-Layer-2 + Bottom (In1.Cu + B.Cu).
    zones = set(re.findall(r'\(net_name "([^"]*)"\)\s*\n\s*\(layer "([^"]+)"',
                           pcb.read_text()))
    assert ("GND", "In1.Cu") in zones and ("GND", "B.Cu") in zones

    # Session 13: SEQUENTIAL pre-stamps (each generator's fill-aware probe sees
    # the previous stamps — the build-flag discipline), then the inner links
    # stamped LAST, then route with the copper already on the board (the
    # reliable path; equivalent floors measured vs fixed_vias+stamp_fixed).
    for gen in (generate_wide_net_vias, generate_return_vias):
        stamp_fixed_wiring_file(pcb, [], gen(bound, circ, pcb, cli=cli))
    lwires, lvias = generate_inner_links(bound, circ, pcb, cli=cli)
    assert len(lvias) >= 4, f"inner links collapsed: {[(v.net, v.at_mm) for v in lvias]}"
    stamp_fixed_wiring_file(pcb, lwires, lvias)
    routed = tmp_path / "bq.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(), options={"threads": 1, "passes": 25},
                    timeout_s=540.0, out_pcb=routed)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    viol = rep.get("violations", [])
    # kicad-cli reports unconnected items under a TOP-LEVEL key, NOT inside
    # violations[] — reading violations[type=="unconnected_items"] is vacuous
    # (always empty). Found 2026-06-09; see phase17_datasheet_fidelity_experiments.
    # Session 13 honest floor: 2 (was 15 → stamp_fixed no-op fix → 7 → inner
    # links → 2). The residue is the SW pad-16 / PMID pad-17 centre columns —
    # the inter-row corridor + outward slots are exhausted by the earlier
    # links at this 0.4 mm column pitch (link vias need 0.8 mm), and no clean
    # straight In2 exit survives the via forest there. Jar-independent. See
    # design/phase17_freerouting_closure_plan_2026-06-10.md. Ratchet the
    # no-regression ceiling, not zero. On FR 2.5.0 (SR-2319) the 2 are U1 pad 12
    # (SDA) and U1 pad 16 (SW), identical on every run.
    unconnected = rep.get("unconnected_items", []) or []
    assert len(unconnected) <= 2, f"{len(unconnected)} unconnected items: " + str(
        [u.get("description") for u in unconnected[:5]])
    assert [v for v in viol if v.get("severity") == "error"] == []


@pytest.mark.freerouting
@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason=("SR-2513 (split from SR-307) known red on nightly-heavy freerouting-bbox, idle box too: "
            "strategic copper lost in the route (assert 1 >= 2) -- U1 fine-pitch escapes "
            "Freerouting cannot solve (research-grade). An XPASS is news: drop this mark."))
def test_ground_truth_strategic_copper_wires_up(tmp_path):
    """⭐ E2+E4 capstone (session-10 §7 acceptance): the FULL strategic-copper board
    — the 4-layer PGND/SW plane stack + the under-IC PGND via field (E2) + multi-via
    cap returns (E4, 2/cap) + the SW inner-layer drop, ALL laid as ground truth —
    routes DRC-error-clean with the upstream-refusal unconnected floor held (see
    the floor comment below). The strategic 20 % is deterministic copper; the
    router only fulfils the remainder (I2C / status / enable)."""
    _require_route()
    _register()
    spec = _spec()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622_golden"))[0]
    cli = KiCadCli()
    res = build_project(spec, tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622_golden"], extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=True))
    pcb = Path(res["files"]["pcb"])

    # Session 13: SEQUENTIAL pre-stamps (each fill-aware probe sees the last),
    # inner links LAST, route with the copper on the board pre-export.
    svias = generate_wide_net_vias(bound, circ, pcb, cli=cli)       # SW drop
    stamp_fixed_wiring_file(pcb, [], svias)
    rvias = generate_return_vias(bound, circ, pcb, cli=cli)         # E4 (2/cap)
    stamp_fixed_wiring_file(pcb, [], rvias)
    field = generate_thermal_via_field(bound, circ, pcb, cli=cli)   # E2
    stamp_fixed_wiring_file(pcb, [], field)
    n_stitch = len({bc.ref for bc in bound.companions if bc.gnd_stitch})
    assert len(field) >= 2       # under-IC field present (SR-1255: 2 fit at 0.8 mm pitch)
    assert len(rvias) >= 2 * n_stitch            # multi-via returns present
    lwires, lvias = generate_inner_links(bound, circ, pcb, cli=cli)  # session 13
    assert len(lvias) >= 4, f"inner links collapsed: {[(v.net, v.at_mm) for v in lvias]}"
    stamp_fixed_wiring_file(pcb, lwires, lvias)

    routed = tmp_path / "bq.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(), options={"threads": 1, "passes": 25},
                    timeout_s=540.0, out_pcb=routed)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    viol = rep.get("violations", [])
    # kicad-cli reports unconnected items under a TOP-LEVEL key, NOT inside
    # violations[] — reading violations[type=="unconnected_items"] is vacuous
    # (always empty). Found 2026-06-09; see phase17_datasheet_fidelity_experiments.
    # Session 13 honest floor: 2 (15 → stamp_fixed no-op fix 7 → inner links 2).
    # The residue = the SW pad-16 / PMID pad-17 centre columns (corridor +
    # outward via slots exhausted at the 0.4 mm column pitch; no clean In2
    # exit survives the via forest). Jar-independent; see the FR-closure plan.
    # No-regression ceiling, not zero.
    unconnected = rep.get("unconnected_items", []) or []
    assert len(unconnected) <= 2, f"{len(unconnected)} unconnected items: " + str(
        [u.get("description") for u in unconnected[:5]])
    assert [v for v in viol if v.get("severity") == "error"] == []


# --- B3: SW dropped to a second inner layer ---------------------------------


def test_sw_inner_layer_island_spreads(tmp_path):
    """B3 (§11 point 5): SW poured as an F.Cu+In2.Cu island pair reaches the
    inductor through the inner layer and spreads current (ratio > 1), beating the
    single-trace baseline. The DRC-filtered wide-net via stitches the layers;
    on this tiny package as many as fit land clean (≥1)."""
    _register()
    cli = KiCadCli()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    pcb = _build(tmp_path)
    vias = generate_wide_net_vias(bound, circ, pcb, cli=cli)
    assert len(vias) >= 1                       # ≥1 SW via lands DRC-clean
    stamp_fixed_wiring_file(pcb, [], vias)

    # the SW pin reaches the inductor across F.Cu + In2.Cu
    r = analyze_pdn(pcb, {"net": "SW", "source": {"ref": "U1", "pad": "16"},
                          "sinks": [{"ref": "L1", "pad": "1", "current_a": 1.0}]})
    assert r["paths"][0]["reachable"]
    assert set(r["mesh"]["layers"]) == {"F.Cu", "In2.Cu"}

    g = grade_pour_compliance(pcb, bound, circ)
    sw = next(i for i in g.islands if i.net == "SW")
    assert sw.reachable and sw.over_reference_plane
    assert sw.spreading_ratio is not None and sw.spreading_ratio > 1.0
    assert g.beats_unconstrained


def test_sw_via_board_drc_clean(tmp_path):
    """Stamping the DRC-filtered SW wide-net via keeps the board DRC error-clean
    (the via is filtered against the real geometry — the tiny-package risk handled)."""
    _register()
    cli = KiCadCli()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    pcb = _build(tmp_path)
    vias = generate_wide_net_vias(bound, circ, pcb, cli=cli)
    stamp_fixed_wiring_file(pcb, [], vias)
    report = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


def _build_flags(tmp_path, recipes=("bq25622_golden",), **flags) -> tuple[Path, dict]:
    """Build a golden board with the strategic-copper build flags (E5 one-call path)."""
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=list(recipes), extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=True), **flags)
    return Path(res["files"]["pcb"]), res


def test_one_call_wide_net_vias_is_drc_clean(tmp_path):
    """E5: ``build_project(wide_net_vias=True)`` on the genuine WQFN-HR-18 is now
    DRC error-clean. The pre-E5 inline emit was geometry-only and dropped an SW
    bridge via on the IC's fine-pitch switch pad (pad 16) → a GND↔SW short + two
    hole-clearance errors; the build now routes the bridge vias through the same
    DRC filter the return/thermal fields use, dropping the offender."""
    pcb, res = _build_flags(tmp_path, wide_net_vias=True)
    assert res["layout_recipes"]["wide_net_vias_stamped"] >= 0
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


def test_one_call_full_strategic_copper_is_drc_clean(tmp_path):
    """E5: the FULL strategic-copper one-call build (SW wide-net vias + per-cap
    return vias + under-IC thermal field, all stamped pre-route) is DRC error-clean
    on the genuine BQ25622 — the ground-truth grade board no longer carries the 3
    pre-existing wide-net-via errors (session-10 findings §3 residual closed)."""
    pcb, res = _build_flags(tmp_path, wide_net_vias=True, return_vias=True,
                            thermal_via_field=True)
    # E2 field present (SR-1255).
    # SR-1324: the floor was 2 until the geometric pad guard landed. One of those
    # two vias was drilled through U1 pad 1 (BTST) — a short kicad-cli DRC does
    # not report, so the count SR-1255 recorded included it. 1 is the honest number
    # for this no-exposed-pad WQFN-HR-18; SR-1325 may take it to N/A entirely.
    assert res["layout_recipes"]["thermal_via_field_stamped"] >= 1
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


# --- E2: under-IC PGND thermal/return via field -----------------------------


def _golden_bound():
    return bind_recipe(parse_spec(_spec(), strict=True),
                       library_recipe("bq25622_golden"))[0]


def test_thermal_via_field_lands_and_is_drc_clean(tmp_path):
    """E2 (§11 Fig 11-2): the under-IC PGND via field stitches the inner PGND
    planes right under the IC. On this no-exposed-pad WQFN-HR-18 the count is
    package-limited (a handful in the clear interior band, at the board's 0.6/0.3
    min via), but it lands ≥3 DRC-clean and ties the GND net — the primary return
    path becomes ground truth instead of a router accident."""
    _register()
    cli = KiCadCli()
    bound, circ = _golden_bound(), parse_spec(_spec(), strict=True)
    pcb = _build(tmp_path, recipes=("bq25622_golden",))
    vias = generate_thermal_via_field(bound, circ, pcb, cli=cli)
    # SR-1324: the floor was 2 until the geometric pad guard landed. One of those
    # two vias was drilled through U1 pad 1 (BTST) — a short kicad-cli DRC does
    # not report, so the count SR-1255 recorded included it. 1 is the honest number
    # for this no-exposed-pad WQFN-HR-18; SR-1325 may take it to N/A entirely.
    assert len(vias) >= 1, f"only {len(vias)} under-IC GND vias landed"
    assert all(v.net.rsplit("/", 1)[-1].upper() in {"GND", "PGND"} for v in vias)
    # every field via sits inside the IC's pad-extent bbox (genuinely under the IC)
    ic_pads = [p.world_at for (r, _n), p in _parse_pads(sexpr.load(pcb)).items()
               if r == "U1"]
    xs = [p[0] for p in ic_pads]; ys = [p[1] for p in ic_pads]
    for v in vias:
        assert min(xs) <= v.at_mm[0] <= max(xs) and min(ys) <= v.at_mm[1] <= max(ys)
    stamp_fixed_wiring_file(pcb, [], vias)
    report = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors
    # SR-1324 — and DRC clean is NOT enough: kicad-cli does not report a via drilled
    # through a pad of another net, so this assertion (which passed for as long as
    # the field pierced BTST) has to be paired with the geometric one that cannot.
    from .util.via_pad_shorts import _pad_shorts
    assert _pad_shorts(Path(pcb)) == []


def test_thermal_via_field_needs_oracle(tmp_path):
    """Without a DRC oracle the field is empty (an unvetted grid under a 0.4 mm-pitch
    part would short its pads) — the no-cli path is safe."""
    bound, circ = _golden_bound(), parse_spec(_spec(), strict=True)
    pcb = _build(tmp_path, recipes=("bq25622_golden",))
    assert generate_thermal_via_field(bound, circ, pcb, cli=None) == []


# --- E4: multi-via cap returns ----------------------------------------------


def test_multi_via_returns_per_cap(tmp_path):
    """E4 (§11.1 pt2-4: "MULTIPLE vias to an all-ground internal layer"): the golden
    recipe's power-cap companions carry gnd_stitch_vias=2, so each lands >=2 GND
    return vias at its ground pad, DRC-clean, lowering the mounting-loop inductance
    (parallel barrels) vs the single via."""
    _register()
    cli = KiCadCli()
    bound, circ = _golden_bound(), parse_spec(_spec(), strict=True)
    pcb = _build(tmp_path, recipes=("bq25622_golden",))
    vias = generate_return_vias(bound, circ, pcb, cli=cli)
    want = {bc.ref for bc in bound.companions if bc.gnd_stitch and bc.gnd_stitch_vias > 1}
    assert want, "golden recipe should request multi-via returns"
    # >=2 vias per requesting cap means the total reaches >=2x the cap count
    assert len(vias) >= 2 * len(want), (len(vias), len(want))
    stamp_fixed_wiring_file(pcb, [], vias)
    report = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


def test_single_via_returns_byte_identical_without_array(tmp_path):
    """The default recipe leaves gnd_stitch_vias at 1, so generate_return_vias emits
    exactly one via per gnd_stitch cap (the pre-E4 behaviour) — no array, no DRC
    oracle needed (byte-identical default path)."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)   # default bq25622
    pcb = _build(tmp_path)
    assert all(bc.gnd_stitch_vias == 1 for bc in bound.companions)
    vias = generate_return_vias(bound, circ, pcb)              # no cli
    n_stitch = len({bc.ref for bc in bound.companions if bc.gnd_stitch})
    assert len(vias) == n_stitch, (len(vias), n_stitch)


# --- E3: hot loop as (type fix) ground truth --------------------------------


def _hot_loop_segments(pcb_path: Path) -> list:
    """Sorted (net, start, end) of every locked segment stamped on the *emitter's*
    board — the hot-loop ground-truth traces (the emitted recipe board has no other
    tracks). Reads the ``(net N "name")`` numeric form the emitter writes."""
    txt = pcb_path.read_text()
    id2name = {int(m.group(1)): m.group(2)
               for m in re.finditer(r'\(net (\d+) "([^"]*)"\)', txt)}
    out = []
    for blk in txt.split("(segment")[1:]:
        s = blk[:400]
        st = re.search(r"\(start ([-\d.]+) ([-\d.]+)\)", s)
        en = re.search(r"\(end ([-\d.]+) ([-\d.]+)\)", s)
        nid = re.search(r"\(net (\d+)\)", s)
        if st and en and nid:
            out.append((id2name.get(int(nid.group(1))),
                        (round(float(st.group(1)), 4), round(float(st.group(2)), 4)),
                        (round(float(en.group(1)), 4), round(float(en.group(2)), 4))))
    return sorted(out)


def _segment_endpoints(pcb_path: Path) -> list:
    """(start, end) of every segment — net-format-agnostic (works on the routed
    board, which pcbnew re-serializes with the name-only ``(net "PMID")`` form)."""
    out = []
    for blk in pcb_path.read_text().split("(segment")[1:]:
        s = blk[:400]
        st = re.search(r"\(start ([-\d.]+) ([-\d.]+)\)", s)
        en = re.search(r"\(end ([-\d.]+) ([-\d.]+)\)", s)
        if st and en:
            out.append(((float(st.group(1)), float(st.group(2))),
                        (float(en.group(1)), float(en.group(2)))))
    return out


def test_hot_loop_wiring_stamps_clean_ground_truth(tmp_path):
    """E3: ``build_project(hot_loop_wiring=True)`` lays the commutation hot loop as
    locked ``(type fix)`` ground-truth copper on the hot-loop nets (PMID/VBUS),
    DRC error-clean — the DRC-oracle escape variant truncates each trace to a clean
    prefix (the raw straight trace would short the dense WQFN-HR-18, 8 DRC errors)."""
    pcb, res = _build_flags(tmp_path, hot_loop_wiring=True)
    n = res["layout_recipes"]["hot_loop_wiring_stamped"]
    assert n >= 1, res["layout_recipes"]
    segs = _hot_loop_segments(pcb)
    assert len(segs) == n
    assert {s[0] for s in segs} <= {"PMID", "VBUS"}      # only hot-loop nets pinned
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


def test_hot_loop_wiring_is_deterministic(tmp_path):
    """E3 (the determinism claim): the hot loop is *generated*, not routed, so two
    builds stamp byte-identical trace geometry — strategic copper you can regress
    on, unlike a stochastic router's hot-loop path."""
    a, _ = _build_flags(tmp_path / "a", hot_loop_wiring=True)
    b, _ = _build_flags(tmp_path / "b", hot_loop_wiring=True)
    assert _hot_loop_segments(a) == _hot_loop_segments(b)
    assert _hot_loop_segments(a)                          # non-empty


def test_hot_loop_wiring_default_off_byte_identical(tmp_path):
    """Off ⇒ no pinned hot-loop copper and byte-identical to a second off-build
    (the emitted recipe board carries no tracks without the flag)."""
    off1, _ = _build_flags(tmp_path / "o1")
    off2, _ = _build_flags(tmp_path / "o2")
    assert _hot_loop_segments(off1) == []
    assert off1.read_text() == off2.read_text()


def test_hot_loop_wiring_composes_with_full_strategic_stack(tmp_path):
    """E3 composes with E2/E4/E5: hot loop + under-IC field + per-cap returns + SW
    wide-net vias all stamped pre-route, the whole strategic-copper board still DRC
    error-clean (each generator is DRC-filtered against the others' copper)."""
    pcb, res = _build_flags(tmp_path, hot_loop_wiring=True, return_vias=True,
                            thermal_via_field=True, wide_net_vias=True)
    lr = res["layout_recipes"]
    assert lr["hot_loop_wiring_stamped"] >= 1
    # SR-1324: the floor was 2 until the geometric pad guard landed. One of those
    # two vias was drilled through U1 pad 1 (BTST) — a short kicad-cli DRC does
    # not report, so the count SR-1255 recorded included it. 1 is the honest number
    # for this no-exposed-pad WQFN-HR-18; SR-1325 may take it to N/A entirely.
    assert lr["thermal_via_field_stamped"] >= 1
    assert lr["return_vias_stamped"] >= 1
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


@pytest.mark.freerouting
# SR-2513: the strict xfail is dropped. Since SR-2832 (a5c0f54d) resolves U1's
# L-shaped corner pads 10/14 to their smaller leg, the placer seats C4/C5/L1
# 0.1/1.0/0.5 mm lower and the route reaches the ceiling: 2 unconnected (SDA,
# PMID pad 17), 0 errors, hot-loop copper kept. Was 4 on its parent 439719ee.
# XPASS on nightly 45253744370 + 45469523933 and four local runs (FR 2.5.0).
def test_hot_loop_ground_truth_survives_the_route(tmp_path):
    """⭐ E3 capstone: build the BQ with the hot loop stamped as locked ground-truth
    copper (``hot_loop_wiring=True``) + the E2/E4/E5 via stack, then route it and let
    Freerouting fulfil only the remainder (I2C / status / enable). The board routes
    0 unconnected / 0 error AND the deterministic hot-loop traces **survive** on the
    final routed board — the strategic 20 % is ground truth the router kept around,
    not a router accident.

    Building *with the flag* is the load-bearing part: the loop is locked copper on
    the board before the DSN export, so it rides through the SES round-trip
    untouched. (Injecting it only via ``autoroute(fixed_wires=)`` would NOT land it —
    Freerouting's SES echoes only the wires it adds, and the post-route ``stamp_fixed``
    is a no-op once pcbnew has re-serialized the board's net table to the name-only
    form. See design/phase17_session10_e3_findings_2026-06-09.md — NOT IN THE REPO,
    SR-1405.) On this
    ultra-compact placement the input caps abut the IC power pins, so the hot loop is
    near-zero-length and Freerouting adds no PMID/VBUS trace of its own — the pinned
    escape prefix IS the hot-loop copper; the deliverable is a clean route with the
    deterministic loop present, not a continuity win vs the free route."""
    _require_route()
    _register()
    spec = _spec()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622_golden"))[0]
    cli = KiCadCli()
    res = build_project(spec, tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622_golden"], extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=True),
                        hot_loop_wiring=True, return_vias=True,
                        thermal_via_field=True, wide_net_vias=True,
                        inner_links=True)
    pcb = Path(res["files"]["pcb"])
    assert res["layout_recipes"]["hot_loop_wiring_stamped"] >= 1
    assert res["layout_recipes"]["inner_links_stamped"] >= 8   # session 13
    # session 13: the emitted board now ALSO carries the inner-link tracks
    # (SW/SYS/GND/VBUS) — filter to the hot-loop nets for the survival check
    # (the old "no other tracks" premise is gone).
    hot_segs = [s for s in _hot_loop_segments(pcb) if s[0] in {"PMID", "VBUS"}]
    assert hot_segs

    # Session 13: everything is already ON the board (the build flags stamp
    # sequentially, inner links last) — route the pre-stamped copper directly.
    routed = tmp_path / "bq.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(), options={"threads": 1, "passes": 25},
                    timeout_s=540.0, out_pcb=routed)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    viol = rep.get("violations", [])
    # kicad-cli reports unconnected items under a TOP-LEVEL key, NOT inside
    # violations[] — reading violations[type=="unconnected_items"] is vacuous
    # (always empty). Found 2026-06-09; see phase17_datasheet_fidelity_experiments.
    # Session 13 honest floor: 2 (was 9) — the one-call build-flag stack +
    # inner links. Residue = BAT pad 8 / PMID pad 17 (the link-via slot
    # exhaustion tail). Jar-independent; no-regression ceiling, not zero.
    unconnected = rep.get("unconnected_items", []) or []
    assert len(unconnected) <= 2, f"{len(unconnected)} unconnected items: " + str(
        [u.get("description") for u in unconnected[:5]])
    assert [v for v in viol if v.get("severity") == "error"] == []

    # each stamped hot-loop trace survives on the final board — match by endpoint
    # proximity (refill re-serializes coords, stripping trailing zeros), both
    # directions (KiCad may swap a segment's start/end).
    routed_segs = _segment_endpoints(routed)

    def _close(p, q):
        return math.hypot(p[0] - q[0], p[1] - q[1]) < 0.02

    def _present(seg):
        _net, a, b = seg
        return any((_close(a, s[0]) and _close(b, s[1]))
                   or (_close(a, s[1]) and _close(b, s[0])) for s in routed_segs)
    assert all(_present(s) for s in hot_segs), "hot-loop ground truth lost in the route"


# --- E6: strategic-copper completeness gate ---------------------------------


def test_full_strategic_copper_is_complete(tmp_path):
    """E6: the full strategic-copper one-call build (planes + under-IC via field +
    per-cap returns + hot-loop wiring + SW inner drop) reads COMPLETE on the
    route-free completeness grader — every applicable datasheet element is present
    on the emitted board (the §4 Phase-C contract as a gate)."""
    _register()
    circ = parse_spec(_spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622_golden"))[0]
    pcb, _res = _build_flags(tmp_path, hot_loop_wiring=True, return_vias=True,
                             thermal_via_field=True, wide_net_vias=True)
    # via_field_floor 2 -> 1:
    # SR-1324: the floor was 2 until the geometric pad guard landed. One of those
    # two vias was drilled through U1 pad 1 (BTST) — a short kicad-cli DRC does
    # not report, so the count SR-1255 recorded included it. 1 is the honest number
    # for this no-exposed-pad WQFN-HR-18; SR-1325 may take it to N/A entirely.
    sc = grade_strategic_completeness(pcb, bound, circ, expected_layers=4,
                                      via_field_floor=1)
    assert sc.complete, sc.summary()
    # each element (E1-E5) present
    assert sc.planes_present and sc.planes_missing == []
    assert sc.layer_count_ok and sc.layer_count == 4
    assert sc.via_field_present and sc.via_field_count >= 1            # E2 (SR-1255, SR-1324)
    assert sc.return_vias_present and sc.return_vias_worst >= 2        # E4
    assert sc.hot_loop_present and sc.hot_loop_traces >= 1            # E3
    assert sc.sw_drop_present and sc.sw_inner_pour_present            # E5
    assert sc.sw_drop_vias >= 1


def test_completeness_gate_flags_missing_strategic_copper(tmp_path):
    """E6 (the gate has teeth): a recipe build WITHOUT the strategic-copper flags
    has the planes (the recipe pours them) but NO under-IC via field, return vias,
    hot loop, or SW drop — so the completeness grader reads NOT complete and names
    each missing element. A build that silently drops the strategic 20 % fails."""
    _register()
    circ = parse_spec(_spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622_golden"))[0]
    pcb = _build(tmp_path, recipes=("bq25622_golden",))           # no strategic flags
    sc = grade_strategic_completeness(pcb, bound, circ, expected_layers=4,
                                      via_field_floor=2)
    assert not sc.complete, sc.summary()
    assert sc.via_field_count == 0 and not sc.via_field_present
    assert (sc.return_vias_worst or 0) == 0 and not sc.return_vias_present
    assert sc.hot_loop_traces == 0 and not sc.hot_loop_present
    assert sc.sw_drop_vias == 0 and not sc.sw_drop_present
    # the planes ARE poured by the recipe even without the via/trace flags
    assert sc.planes_present


# --- B4: PGND plane stack ---------------------------------------------------


def test_pgnd_plane_stack_present(tmp_path):
    """B4 (§11.1): PGND poured on In1.Cu + B.Cu (the multi-layer ground concept —
    T5a single-layer slot is N/A on this single-GND-pin part, session 6).
    Route-flow fix 2026-06-16: PGND moved In2.Cu → In1.Cu (the layer directly under
    the top, matching the golden 4-layer stack; In2.Cu now carries the SW plane)."""
    pcb = _build(tmp_path)
    txt = pcb.read_text()
    zones = set(re.findall(r'\(net_name "([^"]*)"\)\s*\n\s*\(layer "([^"]+)"', txt))
    gnd_layers = {ly for nn, ly in zones if nn == "GND"}
    assert {"In1.Cu", "B.Cu"} <= gnd_layers, gnd_layers


def test_island_over_reference_plane(tmp_path):
    """B4: the SW/SYS islands sit over an adjacent GND reference plane (the
    route-free continuity check; full segment continuity needs a routed board)."""
    _register()
    bound, circ = _bound(), parse_spec(_spec(), strict=True)
    g = grade_pour_compliance(_build(tmp_path), bound, circ)
    assert g.islands
    assert all(i.over_reference_plane for i in g.islands), [
        (i.net, i.over_reference_plane) for i in g.islands]


# --- B5: ⭐ SW↔I2C keep-out, recipe-threaded + enforced ---------------------


def test_keepout_dru_emitted_for_recipe_victims(tmp_path):
    """B5: the recipe's explicit keep-out (SW vs SDA/SCL) is threaded into the
    build — the ``.kicad_dru`` bars the SDA/SCL victims from the SW loop zone
    (the generic detector's sensitive set omits an I2C bus, so before the
    threading this emitted nothing)."""
    _register()
    res = build_project(_spec(), tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622"], extra_lib_symbols=LIB_SYMBOLS)
    dru = Path(res["files"]["dru"])
    assert dru.exists(), res["files"]
    text = dru.read_text()
    assert "A.NetName == 'SDA'" in text and "A.NetName == 'SCL'" in text, text
    assert "(constraint disallow track via)" in text
    # the rules target the SW switch-node keep-out zone
    assert "insideArea('switcher_ko_" in text


def test_keepout_is_enforced_by_drc(tmp_path):
    """B5 acceptance: ``kicad-cli drc`` enforces the recipe keep-out on the genuine
    board — a clean board passes; an SDA track routed into the SW loop zone is
    flagged ``items_not_allowed`` by the recipe's own rule."""
    _register()
    pcb = _build(tmp_path)
    cli = KiCadCli()
    clean = cli.drc(pcb, report_path=tmp_path / "d0.json", schematic_parity=False)
    assert not any(v["type"] == "items_not_allowed"
                   for v in clean.report["violations"])

    # Stamp short SDA segments at several interior points of the SW keep-out zone
    # and assert at least one is flagged. (Each vertex pulled toward the centroid
    # is a robust interior probe — robust to a *non-convex* zone, which the polygon
    # centroid alone is not: the keep-out hull can grow an L-shape once the boot
    # cap joins the SW net near a corner, putting the bare centroid outside it.)
    txt = pcb.read_text()
    i = txt.find("switcher_ko_")
    assert i != -1, "no switcher keep-out zone emitted"
    blk = txt[i:i + 800]
    pts = [(float(a), float(b))
           for a, b in re.findall(r"\(xy ([-0-9.]+) ([-0-9.]+)\)", blk)]
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    sda = {b: int(a) for a, b in re.findall(r'\(net (\d+) "([^"]*)"\)', txt)}["SDA"]
    probes = [((px + cx) / 2.0, (py + cy) / 2.0) for px, py in pts] + [(cx, cy)]
    segs = "\n".join(
        f'  (segment (start {x - 0.15} {y}) (end {x + 0.15} {y}) '
        f'(width 0.2) (layer "F.Cu") (net {sda}))' for x, y in probes)
    pcb.write_text(txt.rstrip()[:-1] + "\n" + segs + "\n)\n")
    flagged = cli.drc(pcb, report_path=tmp_path / "d1.json", schematic_parity=False)
    not_allowed = [v for v in flagged.report["violations"]
                   if v["type"] == "items_not_allowed"]
    assert not_allowed, "no SDA track in the SW keep-out zone was flagged"


# --- B6: ⭐ the board WIRES UP — full route, 6-layer datasheet stack ----------


def _require_route():
    """Skip unless live Freerouting (jdk25) + a pcbnew-capable Python are present."""
    ok, reason = FreeroutingJarBackend().available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {reason}")
    try:
        find_kicad_python()
    except FileNotFoundError as exc:                 # no pcbnew for DSN export/import
        pytest.skip(f"DSN export unavailable: {exc}")


def _strip_zones_on_layers(text: str, layers: set[str]) -> str:
    """Remove paren-balanced ``(zone …)`` blocks whose ``(layer "X")`` is in
    ``layers`` — frees a copper layer of pour fill so the router can use it."""
    out, i = [], 0
    while i < len(text):
        j = text.find("(zone", i)
        if j == -1:
            out.append(text[i:]); break
        out.append(text[i:j])
        depth, k = 0, j
        while k < len(text):
            if text[k] == "(":
                depth += 1
            elif text[k] == ")":
                depth -= 1
                if depth == 0:
                    k += 1; break
            k += 1
        block = text[j:k]
        m = re.search(r'\(layer "([^"]+)"\)', block)
        if m and m.group(1) in layers:
            i = k
            while i < len(text) and text[i] in " \t":
                i += 1
            if i < len(text) and text[i] == "\n":
                i += 1
        else:
            out.append(block); i = k
    return "".join(out)


def _six_layer_spec() -> dict:
    """The genuine BQ sub-circuit on a 6-layer datasheet stack (2 PGND planes +
    4 signal layers, the §11 Top/PGND-inner/signal-inner/PGND-bottom concept)."""
    spec = copy.deepcopy(_spec())
    spec["board"] = {"layers": 6, "fab_profile": "jlcpcb_6layer"}
    return spec


@pytest.mark.freerouting
def test_genuine_6layer_board_wires_up(tmp_path):
    """⭐ THE wire-up acceptance: the genuine BQ25622 on a 6-layer datasheet stack
    ROUTES DRC-error-clean with the upstream-refusal unconnected floor held
    (see the floor comment below).

    Pipeline: build (PGND planes In2+B) → free F.Cu of the SYS/SW flood pours (not
    datasheet-faithful + they block top-layer routing; the GND planes + per-cap
    return vias carry the ground return) → per-cap GND return vias + SW via →
    Freerouting → refill zones.

    Connectivity is asserted with ``kicad-cli pcb drc`` (``unconnected_items``) —
    the manufacturability oracle. NOT a ``pcbnew GetUnconnectedCount`` ratsnest
    count, which does *not* credit pads connected through a filled copper plane and
    would falsely report the 8-pad GND net as unrouted (the session-9 measurement
    trap, documented in design/bq25622_wireup_and_golden_layout.md)."""
    _require_route()
    _register()
    spec = _six_layer_spec()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    cli = KiCadCli()

    # Pin front-C8: a recipe build now defaults the BTST boot cap to the BACK
    # (§11 pt 6), but this 6-layer ROUTING-STRESS acceptance (strips F.Cu zones,
    # tuned unconnected floor) validated the front-C8 route, and the backside
    # cap's BTST-connecting via is follow-on. The datasheet pour flow
    # (test_post_route_pour_flow_reaches_floor_one) validates backside routing.
    res = build_project(spec, tmp_path / "p", project_name="bq", place_board=True,
                        layout_recipes=["bq25622"], extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=False))
    pcb = Path(res["files"]["pcb"])
    pcb.write_text(_strip_zones_on_layers(pcb.read_text(), {"F.Cu"}))

    # Session 13: sequential pre-stamps + inner links (probes fill-aware).
    svias = generate_wide_net_vias(bound, circ, pcb, cli=cli)
    stamp_fixed_wiring_file(pcb, [], svias)
    rvias = generate_return_vias(bound, circ, pcb, cli=cli)
    stamp_fixed_wiring_file(pcb, [], rvias)
    assert len(rvias) >= 5                        # a return via per decoupling cap
    lwires, lvias = generate_inner_links(bound, circ, pcb, cli=cli)
    assert len(lvias) >= 4, f"inner links collapsed: {[(v.net, v.at_mm) for v in lvias]}"
    stamp_fixed_wiring_file(pcb, lwires, lvias)

    routed = tmp_path / "bq.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(), options={"threads": 1, "passes": 25},
                    timeout_s=540.0, out_pcb=routed)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    viol = rep.get("violations", [])
    # top-level key — violations[type=="unconnected_items"] is always empty.
    # Session 13 honest floor: 3 (13 → stamp_fixed no-op fix 5 → keep-out
    # escape clips 4 → inner links 3). Residue = BAT pad 8 / PMID pad 17
    # (link via slots exhausted at the 0.4 mm column pitch) + the VPULL
    # pull-up congestion pair. Jar-independent; see the FR-closure plan.
    # No-regression ceiling, not zero.
    #
    # SR-1906: this test carried a strict SR-307 xfail ("Freerouting produces no
    # SES") from 2026-07 until SR-1824 took the two poured inner layers (In1 GND,
    # In2 SW) away from signal routing. With them offered as routing layers the
    # test ran ~21 min and no SES came back (four commits, e548242b..06cabef2);
    # kept off them Freerouting 2.2.4 writes the SES in 9-18 s at the 5 um
    # margin, no fallback. Measured four times (ddc3b04c, 0d046cca, and the
    # SR-1906 per-class restriction before and after its rebase): 38 F.Cu
    # segments added, 0 on In1/In2, 0 DRC violations of any severity, and ONE
    # unconnected item -- U1 pad 16 [SW] against the stub at its own stamped
    # via. So the floor is ratcheted 3 -> 1.
    unconnected = rep.get("unconnected_items", []) or []
    assert len(unconnected) <= 1, f"{len(unconnected)} unconnected items: " + str(
        [[i.get("description") for i in u.get("items", [])] for u in unconnected[:5]])
    # SR-1906: the pass is a route, not an empty board that happens to be clean.
    pl_rep = out.get("plane_layers") or {}
    assert pl_rep.get("layers") == ["In1.Cu", "In2.Cu"] and pl_rep.get("restricted") is True
    assert pl_rep.get("segments_added") == {"In1.Cu": 0, "In2.Cu": 0}, pl_rep
    assert sum((pl_rep.get("segments_by_layer") or {}).values()) >= 30, pl_rep
    errors = [v for v in viol if v.get("severity") == "error"]
    assert errors == [], errors                  # DRC error-clean routed board


# --- Phase 17-A (2026-06-09): per-pin escape stubs + IC-clear keep-out -------


def test_pin_escape_stubs_generate_and_stamp_clean(tmp_path):
    """Every netted F.Cu pad of the genuine WQFN-HR-18 gets a DRC-clean escape
    stub (the route-stall bisect proved middle-of-row 0.4 mm-pitch pins cannot
    be track-attached by the router at standard clearance — the stub IS the
    attach; the router connects to its end). Stamping all survivors leaves the
    board DRC-error-clean."""
    from kicad_mcp.authoring.recipes import generate_pin_escape_stubs
    from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file

    _register()
    circ = parse_spec(_spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("bq25622_golden"))[0]
    res = build_project(_spec(), tmp_path / "p", project_name="bq",
                        place_board=True, layout_recipes=["bq25622_golden"],
                        extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=True))
    pcb = Path(res["files"]["pcb"])
    stubs = generate_pin_escape_stubs(bound, circ, pcb)
    # 11 netted pads (incl. both legs of the BTST corner L-pad); a couple may
    # shrink away against hard-anchored companions — require a strong majority.
    assert len(stubs) >= 8, [w.net for w in stubs]
    nets = {w.net for w in stubs}
    assert {"PMID", "VBUS", "BAT", "GND"} <= nets      # the bisect's irreducible 4
    for w in stubs:                                    # never wider than the pad
        assert w.width_mm <= 0.25
    stamp_fixed_wiring_file(pcb, stubs, [])
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False).report
    errs = [v for v in report.get("violations", [])
            if v.get("severity") == "error"]
    assert errs == [], errs


def test_switcher_keepout_clears_ic_pad_ring(tmp_path):
    """The quiet-zone keep-out centres on the inductor and is clipped past the
    IC courtyard (2026-06-09: the old loop-centroid circle covered U1, barring
    every pin attachment — including its own victim nets' pins — and walling
    the IC off in the exported DSN)."""
    import re

    pcb = _build(tmp_path, recipes=("bq25622_golden",))
    txt = pcb.read_text()
    i = txt.find("switcher_ko_L1")
    assert i != -1
    blk = txt[i:i + 3000]
    pts = [(float(a), float(b))
           for a, b in re.findall(r"\(xy ([-\d.]+) ([-\d.]+)\)", blk)]
    assert len(pts) >= 3
    # U1 anchor
    m = re.search(r'\(footprint[^(]*[\s\S]{0,400}?'
                  r'\(property "Reference" "U1"', txt)
    fm = re.search(r"\(at ([-\d.]+) ([-\d.]+)",
                   txt[txt.rfind('(footprint "', 0, txt.find(
                       '(property "Reference" "U1"')):])
    ux, uy = float(fm.group(1)), float(fm.group(2))
    # no keep-out vertex inside the IC courtyard core (±1.55 mm + the 0.3
    # breathing margin the emitter adds)
    inside = [(x, y) for x, y in pts
              if abs(x - ux) < 1.55 and abs(y - uy) < 1.55]
    assert inside == [], inside


@pytest.mark.freerouting
# SR-2085 dropped this mark (courtyards in the DSN reached the floor, residue SCL
# pad 13). SR-2513 puts it back: since SR-2832 (a5c0f54d) re-seats C4/C5/L1 (U1's
# corner pads 10/14 resolve to their smaller leg) the route leaves 2 -- SDA
# U1.12-R1.1 and PMID pad 17. 1 on its parent 439719ee, 2 on a5c0f54d, main
# 4db96042, PR SR-2934's head, and nightly 45253744370 + 45469523933 (FR 2.5.0).
@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason=("SR-2513 known red on nightly-heavy freerouting-bbox since SR-2832: "
            "2 unconnected (SDA U1.12, PMID U1.17) vs the floor of 1 -- U1 fine-pitch "
            "escapes Freerouting cannot solve. An XPASS is news: drop this mark."))
def test_post_route_pour_flow_reaches_floor_one(tmp_path):
    """⭐ Session 15-16 capstone (rounds 7-12, 2026-06-12): the POST-ROUTE
    POUR flow reaches **floor 1** — the first sub-2 unconnected count in the
    program. The flow inverts the zone strategy: NO SW copper on In2 before
    routing (In2 belongs to the router), then the datasheet's compact
    switch-node island + the F.Cu ground flood are poured AFTER routing
    ("pour ground last"; KiCad fill is subtractive so post-route pours are
    DRC-safe by construction and Freerouting never saw them as obstacles).

    Load-bearing pieces, each measured against its own failure round (full
    ledger: design/phase17_session14_inner_link_dogleg_2026-06-12.md):
    - ground-first probing in generate_inner_links (round 12: ground's
      via is the cheapest claim; probing it last made it the starvation
      victim of the corridor shuffle),
    - rescue-ability wide-net order VBUS, PMID, SYS, BAT, SW (round 10:
      starving SYS costs 3+ pairs — its caps are island-walled, FR cannot
      rescue them; SW yields, a planned pour serves it anywhere),
    - planned_pours (round 9: pad 16's via is accepted because the island
      poured over it post-route makes it real; rounds 7-8: a bare via into
      a floating island is honestly rejected),
    - the merged (NOT per-cluster) island outline bridging U1.16 + L1
      through their vias.

    Residue floor 1 = the PMID pad-17 exit (clean via, no displacement-free
    In2 exit — the round-3/4 router-displacement bound). BAT pad 8 closes
    via Freerouting itself once In2 is free — the ideal division of labour.
    """
    _require_route()
    _register()
    from dataclasses import replace as _replace

    from kicad_mcp.autorouter.fixed_wiring import stamp_zone_pours_file
    from kicad_mcp.authoring.recipes.hot_loop import planned_pour_outline

    spec = _spec()
    circ = parse_spec(spec, strict=True)
    rec = library_recipe("bq25622_golden")
    rec_nosw = _replace(rec, pours=[p for p in rec.pours
                                    if "SW" not in (p.net_role or "")])
    bound = bind_recipe(circ, rec_nosw)[0]
    # rescue-ability slot order (see docstring)
    order = {"VBUS": 0, "PMID": 1, "SYS": 2, "BAT": 3, "SW": 4}
    bound.wide_nets.sort(
        key=lambda wn: order.get(wn[1].rsplit("/", 1)[-1].upper(), 9))
    cli = KiCadCli()

    res = build_project(spec, tmp_path / "p", project_name="bq",
                        place_board=True, layout_recipes=[rec_nosw],
                        extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=True))
    pcb = Path(res["files"]["pcb"])
    # In2 must be EMPTY pre-route: the wide_nets inner-drop islands (T2) are
    # what the post-route island replaces (recipe `pours` filtering alone
    # does not remove them — measured round 8)
    pcb.write_text(_strip_zones_on_layers(pcb.read_text(), {"In2.Cu"}))

    for gen in (generate_wide_net_vias, generate_return_vias):
        stamp_fixed_wiring_file(pcb, [], gen(bound, circ, pcb, cli=cli))
    sw_outline = planned_pour_outline(circ, pcb, "SW", margin_mm=1.0)
    assert sw_outline is not None
    lwires, lvias = generate_inner_links(
        bound, circ, pcb, cli=cli, planned_pours={"SW": [sw_outline]})
    stamp_fixed_wiring_file(pcb, lwires, lvias)

    routed = tmp_path / "bq.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(),
                    options={"threads": 1, "passes": 25},
                    timeout_s=540.0, out_pcb=routed)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    gm = re.search(r'\(gr_rect\s*\(start ([-\d.]+) ([-\d.]+)\)'
                   r'\s*\(end ([-\d.]+) ([-\d.]+)\)', routed.read_text())
    bx0, by0, bx1, by1 = (float(gm.group(i)) for i in range(1, 5))
    stamp_zone_pours_file(routed, [
        # the planned island, verbatim — island_removal 1 so fragmentation
        # would be REPORTED, not silently dropped
        {"net": "SW", "layer": "In2.Cu", "outline": sw_outline,
         "island_removal_mode": 1},
        # the datasheet-typical top ground flood
        {"net": "GND", "layer": "F.Cu", "island_removal_mode": 0,
         "outline": [(bx0 + 0.3, by0 + 0.3), (bx1 - 0.3, by0 + 0.3),
                     (bx1 - 0.3, by1 - 0.3), (bx0 + 0.3, by1 - 0.3)]},
    ])
    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    unconnected = rep.get("unconnected_items", []) or []
    assert len(unconnected) <= 1, f"{len(unconnected)} unconnected: " + str(
        [" | ".join(it.get("description", "") for it in u.get("items", []))
         for u in unconnected])
    assert [v for v in rep.get("violations", [])
            if v.get("severity") == "error"] == []


@pytest.mark.freerouting
# SR-2085 dropped this mark (courtyards in the DSN reached the floor, residue SCL
# pad 13). SR-2513 puts it back: since SR-2832 (a5c0f54d) re-seats C4/C5/L1 (U1's
# corner pads 10/14 resolve to their smaller leg) the route leaves 2 -- SDA
# U1.12-R1.1 and PMID pad 17. 1 on its parent 439719ee, 2 on a5c0f54d, main
# 4db96042, PR SR-2934's head, and nightly 45253744370 + 45469523933 (FR 2.5.0).
@pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason=("SR-2513 known red on nightly-heavy freerouting-bbox since SR-2832: "
            "2 unconnected (SDA U1.12, PMID U1.17) vs the floor of 1 -- U1 fine-pitch "
            "escapes Freerouting cannot solve. An XPASS is news: drop this mark."))
def test_local_power_pours_datasheet_top_layer(tmp_path):
    """⭐ Phase 18 capstone — the DATASHEET-FIDELITY top layer (Fig 11-2): the
    post-route GND flood with **local F.Cu power pours carved out around each
    cap+pin cluster** (VBUS / SYS / BAT / REGN), the datasheet's "top layer =
    PGND fill + local power islands" pattern — instead of thin power traces in
    bare copper.

    Builds on ``test_post_route_pour_flow_reaches_floor_one``: identical
    build→stamp→route, then the post-route pour set GAINS the four local power
    pours (priority 5 over the flood). Measured 2026-06-12 (parallel per-net
    probes, `scratch/lpp_*`): each of the four pours forms ONE connected island
    and the floor + DRC are unchanged from the floor-one capstone. PMID is
    deliberately EXCLUDED — its pin-17 patch is walled off its cap region by the
    VBUS/SW corridor vias, so its pour splits (the floor-1 residue; phase-18
    ledger). Render: `renders/phase18/local-pours-2026-06-12/combo_top_F_Cu.png`.
    """
    _require_route()
    _register()
    from dataclasses import replace as _replace

    from kicad_mcp.autorouter.fixed_wiring import stamp_zone_pours_file
    from kicad_mcp.authoring.recipes.hot_loop import (
        local_power_pour_specs, planned_pour_outline)

    spec = _spec()
    circ = parse_spec(spec, strict=True)
    rec = library_recipe("bq25622_golden")
    rec_nosw = _replace(rec, pours=[p for p in rec.pours
                                    if "SW" not in (p.net_role or "")])
    bound = bind_recipe(circ, rec_nosw)[0]
    order = {"VBUS": 0, "PMID": 1, "SYS": 2, "BAT": 3, "SW": 4}
    bound.wide_nets.sort(
        key=lambda wn: order.get(wn[1].rsplit("/", 1)[-1].upper(), 9))
    cli = KiCadCli()

    res = build_project(spec, tmp_path / "p", project_name="bq",
                        place_board=True, layout_recipes=[rec_nosw],
                        extra_lib_symbols=LIB_SYMBOLS,
                        placer=BoardPlacerConfig(backside_opposite=True))
    pcb = Path(res["files"]["pcb"])
    pcb.write_text(_strip_zones_on_layers(pcb.read_text(), {"In2.Cu"}))
    for gen in (generate_wide_net_vias, generate_return_vias):
        stamp_fixed_wiring_file(pcb, [], gen(bound, circ, pcb, cli=cli))
    sw_outline = planned_pour_outline(circ, pcb, "SW", margin_mm=1.0)
    lwires, lvias = generate_inner_links(
        bound, circ, pcb, cli=cli, planned_pours={"SW": [sw_outline]})
    stamp_fixed_wiring_file(pcb, lwires, lvias)

    routed = tmp_path / "bq.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(),
                    options={"threads": 1, "passes": 25},
                    timeout_s=540.0, out_pcb=routed)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    gm = re.search(r'\(gr_rect\s*\(start ([-\d.]+) ([-\d.]+)\)'
                   r'\s*\(end ([-\d.]+) ([-\d.]+)\)', routed.read_text())
    bx0, by0, bx1, by1 = (float(gm.group(i)) for i in range(1, 5))
    # the local-pour nets come from the recipe (`local_power_pours` roles,
    # resolved by the binder) — VBUS/SYS/BAT/REGN; PMID is omitted there (it
    # fragments at the corridor — the floor-1 residue).
    power_nets = list(bound.local_power_pour_nets)
    assert set(power_nets) == {"VBUS", "SYS", "BAT", "REGN"}, power_nets
    pours = [
        {"net": "SW", "layer": "In2.Cu", "outline": sw_outline,
         "island_removal_mode": 1},
        {"net": "GND", "layer": "F.Cu", "island_removal_mode": 0,
         "outline": [(bx0 + 0.3, by0 + 0.3), (bx1 - 0.3, by0 + 0.3),
                     (bx1 - 0.3, by1 - 0.3), (bx0 + 0.3, by1 - 0.3)]},
    ] + local_power_pour_specs(circ, routed, power_nets)
    assert {p["net"] for p in pours} >= {"VBUS", "SYS", "BAT", "REGN"}, \
        f"local power pours not generated: {[p['net'] for p in pours]}"
    stamp_zone_pours_file(routed, pours)
    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    unconnected = rep.get("unconnected_items", []) or []
    # floor held at the floor-one residue (PMID), and NO local power pour
    # fragmented into an unconnected zone.
    descs = [it.get("description", "") for u in unconnected
             for it in u.get("items", [])]
    assert len(unconnected) <= 1, f"floor regressed: {descs}"
    for net in ("VBUS", "SYS", "BAT", "REGN"):
        assert not any(f"Zone [{net}]" in d for d in descs), \
            f"{net} local pour fragmented: {descs}"
    assert [v for v in rep.get("violations", [])
            if v.get("severity") == "error"] == []
    # the four local power pours are present on F.Cu. Post-SES refilled boards
    # carry the NAME-form zone token `(net "X")` (no numeric net table → no
    # `(net_name …)` line), so match either token form per F.Cu zone block.
    zone_nets = set()
    for blk in routed.read_text().split("(zone")[1:]:
        head = blk[:200]
        if '(layer "F.Cu")' not in head:
            continue
        m = re.search(r'\(net(?:_name)? "([^"]+)"', head)
        if m:
            zone_nets.add(m.group(1))
    assert {"VBUS", "SYS", "BAT", "REGN"} <= zone_nets, zone_nets


# --- datasheet-intent placement objective wired into the build path ---------


def _build_hpwl(tmp_path) -> Path:
    """``place_intent=False`` — the plain HPWL cascade (intent placement is now the
    default for recipe builds)."""
    _register()
    res = build_project(_spec(), tmp_path / "hpwl", project_name="bq",
                        place_board=True, layout_recipes=["bq25622"],
                        place_intent=False, extra_lib_symbols=LIB_SYMBOLS)
    return Path(res["files"]["pcb"])


def test_intent_default_lifts_score_without_hurting_loop(tmp_path):
    """Datasheet-intent placement is the DEFAULT for recipe builds, made safe by
    the figure-anchor + real-loop gate. On bq25622 it must (a) place ON PAR WITH the
    HPWL opt-out on the datasheet rubric, (b) NOT regress the real commutation-loop
    inductance reduction (the loop gate), and (c) stay DRC-clean.

    ON-PAR, not strictly-greater: when this test was written (b4f09e3) the intent
    refine measurably beat HPWL (0.758 vs 0.738). Since then the placer gained strong
    DETERMINISTIC passes (tight-decap tucking, device-pin cap bridging, output-cap
    rows) that dominate bq's layout regardless of the refine OBJECTIVE, so the intent
    and HPWL builds now converge to nearly the same board — every datasheet-rubric
    term is identical except the hot loop, which differs only by placement noise
    (~0.08 nH on one cap). The headline guarantee is that intent does not REGRESS the
    rubric vs HPWL; the loop is independently protected by the real-loop gate below.
    Measured: intent ~0.732 vs hpwl ~0.738 (within tol), loop reduction >15% vs the
    no-recipe baseline, DRC 0."""
    from kicad_mcp.authoring.recipes.datasheet_intent import score_datasheet_intent
    _register()
    circ = parse_spec(_spec(), strict=True)
    bound = _bound()
    intent_pcb = _build(tmp_path)                       # default ⇒ intent+anchor+gate
    intent = score_datasheet_intent(intent_pcb, bound, circ).placement_score
    hpwl = score_datasheet_intent(_build_hpwl(tmp_path), bound, circ).placement_score
    assert intent >= hpwl - 0.02, \
        f"default(intent) {intent} should be on par with hpwl {hpwl}"
    # real hot loop is protected by the gate: recipe build beats its no-recipe
    # baseline. SR-1349 — that baseline is the SHIPPED default now, not the pinned
    # pre-SR-1230 cascade, and the claim is made on the comparable quantity
    # (placement loop 4.5235 vs 6.9789 nH, +35.2 %).
    base = build_project(_spec(), tmp_path / "base", project_name="bq",
                         place_board=True, extra_lib_symbols=LIB_SYMBOLS)
    cmp = compare_grades(grade_recipe_compliance(intent_pcb, bound, circ),
                         grade_recipe_compliance(Path(base["files"]["pcb"]), bound, circ))
    assert cmp.placement_inductance_reduction_pct > 15.0, cmp.to_dict()
    assert cmp.hot_loop_placement_inductance_nh[0] <= _MAX_HOT_LOOP_NH, cmp.to_dict()
    report = KiCadCli().drc(intent_pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    assert [v for v in report.report["violations"] if v.get("severity") == "error"] == []
