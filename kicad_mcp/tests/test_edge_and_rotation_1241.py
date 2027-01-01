"""#1241 — a part with ``edge`` and ``pcb_rotation_deg`` stands on its edge at that rotation.

The rotation alone became a constraint, which replaced the one that held the part to its
edge: the part was placed like any other, with ``locked_anchors`` empty and no warning.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.core.constraints import Constraint, Constraints
from silkrein.layout.authoring.pcb.edge_seats import with_edge_connectors
from silkrein.layout.authoring.pcb.placer_types import CASCADE

from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

SIZE = (50, 40)
#: A header across the edge has the room for its reference between pin 1 and the edge (mm).
ON_EDGE = 4.2
_HDR = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"


def _spec(size=SIZE, **j1) -> dict:
    parts = [{"ref": "J1", "value": "X", "footprint": _HDR, **j1}]
    parts += [{"ref": f"R{i}", "value": "1k", "footprint": "0603"} for i in range(1, 5)]
    return {"board": {"layers": 2, "size_mm": list(size)}, "parts": parts,
            "nets": [{"name": f"N{n}", "nodes": [["J1", str(n)], [f"R{n}", "1"]]}
                     for n in range(1, 5)]}


def _j1(res) -> tuple[list, float]:
    """The box round J1's pin centres and its rotation, by this file's own arithmetic."""
    part = next(p for p in res["_placed"] if p.ref == "J1")
    x, y = part.pcb_at_mm
    rot = round(part.pcb_rotation_deg) % 360
    dx, dy = {0: (0, 7.62), 90: (7.62, 0), 180: (0, -7.62), 270: (-7.62, 0)}[rot]
    return [min(x, x + dx), min(y, y + dy), max(x, x + dx), max(y, y + dy)], rot


@pytest.fixture
def build(tmp_path, monkeypatch):
    """``build_pcb`` with the placed parts in the result."""
    from silkrein.layout.authoring.pcb import explicit_pose_hold as hold
    placed: list = []
    check = hold.check_held_poses

    def spy(info, circuit):
        placed[:] = circuit.parts
        return check(info, circuit)

    monkeypatch.setattr(hold, "check_held_poses", spy)

    def run(spec, **kw):
        res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=True, **kw)
        return {**res, "_placed": list(placed)}
    return run


def _inset(box, edge) -> float:
    return {"left": box[0], "top": box[1], "right": SIZE[0] - box[2],
            "bottom": SIZE[1] - box[3]}[edge]


@pytest.mark.parametrize("edge", ["left", "right", "top", "bottom"])
@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_the_part_is_on_its_edge_at_the_given_rotation(build, edge, rot):
    res = build(_spec(edge=edge, pcb_rotation_deg=rot))
    box, got = _j1(res)
    assert got == rot
    assert _inset(box, edge) < ON_EDGE
    assert list(res["placement"]["locked_anchors"]) == ["J1"]
    assert res["placement"]["legal"] is True
    assert res["placement"]["held_explicit_pose"]["not_kept"] == []


def test_the_rotation_the_placer_would_choose_gives_the_same_board(build, tmp_path):
    """Saying what the cascade does anyway changes nothing. By name: without a rotation the
    default is the floorplan (#162), which has none for a part it only knows the edge of."""
    free = parse_spec(_spec(edge="right"))
    rot = with_edge_connectors(free, None).fixed["J1"].rotation_deg
    build(_spec(edge="right", pcb_rotation_deg=rot), placer=CASCADE)
    said = (tmp_path / "b.kicad_pcb").read_text()
    build_pcb(_spec(edge="right"), tmp_path / "b.kicad_pcb", place_board=True, placer=CASCADE)
    assert (tmp_path / "b.kicad_pcb").read_text() == said


def test_an_edge_connector_without_a_named_edge_keeps_both_too(build):
    box, rot = _j1(build(_spec(role="edge_connector", pcb_rotation_deg=90)))
    assert rot == 90 and _inset(box, "left") < ON_EDGE


def _entry(**kw) -> Constraints:
    return Constraints(version=1, path=Path(), fixed={"J1": Constraint(ref="J1", **kw)})


@pytest.mark.parametrize("said", [
    {"x_mm": 20.0, "y_mm": 12.0}, {"edge": "top"}, {"region": (10.0, 10.0, 30.0, 30.0)},
    {"relative_to": "R1", "relative_pin": "1"}])
def test_an_entry_that_places_the_part_still_wins(said):
    entry = _entry(**said)
    got = with_edge_connectors(parse_spec(_spec(edge="right")), entry)
    assert got.fixed["J1"] == entry.fixed["J1"]


def test_an_entry_without_a_pose_leaves_the_part_on_its_edge():
    circuit = parse_spec(_spec(edge="right"))
    free = with_edge_connectors(circuit, None).fixed["J1"]
    got = with_edge_connectors(circuit, _entry(reason="hands off")).fixed["J1"]
    assert (got.edge, got.rotation_deg, got.lock) == ("right", free.rotation_deg, True)


def test_no_edge_connector_leaves_the_constraints_as_they_are():
    circuit, entry = parse_spec(_spec(pcb_rotation_deg=90)), _entry(rotation_deg=90.0)
    assert with_edge_connectors(circuit, entry) is entry
    assert with_edge_connectors(circuit, None) is None


def test_two_parts_on_one_edge_are_side_by_side_at_their_rotations(build):
    spec = _spec(edge="right", pcb_rotation_deg=0)
    spec["parts"].append({"ref": "J2", "value": "X", "footprint": _HDR, "edge": "right",
                          "pcb_rotation_deg": 180})
    spec["nets"][0]["nodes"].append(["J2", "1"])
    res = build(spec)
    assert sorted(res["placement"]["locked_anchors"]) == ["J1", "J2"]
    assert res["placement"]["legal"] is True
    assert {p.ref: p.pcb_rotation_deg for p in res["_placed"] if p.ref[0] == "J"} == {
        "J1": 0, "J2": 180}
