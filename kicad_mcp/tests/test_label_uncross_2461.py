"""SR-2461 — the ship step takes a plain label off the foreign wire across its text.

tps546c23 is the case: U1's ``PMB_DATA`` stood vertical on a slide stub across
ADDR0's run and RT's stub, and the ``SMB_ALERT`` port label stood at its wire's
corner across ADDR0. ``label_uncross`` returns the first to its pin (the
neighbour that pushed it off is horizontal again by the time the sheet ships)
and walks the second 2.54 mm along its own wire.
"""
from __future__ import annotations

import itertools
import json
import re
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch import label_crossed_by_foreign_wire as LCW
from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd import label_uncross as lu
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_U = "00000000-0000-4000-8000-{:012d}"
_PIN = (151.13, 62.23)
_END = (148.59, 62.23)


def _slid(owner=("U1", "4"), extra_wires=(), extra_labels=()):
    """A per-pin label standing vertical at the free end of a 2.54 mm stub."""
    lab = LabelGlyph(at=_END, net="PMB_DATA", rotation=90.0, owner=owner)
    g = Geometry(wires=[WireSeg(a=_END, b=_PIN, net="PMB_DATA"), *extra_wires],
                 labels=[lab, *extra_labels])
    pool = ObstaclePool()
    pool.add(make_pin_tip_obstacle("tip/0", "U1", "4", _PIN))
    return g, pool


# --- class A: a label at the end of a slide stub -----------------------------------

def test_a_label_at_the_free_end_of_its_pin_stub_is_a_return_candidate():
    g, pool = _slid()
    stub, pin = lu._slide_stub(g, pool, 0)
    assert stub is g.wires[0] and pin == _PIN


@pytest.mark.parametrize("why, kw", [
    ("no owning pin (a port label)", {"owner": None}),
    ("the pin end carries more wire",
     {"extra_wires": [WireSeg(a=_PIN, b=(151.13, 70.0), net="PMB_DATA")]}),
    ("the label end carries more wire",
     {"extra_wires": [WireSeg(a=_END, b=(148.59, 55.0), net="PMB_DATA")]}),
    ("a second label sits on the stub",
     {"extra_labels": [LabelGlyph(at=_PIN, net="PMB_DATA")]}),
])
def test_anything_but_a_pure_slide_stub_is_left_alone(why, kw):
    g, pool = _slid(**kw)
    assert lu._slide_stub(g, pool, 0) is None, why


def test_the_stub_must_start_at_a_pin_tip():
    g, _pool = _slid()
    assert lu._slide_stub(g, ObstaclePool(), 0) is None


def test_the_returned_label_reads_away_from_its_pin():
    """KiCad reads a label's direction from justify (SR-2209): left is +X / -Y."""
    assert lu._outward_pose((-2.54, 0.0)) == (180, "right")     # left-side pin
    assert lu._outward_pose((2.54, 0.0)) == (0, "")
    assert lu._outward_pose((0.0, -2.54)) == (90, "")           # pin pointing up
    assert lu._outward_pose((0.0, 2.54)) == (270, "right")


def test_the_pin_pose_is_refused_when_something_is_under_the_text():
    g, pool = _slid()
    uuid = "label/x"
    assert lu._pin_pose(g, pool, 0, uuid, g.wires[0], _PIN, frozenset()) == [
        (_PIN, 180, "right")]
    # A foreign wire down the column the text would occupy.
    pool.add(make_wire_obstacle("wire/9", "", (146.05, 55.0), (146.05, 70.0)))
    assert lu._pin_pose(g, pool, 0, uuid, g.wires[0], _PIN, frozenset()) == []


# --- class B: a label anchored on its own wire -------------------------------------

def _port():
    """tps546c23's SMB_ALERT: a port label at the corner of its own wire."""
    wires = [WireSeg(a=(130.81, 111.76), b=(140.97, 111.76), net="SMB_ALERT"),
             WireSeg(a=(140.97, 111.76), b=(140.97, 67.31), net="SMB_ALERT"),
             WireSeg(a=(140.97, 67.31), b=(151.13, 67.31), net="SMB_ALERT"),
             WireSeg(a=(151.13, 59.69), b=(133.35, 59.69), net="ADDR0")]
    lab = LabelGlyph(at=(140.97, 67.31), net="SMB_ALERT", rotation=90.0,
                     justify="left", is_port=True)
    return Geometry(wires=wires, labels=[lab])


def test_the_walk_follows_the_labels_own_wire_nearest_first():
    g = _port()
    pts = lu._walk_points(g, g.labels[0])
    assert pts[:2] == [(140.97, 68.58), (142.24, 67.31)]        # one step down each leg
    assert (143.51, 67.31) in pts and (140.97, 59.69) not in pts
    assert all(abs(x - 140.97) + abs(y - 67.31) <= lu.WALK_MAX_MM + 1e-6 for x, y in pts)
    assert all(x == 140.97 or y == 67.31 for x, y in pts)       # never off the wire


def test_a_walk_candidate_never_reads_along_its_own_wire():
    g = _port()
    cands = lu._walk_candidates(g, ObstaclePool(), 0, "label/x", frozenset())
    assert cands
    for (x, y), rot, _justify in cands:
        on_vertical_leg = x == 140.97 and y > 67.31
        assert (rot % 180 == 0) == on_vertical_leg or (x, y) == (140.97, 67.31)


def test_a_label_with_an_owning_pin_is_not_walked():
    g = _port()
    g.labels[0].owner = ("U1", "6")
    assert lu._walk_candidates(g, ObstaclePool(), 0, "label/x", frozenset()) == []


def test_a_label_at_a_dangling_stub_end_is_not_walked():
    """Moving it would leave the stub's free end unconnected."""
    lab = LabelGlyph(at=(100.0, 50.0), net="N", rotation=90.0)
    g = Geometry(wires=[WireSeg(a=(100.0, 50.0), b=(110.16, 50.0), net="N")], labels=[lab])
    assert lu._walk_candidates(g, ObstaclePool(), 0, "label/x", frozenset()) == []


# --- the cheap pre-test and the acceptance rule ------------------------------------

def test_the_ir_pretest_sees_the_crossing_and_only_the_crossing():
    g = _port()
    assert lu.any_label_crossed(g)              # vertical, across ADDR0's run
    g.labels[0].justify = "right"               # reads down, along its own leg
    assert not lu.any_label_crossed(g)


def test_a_sheet_with_no_crossed_label_is_never_serialized(monkeypatch):
    g = _port()
    g.labels[0].justify = "right"
    monkeypatch.setattr(lu._Sheet, "read", lambda self: pytest.fail("serialized"))
    assert lu.uncross_labels(g, {}, None, None) == []


def _read(prod, eye, n):
    return SimpleNamespace(prod=prod, eye=eye, n=n)


def test_a_move_is_kept_only_when_no_lens_pays_and_a_crossing_goes():
    old = _read((0, 0, 3, 27), (0, 8, 8, 26), 3)
    assert lu._no_worse(_read((0, 0, 3, 23), (0, 8, 6, 22), 1), old)
    assert not lu._no_worse(_read((0, 0, 3, 23), (0, 8, 6, 22), 3), old)   # nothing cleared
    assert not lu._no_worse(_read((0, 0, 4, 26), (0, 8, 7, 25), 2), old)   # production SOFT up
    assert not lu._no_worse(_read((0, 0, 3, 27), (0, 9, 6, 26), 2), old)   # ink HARD up
    # A LETHAL traded for a HARD is still a HARD gained.
    assert not lu._no_worse(_read((0, 0, 3, 27), (0, 9, 0, 0), 2),
                            _read((0, 0, 3, 27), (1, 8, 8, 26), 3))


# --- the shipped sheet -------------------------------------------------------------

#: SR-3441: tps546c23's recorded combo now carries a side comb, which wires
#: PMB_DATA and moves SMB_ALERT's pull-up: the three crossings this case is
#: about are not on that sheet with the pass on or off. The case is the sheet
#: built from the combo recorded before the comb.
_UNCOMBED = {"tps546c23": {"cap_caption_decrowd": True, "derake_body_ride": True,
                           "joint_power_annotation": True, "open_lanes": "0",
                           "port_labels": True, "power_glyph_avoid_pierce": True}}


def _emit(fx, monkeypatch, flag):
    from kicad_mcp.authoring.sch_gd import label_unturn
    monkeypatch.setattr(lu, "UNCROSS_LABELS", flag)
    # SR-2985: the pass that follows this one also returns a stood-up label to its
    # pin (U1's PMB_DATA among them), so "off" holds it off too.
    monkeypatch.setattr(label_unturn, "UNTURN_LABELS", flag)
    # SR-3292: the trunk pass after it can also clear a crossing (by converting
    # the crossing wire's net), so "off" holds it off too.
    from silkroute.schematic.authoring.sch_gd import trunk_destrike
    monkeypatch.setattr(trunk_destrike, "DESTRIKE_TRUNKS", flag)
    combo = _UNCOMBED.get(fx) or json.loads(gh._combo_path(fx).read_text())["combo"]
    return gh.emit_fixed(fx, combo)


def _crossings(tmp_path, text):
    n = itertools.count()
    sch = tmp_path / f"s{next(_SEQ)}.kicad_sch"
    sch.write_text(re.sub("<UUID>", lambda _m: _U.format(next(n)), text))
    pool = build_pool_from_sch(sch)
    return sorted((pool.get(v.items[0]).name, (round(v.location[0], 2), round(v.location[1], 2)))
                  for v in LCW.detect_labels_crossed_by_foreign_wire(pool))


_SEQ = itertools.count()
_LABEL = r'\(label "{}"\n\t\t\(at ([\d.]+) ([\d.]+) (\d+)\)'


def test_tps546c23_ships_without_its_three_crossings(tmp_path, monkeypatch):
    """Off: the three rows SR-2461 was reopened for. On: none, the label at U1's
    pin 4 is back on the pin row reading outward, and ``ADDR1`` (whose SR-2209 flip
    the vertical ``PMB_DATA`` was blocking) reads outward too."""
    from kicad_mcp.authoring.sch_gd.verification.canonical import canonicalize
    off = canonicalize(_emit("tps546c23", monkeypatch, False))
    assert _crossings(tmp_path, off) == [
        ("PMB_DATA", (140.97, 57.15)), ("PMB_DATA", (140.97, 62.23)),
        ("SMB_ALERT", (133.35, 62.23))]
    on = canonicalize(_emit("tps546c23", monkeypatch, True))
    assert _crossings(tmp_path, on) == []
    # SR-3441: ``on`` was the recorded golden until the side comb; the sheet that
    # ships now has none of these crossings either.
    assert _crossings(tmp_path, (gh.GOLDEN_DIR / "tps546c23.canon.sch").read_text()) == []
    poses = {m.groups() for m in re.finditer(_LABEL.format("PMB_DATA"), on)}
    assert ("143.5100", "64.7700", "180") in poses              # U1 pin 4's tip
    assert ("140.9700", "64.7700", "90") not in poses           # the slide's stub end
    # The stub the slide drew is gone with it.
    assert "(xy 140.9700 64.7700)" not in on


def test_the_switch_restores_the_ship_step(monkeypatch):
    """Off, the pass does not look at the build at all."""
    monkeypatch.setattr(lu, "UNCROSS_LABELS", False)
    monkeypatch.setattr(lu, "any_label_crossed", lambda _g: pytest.fail("looked"))
    assert lu.uncross_labels(_port(), {}, None, None) == []
