"""#1248: the reference text of a KiCad 6 / 7 footprint takes the room KiCad 8's takes.

Both spellings of one through-hole footprint, its reference 3 mm above the pins. The old
one was not read, so its parts were packed onto each other's reference texts.
"""
from __future__ import annotations

import shutil
from collections import Counter

import pytest
from silkrein.core.drc import run_drc
from silkrein.layout.authoring.pcb import footprint_geom as geom

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_FONT = "(effects (font (size 1.2 1) (thickness 0.15)))"
_REST = """(fp_rect (start -2 -1) (end 2 1) (stroke (width 0.05) (type solid)) (fill none)
 (layer "F.CrtYd"))
(pad "1" thru_hole circle (at -1 0) (size 1.2 1.2) (drill 0.7) (layers "*.Cu" "*.Mask"))
(pad "2" thru_hole circle (at 1 0) (size 1.2 1.2) (drill 0.7) (layers "*.Cu" "*.Mask")))"""


def _old(name, head="reference", layer="F.SilkS", hide="") -> str:
    return (f'(footprint "{name}" (version 20211014) (generator pcbnew) (layer "F.Cu")\n'
            f'(attr through_hole)\n'
            f'(fp_text {head} "REF**" (at 0 -3) (layer "{layer}") {hide} {_FONT})\n'
            f'(fp_text value "{name}" (at 0 3) (layer "F.SilkS") {_FONT})\n{_REST}')


def _new(name, layer="F.SilkS", hide="") -> str:
    return (f'(footprint "{name}" (version 20241229) (generator "pcbnew") (layer "F.Cu")\n'
            f'(attr through_hole)\n'
            f'(property "Reference" "REF**" (at 0 -3 0) (layer "{layer}") {hide} {_FONT})\n'
            f'(property "Value" "{name}" (at 0 3 0) (layer "F.SilkS") {_FONT})\n{_REST}')


@pytest.fixture(autouse=True)
def _library(tmp_path, monkeypatch):
    lib = tmp_path / "lib" / "Own.pretty"
    lib.mkdir(parents=True)
    rows = {"Old": _old("Old"), "New": _new("New"),
            "Quoted": _old("Quoted", head='"reference"'),
            "User": _old("User", head="user"),
            "OldHidden": _old("OldHidden", hide="hide"),
            "NewHidden": _new("NewHidden", hide="(hide yes)"),
            "OldFab": _old("OldFab", layer="F.Fab"), "NewFab": _new("NewFab", layer="F.Fab")}
    for name, text in rows.items():
        (lib / f"{name}.kicad_mod").write_text(text)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(lib.parent))


def _spec(name, count=2, **board) -> dict:
    refs = [f"R{i + 1}" for i in range(count)]
    return {"parts": [{"ref": r, "value": "1k", "footprint": f"Own:{name}"} for r in refs],
            "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]},
                     {"name": "B", "nodes": [[r, "2"] for r in refs]}],
            "board": {"size_mm": [40, 30], "layers": 2, **board}}


def _envelope(name):
    parse_spec(_spec(name))                 # registers it
    return geom._library_envelope(f"Own:{name}")


def test_the_two_spellings_have_one_envelope():
    new = _envelope("New")
    assert new["ref"] == (0.0, -3.0, 1.0, 1.2, 0.15)
    assert _envelope("Old") == new
    assert _envelope("Quoted") == new


@pytest.mark.parametrize("name", ["OldHidden", "NewHidden", "OldFab", "NewFab", "User"])
def test_a_text_that_does_not_reach_the_silkscreen_takes_no_room(name):
    """Nor does a ``user`` text or the value, in either spelling."""
    assert _envelope(name)["ref"] is None


@pytest.mark.parametrize("turn", [0.0, 90.0, 180.0, 270.0])
def test_the_room_turns_with_the_part_and_goes_to_the_back_with_it(turn):
    for layer in ("F.Cu", "B.Cu"):
        boxes = []
        for name in ("Old", "New"):
            spec = _spec(name)
            spec["parts"][0]["layer"] = layer
            part = parse_spec(spec).parts[0]
            assert part.layer == layer
            boxes.append(geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=turn))
        assert boxes[0] == boxes[1]


def test_the_placer_leaves_the_text_its_room():
    placed = {n: place_board(parse_spec(_spec(n, 6))).positions for n in ("Old", "New")}
    assert placed["Old"] == placed["New"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_kicad_finds_no_text_on_a_neighbour(tmp_path):
    """The library's own places for the texts: 1 ``silk_edge_clearance`` before."""
    build_project(_spec("Old", 6, silk_references="library"), tmp_path / "b", project_name="b",
                  place_board=True, schematic=False)
    found = run_drc(tmp_path / "b" / "b.kicad_pcb", schematic_parity=False).report
    kinds = Counter(v["type"] for v in found["violations"])
    assert not {k for k in kinds if k.startswith("silk")}, kinds
