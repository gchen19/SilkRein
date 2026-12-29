"""#1107: with every edge full, a connector and the loose parts leave a locked part.

A module is locked against the left edge and headers fill the edges of the free strip on
its right. The connector was looked for a place no further off than it is long, so it
stayed on the module, and a resistor the legalizer had wedged there stayed too.
"""
from __future__ import annotations

import warnings
from pathlib import Path

import pytest
from silkrein.core.constraints import Constraint, Constraints
from silkrein.layout.authoring.pcb import footprint_geom as geom
from silkrein.layout.authoring.pcb import placer_walls

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_MODULE = "Module:Arduino_UNO_R3"
_HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"


def _part(ref, footprint, **keys) -> dict:
    return {"ref": ref, "value": "X", "footprint": footprint, **keys}


def _parsed(parts, **board):
    nodes = [[p["ref"], "1"] for p in parts]
    return parse_spec({"board": {"layers": 2, "size_mm": [200, 200], **board},
                       "parts": parts, "nets": [{"name": "N1", "nodes": nodes}]})


def _module_right() -> float:
    """Where the free strip begins (mm)."""
    return _box_at_origin(_MODULE)[2] - _box_at_origin(_MODULE)[0] + 0.1


def _box_at_origin(footprint, rot=0.0):
    part = _parsed([_part("X1", footprint), _part("X2", footprint)]).parts[0]
    return geom.courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=rot)


def _spec(strip: float, *, connectors: int = 1, loose: int = 1, hole: bool = False) -> dict:
    x0, y0, x1, y1 = _box_at_origin(_MODULE)
    size = [round(x1 - x0 + strip, 2), round(y1 - y0 + 1.0, 2)]
    parts = [_part("A1", _MODULE, pcb_at_mm=[0.05 - x0, 0.5 - y0])]

    def lock(box, left, top, rot):
        parts.append(_part(f"H{len(parts)}", _HEADER, pcb_at_mm=[left - box[0], top - box[1]],
                           pcb_rotation_deg=rot))

    lying, upright = _box_at_origin(_HEADER, 90.0), _box_at_origin(_HEADER)
    wide, low = lying[2] - lying[0], lying[3] - lying[1]
    narrow, tall = upright[2] - upright[0], upright[3] - upright[1]
    x = _module_right()
    while x + wide <= size[0] - narrow - 0.1:
        lock(lying, x, 0.3, 90)
        lock(lying, x, size[1] - low - 0.3, 90)
        x += wide + 0.1
    y = 0.3
    while y + tall <= size[1] - 0.1:
        lock(upright, size[0] - narrow - 0.3, y, 0)
        y += tall + 0.1
    parts += [_part(f"J{i}", _HEADER, role="connector") for i in range(1, connectors + 1)]
    parts += [_part(f"R{i}", "0603") for i in range(1, loose + 1)]
    board = {"layers": 2, "size_mm": size}
    if hole:
        board["mounting_holes"] = [{"at_mm": [size[0] - strip / 2.0, size[1] / 2.0 + 8.0],
                                    "diameter_mm": 2.0}]
    free = [p["ref"] for p in parts if p["ref"][0] in "JR"]
    return {"board": board, "parts": parts,
            "nets": [{"name": f"N{k}", "nodes": [[r, str(k)] for r in free]} for k in (1, 2)]}


def _place(spec):
    """``(warnings, {ref: spacing box})``, the module and the edge headers held by hand."""
    circuit = parse_spec(spec)
    held = Constraints(version=1, path=Path(), fixed={
        p["ref"]: Constraint(ref=p["ref"], x_mm=p["pcb_at_mm"][0], y_mm=p["pcb_at_mm"][1],
                             rotation_deg=p.get("pcb_rotation_deg", 0))
        for p in spec["parts"] if "pcb_at_mm" in p})
    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter("always")
        placed = place_board(circuit, constraints=held)
    return [str(w.message) for w in said], {
        p.ref: geom.courtyard_rect_world(p, at=placed.positions[p.ref],
                                         rot_deg=placed.rotations.get(p.ref, 0.0))
        for p in circuit.parts}


def _overlaps(boxes) -> list[tuple[str, str]]:
    refs = sorted(boxes)
    return [(a, b) for i, a in enumerate(refs) for b in refs[i + 1:]
            if min(boxes[a][2], boxes[b][2]) - max(boxes[a][0], boxes[b][0]) > 1e-6
            and min(boxes[a][3], boxes[b][3]) - max(boxes[a][1], boxes[b][1]) > 1e-6]


@pytest.mark.parametrize("strip, hole", [
    (9, False), (12, False), (20, False), (30, False), (12, True), (20, True), (30, True)])
def test_the_connector_and_the_resistor_go_to_the_free_strip(strip, hole):
    """9 mm is wide enough on one grid line only, which a coarser search steps over."""
    spec = _spec(strip, hole=hole)
    said, boxes = _place(spec)
    assert _overlaps(boxes) == []
    for ref in ("J1", "R1"):
        assert boxes[ref][0] >= _module_right() - 0.1
        assert boxes[ref][2] <= spec["board"]["size_mm"][0]
    assert [m for m in said if "for J1, not seated on one" in m]


def test_several_connectors_and_loose_parts():
    assert _overlaps(_place(_spec(20, connectors=3, loose=8))[1]) == []


def test_the_build_is_legal_and_does_not_say_that_the_parts_do_not_fit(tmp_path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_project(_spec(20), tmp_path, project_name="t", place_board=True,
                            schematic=False)
    assert res["ok"] is True and res["placement"]["legal"] is True
    assert not [w for w in res["warnings"] if "NOT LEGAL" in w]


def test_a_connector_with_no_place_at_all_is_reported_on_the_part_it_is_on(tmp_path):
    """7 mm holds the edge headers and nothing beside them but an 0603."""
    boxes = _place(_spec(7))[1]
    assert _overlaps(boxes) == [("A1", "J1")]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_project(_spec(7), tmp_path, project_name="t", place_board=True,
                            schematic=False)
    assert res["placement"]["legal"] is False
    assert [w for w in res["warnings"]
            if "A1/J1" in w and "do not fit the requested outline" in w]


def test_connectors_with_a_place_near_them_keep_it():
    """Only three of six have room. Those that stood beside it get it, as before."""
    hits = _overlaps(_place(_spec(12, connectors=6))[1])
    assert hits == [("A1", "J1"), ("A1", "J2"), ("A1", "J3")]


def test_a_board_with_room_on_its_edges_does_not_ask(monkeypatch):
    """Nothing new runs there, so nothing moves."""
    def asked(*_args, **_keys):
        pytest.fail("searched the board")
    monkeypatch.setattr(placer_walls, "_seat_inboard", asked)
    monkeypatch.setattr(placer_walls, "unstack", asked)
    spec = _spec(30)
    spec["parts"] = [p for p in spec["parts"] if p["ref"][0] != "H"]
    said, boxes = _place(spec)
    assert _overlaps(boxes) == [] and not said
