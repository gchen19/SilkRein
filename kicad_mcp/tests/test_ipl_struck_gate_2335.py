"""SR-2335: ``interior_pin_labels``' per-move gate prices ``label_struck_by_own_wire``.

The lever moves a pin label to the outside end of a new leader. Its own gate
measured in the emit frame, where the struck-label reporter is off, so a move
whose text ran back over the leader was accepted. The gate now counts that kind
on its own, and a refused move is retried with the text reading outward.

These pin the gate's rules with a stubbed measure, so they cost no build.
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd._util import plain_label_bbox
from kicad_mcp.authoring.sch_gd.glue_stages_ipll import (
    _ipll_attempt,
    _ipll_outward_justify,
)

# (tier_lex, target count, emit-frame full lex, ink-frame struck + glyph-on-label
# count, uuids of the struck labels)
_BASE = ((0, 3, 0), 2, (0, 5, 4, 0), 1, frozenset({"other"}))
_ME = "moved-label-uuid"


def _scene():
    lab = SimpleNamespace(net="GPIO25", at=(83.82, 41.91), rotation=180,
                          justify="")
    geo = SimpleNamespace(wires=[])
    return geo, lab


def _try(measured, jst="right"):
    geo, lab = _scene()
    got = _ipll_attempt(geo, lab, (83.82, 41.91), (73.66, 41.91), jst,
                        lambda: measured, _BASE, None, "U1.25", _ME)
    return got, geo, lab


def test_a_move_that_strikes_a_label_is_refused_and_restored():
    """Target drops, legibility tier and lex hold — but one more struck label:
    before SR-2335 this was accepted."""
    got, geo, lab = _try(((0, 2, 0), 1, (0, 4, 4, 0), 2, frozenset()))
    assert got is None
    assert lab.at == (83.82, 41.91) and lab.justify == ""
    assert geo.wires == []


def test_a_free_move_is_kept_with_its_pose():
    measured = ((0, 2, 0), 1, (0, 4, 4, 0), 1, frozenset())
    got, geo, lab = _try(measured)
    assert got == measured
    assert lab.at == (73.66, 41.91) and lab.justify == "right"
    assert len(geo.wires) == 1 and geo.wires[0].net == "GPIO25"


def test_a_move_that_leaves_the_moved_label_struck_is_refused():
    """SR-2335 GPIO22 class (rp2040_min E_sonnet): the label was already struck along
    its pin line, so the sheet's count holds — but at the leader end it is struck
    by the leader instead, where the SR-2209 ship-time flip no longer reaches it."""
    got, geo, lab = _try(((0, 2, 0), 1, (0, 4, 4, 0), 1, frozenset({_ME})))
    assert got is None and geo.wires == [] and lab.justify == ""


def test_the_older_rules_still_refuse():
    for bad in (((0, 2, 0), 2, (0, 4, 4, 0), 0, frozenset()),      # target did not drop
                ((0, 4, 0), 1, (0, 4, 4, 0), 0, frozenset()),      # legibility tier rose
                ((0, 2, 0), 1, (0, 6, 4, 0), 0, frozenset())):     # full lex rose
        got, geo, lab = _try(bad)
        assert got is None and geo.wires == [] and lab.justify == ""


def test_a_failed_measure_refuses():
    geo, lab = _scene()

    def boom():
        raise RuntimeError

    assert _ipll_attempt(geo, lab, (83.82, 41.91), (73.66, 41.91), "right",
                         boom, _BASE, None, "U1.25") is None
    assert geo.wires == [] and lab.at == (83.82, 41.91)


def _reach(net, tip, rot, jst, ow):
    bb = plain_label_bbox(net, tip, rot, jst or "left", frozenset())
    return ((bb[0] + bb[2]) / 2 - tip[0]) * ow[0] + ((bb[1] + bb[3]) / 2 - tip[1]) * ow[1]


def test_outward_justify_picks_the_pose_reading_away_from_the_body():
    tip = (83.82, 41.91)
    for rot in (0, 90, 180, 270):
        for ow in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            for jst in ("", "right"):
                got = _ipll_outward_justify("GPIO25", tip, ow, rot, jst, frozenset())
                assert got in ("", "right")
                other = "" if got == "right" else "right"
                assert _reach("GPIO25", tip, rot, got, ow) >= \
                    _reach("GPIO25", tip, rot, other, ow) - 1e-6
                if got != jst:      # a toggle is offered only when it reaches farther
                    assert _reach("GPIO25", tip, rot, got, ow) > \
                        _reach("GPIO25", tip, rot, jst, ow)
