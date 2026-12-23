"""SR-3519 — an enclosure flip is decided before the board is packed.

The enclosure head-room flip is decided by the last guard, from the final XY,
and used to turn the part in place: its envelope stayed, its pads were mirrored
inside it (pins 1/4 and 5/8 of a SOIC-8 change places, 3.81 mm apart). A
companion seated 2.0 mm from one of those pins ended 5.8 mm from it, with a
``relative_anchor_violation``, on every one of the eight rows below.

The ruling on the issue is option A: when a pass flips a part whose pads the
flip moves, the cascade runs again with that part on the back from the start
(``silkrein.layout.authoring.pcb.enclosure_side_first``), so the board is the
one a spec declaring the part on ``B.Cu`` gets. Unflipped boards, and boards
where only a chip passive flips, take one pass and are unchanged.

Distances are read from the emitted ``.kicad_pcb`` with
``test_backside_scoring_3513._file_pads``, not the placer's pad model.
"""
from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core.constraints import Constraint, Constraints
from silkrein.layout.authoring.pcb import enclosure_side_first as esf
from silkrein.layout.authoring.pcb import placer_cascade
from silkrein.layout.authoring.pcb.placer_anchor_geom import _relative_anchors

from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb_writer import parse_spec
from tests.test_backside_scoring_3513 import _ENCLOSURE, LIB, _emit, _file_pads, _layer_of, _spec

LOW = {"U1": 0.5, "U2": 0.5, "R1": 0.5, "R2": 0.5, "C1": 0.5, "C2": 0.5}
TALL_U1 = {**LOW, "U1": 2.0}        # busts the 0.9 mm top budget, fits the 2.5 mm below


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(LIB))


def _circuit(*, on_back: tuple[str, ...] = ()):
    spec = _spec("SOT-23-6", 6)                 # U1 SOIC-8, U2 SOT-23-6, four 0603s
    for part in spec["parts"]:
        if part["ref"] in on_back:
            part["layer"] = "B.Cu"
    return parse_spec(spec, strict=False)


def _anchor(pin: str, **kw) -> Constraints:
    return Constraints(version=1, path=Path("x"), fixed={
        "C1": Constraint(ref="C1", relative_to="U1", relative_pin=pin, side="near",
                         max_dist_mm=2.0, orient=True, face_pad="1", **kw)})


def _place(circuit, heights, *, refine=False, constraints=None, enclosure=_ENCLOSURE):
    return place_board(circuit, constraints=constraints, enclosure=enclosure,
                       part_heights=heights, config=BoardPlacerConfig(refine=refine))


def _same_board(a, b) -> bool:
    return (a.positions == b.positions and a.rotations == b.rotations
            and a.outline_bbox == b.outline_bbox and a.score.hpwl == b.score.hpwl)


@pytest.fixture
def passes(monkeypatch):
    """How many passes ``place_board`` took to settle the sides, for the pack it made
    last (``two_sides.Packings`` makes a two-sided board two ways, #634)."""
    count = [0]
    settled = esf.SideFirst.settled

    def counting(self, placement):
        done = settled(self, placement)
        count[0] = self._passes
        return done
    monkeypatch.setattr(esf.SideFirst, "settled", counting)
    return count


# ---- 1. the eight rows of the issue ------------------------------------------

@pytest.mark.parametrize("refine", [False, True])
@pytest.mark.parametrize("pin", ["1", "4", "5", "8"])
def test_a_flipped_ics_companion_is_seated_at_the_pin_the_file_has(pin, refine, tmp_path):
    circuit, cons = _circuit(), _anchor(pin)
    rows = {}
    for name, heights in (("low", LOW), ("tall", TALL_U1)):
        placement = _place(circuit, heights, refine=refine, constraints=cons)
        out = tmp_path / name
        out.mkdir()
        pcb, _placed = _emit(placement, circuit, out)
        pads = _file_pads(pcb)
        rows[name] = placement, pcb, math.dist(pads[("C1", "1")], pads[("U1", pin)])
    kept, _pcb, near_mm = rows["low"]
    flipped, pcb, seated_mm = rows["tall"]
    assert _layer_of(pcb, "U1") == "B.Cu" and _layer_of(pcb, "C1") == "F.Cu"
    assert flipped.backside_refs == flipped.back_posed_refs == frozenset({"U1"})
    # main: 5.805 mm and a relative_anchor_violation on every row; the cap is
    # now as near its pin as on the front-side board (1.995 mm, max 2.0)
    assert seated_mm == pytest.approx(near_mm, abs=1e-6)
    assert seated_mm <= 2.0
    assert [v.kind for v in flipped.score.constraint_violations] == []
    assert flipped.score.courtyard_overlaps == []

    enc = flipped.report["enclosure"]
    assert enc["flipped_to_bottom"] == ["U1"] and enc["unresolved"] == []
    assert enc["side_first"] == {"passes": 2, "decided": ["U1"], "per_rerun": [["U1"]],
                                 "settled": True, "late": []}
    assert "side_first" not in kept.report["enclosure"]

    # the board a spec that declares U1 on the back gets
    declared = _place(_circuit(on_back=("U1",)), TALL_U1, refine=refine, constraints=cons)
    assert _same_board(flipped, declared)


# ---- 2. what takes one pass and does not move ---------------------------------

@pytest.mark.parametrize("tall", [(), ("C2",), ("C1",), ("C1", "C2", "R1", "R2")])
def test_a_board_with_no_mirrored_flip_takes_one_pass(tall, passes):
    """No flip, or only chip passives flipped: a two-pad chip is its own mirror
    image, so nothing seated at its pads is left behind. One pass, and the
    board an unflipped run gives."""
    circuit, cons = _circuit(), _anchor("1")
    kept = _place(circuit, LOW, refine=True, constraints=cons)
    passes[0] = 0
    flipped = _place(circuit, {**LOW, **dict.fromkeys(tall, 2.0)}, refine=True,
                     constraints=cons)
    assert passes[0] == 1
    assert flipped.backside_refs == frozenset(tall)
    assert "side_first" not in flipped.report["enclosure"]
    assert _same_board(flipped, kept)


def test_no_enclosure_takes_one_pass(passes):
    _place(_circuit(), None, refine=True, constraints=_anchor("1"), enclosure=None)
    assert passes[0] == 1


@pytest.mark.parametrize("fp, mirrored", [("SOIC-8", True), ("SOT-23-6", True),
                                          ("0603", False)])
def test_which_flips_move_pads(fp, mirrored):
    part = next(p for p in _circuit().parts if p.footprint == fp)
    assert esf.mirrored_by_flip(part) is mirrored


# ---- 3. stability: the passes disagree about the height zone -------------------

def _zone_enclosure(rect):
    return {"internal_size_mm": [50, 40, 9.0], "standoff_height_mm": 3.0,
            "top_clearance_mm": 0.5, "bottom_clearance_mm": 0.5,
            "zones": [{"rect_mm": rect, "max_height_mm": 0.9, "side": "top"}]}


TALL_ICS = {**LOW, "U1": 2.0, "U2": 2.0}     # 2 mm fits the global top; not under the zone


def test_a_part_the_rerun_moves_out_from_under_its_zone_stays_on_the_back(passes):
    """Pass one puts U1 and U2 under a 0.9 mm top zone and flips both. Pass two
    packs them on the back, and U2 lands clear of the zone — on the front it
    would now fit. It stays on the back: un-flipping is what can oscillate (on
    the front it packs under the zone again), and the back has the head room.
    The result is the board a spec declaring both on the back gets."""
    enc = _zone_enclosure([5, 25, 9, 29])
    cons = _anchor("1")
    placement = _place(_circuit(), TALL_ICS, constraints=cons, enclosure=enc)
    side = placement.report["enclosure"]["side_first"]
    assert side["per_rerun"] == [["U1", "U2"]] and side["settled"] is True
    assert passes[0] == 2
    assert placement.backside_refs == frozenset({"U1", "U2"})
    assert placement.report["enclosure"]["unresolved"] == []
    assert [v.kind for v in placement.score.constraint_violations] == []
    # U2 is no longer under the zone: the same board with U2 declared on the
    # front would not flip it
    front_u2 = _place(_circuit(on_back=("U1",)), TALL_ICS, constraints=cons, enclosure=enc)
    assert "U2" not in front_u2.backside_refs
    declared = _place(_circuit(on_back=("U1", "U2")), TALL_ICS, constraints=cons,
                      enclosure=enc)
    assert _same_board(placement, declared)


def test_a_part_that_needs_flipping_only_in_pass_two_gets_a_third_pass(passes):
    """Pass one flips U1 only; packed on the back, U1 leaves room that pass two
    fills with U2, under the zone. U2 is decided too and the cascade runs a
    third time with both on the back; that pass flips nothing new."""
    enc = _zone_enclosure([5, 21, 13, 29])
    cons = _anchor("1")
    placement = _place(_circuit(), TALL_ICS, refine=True, constraints=cons, enclosure=enc)
    side = placement.report["enclosure"]["side_first"]
    assert side == {"passes": 3, "decided": ["U1", "U2"], "per_rerun": [["U1"], ["U2"]],
                    "settled": True, "late": []}
    assert passes[0] == 3
    assert placement.backside_refs == frozenset({"U1", "U2"})
    assert placement.report["enclosure"]["flipped_to_bottom"] == ["U1", "U2"]
    assert placement.report["enclosure"]["unresolved"] == []
    declared = _place(_circuit(on_back=("U1", "U2")), TALL_ICS, refine=True,
                      constraints=cons, enclosure=enc)
    assert _same_board(placement, declared)


def _stub(flipped):
    return SimpleNamespace(report={"enclosure": {"flipped_to_bottom": list(flipped),
                                                 "unresolved": []}},
                           score=SimpleNamespace(courtyard_overlaps=[]))


def test_the_decided_set_only_grows_and_the_reruns_are_bounded():
    """A pass that flips a further mirrored part runs again, up to MAX_RERUNS;
    a part decided once stays in the next config whatever later passes say.
    Past the bound the last board is returned, ``settled: False``."""
    circuit = _circuit()
    side = esf.SideFirst(BoardPlacerConfig(), circuit, _ENCLOSURE)
    # C2 is a chip and could stay as it is, but the next pass may put it over U1 (#634)
    assert side.settled(_stub(["U1", "C2"])) is False
    assert side.cfg.backside_relocate_refs == frozenset({"U1", "C2"})
    assert side.settled(_stub(["U2"])) is False
    assert side.cfg.backside_relocate_refs == frozenset({"U1", "C2", "U2"})
    # a fake mirrored part flipping every pass hits the bound
    side._parts["X"] = side._parts["U1"]
    for _ in range(esf.MAX_RERUNS - 2):
        assert side.settled(_stub(["X"])) is False
    last = _stub(["X"])
    assert side.settled(last) is True
    assert last.report["enclosure"]["side_first"]["settled"] is False
    assert last.report["enclosure"]["side_first"]["late"] == ["X"]
    assert side.cfg.backside_relocate_refs >= frozenset({"U1", "U2"})


def test_a_pass_that_flips_nothing_new_ends_the_loop():
    side = esf.SideFirst(BoardPlacerConfig(), _circuit(), _ENCLOSURE)
    assert side.settled(_stub(["U1"])) is False
    final = _stub([])                                            # U1 is on the back now
    assert side.settled(final) is True
    assert final.report["enclosure"]["flipped_to_bottom"] == ["U1"]
    assert final.report["enclosure"]["side_first"]["settled"] is True


# ---- 4. the opt-in orientation searches read the file's pads ------------------

def test_the_orientation_searches_measure_a_back_side_ic_where_the_file_has_it(tmp_path):
    """``_loop_orient_search`` / ``_cluster_rotation_search`` score each trial
    with these two helpers. They were handed the circuit's own (front-side)
    parts, so for an IC on the back they read pads the file does not have:
    3.81 mm out on this pin."""
    circuit = _circuit()
    cons = _anchor("8", on_hot_loop=True)       # C1.2 and U1.4 are on GND: a hot-loop quad
    placement = _place(circuit, TALL_U1, constraints=cons)
    assert placement.back_posed_refs == frozenset({"U1"})
    front = {p.ref: p for p in circuit.parts}
    rel = _relative_anchors(cons, front)
    net_of = {(str(r), str(pd)): n.name for n in circuit.nets for (r, pd) in n.nodes}

    pcb, _placed = _emit(placement, circuit, tmp_path)
    pads = _file_pads(pcb)
    run_in_file = math.dist(pads[("U1", "8")], pads[("C1", "1")])
    _area, _perim, run = placer_cascade._loop_orient_metrics(
        circuit, placement, rel, front, net_of)
    assert run == pytest.approx(run_in_file, abs=1e-6)

    # the reading the searches had: the same placement with U1 taken for a
    # front-side part
    as_front = replace(placement, back_posed_refs=frozenset())
    assert placer_cascade._loop_orient_metrics(
        circuit, as_front, rel, front, net_of)[2] > run + 1.0
    gap = placer_cascade._active_pad_gaps(placement, rel, front)["C1"]
    assert placer_cascade._active_pad_gaps(as_front, rel, front)["C1"] > gap + 1.0
    assert gap < run_in_file


def test_a_board_with_nothing_on_the_back_is_read_through_the_same_parts():
    circuit = _circuit()
    placement = _place(circuit, LOW, constraints=_anchor("1"))
    front = {p.ref: p for p in circuit.parts}
    assert esf.as_placed(placement, front) is front
