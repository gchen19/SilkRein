"""SR-2985 — the ship step returns a pin label the slide stood up for an own-body
graze the shipped sheet does not have.

At slide time a label at a left-side pin tip is modelled reading into its own
part (KiCad takes the direction from ``justify``, SR-2209), so the slide turns it
vertical at the pin or stands it up on a stub; the ship step then turns the
at-pin pose outward, and nothing returned the label. ``label_unturn`` does, under
``label_uncross``'s keep rule.
"""
from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_body_obstacle,
    make_pin_stub_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch_gd import label_unturn as ut
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg

_PIN = (151.13, 64.77)                       # U1 pin 5's tip; the pin line runs +X
_ROOT = (154.94, 64.77)
_END = (148.59, 64.77)                       # free end of a 2.54 mm slide stub
_BODY = (154.94, 53.34, 180.34, 157.48)
_OWN = ("U1", "5")
_UUID = "label/x"


def _pool(*, tip=_PIN, root=_ROOT, body=_BODY):
    pool = ObstaclePool()
    pool.add(make_body_obstacle("body/U1", "MCU:TPS546C23", body))   # named by lib id
    pool.add(make_pin_tip_obstacle("tip/5", *_OWN, tip))
    pool.add(make_pin_stub_obstacle("stub/5", *_OWN, tip, root))
    return pool


def _at_pin(rot=90.0, **kw):
    lab = LabelGlyph(at=_PIN, net="PMB_CLK", rotation=rot, owner=_OWN, **kw)
    return Geometry(wires=[], labels=[lab])


def _on_stub(rot=90.0):
    lab = LabelGlyph(at=_END, net="PMB_CLK", rotation=rot, owner=_OWN)
    return Geometry(wires=[WireSeg(a=_PIN, b=_END, net="PMB_CLK")], labels=[lab])


def _cand(g, pool):
    return ut._candidate(g, pool, 0, _UUID, frozenset())


# --- which labels ------------------------------------------------------------------

def test_a_label_stood_up_at_its_pin_goes_back_reading_outward():
    assert _cand(_at_pin(), _pool()) == (_PIN, 180, "right", None)
    assert _cand(_at_pin(rot=270.0), _pool()) == (_PIN, 180, "right", None)


def test_a_label_stood_up_on_its_slide_stub_goes_back_and_names_the_stub():
    g = _on_stub()
    assert _cand(g, _pool()) == (_PIN, 180, "right", g.wires[0])


def test_a_right_side_pin_reads_the_other_way():
    tip, root = (182.88, 64.77), (180.34, 64.77)
    lab = LabelGlyph(at=tip, net="PMB_CLK", rotation=90.0, owner=_OWN)
    g = Geometry(wires=[], labels=[lab])
    assert _cand(g, _pool(tip=tip, root=root, body=(154.94, 53.34, 180.34, 157.48))) == (
        tip, 0, "", None)


@pytest.mark.parametrize("why, g, pool", [
    ("already horizontal", _at_pin(rot=180.0), _pool()),
    ("a port label", _at_pin(is_port=True), _pool()),
    ("no owning pin",
     Geometry(wires=[], labels=[LabelGlyph(at=_PIN, net="PMB_CLK", rotation=90.0)]), _pool()),
    ("a vertical pin (the label's natural pose)", _at_pin(),
     _pool(root=(_PIN[0], _PIN[1] + 3.81))),
    ("the inward text does not reach its own part: no graze was ever there", _at_pin(),
     _pool(root=(165.1, 64.77), body=(165.1, 53.34, 180.34, 157.48))),
    ("the tip carries a wire of its net",
     Geometry(wires=[WireSeg(a=_PIN, b=(140.97, 64.77), net="PMB_CLK")],
              labels=[LabelGlyph(at=_PIN, net="PMB_CLK", rotation=90.0, owner=_OWN)]), _pool()),
    ("a stub that leaves the pin's axis",
     Geometry(wires=[WireSeg(a=_PIN, b=(151.13, 62.23), net="PMB_CLK")],
              labels=[LabelGlyph(at=(151.13, 62.23), net="PMB_CLK", rotation=90.0,
                                 owner=_OWN)]), _pool()),
])
def test_left_alone_when(why, g, pool):
    assert _cand(g, pool) is None, why


def test_left_alone_when_something_is_under_the_outward_text():
    pool = _pool()
    pool.add(make_wire_obstacle("wire/9", "", (146.05, 55.0), (146.05, 70.0)))
    assert _cand(_at_pin(), pool) is None
    assert _cand(_on_stub(), pool) is None


def test_a_hex_label_is_not_a_plain_label():
    g = _at_pin()
    assert ut._candidate(g, _pool(), 0, _UUID, frozenset({"PMB_CLK"})) is None


# --- the pre-test and the keep rule ------------------------------------------------

def test_a_sheet_with_no_vertical_pin_label_is_never_serialized(monkeypatch):
    g = _at_pin(rot=180.0)
    assert not ut.any_turned_label(g)
    monkeypatch.setattr(ut._Sheet, "read", lambda self: pytest.fail("serialized"))
    assert ut.unturn_labels(g, {}, None, None) == []


def test_the_switch_restores_the_ship_step(monkeypatch):
    monkeypatch.setattr(ut, "UNTURN_LABELS", False)
    monkeypatch.setattr(ut, "any_turned_label", lambda _g: pytest.fail("looked"))
    assert ut.unturn_labels(_at_pin(), {}, None, None) == []


def _read(prod, eye, n=0, crossed=(), named=None):
    return SimpleNamespace(prod=prod, eye=eye, n=n, crossed=Counter(crossed),
                           named=named or {}, pool=_pool())


def test_a_move_is_kept_only_when_it_costs_nothing():
    old = _read((0, 0, 3, 27), (0, 8, 8, 26), 2)
    assert ut._kept(_read((0, 0, 3, 27), (0, 8, 8, 26), 2), old, 0)       # nothing changed
    assert ut._kept(_read((0, 0, 3, 24), (0, 7, 8, 26), 1), old, 0)
    assert not ut._kept(None, old, 0)                                      # the score failed
    assert not ut._kept(_read((0, 0, 3, 27), (0, 8, 8, 26), 3), old, 0)   # a crossing gained
    assert not ut._kept(_read((0, 0, 3, 28), (0, 8, 8, 26), 2), old, 0)   # production cosmetic up
    assert not ut._kept(_read((0, 0, 3, 27), (0, 8, 9, 20), 2), old, 0)   # ink SOFT up
    assert not ut._kept(_read((0, 1, 0, 0), (0, 8, 8, 26), 2), old, 0)    # a HARD gained
    assert not ut._kept(_read((0, 0, 3, 27), (0, 8, 8, 26), 2, crossed=[0]), old, 0)
    assert not ut._kept(_read((0, 0, 3, 27), (0, 8, 8, 26), 2,
                              named={0: Counter({"label_over_label": 1})}), old, 0)
    # Named in what it was already named in is not new.
    was = _read((0, 0, 3, 27), (0, 8, 8, 26), 2, named={0: Counter({"label_over_label": 1})})
    assert ut._kept(_read((0, 0, 3, 27), (0, 8, 8, 26), 2,
                          named={0: Counter({"label_over_label": 1})}), was, 0)


def _run(monkeypatch, g, reads):
    reads = iter(reads)
    monkeypatch.setattr(ut._Sheet, "read", lambda self: next(reads))
    monkeypatch.setattr(ut, "_offer_flip_again", lambda *a, **k: None)
    return ut.unturn_labels(g, {}, None, None)


def test_a_kept_move_lands_on_the_pin_and_drops_the_stub(monkeypatch):
    g = _on_stub()
    same = _read((0, 0, 0, 5), (0, 1, 0, 5))
    assert _run(monkeypatch, g, [same, same]) == ["PMB_CLK"]
    lab = g.labels[0]
    assert (lab.at, lab.rotation, lab.justify) == (_PIN, 180.0, "right")
    assert g.wires == []


def test_a_refused_move_is_put_back_whole(monkeypatch):
    g = _on_stub()
    stub = g.wires[0]
    worse = _read((0, 0, 0, 5), (0, 2, 0, 5))
    assert _run(monkeypatch, g, [_read((0, 0, 0, 5), (0, 1, 0, 5)), worse]) == []
    lab = g.labels[0]
    assert (lab.at, lab.rotation, lab.justify) == (_END, 90.0, "")
    assert g.wires == [stub]


# --- the shipped sheet -------------------------------------------------------------

_LABEL = r'\(label "{}"\n\t\t\(at ([\d.]+) ([\d.]+) (\d+)\)'


def _emit(fixture, monkeypatch, flag):
    import json

    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    from kicad_mcp.authoring.sch_gd.verification.canonical import canonicalize
    monkeypatch.setattr(ut, "UNTURN_LABELS", flag)
    combo = json.loads(gh._combo_path(fixture).read_text())["combo"]
    return canonicalize(gh.emit_fixed(fixture, combo)), gh.GOLDEN_DIR / f"{fixture}.canon.sch"


def test_regulator_vout_ships_back_on_its_pin_reading_outward(monkeypatch):
    """Off: ``VOUT`` stands vertical on the regulator's pin, across a foreign run
    (the ledger row this pass clears). On: horizontal on the same tip."""
    import re
    fx = "regulator_with_fb_and_indicator"
    off, _golden = _emit(fx, monkeypatch, False)
    assert ("160.0200", "63.5000", "90") in {
        m.groups() for m in re.finditer(_LABEL.format("VOUT"), off)}
    on, golden = _emit(fx, monkeypatch, True)
    poses = {m.groups() for m in re.finditer(_LABEL.format("VOUT"), on)}
    assert ("160.0200", "63.5000", "180") in poses
    assert ("160.0200", "63.5000", "90") not in poses
    assert on == golden.read_text()
