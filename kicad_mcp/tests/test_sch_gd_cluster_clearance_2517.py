"""SR-2517 — a ``place`` entry may not stack one boxed cluster on another's frame.

A subsystem frame is drawn ``SUBSYSTEM_BOX_MARGIN`` outside its expanded content
box, plus ``SUBSYSTEM_TITLE_HEIGHT`` at the top for the title strip. A ``place``
entry's ``gap_mm`` is measured between two ink boxes, so an entry that hangs one
boxed group under another with a small gap drew the lower frame — and its title
— across the upper cluster.

Measured carrier: ``rs485_node`` (``repro_frame_lift_v2s``) — the RS-485 frame
top sat 19.2 mm inside the Power frame, its title strip across the Power LED;
five frame pairs intersected.

The first test runs the real pipeline on a four-resistor sheet and fails on
main; the rest are unit tests of the pair → entry → gap arithmetic.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.emit import SUBSYSTEM_BOX_MARGIN as _M
from kicad_mcp.authoring.sch.emit import SUBSYSTEM_TITLE_HEIGHT as _TH


def _spec(gap_mm=5.08, side="below"):
    def r(ref, group):
        return {"ref": ref, "symbol": "Device:R", "value": "1k",
                "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": group}

    return {
        "board": {"name": "stacked_clusters_2517"},
        "parts": [r("R1", "upper"), r("R2", "upper"), r("R3", "lower"), r("R4", "lower")],
        "nets": [
            {"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
            {"name": "B", "nodes": [["R1", "2"], ["R3", "1"]]},
            {"name": "C", "nodes": [["R3", "2"], ["R4", "2"]]},
            {"name": "D", "nodes": [["R2", "2"], ["R4", "1"]]},
        ],
        "draw": [
            {"place": "R2", "relative_to": "R1", "side": "right", "gap_mm": 10.16},
            {"place": "R3", "relative_to": "R1", "side": side, "gap_mm": gap_mm},
            {"place": "R4", "relative_to": "R3", "side": "right", "gap_mm": 10.16},
        ],
    }


def _frames(res):
    from kicad_mcp.authoring.sch_gd.serialize import _expanded_subsystem_boxes
    boxes = _expanded_subsystem_boxes(res.parts, res.catalog, res.geometry)
    return {s: (b[0] - _M, b[1] - _M - _TH, b[2] + _M, b[3] + _M) for s, b in boxes.items()}


def _crossing(frames):
    names = sorted(frames)
    return [(a, b) for i, a in enumerate(names) for b in names[i + 1:]
            if min(frames[a][2], frames[b][2]) - max(frames[a][0], frames[b][0]) > 0.01
            and min(frames[a][3], frames[b][3]) - max(frames[a][1], frames[b][1]) > 0.01]


def test_a_cluster_placed_under_another_leaves_room_for_its_title_strip():
    """The defect, end to end: two boxed groups, the lower hung 5.08 mm under
    the upper. Their frames must not intersect, the lower stays below, and the
    build says which entry's gap it widened."""
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    diag = Diagnostics()
    res = _run_once(_spec(), diag=diag)
    frames = _frames(res)
    assert set(frames) == {"upper", "lower"}
    assert _crossing(frames) == [], f"frames intersect: {frames}"
    assert frames["lower"][1] >= frames["upper"][3] - 0.01
    assert res.parts["R3"].at_mm[1] > res.parts["R1"].at_mm[1]
    said = [r for r in diag.records if r.rule == "cluster_frame_clearance"]
    assert said and all(r.subject == "draw[1]" for r in said), [r.subject for r in said]


def test_a_gap_that_already_leaves_room_is_not_touched():
    """Room enough ⇒ no re-run, no record: the byte-identity contract."""
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    diag = Diagnostics()
    res = _run_once(_spec(gap_mm=40.64), diag=diag)
    assert _crossing(_frames(res)) == []
    assert not [r for r in diag.records if r.rule == "cluster_frame_clearance"]


# --- the arithmetic ---------------------------------------------------------

class _It:
    def __init__(self, index, ref, relative_to, side, gap_mm=12.7):
        self.index, self.ref, self.relative_to = index, ref, relative_to
        self.side, self.gap_mm = side, gap_mm


def test_frames_that_share_an_edge_do_not_count():
    from kicad_mcp.authoring.sch_gd.cluster_clearance import drawn_frames, frame_overlaps

    boxes = {"a": (0.0, 0.0, 50.0, 20.0),
             "b": (0.0, 20.0 + 2 * _M + _TH, 50.0, 60.0)}   # exactly a strip below
    assert frame_overlaps(drawn_frames(boxes)) == []
    boxes["b"] = (0.0, 20.0 + 2 * _M + _TH - 1.0, 50.0, 60.0)
    (a, b, ox, oy), = frame_overlaps(drawn_frames(boxes))
    assert (a, b) == ("a", "b") and abs(oy - 1.0) < 1e-6 and ox > 50.0


def test_the_pair_goes_to_the_entry_that_can_part_it():
    """rs485_node's shape: RS-485 hangs BELOW Power, Power hangs RIGHT of MCU,
    Clock hangs RIGHT of MCU. Power×RS-485 is cleared by the ``below`` entry;
    Clock×RS-485 (side by side) only by moving Power — which carries RS-485 —
    further right. Neither is cleared by pushing a cluster through the other."""
    from kicad_mcp.authoring.sch_gd.cluster_clearance import _joints, _moves, _needs

    group_of = {"U1": "mcu", "L1": "mcu", "U3": "power", "U2": "rs485", "Y1": "clock"}
    intents = [_It(0, "L1", "U1", "above"), _It(1, "U3", "L1", "right"),
               _It(2, "U2", "U3", "below"), _It(3, "Y1", "U1", "right"),
               _It(4, "U1", None, "left")]
    frames = {"mcu": (26.0, 28.0, 100.0, 147.0), "clock": (99.0, 74.0, 146.0, 144.0),
              "power": (132.0, 22.0, 259.0, 69.0), "rs485": (134.0, 50.0, 278.0, 123.0)}
    joints = _joints(intents, group_of, frames)
    assert {g: [it.index for it in its] for g, its in joints.items()} == {
        "power": [1], "rs485": [2], "clock": [3]}
    moves = _moves(joints, group_of)
    riders = {g: r for g, _axis, _sign, r in moves}
    assert riders == {"clock": {"clock"}, "power": {"power", "rs485"}, "rs485": {"rs485"}}
    need = _needs([("clock", "mcu", 1.0, 70.0), ("clock", "rs485", 12.0, 48.0),
                   ("power", "rs485", 125.0, 19.0)], frames, moves)
    assert need == {"clock": 1.0, "power": 12.0, "rs485": 19.0}


def test_a_group_hung_two_ways_is_left_alone():
    """Joints that push one group in different directions cannot be widened
    together; the pair stays for the scorer to see."""
    from kicad_mcp.authoring.sch_gd.cluster_clearance import _joints, _moves, _needs

    group_of = {"A1": "a", "B1": "b", "B2": "b"}
    intents = [_It(0, "B1", "A1", "below"), _It(1, "B2", "A1", "right")]
    frames = {"a": (0.0, 0.0, 50.0, 20.0), "b": (0.0, 15.0, 50.0, 40.0)}
    moves = _moves(_joints(intents, group_of, frames), group_of)
    assert moves == []
    assert _needs([("a", "b", 50.0, 5.0)], frames, moves) == {}


def test_no_place_entry_means_no_work():
    from kicad_mcp.authoring.sch_gd.cluster_clearance import widened_spec

    assert widened_spec({"parts": [], "nets": []}, {}, None, None) is None
    assert widened_spec({"draw": [{"anchor": "U1.1", "chain": []}]}, {}, None, None) is None
