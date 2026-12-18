"""#162 — the far-decoupler re-seat keeps out of the lanes pins escape through.

The re-seat took the nearest legal pose inside the bound with no regard for the
pins next to the one it served: on ``daq_node`` a cap landed flat against a
0.4 mm QFN's pad row, 0.4 mm in front of seven pins, and the routed board had
six more pads with no track out and six more open connections. These tests
hold:

* the lane geometry (:func:`escape_lanes`): which pads have one, and which way;
* a re-seated cap puts no other net's copper in a lane, on a real board;
* the pin a cap decouples is not walled in by its own cap, and a cap with no
  pose clear of the lanes stays where it was and says so.
"""
from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest
from silkroute.layout.authoring.pcb import placer_function_groups as fg

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb_writer import parse_spec

REPO = Path(__file__).resolve().parents[2]
DAQ = REPO / "experiments" / "authoring_ab_1792" / "specs" / "daq_node.spec.json"
DEPTH = fg._ESCAPE_DEPTH_MM


# --- the lanes -------------------------------------------------------------------

def _quad() -> dict[str, tuple]:
    """A 4-side package: two long pads a side, and an exposed pad in the middle."""
    return {
        "1": (-3.0, -0.6, -2.2, -0.4), "2": (-3.0, 0.4, -2.2, 0.6),      # west
        "3": (-0.6, 2.2, -0.4, 3.0), "4": (0.4, 2.2, 0.6, 3.0),          # south
        "5": (2.2, 0.4, 3.0, 0.6), "6": (2.2, -0.6, 3.0, -0.4),          # east
        "7": (0.4, -3.0, 0.6, -2.2), "8": (-0.6, -3.0, -0.4, -2.2),      # north
        "9": (-1.0, -1.0, 1.0, 1.0),                                     # exposed pad
    }


def test_a_long_pad_escapes_along_its_long_axis():
    lanes = fg.escape_lanes(_quad())
    assert lanes["1"] == [(-3.0 - DEPTH, -0.6, -3.0, -0.4)]
    assert lanes["3"] == [(-0.6, 3.0, -0.4, 3.0 + DEPTH)]
    assert lanes["5"] == [(3.0, 0.4, 3.0 + DEPTH, 0.6)]
    assert lanes["7"] == [(0.4, -3.0 - DEPTH, 0.6, -3.0)]
    assert "9" not in lanes                       # inside the pad box: no lane
    assert sorted(lanes) == list("12345678")


def test_a_two_row_package_escapes_sideways_only():
    """An SOIC's end pads touch the top and bottom of the pad box; they are long
    pads and still leave sideways."""
    soic = {str(i + 1): (-3.4, -1.9 + 1.27 * i - 0.3, -1.5, -1.9 + 1.27 * i + 0.3)
            for i in range(4)}
    soic.update({str(8 - i): (1.5, -1.9 + 1.27 * i - 0.3, 3.4, -1.9 + 1.27 * i + 0.3)
                 for i in range(4)})
    lanes = fg.escape_lanes(soic)
    assert len(lanes) == 8 and all(len(v) == 1 for v in lanes.values())
    assert lanes["1"][0][2] == -3.4 and lanes["8"][0][0] == 3.4


def test_a_square_corner_pad_has_a_lane_each_way_and_a_two_pad_part_none():
    header = {"1": (0.0, 0.0, 1.0, 1.0), "2": (2.0, 0.0, 3.0, 1.0), "3": (4.0, 0.0, 5.0, 1.0)}
    lanes = fg.escape_lanes(header)
    assert len(lanes["1"]) == 3 and len(lanes["2"]) == 2 and len(lanes["3"]) == 3
    assert fg.escape_lanes({"1": (0.0, 0.0, 1.0, 1.0), "2": (2.0, 0.0, 3.0, 1.0)}) == {}


# --- on a board ------------------------------------------------------------------

def _daq(reseat: bool):
    spec = json.loads(DAQ.read_text(encoding="utf-8"))
    spec = copy.deepcopy(spec)
    spec.setdefault("placement_prefs", {})["reseat_decouplers"] = reseat
    circuit = parse_spec(spec)
    return circuit, place_board(circuit)


@pytest.fixture(scope="module")
def daq():
    return {"off": _daq(False), "on": _daq(True)}


def _pad_rects(part, pl) -> dict[str, tuple]:
    rot = pl.rotations.get(part.ref, part.rotation_deg)
    out = {}
    for num, xy in geom.pad_world_positions(part, at=pl.positions[part.ref], rot_deg=rot).items():
        rect = geom.pad_rect_world(part, num, xy, rot)
        if rect is not None:
            out[str(num)] = rect
    return out


def _walled(circuit, pl, caps: dict[str, str], among=None) -> dict[str, list[str]]:
    """``{cap: [IC.pin, ...]}``: for each cap in ``caps`` (``{cap: "IC.pin"}`` it
    decouples), the routed pins of other nets whose lane its copper sits in
    (the pins of the parts ``among``; every part by default)."""
    net_of = {(r, str(n)): net.name for net in circuit.nets for r, n in net.nodes}
    routed = {net.name for net in circuit.nets if len(net.nodes) > 1}
    by = {p.ref: p for p in circuit.parts}
    out: dict[str, list[str]] = {}
    for cap, served in caps.items():
        mine = _pad_rects(by[cap], pl)
        for part in circuit.parts:
            if part.ref == cap or (among is not None and part.ref not in among):
                continue
            for pad, boxes in fg.escape_lanes(_pad_rects(part, pl)).items():
                net = net_of.get((part.ref, pad))
                if net not in routed or f"{part.ref}.{pad}" == served:
                    continue
                if any(net_of.get((cap, a)) != net and geom.rect_gap(r, box) < fg._PAD_CLEARANCE_MM
                       for a, r in mine.items() for box in boxes):
                    out.setdefault(cap, []).append(f"{part.ref}.{pad}")
    return out


def test_a_reseated_cap_walls_no_pin_in(daq):
    circuit, pl = daq["on"]
    done = pl.report["decoupler_reseat"]
    assert len(done["reseated"]) >= 5, done
    walled = _walled(circuit, pl, {ref: row["to"] for ref, row in done["reseated"].items()})
    assert not walled, walled
    for row in done["reseated"].values():
        assert row["distance_mm"] < 3.0 < row["from_mm"]
    assert not pl.score.courtyard_overlaps and not pl.score.off_board_parts


def test_a_cap_with_no_pose_clear_of_the_lanes_stays_and_says_so(daq):
    (_c, off), (_c2, on) = daq["off"], daq["on"]
    blocked = on.report["decoupler_reseat"]["blocked"]
    lane = {ref: row for ref, row in blocked.items() if "pin escape" in row["reason"]}
    assert lane, blocked
    for ref in lane:
        assert on.positions[ref] == off.positions[ref] and ref in on.report["decouplers_far"]
    # the QFN's caps are the ones that had been laid along its pad rows
    assert any(row["to"].startswith("U1.") for row in lane.values())


def test_only_the_far_caps_moved(daq):
    (_c, off), (_c2, on) = daq["off"], daq["on"]
    moved = {r for r in off.positions
             if off.positions[r] != on.positions[r] or off.rotations.get(r) != on.rotations.get(r)}
    assert moved == set(on.report["decoupler_reseat"]["reseated"])
    assert moved <= set(off.report["decouplers_far"])


def test_the_lanes_change_the_pose_and_spare_the_served_pin(daq, monkeypatch):
    """One hub and one of its caps, from the packed board: with the lanes the
    cap lands clear of every other pin's lane (its own pin is not asked: the
    cap is how that pin is reached); without them it lands nearer, in front of
    the neighbouring pins."""
    circuit, off = daq["off"]
    by = {p.ref: p for p in circuit.parts}
    far = off.report["decouplers_far"]
    rows = off.report["decoupler_distances"]
    cfg = BoardPlacerConfig()

    # the spec declares no ``decouples``: the placer inferred them (SR-1230)
    inferred = off.report["decouples_inferred"]

    def reseat(cap):
        hub = rows[cap]["to"].partition(".")[0]
        positions, rotations = dict(off.positions), dict(off.rotations)
        out = fg.reseat_far_decouplers(
            [by[hub], replace(by[cap], decouples=inferred[cap])], positions, rotations,
            circuit.nets, outline=tuple(off.outline_bbox), cfg=cfg,
            inferred=frozenset(inferred))
        return out, SimplePlacement(positions, rotations), {hub}

    class SimplePlacement:
        def __init__(self, positions, rotations):
            self.positions, self.rotations = positions, rotations

    hits = 0
    for cap in sorted(far):
        with_lanes, pl, hub = reseat(cap)
        if cap not in with_lanes["reseated"]:
            continue
        assert not _walled(circuit, pl, {cap: with_lanes["reseated"][cap]["to"]}, hub)
        with monkeypatch.context() as m:
            m.setattr(fg, "escape_lanes", lambda rects, depth=DEPTH: {})
            without, pl0, _hub = reseat(cap)
        assert without["reseated"][cap]["distance_mm"] <= with_lanes["reseated"][cap]["distance_mm"]
        if _walled(circuit, pl0, {cap: without["reseated"][cap]["to"]}, hub):
            hits += 1
            assert ((pl0.positions[cap], pl0.rotations[cap])
                    != (pl.positions[cap], pl.rotations[cap]))
    assert hits >= 3, hits      # the old nearest pose walled pins in on at least three caps


def test_a_pose_is_not_measured_against_the_whole_board_again(monkeypatch):
    """The re-seat is on by default, so its cost is every build's. It tested
    each lattice pose (four to a grid point) against every part's courtyard and
    pads, measured afresh: 2.7 million pad-rect calls and 55 s on this 89-part
    board, whose placement otherwise takes half a second. A part's shape is now
    measured once, a part out of reach is skipped and a grid pose is tried once."""
    calls = {"pads": 0, "poses": 0}
    real_pads, real_blockers = fg._pad_rects, fg._Reseater.blockers

    def pads(*a, **k):
        calls["pads"] += 1
        return real_pads(*a, **k)

    def blockers(self, *a, **k):
        calls["poses"] += 1
        return real_blockers(self, *a, **k)

    monkeypatch.setattr(fg, "_pad_rects", pads)
    monkeypatch.setattr(fg._Reseater, "blockers", blockers)
    _circuit, pl = _daq(True)
    done = pl.report["decoupler_reseat"]
    caps = len(done["reseated"]) + len(done["blocked"])
    assert caps >= 20 and len(done["blocked"]) >= 10        # blocked caps scan the lattice
    # a 3 mm disc on a 0.5 mm grid is ~113 points, four rotations each
    assert calls["poses"] <= caps * 113 * 4, calls
    # one call per pose for the cap itself, and one or two per part for the board
    assert calls["pads"] <= calls["poses"] + 3 * len(pl.positions), calls
