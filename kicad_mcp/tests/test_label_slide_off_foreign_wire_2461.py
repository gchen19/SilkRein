"""SR-2461 (emitter half) — the label slide re-poses a slid label a foreign wire crosses.

``layer1_geometry.label_wire_crossing.repose_crossed_slides`` offers each label
the guarded slide MOVED and left across a foreign wire the slide's other poses,
and keeps one only when the stage's serialized lex is no worse. The corpus effect
is ledgered in ``test_label_crossed_by_foreign_wire_2461._KNOWN``.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import label_wire_crossing as LWC
from kicad_mcp.authoring.sch_gd.occupancy import Occupancy

_PIN = (100.33, 50.8)
_OWN = ("U1", "4")


def _outward(_ref, _pad):
    return (-1.0, 0.0)


def _sheet(*foreign, slid_to=(97.79, 50.8), rot=90.0):
    """A label of net ``SIG`` the slide moved from ``_PIN`` to ``slid_to``, with
    its stub, plus ``foreign`` wires of net ``OTHER``."""
    geo = Geometry()
    stub = WireSeg(a=_PIN, b=slid_to, net="SIG")
    geo.wires.extend(WireSeg(a=a, b=b, net="OTHER") for a, b in foreign)
    geo.wires.append(stub)
    lab = LabelGlyph(at=slid_to, net="SIG", rotation=rot)
    geo.labels.append(lab)
    occ = Occupancy()
    for w in geo.wires:
        occ.add_segment(w.a, w.b, net=w.net, kind="wire")
    return geo, lab, stub, occ, [(lab, _PIN, 180.0, slid_to, rot, stub)]


#: A foreign run two rows above the pin row: a label turned up at the stub's end
#: (text rising from y = 50.8) is crossed by it.
_RUN_ABOVE = ((90.0, 48.26), (110.0, 48.26))


def test_a_perpendicular_foreign_wire_through_the_ink_is_a_crossing():
    wires = [WireSeg(a=_RUN_ABOVE[0], b=_RUN_ABOVE[1], net="OTHER")]
    assert LWC.crossings_of_pose("SIG", (97.79, 50.8), 90, "left", wires) == 1
    assert LWC.crossings_of_pose("SIG", (97.79, 50.8), 0, "left", wires) == 0
    # the label's own net is never foreign
    own = [WireSeg(a=_RUN_ABOVE[0], b=_RUN_ABOVE[1], net="SIG")]
    assert LWC.crossings_of_pose("SIG", (97.79, 50.8), 90, "left", own) == 0


def test_either_way_counts_both_reading_directions():
    """Text rising from the anchor is crossed, text hanging below it is not: the
    ship step's flip may still reverse it, so the pose is not clear."""
    wires = [WireSeg(a=_RUN_ABOVE[0], b=_RUN_ABOVE[1], net="OTHER")]
    assert LWC.crossings_of_pose("SIG", (97.79, 50.8), 90, "right", wires) == 0
    assert LWC.crossings_either_way("SIG", (97.79, 50.8), 90, wires) == 1


def test_a_crossed_slide_is_reposed_when_the_lex_is_no_worse():
    geo, lab, _stub, occ, moves = _sheet(_RUN_ABOVE)
    n_wires = len(geo.wires)
    n = LWC.repose_crossed_slides(moves, geo, occ, {id(lab): _OWN}, _outward,
                                  lambda: (0, 0, 0, 0))
    assert n == 1
    assert (lab.at, lab.rotation) != ((97.79, 50.8), 90.0)
    assert LWC.crossings_either_way("SIG", lab.at, int(lab.rotation), geo.wires) == 0
    # still on its own net's wire: the stub runs pin -> anchor (or the label is
    # back on the pin and the stub is gone)
    stubs = [w for w in geo.wires if w.net == "SIG"]
    assert (lab.at == _PIN and not stubs) or (
        len(stubs) == 1 and {stubs[0].a, stubs[0].b} == {_PIN, lab.at})
    assert len(geo.wires) in (n_wires, n_wires - 1)


def test_a_worse_lex_puts_the_slide_back_exactly():
    geo, lab, _stub, occ, moves = _sheet(_RUN_ABOVE)
    before = list(geo.wires)
    scores = iter([(0, 0, 0, 0)] + [(0, 1, 0, 0)] * 100)
    n = LWC.repose_crossed_slides(moves, geo, occ, {id(lab): _OWN}, _outward,
                                  lambda: next(scores))
    assert n == 0
    assert (lab.at, lab.rotation) == ((97.79, 50.8), 90.0)
    assert len(geo.wires) == len(before)
    assert all(a is b for a, b in zip(geo.wires, before, strict=True))


def test_an_uncrossed_slide_is_not_scored():
    geo, lab, _stub, occ, moves = _sheet()           # no foreign wire at all

    def _boom():
        pytest.fail("scored a sheet with nothing to re-pose")
    assert LWC.repose_crossed_slides(moves, geo, occ, {id(lab): _OWN}, _outward,
                                     _boom) == 0


def test_a_label_only_turned_at_its_pin_is_left_alone():
    """Rotation-only slides are re-turned by the later horizontalize /
    legibility passes; re-posing one onto a stub blocked that repair."""
    geo, lab, stub, occ, _ = _sheet(_RUN_ABOVE, slid_to=_PIN)
    moves = [(lab, _PIN, 180.0, _PIN, 90.0, None)]
    geo.wires.remove(stub)
    assert LWC.repose_crossed_slides(moves, geo, occ, {id(lab): _OWN}, _outward,
                                     lambda: (0, 0, 0, 0)) == 0
    assert (lab.at, lab.rotation) == (_PIN, 90.0)


def test_a_slide_the_guard_took_back_is_skipped():
    geo, lab, _stub, occ, moves = _sheet(_RUN_ABOVE)
    lab.at, lab.rotation = _PIN, 180.0              # the guard's revert
    assert LWC.repose_crossed_slides(moves, geo, occ, {id(lab): _OWN}, _outward,
                                     lambda: (0, 0, 0, 0)) == 0


def test_the_switch_restores_the_slide(monkeypatch):
    monkeypatch.setattr(LWC, "AVOID_FOREIGN_WIRE_CROSSING", False)
    geo, lab, _stub, occ, moves = _sheet(_RUN_ABOVE)
    assert LWC.repose_crossed_slides(moves, geo, occ, {id(lab): _OWN}, _outward,
                                     lambda: (0, 0, 0, 0)) == 0
    assert (lab.at, lab.rotation) == ((97.79, 50.8), 90.0)


@pytest.mark.parametrize("at,cur,new", [(None, False, True), (1, True, True),
                                        (1, True, False)])
def test_swapping_a_stub_back_restores_the_wire_list(at, cur, new):
    a, b, c = (WireSeg(a=(0, i), b=(1, i), net="N") for i in range(3))
    wires = [a, b, c] if cur else [a, c]
    before = list(wires)
    old = b if cur else None
    trial = WireSeg(a=(5, 5), b=(6, 5), net="N") if new else None
    LWC._swap_stub(wires, at, old, trial)
    assert (trial in wires) is new and (b in wires) is False
    LWC._swap_stub(wires, at, trial, old)
    assert len(wires) == len(before)
    assert all(x is y for x, y in zip(wires, before, strict=True))


@pytest.mark.parametrize("rot,justify,outward,back", [
    (0, "left", (-1.0, 0.0), True),      # left-side pin, text +X: over the stub
    (0, "right", (-1.0, 0.0), False),    # reads away from the pin
    (180, "left", (-1.0, 0.0), True),    # direction is justify's, not rotation's
    (0, "left", (1.0, 0.0), False),      # right-side pin: text runs on outward
    (90, "left", (-1.0, 0.0), False),    # perpendicular to the stub
    (90, "left", (0.0, 1.0), True),      # bottom pin, text rising back to it
    (270, "right", (0.0, -1.0), True),   # top pin, text hanging back to it
])
def test_reads_back_along_stub(rot, justify, outward, back):
    assert LWC._reads_back_along_stub(rot, justify, outward) is back


def test_a_pose_back_along_its_own_stub_is_not_offered():
    """Every clear pose of this sheet reads back over the stub (a left-side pin,
    foreign runs above and below the row, the part body behind the pin): nothing
    is tried. ``pytest.fail`` rather than an assert: the pass swallows a scorer's
    ``Exception``, which hid a pose offered at the pin in this test's first form."""
    above, below = ((80.0, 48.26), (110.0, 48.26)), ((80.0, 53.34), (110.0, 53.34))
    geo, lab, _stub, occ, moves = _sheet(above, below)
    occ.add((101.0, 40.0, 110.0, 60.0), key="U1", kind="body")   # no pose AT the pin

    def _boom():
        pytest.fail("offered a pose along its own stub")
    scores = iter([(0, 0, 0, 0)])
    assert LWC.repose_crossed_slides(
        moves, geo, occ, {id(lab): _OWN}, _outward,
        lambda: next(scores, None) or _boom()) == 0
