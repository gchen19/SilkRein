"""#1079: a connector pinned to a board edge is not put on another connector there.

``edge`` names an edge and no place along it. Two parts on one edge both went to its
middle, and the automatic column down the left edge did not look at a part pinned there.
"""
from __future__ import annotations

import warnings
from pathlib import Path

import pytest
from silkrein.core.constraints import Constraint, Constraints

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_EDGES = ("left", "right", "top", "bottom")
_AUTO = {"role": "connector"}


def _hdr(pins: int) -> str:
    return f"Connector_PinHeader_2.54mm:PinHeader_1x{pins:02d}_P2.54mm_Vertical"


def _spec(size, *connectors, **board) -> dict:
    parts = [{"ref": f"J{i}", "value": "X", "footprint": _hdr(pins), **keys}
             for i, (pins, keys) in enumerate(connectors, 1)]
    parts.append({"ref": "R1", "value": "1k", "footprint": "0603"})
    return {"board": {"layers": 2, "size_mm": list(size), **board}, "parts": parts,
            "nets": [{"name": f"N{n}", "nodes": [[p["ref"], str(n)] for p in parts]}
                     for n in (1, 2)]}


def _by_hand(ref: str, at) -> Constraints:
    return Constraints(version=1, path=Path(), fixed={
        ref: Constraint(ref=ref, x_mm=at[0], y_mm=at[1])})


def _pins(spec, constraints=None):
    """``(placement, {ref: box round its pin centres})``. The pins are read with this
    file's own arithmetic: pin ``k`` of a header is ``2.54 (k - 1)`` below pin 1."""
    placed = place_board(parse_spec(spec), constraints=constraints)
    boxes = {}
    for ref, (x, y) in placed.positions.items():
        if ref[0] != "J":
            continue
        name = next(p["footprint"] for p in spec["parts"] if p["ref"] == ref)
        reach = 2.54 * (int(name.split("_1x")[1][:2]) - 1)
        dx, dy = {0: (0, reach), 90: (reach, 0), 180: (0, -reach), 270: (-reach, 0)}[
            round(placed.rotations[ref]) % 360]
        boxes[ref] = (min(x, x + dx), min(y, y + dy), max(x, x + dx), max(y, y + dy))
    return placed, boxes


def _apart(a, b) -> float:
    """The room between two boxes of pin centres (mm)."""
    return max(b[0] - a[2], a[0] - b[2], b[1] - a[3], a[1] - b[3])


def _inset(box, edge: str, size) -> float:
    return {"left": box[0], "top": box[1], "right": size[0] - box[2],
            "bottom": size[1] - box[3]}[edge]


def _clear(boxes) -> bool:
    # a header's drawn courtyard is 1.8 mm round its pins
    refs = sorted(boxes)
    return all(_apart(boxes[a], boxes[b]) >= 3.6
               for i, a in enumerate(refs) for b in refs[i + 1:])


@pytest.mark.parametrize("edge", _EDGES)
def test_two_connectors_on_one_edge_stand_side_by_side(edge):
    placed, boxes = _pins(_spec((50, 40), (4, {"edge": edge}), (4, {"edge": edge})))
    assert _clear(boxes)
    assert all(_inset(b, edge, (50, 40)) < 3.0 for b in boxes.values())
    along = 0 if edge in ("top", "bottom") else 1
    assert boxes["J1"][along] < boxes["J2"][along]                   # in spec order
    assert placed.score.lex_tuple()[:2] == (0, 0)


@pytest.mark.parametrize("edge", _EDGES)
@pytest.mark.parametrize("others, size", [((4,), (50, 40)), ((4, 4), (50, 40)),
                                          ((8, 8), (60, 30))])
def test_automatic_connectors_keep_off_a_pinned_one(edge, others, size):
    """The last size is too low for a column: the connectors go round the edges."""
    pinned = (4, {"edge": edge})
    alone = _pins(_spec(size, pinned))[1]["J1"]
    placed, boxes = _pins(_spec(size, pinned, *((n, _AUTO) for n in others)))
    assert _clear(boxes)
    assert boxes["J1"] == pytest.approx(alone)                       # the pinned one stays
    for ref in set(boxes) - {"J1"}:
        assert min(_inset(boxes[ref], e, size) for e in _EDGES) < 4.0
    assert placed.score.lex_tuple()[:2] == (0, 0)


def test_the_column_keeps_off_a_connector_placed_by_hand():
    spec = _spec((50, 40), (4, _AUTO), (4, _AUTO), (4, _AUTO))
    placed, boxes = _pins(spec, _by_hand("J1", (2.6, 8)))
    assert placed.positions["J1"] == (2.6, 8)
    assert _clear(boxes)


def test_a_pinned_connector_keeps_off_one_placed_by_hand():
    spec = _spec((50, 40), (4, _AUTO), (4, {"edge": "left"}))
    placed, boxes = _pins(spec, _by_hand("J1", (2.6, 16)))
    assert placed.positions["J1"] == (2.6, 16)
    assert _clear(boxes)
    assert _inset(boxes["J2"], "left", (50, 40)) < 3.0


@pytest.mark.parametrize("edge", _EDGES)
def test_the_row_keeps_clear_of_mounting_holes(edge):
    at = {"left": (3, 30), "right": (57, 30), "top": (30, 3), "bottom": (30, 57)}[edge]
    _placed, boxes = _pins(_spec((60, 60), (4, {"edge": edge}), (4, {"edge": edge}),
                                 mounting_holes=[{"at_mm": list(at), "diameter_mm": 3.2}]))
    assert _clear(boxes)
    # the hole's radius and the body round the pins
    assert all(_apart(b, (*at, *at)) >= 1.6 + 1.27 for b in boxes.values())


def test_two_rows_share_a_corner():
    """The left row fits only from end to end, so the top connector gives up the corner."""
    _placed, boxes = _pins(_spec((43, 43), (10, {"edge": "left"}), (13, {"edge": "top"}),
                                 (4, {"edge": "left"})))
    assert _clear(boxes)
    assert _inset(boxes["J2"], "top", (43, 43)) < 3.0
    assert all(_inset(boxes[r], "left", (43, 43)) < 3.0 for r in ("J1", "J3"))


_MODULE = "RF_Module:ESP32-WROOM-32"


@pytest.mark.parametrize("edge", _EDGES)
@pytest.mark.parametrize("row", [(_MODULE, _MODULE), (_MODULE, _hdr(4)), (_hdr(4), _MODULE)])
def test_an_antenna_keep_out_moves_with_its_module(edge, row):
    """The module's footprint bars other parts beside its antenna. A neighbour kept off
    that area where the module had been, so two of them never got a place."""
    spec = _spec((130, 130), *((4, {"edge": edge}) for _ in row))
    for part, footprint in zip(spec["parts"], row, strict=False):
        part["footprint"] = footprint
    spec["nets"] = [{"name": "N1", "nodes": [["J1", "1"], ["J2", "1"], ["R1", "1"]]}]
    placed = place_board(parse_spec(spec))
    along = 0 if edge in ("top", "bottom") else 1
    assert placed.positions["J1"][along] < placed.positions["J2"][along]
    assert not (placed.report.get("footprint_keepouts") or {}).get("unresolved")
    assert placed.score.lex_tuple()[:2] == (0, 0)


def test_connectors_on_an_edge_that_were_clear_do_not_move():
    """One on each edge, and one on each side of the board: both were legal before."""
    one_each = _pins(_spec((60, 60), *((4, {"edge": e}) for e in _EDGES)))[0]
    for i, edge in enumerate(_EDGES, 1):
        alone = _pins(_spec((60, 60), (4, {"edge": edge})))[0]
        assert one_each.positions[f"J{i}"] == alone.positions["J1"]
    spec = _spec((50, 40), (4, {"edge": "left"}), (4, {"edge": "left", "layer": "B.Cu"}))
    for part in spec["parts"][:2]:
        part["footprint"] = "Connector_JST:JST_SH_SM04B-SRSS-TB_1x04-1MP_P1.00mm_Horizontal"
    both = place_board(parse_spec(spec)).positions
    assert both["J1"][1] == both["J2"][1] == 20.0


def test_a_full_edge_fails_the_build_and_names_the_part(tmp_path):
    """The placer chose the place, so this is not a collision the user asked for."""
    spec = _spec((40, 40), (12, {"edge": "left"}), (12, {"edge": "left"}))
    with pytest.warns(UserWarning, match=r"connector edge: no room for J2 on the left edge"):
        res = build_project(spec, tmp_path, project_name="t", place_board=True,
                            schematic=False)
    assert res["ok"] is False and res["outline_ok"] is False
    assert "J1/J2" in res["reason"]
    assert res["placement"]["legal"] is False


def test_two_connectors_placed_by_hand_on_each_other_stay_the_users_choice(tmp_path):
    """SR-1968: the build says so and does not fail."""
    spec = _spec((50, 40), (4, {"pcb_at_mm": [20, 10]}), (4, {"pcb_at_mm": [21, 12]}))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_project(spec, tmp_path, project_name="t", place_board=True,
                            schematic=False)
    assert res["ok"] is True and res["placement"]["legal"] is False
    assert res["placement"]["locked_collisions"]
