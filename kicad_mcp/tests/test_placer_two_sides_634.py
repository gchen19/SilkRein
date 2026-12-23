"""#634 — a part on the back takes no room on the front.

The placer compared every pair of parts whatever their side, so half the parts
of a board on ``B.Cu`` freed nothing: 12 loose 0805s took 189.6 mm² with 0 or 6
of them on the back, at the same coordinates."""
from __future__ import annotations

import json
import shutil
import subprocess
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core.constraints import Constraint, Constraints
from silkrein.layout.authoring.pcb import footprint_geom as geom
from silkrein.layout.authoring.pcb import placer_cascade
from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from silkrein.layout.authoring.pcb.board_score import score_board
from silkrein.layout.authoring.pcb.companion_infer import _seat_is_legal
from silkrein.layout.authoring.pcb.decap_underside_score import annotate_rescore
from silkrein.layout.authoring.pcb.placement_check import check_placement
from silkrein.layout.authoring.pcb.placer_companions import _placed_obstacle_aabbs
from silkrein.layout.authoring.pcb.placer_envelope_guard import resolve_envelope_overlaps
from silkrein.layout.authoring.pcb.placer_legalize import (
    _legalize,
    _resolve_pad_shorts,
    _snap_to_grid_keeping_courtyards,
)
from silkrein.layout.authoring.pcb.placer_refine import (
    _courtyard_overlap_measure,
    _min_cross_net_pad_gap,
)
from silkrein.layout.authoring.pcb.two_sides import Packings, in_the_way, side_map, sides_taken

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec

R0805 = "Resistor_SMD:R_0805_2012Metric"
HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"


def _circuit(fps: dict, back=(), board=None, at=None):
    """Parts ``{ref: footprint}``, each pad 1 on net A and each pad 2 on net B."""
    parts = [{"ref": r, "value": "X", "footprint": fp,
              "symbol": "Device:R" if fp == R0805 else "Connector_Generic:Conn_01x04",
              **({"layer": "B.Cu"} if r in back else {}),
              **({"pcb_at_mm": at[r]} if at else {})}
             for r, fp in fps.items()]
    return parse_spec({"parts": parts, "board": board or {"layers": 2}, "nets": [
        {"name": n, "nodes": [[r, p] for r in fps]} for n, p in (("A", "1"), ("B", "2"))]},
        strict=False)


TWELVE = {f"R{i}": R0805 for i in range(1, 13)}


def _loose(n, back=()):
    return _circuit({f"R{i}": R0805 for i in range(1, n + 1)}, back)


def _rects(circuit, placement):
    by = {p.ref: p for p in circuit.parts}
    return {r: geom.courtyard_rect_world(by[r], at=at, rot_deg=placement.rotations.get(r, 0.0))
            for r, at in placement.positions.items()}


def _area(placement):
    x0, y0, x1, y1 = placement.outline_bbox
    return (x1 - x0) * (y1 - y0)


def _over(rects, one, other):
    return [(a, b) for a in one for b in other
            if geom.aabb_overlap_area(rects[a], rects[b]) > 0.01]


BACK6 = tuple(f"R{i}" for i in range(1, 7))


@pytest.mark.parametrize("refine", [False, True])
def test_half_the_parts_on_the_back_make_a_smaller_board(refine):
    cfg = BoardPlacerConfig(refine=refine)
    one, two = _loose(12), _loose(12, BACK6)
    flat, both = place_board(one, config=cfg), place_board(two, config=cfg)
    assert _area(both) < 0.6 * _area(flat)
    rects = _rects(two, both)
    front = [r for r in rects if r not in BACK6]
    assert _over(rects, BACK6, front)               # they really lie under each other
    for side in (BACK6, front):
        assert not [(a, b) for a, b in _over(rects, side, side) if a != b]
    assert both.score.lex_tuple() == (0, 0, 0, 0)


def test_a_board_with_all_parts_on_one_side_is_placed_as_before():
    """Chip passives are their own mirror image, so front and back must agree."""
    refs = [f"R{i}" for i in range(1, 13)]
    front, back = place_board(_loose(12)), place_board(_loose(12, refs))
    assert front.positions == back.positions
    assert front.positions["R1"] == (4.0, 3.0)      # the coordinates before #634
    assert front.positions["R9"] == (9.5, 22.5)
    assert side_map(_loose(12).parts) is None
    assert side_map(_loose(12, refs).parts) is None


def test_a_through_hole_part_keeps_both_sides():
    fps = {"J1": HEADER, "J2": HEADER, "R1": R0805, "R2": R0805, "R3": R0805, "R4": R0805}
    circuit = _circuit(fps, back=("J2", "R1", "R2"))
    placement = place_board(circuit)
    rects = _rects(circuit, placement)
    assert not _over(rects, ["J1"], [r for r in fps if r != "J1"])
    assert not _over(rects, ["J2"], [r for r in fps if r != "J2"])
    sides = side_map(circuit.parts)
    assert sides.apart("R1", "R3")
    assert not sides.apart("R1", "R2")
    assert not sides.apart("J1", "R1") and not sides.apart("J2", "R3")
    assert not sides.apart("R1", "nobody")


def test_a_through_hole_part_with_smd_parts_on_one_side_only_needs_no_map():
    assert side_map(_circuit({"J1": HEADER, "R1": R0805}, back=("R1",)).parts) is None


def _pair(back):
    circuit = _circuit({"R1": R0805, "R2": R0805}, back)
    return circuit, circuit.parts, {p.ref: p for p in circuit.parts}


@pytest.mark.parametrize("back, meets", [((), True), (("R2",), False), (("R1", "R2"), True)])
def test_every_pair_check_asks_the_side(back, meets):
    """Two 0805s 0.5 mm apart: each pass separates or counts them only when they
    share a side."""
    circuit, parts, by_ref = _pair(back)
    rot = {"R1": 0.0, "R2": 0.0}
    here = {"R1": (10.0, 10.0), "R2": (10.5, 10.0)}

    at = dict(here)
    _legalize(parts, at, {"R1": (1.68, 0.95), "R2": (1.68, 0.95)}, BoardPlacerConfig())
    assert (at != here) is meets

    at = dict(here)
    notes = resolve_envelope_overlaps(parts, by_ref, at, rot, pinned=frozenset())
    assert (at != here) is meets and bool(notes) is meets

    at = {"R1": (10.0, 10.0), "R2": (11.5, 10.0)}   # pad 2 of R1 on pad 1 of R2
    was = dict(at)
    notes = _resolve_pad_shorts(parts, by_ref, at, rot, circuit.nets, pinned=frozenset())
    assert (at != was) is meets and bool(notes) is meets

    before = {"R1": (10.0, 10.0), "R2": (13.4, 10.0)}
    at = {"R1": (10.0, 10.0), "R2": (13.0, 10.0)}
    steps = _snap_to_grid_keeping_courtyards(
        parts, before, at, rot, 0.5, {"R1", "R2"}, two_pad=True, shallow_two_pad=True)
    assert bool(steps) is meets

    assert (_courtyard_overlap_measure(parts, here, rot)[0] > 0.0) is meets
    net_of = {(r, str(p)): n.name for n in circuit.nets for r, p in n.nodes}
    assert (_min_cross_net_pad_gap(parts, here, rot, net_of) < 5.0) is meets
    assert bool(_placed_obstacle_aabbs(by_ref, here, rot, exclude={"R1"})) is meets
    mine = geom.courtyard_rect_world(by_ref["R1"], at=here["R1"], rot_deg=0.0)
    assert _seat_is_legal("R1", mine, in_the_way(here, {"R1"}, by_ref),
                          {"R2": (1.68, 0.95)}, {}, {}) is not meets

    score = score_board(parts, here, rot, (0, 0, 30, 30),
                        back_refs={p.ref for p in parts if p.layer == "B.Cu"})
    assert bool(score.courtyard_overlaps) is meets


def test_the_score_counts_a_part_under_a_through_hole_part():
    circuit = _circuit({"J1": HEADER, "R1": R0805, "R2": R0805}, back=("R1",))
    at = {"J1": (10.0, 10.0), "R1": (10.0, 12.0), "R2": (25.0, 25.0)}
    score = score_board(circuit.parts, at, {}, (0, 0, 40, 40), back_refs={"R1"})
    assert [v.refs for v in score.courtyard_overlaps] == [["J1", "R1"]]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_kicad_accepts_the_two_sided_board(tmp_path):
    fps = {"J1": HEADER, **{f"R{i}": R0805 for i in range(1, 13)}}
    circuit = _circuit(fps, BACK6)
    placement = place_board(circuit)
    placed = placement.apply_to(circuit)
    rects = _rects(circuit, placement)
    assert _over(rects, BACK6, [f"R{i}" for i in range(7, 13)])
    pcb, out = tmp_path / "b.kicad_pcb", tmp_path / "drc.json"
    build_pcb(placed, pcb)
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], check=True, capture_output=True, timeout=120)
    kinds = {v["type"] for v in json.loads(out.read_text())["violations"]}
    assert not kinds & {"courtyards_overlap", "shorting_items", "clearance",
                        "hole_clearance", "pth_inside_courtyard", "solder_mask_bridge"}, kinds
    assert check_placement(pcb)["legal"]

# --- what the first version got wrong ------------------------------------------

SMA = "Connector_Coaxial:SMA_Amphenol_132289_EdgeMount"
TAG = "Connector:Tag-Connect_TC2030-IDC-NL_2x03_P1.27mm_Vertical"
SLIMSTACK = "Connector_Molex:Molex_SlimStack_502430-2610_2x13_P0.40mm_Vertical"
VSON = "Package_SON:VSON-10-1EP_3x3mm_P0.5mm_EP1.65x2.4mm"
SWITCH = "Button_Switch_SMD:SW_SPDT_PCM12"
QFN = "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm"
BGA = ("Package_BGA:BGA-100_11.0x11.0mm_Layout10x10_P1.0mm_"
       "Ball0.5mm_Pad0.4mm_NSMD")
SOIC = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
DIP = "Package_DIP:DIP-16_W7.62mm"
R0402 = "Resistor_SMD:R_0402_1005Metric"


@pytest.mark.parametrize("fp, there, with_vias", [
    (R0805, "F", "F"), (SOIC, "F", "F"),
    (HEADER, "FB", "FB"),
    (TAG, "FB", "FB"), (SWITCH, "FB", "FB"),    # locating holes without a pad number
    (SMA, "FB", "FB"),                          # pads and a courtyard on B.Cu, no hole
    (SLIMSTACK, "FB", "FB"),                    # a cut-out in the board under it
    (VSON, "F", "FB"),                          # an exposed pad numbered like its tabs
    (QFN, "F", "FB"),                           # an exposed pad takes vias
    (BGA, "F", "FB"),                           # so does a ball grid
])
def test_the_sides_a_footprint_takes(fp, there, with_vias):
    part = _circuit({"X1": fp}).parts[0]
    assert sides_taken(part, vias=False) == frozenset(there)
    assert sides_taken(part) == frozenset(with_vias)


def _kicad_errors(circuit, placement, tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(placement.apply_to(circuit), pcb)
    report = check_placement(pcb)
    return report["errors"], report["drc"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize("fp", [TAG, SMA, SWITCH, SLIMSTACK])
def test_back_parts_stay_off_a_front_part_that_reaches_through(fp, tmp_path):
    back = [f"R{i}" for i in range(1, 21)]
    circuit = _circuit({"X1": fp, **dict.fromkeys(back, R0402)}, back)
    placement = place_board(circuit)
    assert not _over(_rects(circuit, placement), ["X1"], back)
    errors, drc = _kicad_errors(circuit, placement, tmp_path)
    assert errors == 0, drc


def test_through_hole_parts_with_back_parts_only_are_placed_as_before():
    """Nothing may overlap here, so there is nothing to lay under anything. The
    first version packed the resistors over the DIPs: 1864 mm² for 1225."""
    back = [f"R{i}" for i in range(1, 21)]
    fps = {"U1": DIP, "U2": DIP, "U3": DIP, **dict.fromkeys(back, R0805)}
    circuit = _circuit(fps, back)
    placement = place_board(circuit)
    assert side_map(circuit.parts) is None
    assert _area(placement) < 1300.0
    assert placement.score.lex_tuple() == (0, 0, 0, 0)


@pytest.mark.parametrize("fp", [DIP, QFN, BGA])
def test_back_parts_go_round_a_part_that_takes_both_sides(fp):
    back = [f"R{i}" for i in range(1, 9)]
    front = [f"R{i}" for i in range(9, 17)]
    fps = {"U1": fp, **dict.fromkeys([*back, *front], R0805)}
    circuit, flat = _circuit(fps, back), _circuit(fps)
    placement = place_board(circuit)
    rects = _rects(circuit, placement)
    assert not _over(rects, ["U1"], [*back, *front])
    assert _over(rects, back, front)
    assert _area(placement) < _area(place_board(flat))
    assert placement.score.lex_tuple() == (0, 0, 0, 0)


@pytest.mark.parametrize("n, fp", [(12, "Resistor_SMD:R_0603_1608Metric"), (10, R0805),
                                   (30, R0402)])
def test_back_parts_stay_off_the_decouplers_under_a_bga(n, fp):
    """The caps go in after the rest is placed; their room has to be kept."""
    back = [f"R{i}" for i in range(1, n + 1)]
    caps = {"C1": "D5", "C2": "E6", "C3": "F5", "C4": "G6"}
    circuit = parse_spec({"board": {"layers": 4}, "parts": [
        {"ref": "U1", "value": "IC", "footprint": BGA},
        *({"ref": c, "value": "100n", "footprint": "Capacitor_SMD:C_0402_1005Metric",
           "decouples": f"U1.{ball}", "layer": "B.Cu"} for c, ball in caps.items()),
        *({"ref": r, "value": "1k", "footprint": fp, "layer": "B.Cu"} for r in back)],
        "nets": [
            {"name": "VCC", "nodes": [["U1", b] for b in caps.values()]
             + [[c, "1"] for c in caps]},
            {"name": "GND", "nodes": [["U1", "D4"], ["U1", "E5"]] + [[c, "2"] for c in caps]},
            {"name": "A", "nodes": [[r, "1"] for r in back]},
            {"name": "B", "nodes": [[r, "2"] for r in back]}]}, strict=False)
    placement = place_board(circuit)
    assert placement.report["decouplers_under"]["placed"] == 4
    placed = {p.ref: p for p in placement.apply_to(circuit).parts}
    rects = {r: geom.courtyard_rect_world(p, at=p.pcb_at_mm, rot_deg=p.pcb_rotation_deg or 0.0)
             for r, p in placed.items()}
    assert not _over(rects, caps, back)
    assert placement.score.lex_tuple() == (0, 0, 0, 0)

    # and the score would have said so: a resistor put on a cap is an overlap
    placement.positions["R1"] = placement.positions["C1"]
    annotate_rescore(placement, circuit, BoardPlacerConfig())
    assert ["C1", "R1"] in [sorted(v.refs) for v in placement.score.courtyard_overlaps]


def test_a_part_turned_over_for_height_does_not_land_on_a_back_part():
    front, back = [f"C{i}" for i in range(1, 6)], [f"R{i}" for i in range(1, 9)]
    circuit = _circuit(dict.fromkeys([*front, *back], R0805), back)
    heights = {**dict.fromkeys([*front, *back], 0.5), "C3": 2.0}
    placement = place_board(circuit, part_heights=heights, enclosure={
        "internal_size_mm": [70, 70, 6.0], "standoff_height_mm": 3.5,
        "top_clearance_mm": 0.5, "bottom_clearance_mm": 0.5})
    assert "C3" in placement.report["enclosure"]["flipped_to_bottom"]
    assert placement.score.lex_tuple() == (0, 0, 0, 0)
    assert not _over(_rects(circuit, placement), ["C3"], back)


# --- the better of the two finished boards -------------------------------------

@pytest.fixture
def boards_made(monkeypatch):
    """How the interior of each board ``place_board`` made was packed."""
    made = []
    setup = placer_cascade._CascadePass.setup

    def counting(self):
        made.append("by side" if self.pack.__self__.by_side else "together")
        return setup(self)
    monkeypatch.setattr(placer_cascade._CascadePass, "setup", counting)
    return made


def test_a_two_sided_board_is_made_both_ways_and_any_other_once(boards_made):
    place_board(_circuit(TWELVE))
    assert boards_made == ["by side"]
    place_board(_circuit(TWELVE, TWELVE))
    assert boards_made == ["by side"] * 2
    place_board(_circuit(TWELVE, list(TWELVE)[:6]))
    assert boards_made == ["by side"] * 3 + ["together"]


def _board(lex, box, hpwl=1.0, too_tall=()):
    score = SimpleNamespace(lex_tuple=lambda: lex, acceptance_key=lambda: (lex, hpwl))
    return SimpleNamespace(outline_bbox=box, score=score,
                           report={"enclosure": {"unresolved": too_tall}})


@pytest.mark.parametrize("fitted, by_side, together, better", [
    # a legal board beats a smaller one; then the smaller; and a tie is by side
    (True, _board((0, 1, 0, 0), (0, 0, 5, 5)), _board((0, 0, 0, 0), (0, 0, 9, 9)), 1),
    (True, _board((0, 0, 0, 0), (0, 0, 9, 9)), _board((0, 0, 0, 1), (0, 0, 8, 9)), 1),
    (True, _board((0, 0, 0, 0), (0, 0, 9, 9)), _board((0, 0, 0, 0), (0, 0, 9, 9)), 0),
    # a board that fits the enclosure beats a smaller one that does not
    (True, _board((0, 0, 0, 0), (0, 0, 5, 5), too_tall=["R1"]),
     _board((0, 0, 0, 0), (0, 0, 9, 9)), 1),
    # in a requested outline the size says nothing
    (False, _board((0, 0, 0, 1), (0, 0, 9, 9)), _board((0, 0, 0, 0), (0, 0, 9, 9)), 1),
])
def test_which_board_is_kept_and_only_its_warnings(fitted, by_side, together, better):
    packings = Packings(_circuit(TWELVE, ["R1"]), BoardPlacerConfig())
    packings.split = True
    boards = [by_side, together]
    for i, _ in enumerate(packings.boards()):
        with packings.heard():
            warnings.warn(f"board {i}", stacklevel=1)
        packings.add(boards[i], fitted=fitted)
    with pytest.warns(UserWarning) as said:
        assert packings.best() is boards[better]
    assert [str(w.message) for w in said] == [f"board {better}"]


def test_only_one_boards_warnings_with_parts_put_on_the_back_by_a_constraint():
    """``backside_opposite`` puts C1 on the back; the spec has it on the front."""
    circuit = _circuit({"U1": SOIC, "C1": R0805, **TWELVE})
    fixed = {"C1": Constraint(ref="C1", relative_to="U1", relative_pin="1", side="opposite",
                              max_dist_mm=3.0),
             "R1": Constraint(ref="R1", x_mm=30.0, y_mm=30.0),
             "R2": Constraint(ref="R2", x_mm=32.0, y_mm=30.0)}
    with pytest.warns(UserWarning) as said:
        placed = place_board(circuit, config=BoardPlacerConfig(backside_opposite=True),
                             constraints=Constraints(version=1, path=Path("."), fixed=fixed))
    assert placed.backside_refs == {"C1"}
    assert ["R1/R2" in str(w.message) for w in said] == [True]


def test_a_block_that_is_smaller_but_taller_does_not_spoil_a_requested_outline(monkeypatch):
    fps = {"R1": R0402, "R2": R0402, "R3": "Resistor_SMD:R_1206_3216Metric", "R4": R0805,
           "U1": QFN, "U2": QFN}
    circuit = _circuit(fps, ["R2", "R3", "R4"], board={"size_mm": [17, 9]})
    assert place_board(circuit).score.lex_tuple() == (0, 0, 0, 0)
    # with that block alone it does not fit
    monkeypatch.setattr(Packings, "boards", lambda self: iter([None]))
    assert len(place_board(circuit).score.courtyard_overlaps) == 1


def test_parts_turned_over_for_height_are_decided_together():
    """Only the SOIC is mirrored by the flip. Deciding it alone packed the tall
    resistors over it, and each re-run turned a few more of them over onto it."""
    tall, low = [f"R{i}" for i in range(1, 7)], [f"R{i}" for i in range(7, 13)]
    circuit = _circuit({"U1": SOIC, **dict.fromkeys([*tall, *low], R0805)})
    placement = place_board(circuit, enclosure={
        "internal_size_mm": [70, 70, 6.0], "standoff_height_mm": 3.5,
        "top_clearance_mm": 0.5, "bottom_clearance_mm": 0.5},
        part_heights={"U1": 1.7, **dict.fromkeys(tall, 2.0), **dict.fromkeys(low, 0.4)})
    side = placement.report["enclosure"]["side_first"]
    assert side["decided"] == sorted([*tall, "U1"])
    assert side["settled"] and side["passes"] == 2
    assert placement.score.lex_tuple() == (0, 0, 0, 0)
