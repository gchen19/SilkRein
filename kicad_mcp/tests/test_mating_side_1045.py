"""#1045 — a side-entry connector on a board edge has its mouth off the board.

The placer laid the longer side of the part along the edge and then only
considered a 180 degree flip, so a part deeper than it is wide had its mouth
ALONG the edge. The mouth directions below are read off the footprint drawings,
not computed by the code under test, and the turn is read from the emitted board.
"""
from __future__ import annotations

import json
import math

import pytest
from silkrein.core.constraints import Constraint, Constraints
from silkrein.layout.authoring.pcb.floorplan.from_circuit import problem_from_circuit
from silkrein.layout.authoring.pcb.floorplan.problem import edge_turns
from silkrein.layout.authoring.pcb.floorplan.spec_part import part_of

from kicad_mcp import sexpr
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import connector_edges
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.placer_constraints import _orient_pads_outward
from kicad_mcp.authoring.pcb.placer_types import CASCADE
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_OUT = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}
_USB = "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12"
_JST = "Connector_JST:JST_PH_S2B-PH-K_1x02_P2.00mm_Horizontal"
_BARREL = "Connector_BarrelJack:BarrelJack_Horizontal"
#: footprint -> (its mouth in its own frame, two of its pads)
_MOUTH = {_USB: ((0, 1), ("A5", "A1")), _JST: ((0, 1), ("1", "2")),
          _BARREL: ((-1, 0), ("1", "2"))}


def _spec(fp, pads, **j1) -> dict:
    return {
        "board": {"layers": 2, "size_mm": [50, 40]},
        "parts": [{"ref": "J1", "value": "J", "footprint": fp, **j1},
                  {"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": "A", "nodes": [["J1", pads[0]], ["R1", "1"]]},
                 {"name": "B", "nodes": [["J1", pads[1]], ["R1", "2"]]}],
    }


def _part(fp, **j1):
    return parse_spec({"parts": [{"ref": "J1", "value": "J", "footprint": fp, **j1}],
                       "nets": []}).parts[0]


def _all_turns(part, fp, edge) -> tuple[float, ...]:
    """The turn on ``edge`` by each of the three callers: a part's own ``edge``, the
    automatic arrangement, the placer of a ``placement`` block."""
    block = parse_spec({"board": {"layers": 2, "size_mm": [200, 200]}, "nets": [],
                        "parts": [{"ref": "J1", "value": "J", "footprint": fp}]})
    return (_orient_pads_outward(part, edge),
            connector_edges.facing_rotation(part, edge, 0.25),
            edge_turns(problem_from_circuit(block).by_ref["J1"])[edge])


def _turned(v, rot) -> tuple[int, int]:
    """``v`` on the board for a footprint at ``rot``: KiCad turns counter-clockwise
    with y down. Written out here so that the placer's own helper is not its judge."""
    a = math.radians(rot)
    return (round(v[0] * math.cos(a) + v[1] * math.sin(a)),
            round(-v[0] * math.sin(a) + v[1] * math.cos(a)))


def _emitted_rotation(pcb) -> float:
    for fp in sexpr.loads(pcb.read_text())[1:]:
        if not isinstance(fp, list) or sexpr.tag_of(fp) != "footprint":
            continue
        kids = [c for c in fp if isinstance(c, list)]
        if any(sexpr.tag_of(c) == "property" and c[1:3] == ["Reference", "J1"] for c in kids):
            at = next(c for c in kids if sexpr.tag_of(c) == "at")
            return float(at[3]) if len(at) > 3 else 0.0
    pytest.fail("no J1 on the board")


@pytest.mark.parametrize("edge", _OUT)
@pytest.mark.parametrize("fp", _MOUTH)
def test_the_mouth_points_off_the_built_board(fp, edge, tmp_path):
    mouth, pads = _MOUTH[fp]
    res = build_project(_spec(fp, pads, edge=edge), tmp_path, project_name="b",
                        place_board=True, schematic=False)
    assert _turned(mouth, _emitted_rotation(tmp_path / "b.kicad_pcb")) == _OUT[edge]
    assert res["outline_ok"] is True


@pytest.mark.parametrize("edge", _OUT)
@pytest.mark.parametrize("fp", _MOUTH)
def test_the_automatic_arrangement_turns_them_the_same_way(fp, edge):
    rot = connector_edges.facing_rotation(_part(fp), edge, 0.25)
    assert _turned(_MOUTH[fp][0], rot) == _OUT[edge]


def test_connectors_the_planner_seats_face_out():
    """No ``edge`` given and one column too long for the board: the planner picks
    the edges, and every mouth is off the board on the one it picked."""
    spec = _spec(_USB, _MOUTH[_USB][1], role="connector")
    spec["board"]["size_mm"] = [60, 30]
    spec["parts"] += [
        {"ref": "J2", "value": "J", "footprint": _JST, "role": "connector"},
        {"ref": "J3", "value": "J", "footprint": _BARREL, "role": "connector"}]
    placed = place_board(parse_spec(spec))
    edges = placed.report["connector_arrangement"]["edges"]
    assert set(edges) == {"J1", "J2", "J3"}
    for ref, fp in (("J1", _USB), ("J2", _JST), ("J3", _BARREL)):
        assert _turned(_MOUTH[fp][0], placed.rotations[ref]) == _OUT[edges[ref]], ref


_IFA = "RF_Antenna:Texas_SWRA117D_2.4GHz_Right"


@pytest.mark.parametrize("authored", [0, 90])
def test_an_antenna_the_planner_seats_keeps_its_turn(authored):
    """#1336: nothing mates with one, so its pads name no side to turn outward."""
    spec = _spec(_USB, _MOUTH[_USB][1], role="connector")
    spec["board"]["size_mm"] = [60, 30]
    spec["parts"] += [
        {"ref": "J2", "value": "J", "footprint": _JST, "role": "connector"},
        {"ref": "AE1", "value": "IFA", "footprint": _IFA, "role": "connector",
         "rotation_deg": authored}]
    placed = place_board(parse_spec(spec))
    assert "AE1" in placed.report["connector_arrangement"]["edges"]
    assert placed.rotations["AE1"] == authored
    edges = placed.report["connector_arrangement"]["edges"]
    assert _turned(_MOUTH[_USB][0], placed.rotations["J1"]) == _OUT[edges["J1"]]


@pytest.mark.parametrize("edge", _OUT)
@pytest.mark.parametrize("fp", [_IFA, "RF_Antenna:Johanson_2450AT43F0100"])
def test_untangling_pins_does_not_turn_an_antenna(fp, edge):
    """The pads of a chip antenna are at its two ends, so they show no side at all."""
    ant = _part(fp, role="connector")
    cand = connector_edges._candidates([ant], 0.25)["J1"][edge]
    assert cand.rot == 0.0 and connector_edges.one_way_round(ant, edge, cand.rot, 0.25)


@pytest.mark.parametrize("edge", _OUT)
def test_mounting_tabs_do_not_hide_the_mouth(edge):
    """The two tabs of a two-pin JST SH balance its two contacts: the centre of
    all four pads is the centre of the part. Its contacts are at -y."""
    fp = "Connector_JST:JST_SH_SM02B-SRSS-TB_1x02-1MP_P1.00mm_Horizontal"
    for rot in _all_turns(_part(fp), fp, edge):
        assert _turned((0, 1), rot) == _OUT[edge]


@pytest.mark.parametrize("edge", _OUT)
@pytest.mark.parametrize("fp", [
    "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
    "Connector_PinHeader_2.54mm:PinHeader_1x20_P2.54mm_Vertical",
    # pads off centre along the long side, by its staggered pins / by one tab of two
    "TerminalBlock_WAGO:TerminalBlock_WAGO_236-309_1x09_P10.00mm_45Degree",
    "Connector_IDC:IDC-Header_2x08-1MP_P2.54mm_Latch_Vertical",
    # wider than deep, and the other way round with the Reference text counted
    "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical",
])
def test_a_part_with_no_mouth_lies_along_its_edge(fp, edge):
    part = _part(fp)
    x0, y0, x1, y1 = geom._drawn_courtyard_bbox(part.footprint)
    long_side = (1, 0) if x1 - x0 > y1 - y0 else (0, 1)
    for rot in _all_turns(part, fp, edge):
        along = _turned(long_side, rot)
        assert along[0] * _OUT[edge][0] + along[1] * _OUT[edge][1] == 0


@pytest.mark.parametrize("edge", _OUT)
def test_a_connector_on_the_back_faces_out_too(edge):
    """KiCad's flip negates a footprint's y, so on the back the JST's mouth is at -y."""
    part = _part(_JST, layer="B.Cu")
    assert _turned((0, -1), _orient_pads_outward(part, edge)) == _OUT[edge]


def test_untangling_pins_never_turns_a_mouth_inboard():
    """The pin-order pass may turn a symmetric header by 180 degrees, not these."""
    for fp in _MOUTH:
        for edge in _OUT:
            rot = connector_edges.facing_rotation(_part(fp), edge, 0.25)
            assert connector_edges.one_way_round(_part(fp), edge, rot, 0.25)
    header = _part("Connector_PinHeader_2.54mm:PinHeader_1x20_P2.54mm_Vertical")
    assert not connector_edges.one_way_round(header, "left", 0.0, 0.25)


# ── #1150: a screw terminal, whose pins say nothing of the side its wires go in at ──

_PHOENIX = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_"
#: Their wire openings are on +y, read off KiCad's 3D models.
_TERMINALS = [
    _PHOENIX + "MKDS-1,5-3-5.08_1x03_P5.08mm_Horizontal",
    _PHOENIX + "MKDS-1-2-3.81_1x02_P3.81mm_Horizontal",
    _PHOENIX + "MKDS-3-2-5.08_1x02_P5.08mm_Horizontal",       # deeper than it is wide
    _PHOENIX + "PT-1,5-3-5.0-H_1x03_P5.00mm_Horizontal",
    _PHOENIX + "MPT-0,5-4-2.54_1x04_P2.54mm_Horizontal",
    "TerminalBlock_Altech:Altech_AK300_1x02_P5.00mm_45-Degree",
    "ScrewTerminal_1x03",                                     # the catalog's name for an MKDS-1,5
]
#: A terminal block nobody has looked at.
_UNKNOWN = "TerminalBlock_RND:TerminalBlock_RND_205-00001_1x02_P5.00mm_Horizontal"


@pytest.mark.parametrize("edge", _OUT)
@pytest.mark.parametrize("fp", _TERMINALS)
def test_a_screw_terminal_opens_off_the_board(fp, edge):
    part = _part(fp)
    for rot in _all_turns(part, fp, edge):
        assert _turned((0, 1), rot) == _OUT[edge]
    assert connector_edges.one_way_round(part, edge, rot, 0.25)


@pytest.mark.parametrize("edge", _OUT)
def test_a_screw_terminal_on_the_back_opens_off_the_board_too(edge):
    part = _part(_TERMINALS[0], layer="B.Cu")
    assert _turned((0, -1), _orient_pads_outward(part, edge)) == _OUT[edge]
    assert _turned((0, -1), edge_turns(part_of(part))[edge]) == _OUT[edge]


@pytest.mark.parametrize("own_edge", [True, False])
@pytest.mark.parametrize("edge", _OUT)
def test_a_screw_terminal_opens_off_the_built_board(edge, own_edge, tmp_path):
    spec = _spec(_TERMINALS[0], ("1", "2"), **({"edge": edge} if own_edge else {}))
    if not own_edge:
        spec["placement"] = {"edges": {"J1": edge}}
    res = build_project(spec, tmp_path, project_name="b", place_board=True, schematic=False)
    assert _turned((0, 1), _emitted_rotation(tmp_path / "b.kicad_pcb")) == _OUT[edge]
    assert res["outline_ok"] is True
    assert not [w for w in res["warnings"] if "wires go in" in w]


def test_a_terminal_with_no_known_opening_says_so(tmp_path):
    """Where neither the pins nor the family name the side, the answer does not pass as met
    without a word. A pin header has no such side, and nothing is said of one."""
    header = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"
    for fp, block, known in ((_UNKNOWN, True, False), (_UNKNOWN, False, False),
                             (header, True, True), (header, False, True)):
        spec = _spec(fp, ("1", "2"), **({} if block else {"edge": "left"}))
        if block:
            spec["placement"] = {"edges": {"J1": "left"}}
        res = build_project(spec, tmp_path, project_name="b", place_board=True, schematic=False)
        said = [w for w in res["warnings"] if "wires go in" in w]
        assert (not said) if known else ("J1" in said[0]), (fp, block)
        if block:
            row = next(r for r in res["placement"]["constraints"] if "J1" in r["constraint"])
            assert row["met"] and row.get("facing") == (None if known else "not known")


# ── #1234: the same terminal that got to its edge without an ``edge`` in the spec ──

_HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"


def _placed(spec, tmp_path, *, sidecar=None, extra=None, **kw):
    """The built board's J1 turn, what was said of its wire side, and the answer."""
    if sidecar is not None:
        (tmp_path / "b.constraints.json").write_text(
            json.dumps({"version": 1, "fixed": [{"ref": "J1", **sidecar}]}))
    if extra is None:
        res = build_project(spec, tmp_path, project_name="b", place_board=True,
                            schematic=False, **kw)
    else:                                    # how a layout recipe reaches the placer
        res = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=True, extra_constraints=(
            Constraints(version=1, path=tmp_path, fixed={"J1": Constraint(ref="J1", **extra)})))
    said = [w for w in res.get("warnings", ()) if "wires go in" in w]
    return _emitted_rotation(tmp_path / "b.kicad_pcb"), said, res


@pytest.mark.parametrize("outline", [True, False])
@pytest.mark.parametrize("authored", [0, 90, 180, 270])
@pytest.mark.parametrize("fp", [_TERMINALS[0], _TERMINALS[2]])
def test_a_terminal_in_the_default_column_opens_to_the_left(fp, authored, outline, tmp_path):
    spec = _spec(fp, ("1", "2"), role="connector", rotation_deg=authored)
    if not outline:
        del spec["board"]["size_mm"]
    rot, said, res = _placed(spec, tmp_path, placer=CASCADE)       # it has the column (#162)
    assert res["placement"]["connectors"] == ["J1"]
    assert "connector_arrangement" not in res["placement"]         # the column was kept
    assert _turned((0, 1), rot) == _OUT["left"]
    assert res["placement"]["legal"] and not said


def test_an_inferred_connector_opens_to_the_left_too(tmp_path):
    rot, said, res = _placed(_spec(_TERMINALS[0], ("1", "2")), tmp_path, infer_connectors=True)
    assert res["placement"]["connectors"] == ["J1"]
    assert _turned((0, 1), rot) == _OUT["left"] and not said


def test_the_global_placer_s_column_opens_to_the_left_too():
    spec = _spec(_TERMINALS[0], ("1", "2"), role="connector")
    placed = place_board(parse_spec(spec), config=BoardPlacerConfig(global_place=True))
    assert _turned((0, 1), placed.rotations["J1"]) == _OUT["left"]


@pytest.mark.parametrize("how", ["sidecar", "extra"])
@pytest.mark.parametrize("edge", _OUT)
def test_a_terminal_sent_to_an_edge_by_a_constraint_opens_off_it(edge, how, tmp_path):
    rot, said, _res = _placed(_spec(_TERMINALS[0], ("1", "2")), tmp_path, **{how: {"edge": edge}})
    assert _turned((0, 1), rot) == _OUT[edge] and not said


def test_a_constraint_s_edge_beats_the_spec_s(tmp_path):
    spec = _spec(_TERMINALS[0], ("1", "2"), edge="left")
    rot, _said, _res = _placed(spec, tmp_path, sidecar={"edge": "right"})
    assert _turned((0, 1), rot) == _OUT["right"]


@pytest.mark.parametrize("told", [
    {"spec": {"role": "connector", "pcb_rotation_deg": 90}},
    {"sidecar": {"edge": "left", "rotation_deg": 90}},
    {"spec": {"role": "connector"}, "sidecar": {"rotation_deg": 90}},
])
@pytest.mark.parametrize("fp", [_TERMINALS[0], _UNKNOWN])
def test_a_turn_the_user_gave_stands_and_nothing_is_said(fp, told, tmp_path):
    rot, said, _res = _placed(_spec(fp, ("1", "2"), **told.get("spec", {})), tmp_path,
                              sidecar=told.get("sidecar"))
    assert rot == 90.0 and not said


@pytest.mark.parametrize("way", [
    {"spec": {"role": "connector"}}, {"infer_connectors": True},
    {"sidecar": {"edge": "right"}}, {"extra": {"edge": "right"}}])
def test_an_unknown_terminal_is_named_whichever_way_it_got_to_its_edge(way, tmp_path):
    way = dict(way)
    own = way.pop("spec", {})
    _rot, said, _res = _placed(_spec(_UNKNOWN, ("1", "2"), **own), tmp_path, **way)
    assert len(said) == 1 and "J1" in said[0]


def test_a_terminal_that_is_not_sent_to_an_edge_keeps_its_turn(tmp_path):
    """Packed with the other parts, or seated in the user's own area: no edge to open off."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    for sub, side in (("a", None), ("b", {"region": [10, 10, 40, 30]})):
        rot, said, _res = _placed(_spec(_UNKNOWN, ("1", "2"), rotation_deg=90), tmp_path / sub,
                                  sidecar=side, placer=CASCADE)    # the floorplan sends it to one
        assert rot == 90.0 and not said


def test_a_pin_header_in_the_column_keeps_its_turn(tmp_path):
    spec = _spec(_HEADER, ("1", "2"), role="connector", rotation_deg=90)
    rot, said, _res = _placed(spec, tmp_path)
    assert rot == 90.0 and not said


def test_the_column_is_measured_with_its_terminals_as_they_will_lie():
    """Three terminals 17 mm long lie end to end in the column: too long for a board of
    48 mm, and only because they were turned."""
    spec = _spec(_TERMINALS[0], ("1", "2"), role="connector")
    spec["board"]["size_mm"] = [80, 48]
    spec["parts"] += [{"ref": r, "value": "J", "footprint": _TERMINALS[0], "role": "connector"}
                      for r in ("J2", "J3")]
    placed = place_board(parse_spec(spec))
    edges = placed.report["connector_arrangement"]["edges"]
    for ref in ("J1", "J2", "J3"):
        assert _turned((0, 1), placed.rotations[ref]) == _OUT[edges[ref]], ref


# ── #1300: every other connector with a known mating side, in the same column ──

@pytest.mark.parametrize("outline", [True, False])
@pytest.mark.parametrize("authored", [0, 90, 180, 270])
@pytest.mark.parametrize("fp", sorted(_MOUTH))
def test_a_connector_in_the_default_column_opens_to_the_left(fp, authored, outline, tmp_path):
    mouth, pads = _MOUTH[fp]
    spec = _spec(fp, pads, role="connector", rotation_deg=authored)
    if not outline:
        del spec["board"]["size_mm"]
    rot, said, res = _placed(spec, tmp_path, placer=CASCADE)
    assert res["placement"]["connectors"] == ["J1"]
    assert "connector_arrangement" not in res["placement"]         # the column was kept
    assert _turned(mouth, rot) == _OUT["left"]
    assert res["placement"]["legal"] and not said


@pytest.mark.parametrize("fp", sorted(_MOUTH))
def test_an_inferred_connector_and_the_global_column_open_to_the_left_too(fp, tmp_path):
    mouth, pads = _MOUTH[fp]
    rot, _said, res = _placed(_spec(fp, pads), tmp_path, placer=CASCADE, infer_connectors=True)
    assert res["placement"]["connectors"] == ["J1"] and _turned(mouth, rot) == _OUT["left"]
    placed = place_board(parse_spec(_spec(fp, pads, role="connector")),
                         config=BoardPlacerConfig(global_place=True))
    assert _turned(mouth, placed.rotations["J1"]) == _OUT["left"]


@pytest.mark.parametrize("fp", sorted(_MOUTH))
def test_the_floorplan_opens_it_off_the_edge_it_chose(fp, tmp_path):
    """The other placer has no column: it sends a connector to an edge and turns it for that."""
    mouth, pads = _MOUTH[fp]
    rot, _said, res = _placed(_spec(fp, pads, role="connector"), tmp_path)
    assert res["placement"]["placer"]["used"] == "floorplan"
    edge = res["placement"]["connector_arrangement"]["edges"]["J1"]
    assert _turned(mouth, rot) == _OUT[edge]


@pytest.mark.parametrize("told", [
    {"spec": {"role": "connector", "pcb_rotation_deg": 90}},
    {"spec": {"role": "connector"}, "sidecar": {"rotation_deg": 90}},
    {"spec": {"role": "connector", "pcb_at_mm": [20, 20], "pcb_rotation_deg": 90}},
])
def test_a_connector_the_user_turned_stays_as_it_is(told, tmp_path):
    rot, _said, _res = _placed(_spec(_USB, ("A5", "A1"), **told["spec"]), tmp_path,
                               sidecar=told.get("sidecar"), placer=CASCADE)
    assert rot == 90.0


def test_a_connector_the_column_does_not_hold_keeps_its_turn(tmp_path):
    """Without the role and without the guess from its name it is packed with the others."""
    rot, _said, res = _placed(_spec(_USB, ("A5", "A1"), rotation_deg=90), tmp_path,
                              placer=CASCADE, infer_connectors=False)
    assert res["placement"]["connectors"] == [] and rot == 90.0


@pytest.mark.parametrize("fp", [_HEADER, "RF_Antenna:Texas_SWRA117D_2.4GHz_Right"])
def test_a_part_nothing_mates_with_from_the_side_keeps_its_turn_in_the_column(fp, tmp_path):
    spec = _spec(fp, ("1", "2"), role="connector", rotation_deg=90)
    rot, _said, res = _placed(spec, tmp_path, placer=CASCADE)
    assert res["placement"]["connectors"] == ["J1"] and rot == 90.0
