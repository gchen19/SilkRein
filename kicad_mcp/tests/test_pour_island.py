"""Phase 17 T1 — shaped copper-island pours + the DC current-spreading grader.

D5 pours are board-wide planes (PGND on a whole inner layer). The datasheet (Fig
39) also shows VOUT/SW as *local* poured islands hugging their caps. This adds a
``shape:"island"`` pour outline (bbox of the net's pads + margin, clipped to the
board) and a route-free grader that scores an island by its DC current-spreading
resistance vs the equivalent wide trace it replaces — the island's real job
(IR drop / thermal), with the AC plane-cap anti-resonance reported as a caveat.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compile_recipes, grade_pour_compliance, library_recipe,
)
from kicad_mcp.authoring.recipes.schema import PourSpec, RecipeSchemaError
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"
_FOOTPRINT = _DATASET / "footprints.pretty" / "RWL0009A.kicad_mod"

_SPEC = {
    "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
    "parts": [
        {"ref": "U1", "value": "TPS61235P", "footprint": "RWL0009A"},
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
    once this module's tests are done — ``_register()`` below has no teardown
    of its own."""
    with seeded_footprints("RWL0009A"):
        yield


def _register():
    if "RWL0009A" in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FOOTPRINT))
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG["RWL0009A"] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(
        "RWL0009A", "Connector_Generic:Conn_01x09")


def _zones(text):
    """[(net, layer, [(x,y)…])] for every copper zone (net_name non-empty)."""
    out = []
    for m in re.finditer(
        r'\(zone\s*\n\s*\(net (\d+)\)\s*\n\s*\(net_name "([^"]+)"\)\s*\n\s*'
        r'\(layer "([^"]+)".*?\(polygon\s*\n\s*\(pts\s*\n\s*(.*?)\s*\)\s*\n\s*\)\s*\n\s*\)',
        text, re.DOTALL):
        pts = [(float(a), float(b)) for a, b in
               re.findall(r'\(xy ([-\d.]+) ([-\d.]+)\)', m.group(4))]
        out.append((m.group(2), m.group(3), pts))
    return out


def _bbox_area(pts):
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


# --- schema ----------------------------------------------------------------


def test_pourspec_shape_parsing():
    assert PourSpec.from_dict({"net_role": "PGND"}).shape == "plane"   # default
    isl = PourSpec.from_dict({"net_role": "VOUT", "shape": "island", "margin_mm": 1.5})
    assert isl.shape == "island" and isl.margin_mm == 1.5
    with pytest.raises(RecipeSchemaError):
        PourSpec.from_dict({"net_role": "VOUT", "shape": "blob"})


# --- emitter: island vs plane outline --------------------------------------


def test_island_outline_bounded_vs_plane(tmp_path):
    """The island hugs its cluster — a small fraction of the board-wide plane.
    (That it actually *spans* the IC pin→caps is proven by the grader's
    ``reachable`` flag in :func:`test_grade_pour_island_beats_unconstrained`.)"""
    _register()
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_SPEC, strict=True), pcb, place_board=True, pour_specs=[
        {"net": "GND", "layers": ["In1.Cu"]},                       # plane
        {"net": "VOUT", "layers": ["F.Cu"], "shape": "island", "style": "solid"},
    ])
    zones = {(n, ly): pts for n, ly, pts in _zones(pcb.read_text())}
    plane, island = zones[("GND", "In1.Cu")], zones[("VOUT", "F.Cu")]
    assert _bbox_area(island) < 0.5 * _bbox_area(plane)
    # a plane fills the full inset; an island is strictly inside it
    pxs = [p[0] for p in plane]; pys = [p[1] for p in plane]
    ixs = [p[0] for p in island]; iys = [p[1] for p in island]
    assert min(pxs) <= min(ixs) and max(ixs) <= max(pxs)
    assert min(pys) <= min(iys) and max(iys) <= max(pys)


def test_island_default_off_byte_identical(tmp_path):
    """An omitted shape == 'plane' produces byte-identical output."""
    _register()
    circ = parse_spec(_SPEC, strict=True)
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(circ, a, place_board=True, pour_specs=[{"net": "GND", "layers": ["In1.Cu"]}])
    build_pcb(circ, b, place_board=True,
              pour_specs=[{"net": "GND", "layers": ["In1.Cu"], "shape": "plane"}])
    assert a.read_bytes() == b.read_bytes()


def test_island_no_pads_skipped(tmp_path):
    _register()
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(parse_spec(_SPEC, strict=True), pcb, place_board=True, pour_specs=[
        {"net": "NOSUCH", "layers": ["F.Cu"], "shape": "island"},
    ])
    skipped = {(s["net"], s["reason"]) for s in res.get("pour_skipped", [])}
    assert ("NOSUCH", "unknown-net") in skipped
    assert not _zones(pcb.read_text())


# --- compiler + recipe -----------------------------------------------------


def test_compiler_carries_island_shape():
    _register()
    comp = compile_recipes(parse_spec(_SPEC, strict=True), ["tps61235"])
    by_net = {p["net"]: p for p in comp.pour_specs}
    assert by_net["VOUT"]["shape"] == "island" and by_net["VOUT"]["layers"] == ["F.Cu"]
    assert by_net["GND"]["shape"] == "plane"          # PGND stays a board-wide plane


def test_recipe_emits_solid_vout_island(tmp_path):
    _register()
    res = build_project(_SPEC, tmp_path / "p", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"])
    zones = {(n, ly): pts for n, ly, pts in _zones(Path(res["files"]["pcb"]).read_text())}
    assert ("VOUT", "F.Cu") in zones
    assert ("GND", "In1.Cu") in zones and ("GND", "B.Cu") in zones


# --- the DC current-spreading grader ---------------------------------------


def test_grade_pour_island_beats_unconstrained(tmp_path):
    _register()
    circ = parse_spec(_SPEC, strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235"))[0]
    res = build_project(_SPEC, tmp_path / "p", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"])
    g = grade_pour_compliance(res["files"]["pcb"], bound, circ)
    assert g.beats_unconstrained
    vout = next(i for i in g.islands if i.net == "VOUT")
    assert vout.reachable and vout.over_reference_plane
    assert vout.spreading_ratio > 1.0           # spreads at lower R than the trace
    assert vout.spreading_resistance_mohm < vout.trace_resistance_mohm
    # honest caveat: the small plane cap is anti-resonant (NOT a decoupling win)
    assert vout.decoupling_anti_resonant


def test_grade_pour_rejects_island_without_reference_plane(tmp_path):
    """Anti-Goodhart: an island with no GND pour on the adjacent layer doesn't
    count — the plane cap would be a phantom, and the gate must fail."""
    _register()
    circ = parse_spec(_SPEC, strict=True)
    pcb = tmp_path / "b.kicad_pcb"
    # VOUT island on B.Cu, GND only on In1 — B.Cu's neighbour (In2) has no GND.
    build_pcb(circ, pcb, place_board=True,
              pour_specs=[{"net": "GND", "layers": ["In1.Cu"]},
                          {"net": "VOUT", "layers": ["B.Cu"],
                           "shape": "island", "style": "solid"}])
    from dataclasses import replace
    rec = replace(library_recipe("tps61235"),
                  pours=[PourSpec(net_role="VOUT", layers=["B.Cu"],
                                  shape="island", style="solid")])
    b2 = bind_recipe(circ, rec)[0]
    g = grade_pour_compliance(pcb, b2, circ)
    vout = next(i for i in g.islands if i.net == "VOUT")
    assert not vout.over_reference_plane
    assert not g.beats_unconstrained


def test_grade_no_islands_is_empty(tmp_path):
    """A recipe with only plane pours and no inner-layer wide-nets has no islands
    to grade (planes are board-wide return/power copper, not graded islands)."""
    _register()
    circ = parse_spec(_SPEC, strict=True)
    from dataclasses import replace
    rec = replace(library_recipe("tps61235"),
                  pours=[PourSpec(net_role="PGND", layers=["In1.Cu", "B.Cu"])],
                  wide_nets=[])   # T2 inner_layer wide-nets also create islands
    bound = bind_recipe(circ, rec)[0]
    res = build_project(_SPEC, tmp_path / "p", project_name="t",
                        place_board=True, layout_recipes=[rec])
    g = grade_pour_compliance(res["files"]["pcb"], bound, circ)
    assert g.islands == []
    assert not g.beats_unconstrained


# --- DRC ---------------------------------------------------------------------


def test_recipe_board_with_island_is_drc_clean(tmp_path):
    """The island ships solid (a thermal-relief island starves spokes → DRC
    errors); the recipe board must be DRC error-clean."""
    from kicad_mcp.cli import KiCadCli
    _register()
    res = build_project(_SPEC, tmp_path / "p", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"])
    report = KiCadCli().drc(Path(res["files"]["pcb"]),
                            report_path=tmp_path / "drc.json", schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors
