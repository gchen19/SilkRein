"""#1253: a hole without copper is no copper at the board's edge.

The guard looked for the pad's kind under a key the catalog does not use, so it never found
one and named a mounting hole near the edge as copper. KiCad holds a hole without a ring to
no edge rule, and one with a ring to the copper's.
"""
from __future__ import annotations

import json
import shutil

import pytest
from silkrein.core.constraints import Constraint, Constraints
from silkrein.core.drc import run_drc
from silkrein.layout.authoring.pcb import placer_edge_guard as peg

from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _hole(size, drill, *, num="", x=0, layers='"*.Cu" "*.Mask"') -> str:
    return (f'(pad "{num}" np_thru_hole circle (at {x} 0) (size {size}) (drill {drill})'
            f' (layers {layers}))')


#: name -> (pads, half the width of the first, does KiCad see copper there?)
FOOTPRINTS = {
    "bare": (_hole("2.2 2.2", 2.2), 1.1, False),
    "numbered": (_hole("2.2 2.2", 2.2, num="1"), 1.1, False),
    "no_copper_layer": (_hole("4 4", 2.2, layers='"*.Mask"'), 2.0, False),
    "ring": (_hole("4 4", 2.2), 2.0, True),
    "plated": (_hole("4 4", 2.2).replace("np_thru_hole", "thru_hole"), 2.0, True),
    # the catalog keeps one record a number: this dot's says what the hole is
    "dot_and_hole": ('(pad "" smd circle (at 0 0) (size 1.4 1.4) (layers "F.Cu" "F.Mask"))'
                     + _hole("2.2 2.2", 2.2, x=4), 0.7, True),
}


@pytest.fixture(autouse=True)
def _library(tmp_path, monkeypatch):
    lib = tmp_path / "lib" / "Own.pretty"
    lib.mkdir(parents=True)
    for name, (pads, _half, _copper) in FOOTPRINTS.items():
        (lib / f"{name}.kicad_mod").write_text(
            f'(footprint "{name}" (version 20240108) (generator "x") (layer "F.Cu")'
            f' (attr exclude_from_pos_files exclude_from_bom) {pads})\n')
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(lib.parent))


def _circuit(name, size=(40, 30)):
    return parse_spec({
        "parts": [{"ref": "H1", "value": "H", "footprint": f"Own:{name}"},
                  {"ref": "R1", "value": "1k", "footprint": "0603"},
                  {"ref": "R2", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
        "board": {"size_mm": list(size), "layers": 2}}, strict=False)


def _held(tmp_path, x) -> Constraints:
    return Constraints(version=1, path=tmp_path / "x", fixed={
        "H1": Constraint(ref="H1", x_mm=x, y_mm=15.0, rotation_deg=0.0)})


@pytest.mark.parametrize("name", FOOTPRINTS)
def test_only_a_hole_without_copper_is_exempt(name, tmp_path):
    _pads, half, copper = FOOTPRINTS[name]
    got = place_board(_circuit(name), constraints=_held(tmp_path, half + 0.2))
    rows = (got.report.get("edge_clearance") or {}).get("unresolved") or []
    assert [(r["ref"], r["copper_to_edge_mm"]) for r in rows] == ([("H1", 0.2)] if copper else [])


@needs_cli
@pytest.mark.parametrize("name", FOOTPRINTS)
def test_kicad_says_the_same(name, tmp_path):
    _pads, half, copper = FOOTPRINTS[name]
    pcb = tmp_path / "b.kicad_pcb"
    circuit = _circuit(name)
    got = place_board(circuit, constraints=_held(tmp_path, half + 0.2))
    build_pcb(got.apply_to(circuit), pcb, place_board=False)
    kinds = {v["type"] for v in run_drc(pcb, schematic_parity=False).report["violations"]}
    assert ("copper_edge_clearance" in kinds) is copper


def test_a_slot_counts_as_copper():
    """``pad_meta`` holds one size of a slot: whether there is a ring along the other
    cannot be told, so the pad is held to the rule."""
    def bare(size, drill):
        rows = [("1", (0.0, 0.0), size)]
        meta = {"1": {"pad_type": "np_thru_hole", "drill_mm": drill, "layers": ["*.Cu"]}}
        return peg._bare_rows({"pads": rows, "pad_meta": meta})
    assert bare((2.2, 2.2), 2.2) == [True]
    assert bare((3.0, 2.2), 3.0) == [False]
    assert bare((2.2, 3.0), 2.2) == [False]
    assert bare((2.2, 2.2), None) == [False]


def test_a_hole_over_the_edge_is_named_without_a_copper_distance():
    """A board lower than the hole's courtyard: there is no copper to measure."""
    got = place_board(_circuit("bare", size=(40, 2.5)))
    row = next(r for r in got.report["edge_clearance"]["unresolved"] if r["ref"] == "H1")
    assert row == {"ref": "H1", "copper_to_edge_mm": None, "why": "no_legal_pose"}
    json.dumps(got.report["edge_clearance"], allow_nan=False)
    text, = peg.edge_warnings(got.report)
    assert "H1 (no copper, courtyard over the edge, no legal pose found)" in text
