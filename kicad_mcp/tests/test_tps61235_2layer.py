"""Phase 19 S2 — the 2-LAYER datasheet-faithful TPS61235 (SLVSCK4A Fig 39).

The datasheet layout is a TWO-layer board: top = signals + power copper, bottom
= a solid GND plane via-stitched. This variant (recipe ``tps61235_2layer``)
emulates that directly — vs the 4-layer ``tps61235`` recipe + its SW-inner-layer
feature (an over-engineering beyond the datasheet). The reference circuit here is
datasheet-faithful: FB is a feedback-divider tap (VOUT→R5→FB→R6→GND) and EN a
pull-up (R7), so the control pins stay OFF the power rails and the VOUT/VIN power
islands are compact power clusters.

Two layers of coverage:
* fast (default): the recipe binds 2-layer (GND plane on B.Cu, local_power_pours
  → VOUT/VIN), and the post-build power islands form ONE clean F.Cu zone each
  (not fragmented) over the bottom GND plane, DRC-error clean.
* ``@freerouting`` capstone: the full board routes to floor 1 (the lone SW
  airwire at the inductor — an inductor-orientation placement detail, documented
  in the ledger), DRC-clean, with the VOUT/VIN islands fully connected and the
  B.Cu GND plane intact.

Ledger: design/phase19_s2_tps61235_2layer_2026-06-13.md.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.recipes.hot_loop import local_power_pour_specs
from kicad_mcp.autorouter.fixed_wiring import (stamp_fixed_wiring_file,
                                               stamp_zone_pours_file)
from kicad_mcp.cli import KiCadCli
from tests.conftest import seeded_footprints

# Reuse the genuine TPS61235PRWLR symbol + RWL0009A land-pattern registration.
sys.path.insert(0, str(Path(__file__).parent))
import test_sw_inner_layer as _t6   # noqa: E402

_register = _t6._register


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """Restore the RWL0009A catalog entry ``_register()`` seeds once this
    module is done, so it cannot leak into later tests in the same worker
    (#445: it moved the switcher keep-out corpus hash)."""
    with seeded_footprints("RWL0009A"):
        yield


LIB_SYMBOLS = _t6.LIB_SYMBOLS
_FP = _t6._FP
_LIB_ID = _t6._LIB_ID


def _spec() -> dict:
    """The 2-layer datasheet TPS61235 boost (Fig 39). Control pins are kept off
    the power rails: FB via a divider (R5/R6), EN via a pull-up (R7)."""
    return {
        "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
        "parts": [
            {"ref": "U1", "value": "TPS61235PRWLR", "footprint": _FP, "symbol": _LIB_ID},
            {"ref": "L1", "value": "2.2uH", "footprint": "1206"},
            {"ref": "C1", "value": "10uF", "footprint": "0603"},     # VIN decouple
            {"ref": "C2", "value": "22uF", "footprint": "0805"},     # VOUT
            {"ref": "C3", "value": "22uF", "footprint": "0805"},     # VOUT
            {"ref": "C4", "value": "22uF", "footprint": "0805"},     # VOUT
            {"ref": "R1", "value": "100k", "footprint": "0402"},     # CC resistor
            {"ref": "C5", "value": "100pF", "footprint": "0402"},    # CC
            {"ref": "R5", "value": "100k", "footprint": "0402"},     # FB divider top
            {"ref": "R6", "value": "30k", "footprint": "0402"},      # FB divider bottom
            {"ref": "R7", "value": "100k", "footprint": "0402"},     # EN pull-up
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "3"], ["C1", "1"], ["L1", "1"], ["R7", "1"]]},
            {"name": "SW", "nodes": [["U1", "2"], ["L1", "2"]]},
            {"name": "VOUT", "nodes": [["U1", "9"], ["C2", "1"], ["C3", "1"],
                                       ["C4", "1"], ["R5", "1"]]},
            {"name": "FB", "nodes": [["U1", "6"], ["R5", "2"], ["R6", "1"]]},
            {"name": "EN", "nodes": [["U1", "7"], ["R7", "2"]]},
            {"name": "CC", "nodes": [["U1", "4"], ["R1", "1"], ["C5", "1"]]},
            {"name": "GND", "nodes": [["U1", "1"], ["U1", "5"], ["C1", "2"], ["C2", "2"],
                                      ["C3", "2"], ["C4", "2"], ["R1", "2"], ["C5", "2"],
                                      ["R6", "2"]]},
        ],
    }


def _bound():
    _register()
    return bind_recipe(parse_spec(_spec(), strict=True),
                       library_recipe("tps61235_2layer"))[0]


def _fcu_zone_nets(text: str) -> list[str]:
    nets = []
    for blk in text.split("(zone")[1:]:
        head = blk[:240]
        if '(layer "F.Cu")' not in head:
            continue
        m = re.search(r'\(net(?:_name)? "([^"]+)"', head)
        if m:
            nets.append(m.group(1))
    return nets


# --- fast: the 2-layer datasheet structure ---------------------------------


def test_recipe_binds_2layer_datasheet():
    """The 2-layer recipe binds: a single B.Cu GND plane (no inner layers) and
    VOUT/VIN as local power islands — the Fig-39 stack."""
    b = _bound()
    assert b.ic_ref == "U1" and not b.unresolved, \
        [(u.role, u.reason) for u in b.unresolved]
    poured = {ps.net_role: ps.layers for ps, _net in b.pours}
    assert poured == {"PGND": ["B.Cu"]}                  # one bottom GND plane
    assert set(b.local_power_pour_nets) == {"VOUT", "VIN"}


def test_power_islands_pour_clean(tmp_path):
    """Post-build, each power island is ONE clean F.Cu zone over the bottom GND
    plane (not fragmented) and DRC-error clean. local_power_pour_specs scopes the
    island to the power cluster, excluding the FB/EN resistor taps (which connect
    by trace), so a divider tap can't drag the hull across the IC. No FR route —
    the rails are realized as pours/islands (the corpus convention)."""
    _register()
    circ = parse_spec(_spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235_2layer"))[0]
    res = build_project(_spec(), tmp_path / "p", project_name="t61235_2L",
                        place_board=True, layout_recipes=["tps61235_2layer"],
                        extra_lib_symbols=LIB_SYMBOLS)
    pcb = Path(res["files"]["pcb"])
    pours = local_power_pour_specs(circ, pcb, list(bound.local_power_pour_nets),
                                   margin_mm=0.5)
    assert {p["net"] for p in pours} == {"VOUT", "VIN"}
    cli = KiCadCli()
    stamp_zone_pours_file(pcb, pours)
    cli.refill_zones(pcb)
    rep = cli.drc(pcb, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    assert [v for v in rep.get("violations", [])
            if v.get("severity") == "error"] == []
    text = pcb.read_text()
    fcu = _fcu_zone_nets(text)
    # each power island is exactly ONE F.Cu zone (a single clean island, not a
    # fragmented fill)
    assert fcu.count("VOUT") == 1, fcu
    assert fcu.count("VIN") == 1, fcu
    # GND is the bottom plane, not on top
    bcu = [n for blk in text.split("(zone")[1:] if '(layer "B.Cu")' in blk[:240]
           for n in re.findall(r'\(net(?:_name)? "([^"]+)"', blk[:240])]
    assert "GND" in bcu


# --- capstone: the full datasheet board routes (floor 1) -------------------


@pytest.mark.freerouting
def test_2layer_datasheet_routes_floor_one(tmp_path):
    """⭐ The 2-layer datasheet board: build → GND stitch → FR-route → post-route
    VOUT/VIN power islands → refill reaches floor 1 (the lone SW airwire at the
    inductor — an inductor-orientation placement detail), DRC-error clean, with
    the power islands fully connected (no fragment) and the B.Cu GND plane
    intact. The Fig-39 top-layer power-island move on the native 2-layer stack."""
    from kicad_mcp.authoring.recipes import generate_return_vias
    from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute

    _t6._require_route() if hasattr(_t6, "_require_route") else None
    _register()
    circ = parse_spec(_spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235_2layer"))[0]
    cli = KiCadCli()
    res = build_project(_spec(), tmp_path / "p", project_name="t61235_2L",
                        place_board=True, layout_recipes=["tps61235_2layer"],
                        extra_lib_symbols=LIB_SYMBOLS)
    pcb = Path(res["files"]["pcb"])
    stamp_fixed_wiring_file(pcb, [], generate_return_vias(bound, circ, pcb, cli=cli))

    routed = tmp_path / "t61235_2L.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(),
                    options={"threads": 1, "passes": 25},
                    timeout_s=300.0, out_pcb=routed)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    pours = local_power_pour_specs(circ, routed, ["VOUT", "VIN"], margin_mm=0.5)
    stamp_zone_pours_file(routed, pours)
    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    unc = rep.get("unconnected_items", []) or []
    descs = [it.get("description", "") for u in unc for it in u.get("items", [])]
    assert len(unc) <= 1, f"floor regressed past 1: {descs}"
    # the power islands connected fully (no VOUT/VIN zone fragment) — the lone
    # residue, if any, is the SW node at the inductor
    for net in ("VOUT", "VIN"):
        assert not any(f"Zone [{net}]" in d for d in descs), \
            f"{net} island fragmented: {descs}"
    assert [v for v in rep.get("violations", [])
            if v.get("severity") == "error"] == []
    fcu = _fcu_zone_nets(routed.read_text())
    assert "VOUT" in fcu and "VIN" in fcu


@pytest.mark.freerouting
def test_2layer_datasheet_routes_floor_zero(tmp_path):
    """⭐ Phase 19 D4 — SW→0. The lone floor-1 residue is the SW node: a 0.4 mm
    SW trace can't escape between the wide SW pad's neighbours. ``generate_sw_escape``
    stamps a fixed escape off the SW pad's inductor-facing edge (clearing the VIN
    pin) before routing, so the full datasheet board reaches **floor 0 (fully
    connected), DRC-error clean**, with the VOUT/VIN islands + B.Cu GND plane
    intact."""
    from kicad_mcp.authoring.recipes import generate_return_vias, generate_sw_escape
    from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute

    _t6._require_route() if hasattr(_t6, "_require_route") else None
    _register()
    circ = parse_spec(_spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235_2layer"))[0]
    cli = KiCadCli()
    res = build_project(_spec(), tmp_path / "p", project_name="t61235_2L",
                        place_board=True, layout_recipes=["tps61235_2layer"],
                        extra_lib_symbols=LIB_SYMBOLS)
    pcb = Path(res["files"]["pcb"])
    sw = generate_sw_escape(bound, circ, pcb)
    assert sw, "SW escape should resolve for the wide-SW-pad boost"
    stamp_fixed_wiring_file(pcb, sw,
                            generate_return_vias(bound, circ, pcb, cli=cli))

    routed = tmp_path / "t61235_2L.routed.kicad_pcb"
    out = autoroute(pcb, FreeroutingJarBackend(),
                    options={"threads": 1, "passes": 25},
                    timeout_s=300.0, out_pcb=routed)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    pours = local_power_pour_specs(circ, routed, ["VOUT", "VIN"], margin_mm=0.5)
    stamp_zone_pours_file(routed, pours)
    cli.refill_zones(routed)
    rep = cli.drc(routed, report_path=tmp_path / "drc.json",
                  schematic_parity=False).report
    unc = rep.get("unconnected_items", []) or []
    descs = [it.get("description", "") for u in unc for it in u.get("items", [])]
    assert len(unc) == 0, f"not fully connected (floor 0): {descs}"
    assert [v for v in rep.get("violations", [])
            if v.get("severity") == "error"] == [], "DRC errors at floor 0"
    fcu = _fcu_zone_nets(routed.read_text())
    assert "VOUT" in fcu and "VIN" in fcu
