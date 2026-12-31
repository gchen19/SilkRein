"""#1170: an edge connector whose spec names no edge is not stacked on a full left one.

``role: edge_connector`` without an ``edge`` meant "left", as firmly as if the user had said
so: three connectors where two fit were put on each other while the other edges were empty.
And the answer said only that the board should be larger, never which edge was full.
"""
from __future__ import annotations

import warnings
from itertools import combinations

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.footprint_geom import courtyard_rect_world
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_UNNAMED = {"role": "edge_connector"}
_LEFT = {"edge": "left"}
_TERMINAL = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal"


def _hdr(pins: int) -> str:
    return f"Connector_PinHeader_2.54mm:PinHeader_1x{pins:02d}_P2.54mm_Vertical"


def _spec(size, *connectors, **board) -> dict:
    parts = [{"ref": f"J{i}", "value": "X",
              "footprint": _hdr(what) if isinstance(what, int) else what, **keys}
             for i, (what, keys) in enumerate(connectors, 1)]
    return {"board": {"layers": 2, "size_mm": list(size), **board}, "parts": parts,
            "nets": [{"name": f"N{n}", "nodes": [[p["ref"], str(n)] for p in parts]}
                     for n in (1, 2)]}


def _edges_of(spec, positions, rotations) -> dict:
    """The edge each connector's courtyard is within 1.5 mm of, read off the poses."""
    w, h = spec["board"]["size_mm"]
    out, boxes = {}, {}
    for p in parse_spec(spec).parts:
        b = courtyard_rect_world(p, at=positions[p.ref], rot_deg=rotations[p.ref])
        gaps = {"left": b[0], "top": b[1], "right": w - b[2], "bottom": h - b[3]}
        assert min(gaps.values()) >= -0.01, (p.ref, gaps)
        edge = min(gaps, key=gaps.get)
        assert gaps[edge] < 1.5, (p.ref, gaps)
        out[p.ref], boxes[p.ref] = edge, b
    for a, b in combinations(boxes, 2):
        (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = boxes[a], boxes[b]
        assert max(bx0 - ax1, ax0 - bx1, by0 - ay1, ay0 - by1) >= -0.01, (a, b)
    return out


def _placed(spec):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        got = place_board(parse_spec(spec))
    assert got.score.lex_tuple()[:2] == (0, 0)
    return got, _edges_of(spec, got.positions, got.rotations)


def test_the_connector_with_no_room_goes_to_a_free_edge():
    spec = _spec((60, 40), *[(6, _UNNAMED)] * 3)
    got, edges = _placed(spec)
    assert edges == {"J1": "left", "J2": "left", "J3": "top"}      # the longest free edge
    assert got.report["edge_seats"] == {"moved": {"J3": "top"}}


def test_four_connectors_stand_round_a_small_board():
    _got, edges = _placed(_spec((40, 30), *[(4, _UNNAMED)] * 4))
    assert list(edges.values()).count("left") == 2


def test_a_list_of_edge_connectors_is_no_named_edge_either():
    spec = _spec((60, 40), *[(6, {})] * 3)
    spec["placement_prefs"] = {"edge_connectors": ["J1", "J2", "J3"]}
    assert _placed(spec)[1]["J3"] == "top"


def test_the_left_edge_stays_the_default_while_it_has_room():
    unnamed = place_board(parse_spec(_spec((60, 70), *[(6, _UNNAMED)] * 3)))
    named = place_board(parse_spec(_spec((60, 70), *[(6, _LEFT)] * 3)))
    assert unnamed.positions == named.positions
    assert "edge_seats" not in unnamed.report


@pytest.mark.parametrize("at", range(3))
def test_the_unnamed_one_makes_way_for_those_told_left(at):
    keys = [_LEFT] * 3
    keys[at] = _UNNAMED
    edges = _placed(_spec((60, 40), *[(6, k) for k in keys]))[1]
    assert {r for r, e in edges.items() if e != "left"} == {f"J{at + 1}"}


def test_the_moved_one_is_turned_for_its_new_edge():
    """The wire openings of the terminal are on +y at rotation 0."""
    spec = _spec((60, 26), *[(_TERMINAL, _UNNAMED)] * 3)
    got, edges = _placed(spec)
    assert set(edges.values()) != {"left"}
    for ref, edge in edges.items():
        assert got.rotations[ref] % 360 == {"left": 270, "right": 90, "top": 180,
                                            "bottom": 0}[edge]


def test_the_moved_one_keeps_off_a_mounting_hole():
    hole = {"at_mm": [30, 3], "diameter_mm": 3.2}
    spec = _spec((60, 40), *[(6, _UNNAMED)] * 3, mounting_holes=[hole])
    got, _edges = _placed(spec)
    x0, y0, x1, y1 = courtyard_rect_world(
        parse_spec(spec).parts[2], at=got.positions["J3"], rot_deg=got.rotations["J3"])
    assert max(x0 - 30, 30 - x1, y0 - 3, 3 - y1) >= 1.6


def test_a_connector_longer_than_the_left_edge_takes_a_longer_one():
    edges = _placed(_spec((60, 25), (15, _UNNAMED)))[1]
    assert edges["J1"] in ("top", "bottom")


def test_no_room_on_any_edge_is_said():
    spec = _spec((20, 20), *[(6, _UNNAMED)] * 5)
    with pytest.warns(UserWarning, match="no other edge has room"):
        got = place_board(parse_spec(spec))
    assert got.report["edge_seats"]["no_room"]["left"]


@pytest.mark.parametrize("tool", ["build_project", "build_pcb"])
def test_the_tools_answer_names_the_full_edge(tool, tmp_path):
    from silkrein.server.tools import authoring
    spec = _spec((60, 40), *[(6, _LEFT)] * 3)
    run = getattr(authoring, tool)
    run = getattr(run, "fn", run)
    where = ({"out_dir": str(tmp_path), "project_name": "b", "schematic": False}
             if tool == "build_project" else {"out_path": str(tmp_path / "b.kicad_pcb")})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = run(spec=spec, place_board=True, **where)
    assert res["ok"] is False
    said = [w for w in res["warnings"] if "no room for J3 on the left edge" in w]
    assert len(said) == 1
    assert res["placement"]["edge_seats"]["no_room"] == {"left": ["J3"]}


def _with_block(spec, tmp_path, **block):
    spec = {**spec, "placement": block}
    return build_project(spec, tmp_path, project_name="b", place_board=True, schematic=False)


@pytest.mark.parametrize("holes", [False, True])
def test_a_placement_block_takes_another_edge_too(holes, tmp_path):
    """Two 1x06 fit 40 mm, and only one between two corner holes."""
    corners = [{"at_mm": [x, y], "diameter_mm": 3.2} for x in (4, 56) for y in (4, 36)]
    spec = _spec((60, 40), *[(6, _UNNAMED)] * 3, **({"mounting_holes": corners} if holes else {}))
    res = _with_block(spec, tmp_path)
    assert res["ok"] is True and res["placement"]["legal"] is True
    rows = {r["constraint"] for r in res["placement"]["constraints"]}
    assert all(r["met"] for r in res["placement"]["constraints"])
    assert rows >= ({"edge: J1 left", "edge: J2 any", "edge: J3 any"} if holes
                    else {"edge: J1 left", "edge: J2 left", "edge: J3 any"})


def test_a_placement_block_keeps_the_left_edge_that_has_room(tmp_path):
    res = _with_block(_spec((60, 70), *[(6, _UNNAMED)] * 3), tmp_path)
    assert {r["constraint"] for r in res["placement"]["constraints"]} == {
        "edge: J1 left", "edge: J2 left", "edge: J3 left"}


def test_a_placement_block_refuses_a_full_edge_that_was_named(tmp_path):
    with pytest.raises(ValueError, match=r"J1, J2, J3 need .* of the left edge"):
        _with_block(_spec((60, 40), *[(6, _LEFT)] * 3), tmp_path)
