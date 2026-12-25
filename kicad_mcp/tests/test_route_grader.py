"""Phase 17 E3 — the route-level recipe grader (C5 continuity + SW→victim clearance).

The placement grader (D6, ``test_recipe_grader.py``) is blind to two outcomes
that only exist after a route: reference-plane continuity under the high-di/dt
nets, and the realized switch-node→victim clearance. This grades both on a
routed ``.kicad_pcb`` and checks the anti-Goodhart gate: the recipe route must
beat its own unconstrained autoroute.

The TPS61235 boost is the unblocking fixture (the BQ25622 one couldn't show
either dimension — no SW net, and its 6-layer PGND-on-In2 stack leaves the
4-layer build's F.Cu signals with no adjacent GND → continuity 0.0). The
TPS61235 recipe pours GND on **In1** (adjacent to the F.Cu signal layer) and the
part has a real **SW** net, so both dimensions are demonstrable. The IC footprint
is the REAL ``RWL0009A`` (VQFN-HR, 2.5×2.5 mm 9-terminal, generated from TI's land pattern, #445).

Offline tests grade committed routed boards (deterministic, no Freerouting). The
end-to-end ``freerouting``-marked test builds + routes both boards live and
asserts the recipe beats the baseline.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.recipes import (
    bind_recipe, compare_route_grades, grade_route_compliance,
    keepout_crosstalk_rules, library_recipe,
)
from kicad_mcp.authoring.recipes.route_grader import (
    ClearanceGrade, NetContinuityGrade, RouteGrade,
)
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

# The real TPS61235PRWLR symbol (real symbol + RWL0009A footprint) from T2.
from .test_sw_inner_layer import LIB_SYMBOLS, _LIB_ID

_DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"
_FOOTPRINT = _DATASET / "footprints.pretty" / "RWL0009A.kicad_mod"

# TPS61235P boost (phase-11 ground truth), U1 pins by VQFN-HR number:
# PGND=1 SW=2 VIN=3 CC=4 AGND=5 FB=6 EN=7 INACT=8 VOUT=9.  FB is tied to VOUT on
# the fixed-output variant. The IC uses the real RWL0009A land pattern.
_SPEC = {
    "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
    "parts": [
        {"ref": "U1", "value": "TPS61235PRWLR", "footprint": "RWL0009A",
         "symbol": _LIB_ID},
        {"ref": "L1", "value": "2.2uH", "footprint": "1206"},
        {"ref": "C1", "value": "10uF", "footprint": "0603"},
        {"ref": "C2", "value": "22uF", "footprint": "0805"},
        {"ref": "C3", "value": "22uF", "footprint": "0805"},
        {"ref": "C4", "value": "22uF", "footprint": "0805"},
        {"ref": "R1", "value": "100k", "footprint": "0402"},
        {"ref": "C5", "value": "100pF", "footprint": "0402"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"], ["U1", "7"], ["C1", "1"], ["L1", "1"]]},
        {"name": "SW", "nodes": [["U1", "2"], ["L1", "2"]]},
        {"name": "VOUT", "nodes": [["U1", "9"], ["U1", "6"],
                                   ["C2", "1"], ["C3", "1"], ["C4", "1"]]},
        {"name": "CC", "nodes": [["U1", "4"], ["R1", "1"], ["C5", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["U1", "5"], ["C1", "2"], ["C2", "2"],
                                  ["C3", "2"], ["C4", "2"], ["R1", "2"], ["C5", "2"]]},
    ],
}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: restore FOOTPRINT_CATALOG/DEFAULT_SYMBOL_FOR_FOOTPRINT["RWL0009A"]
    once this module's tests are done — ``_register_footprint()`` below has no
    teardown of its own."""
    with seeded_footprints("RWL0009A"):
        yield


def _register_footprint():
    """Register the real RWL0009A land pattern in the emitter catalog (idempotent)."""
    if "RWL0009A" in pcb_writer.FOOTPRINT_CATALOG:
        return
    fp = parse_kicad_mod(_FOOTPRINT)
    entry, warns = footprint_to_catalog_entry(fp)
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG["RWL0009A"] = entry
    # Fallback default (overridden by U1's explicit real symbol) — keeps the
    # global catalog invariant (test_default_symbol_covers_every_multipin_family).
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(
        "RWL0009A", "Connector_Generic:Conn_01x09")


def _bound():
    _register_footprint()
    return bind_recipe(_SPEC, library_recipe("tps61235"))[0]


# --- offline: the recipe → route-steering rules ----------------------------


def test_keepout_rules_target_only_sensitive_victims():
    """The recipe keep-out is SW→[FB, CC]; FB resolves to VOUT (tied on the fixed
    variant). VOUT is a hot-loop/wide power net the output caps must hug — pushing
    SW away from it strands the route — so it is filtered out, leaving only the
    genuine sensitive control net (CC)."""
    bound = _bound()
    # binder resolves the keep-out victims to nets, including the FB→VOUT collapse
    assert bound.keepout_nets[0] == "SW"
    assert set(bound.keepout_nets[1]) == {"VOUT", "CC"}
    rules = keepout_crosstalk_rules(bound)
    assert [r.victim for r in rules] == ["CC"]
    assert rules[0].aggressor == "SW"
    assert rules[0].min_spacing_mm > 0


# --- offline: grade committed routed boards --------------------------------


def test_grade_recipe_board_has_continuity_and_clearance():
    bound = _bound()
    g = grade_route_compliance(_DATASET / "recipe.routed.kicad_pcb", bound)
    assert g.reference_nets == ["GND"]            # recipe pours GND on In1+B.Cu
    # the recipe's adjacent-layer GND plane gives the signals a continuous return
    assert g.mean_continuity == 1.0
    assert g.worst_continuity == 1.0
    # SW↔CC clearance is graded (the sensitive victim); VOUT is not
    assert [c.victim for c in g.clearances] == ["CC"]
    assert g.min_keepout_clearance_mm is not None and g.min_keepout_clearance_mm > 1.0


def test_grade_baseline_board_has_no_return_plane():
    bound = _bound()
    g = grade_route_compliance(_DATASET / "baseline.routed.kicad_pcb", bound)
    # unconstrained build pours no plane → no adjacent GND → zero continuity
    assert g.mean_continuity == 0.0
    assert all(c.coverage == 0.0 for c in g.continuity)
    # SW↔CC still routes somewhere with an incidental clearance
    assert g.min_keepout_clearance_mm is not None


def test_recipe_beats_baseline_on_committed_routes():
    """The anti-Goodhart gate on the frozen routed fixtures."""
    bound = _bound()
    rg = grade_route_compliance(_DATASET / "recipe.routed.kicad_pcb", bound)
    bg = grade_route_compliance(_DATASET / "baseline.routed.kicad_pcb", bound)
    cmp = compare_route_grades(rg, bg)
    assert cmp.continuity_improved          # 1.0 vs 0.0
    assert cmp.clearance_improved           # SW↔CC pushed apart by the keep-out
    assert not cmp.clearance_regressed
    assert cmp.beats_baseline


# --- offline: the comparison gate logic ------------------------------------


def _grade(cont, clear_mm=None, isolated=False):
    g = RouteGrade(ic_ref="U1", ic_value="X", reference_nets=["GND"])
    g.continuity = [NetContinuityGrade("VOUT", 4, cont, cont == 1.0)]
    g.mean_continuity = cont
    g.worst_continuity = cont
    if clear_mm is not None or isolated:
        g.clearances = [ClearanceGrade("SW", "CC", clear_mm,
                                       coplanar=not isolated, both_routed=True)]
    g.min_keepout_clearance_mm = clear_mm
    g.switch_isolated = isolated
    return g


def test_gate_requires_continuity_gain():
    # continuity equal → not a win even if clearance improved
    cmp = compare_route_grades(_grade(1.0, 2.0), _grade(1.0, 1.0))
    assert not cmp.continuity_improved
    assert not cmp.beats_baseline


def test_gate_fails_on_clearance_regression():
    # continuity up but the recipe brought SW↔CC closer → trade-off rejected
    cmp = compare_route_grades(_grade(1.0, 0.4), _grade(0.0, 1.1))
    assert cmp.continuity_improved
    assert cmp.clearance_regressed
    assert not cmp.beats_baseline


def test_full_isolation_ranks_above_any_finite_clearance():
    # SW routed entirely off the victim's layers beats a finite same-layer gap
    cmp = compare_route_grades(_grade(1.0, None, isolated=True), _grade(0.0, 1.1))
    assert cmp.clearance_improved
    assert not cmp.clearance_regressed
    assert cmp.beats_baseline


def test_gate_passes_clean_double_win():
    cmp = compare_route_grades(_grade(1.0, 2.0), _grade(0.0, 1.1))
    assert cmp.beats_baseline


# --- end-to-end: build + live route + grade --------------------------------


@pytest.mark.freerouting
def test_recipe_route_beats_baseline_live(tmp_path):
    """Build the TPS61235 recipe + unconstrained boards, route both live, and
    assert the recipe beats the baseline on continuity + SW↔CC clearance."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
    from kicad_mcp.autorouter.orchestrator import autoroute

    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(f"Freerouting not available: {why}")

    bound = _bound()
    rules = keepout_crosstalk_rules(bound)

    # #877: both boards from the search engine's sheet, whose net names are the spec's.
    # A small sheet now goes to the rule layout by default (#771); its names are #788's.
    recipe_pcb = Path(build_project(
        _SPEC, tmp_path / "recipe", project_name="tps61235", sheet_layout="search",
        place_board=True, layout_recipes=["tps61235"],
        wide_net_escapes=True,                # let FR finish the wide VOUT/SW
        extra_lib_symbols=LIB_SYMBOLS)["files"]["pcb"])
    base_pcb = Path(build_project(
        _SPEC, tmp_path / "base", project_name="tps61235", sheet_layout="search",
        place_board=True, extra_lib_symbols=LIB_SYMBOLS)["files"]["pcb"])

    r_routed = tmp_path / "recipe.routed.kicad_pcb"
    b_routed = tmp_path / "base.routed.kicad_pcb"
    rr = autoroute(recipe_pcb, be, options={"passes": 10}, out_pcb=r_routed,
                   timeout_s=400, si_crosstalk_rules=rules)
    br = autoroute(base_pcb, be, options={"passes": 10}, out_pcb=b_routed, timeout_s=400)
    assert rr.get("ok"), rr
    assert br.get("ok"), br

    rg = grade_route_compliance(r_routed, bound)
    bg = grade_route_compliance(b_routed, bound)
    cmp = compare_route_grades(rg, bg)

    # the recipe's adjacent-layer GND plane gives a continuous return; the
    # unconstrained build has none.
    assert rg.mean_continuity and rg.mean_continuity > bg.mean_continuity
    assert cmp.beats_baseline, cmp.to_dict()
