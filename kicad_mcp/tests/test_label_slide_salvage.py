"""SR-985 — the label-slide guard salvages the improving subset.

The EXP-4 slide guard scores the whole sheet once and reverted EVERY slide when
the tuple rose: on the ecc83 demo regen ONE bad slide (an anchor landing on a
foreign wire → new LETHAL) discarded all nine moves, shipping the valve's
3-label heater stack. Two changes under test:

* ``_slide_labels_off_annotations`` records per-move data via ``moves_out``
  and its stub-clearance check includes foreign WIRES (a stub across a foreign
  net's wire is an inter_net_wire_crossing LETHAL);
* ``_greedy_keep_slides`` re-applies recorded moves one at a time after a
  guard revert, keeping each only while the score stays at-or-below the best
  seen (keep-on-equal, matching the global guard's semantics).
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
    _SLIDE_GREEDY_CAP,
    _greedy_keep_slides,
    _slide_labels_off_annotations,
)
from kicad_mcp.authoring.sch_gd.occupancy import Occupancy


def _outward(_ref, _pad):
    return (1.0, 0.0)


def _geometry():
    g = Geometry()
    return g


# ---------------------------------------------------------------- fix A ----

def test_stub_does_not_cross_a_foreign_wire():
    """A foreign-net wire lying across the outward slide axis blocks every
    slide anchor beyond it — the label stays at the pin rather than drawing a
    stub that mints an inter_net_wire_crossing."""
    g = _geometry()
    lab = LabelGlyph(at=(10.16, 10.16), net="A", rotation=0.0)
    g.labels.append(lab)
    occ = Occupancy()
    # A HARD obstacle on the at-pin footprint so the pass wants to slide.
    occ.add((9.0, 9.7, 14.0, 10.7), kind="ann")
    # A foreign vertical wire crossing the outward (+X) axis just past the pin.
    occ.add_segment((11.0, 0.0), (11.0, 20.0), net="B", kind="wire")
    moves: list = []
    _slide_labels_off_annotations(
        g.labels, {id(lab): ("R1", "1")}, occ, _outward, g,
        moves_out=moves)
    # Every positive slide crosses the foreign wire, and the at-pin anchor is
    # obstructed at every rotation by the ann box — so nothing moves and no
    # stub wire is drawn across the foreign net.
    for seg in g.wires:
        assert not (seg.a[0] < 11.0 < seg.b[0] or seg.b[0] < 11.0 < seg.a[0]), (
            "stub crosses the foreign wire at x=11")


def test_same_net_wire_does_not_block_the_slide():
    """The wire-crossing check must exempt the label's OWN net (the stub joins
    its own net's wiring by construction)."""
    g = _geometry()
    lab = LabelGlyph(at=(10.16, 10.16), net="A", rotation=0.0)
    g.labels.append(lab)
    occ = Occupancy()
    occ.add((9.0, 9.7, 14.0, 10.7), kind="ann")
    occ.add_segment((11.0, 0.0), (11.0, 20.0), net="A", kind="wire")  # own net
    moves: list = []
    moved, stubs = _slide_labels_off_annotations(
        g.labels, {id(lab): ("R1", "1")}, occ, _outward, g, moves_out=moves)
    assert moved == 1 and stubs == 1
    assert len(moves) == 1
    lab_r, old_at, _old_rot, _new_at, _new_rot, stub = moves[0]
    assert lab_r is lab and old_at == (10.16, 10.16) and stub is g.wires[-1]


def test_anchor_does_not_land_on_a_foreign_wire():
    """A candidate anchor sitting ON a foreign net's wire binds the label to
    that wire electrically — the slide must skip it (ecc83's Net-(P2-P1)
    lethal-minter). Here the foreign wire runs vertically through the 2.54 mm
    slide anchor, so the pass must pick a farther anchor instead."""
    g = _geometry()
    lab = LabelGlyph(at=(10.16, 10.16), net="A", rotation=0.0)
    g.labels.append(lab)
    occ = Occupancy()
    # ann obstructs the at-pin anchor but NOT the 2.54 mm slide anchor, so
    # without the anchor guard the pass would pick (12.7, 10.16).
    occ.add((9.0, 9.7, 12.0, 10.7), kind="ann")
    # A foreign net's wire touching exactly that first slide anchor.
    occ.add_segment((12.7, 10.16), (12.7, 10.16), net="B", kind="wire")
    moves: list = []
    _slide_labels_off_annotations(
        g.labels, {id(lab): ("R1", "1")}, occ, _outward, g, moves_out=moves)
    assert lab.at != (12.7, 10.16), "anchor landed on the foreign wire"
    for seg in g.wires:
        assert seg.b != (12.7, 10.16), "stub terminates on the foreign wire"


# ---------------------------------------------------------------- fix B ----

def _mk_moves(g: Geometry, n: int):
    """n recorded moves: label i slid from (i, 0) to (i, 5) with a stub."""
    moves = []
    for i in range(n):
        lab = LabelGlyph(at=(float(i), 0.0), net=f"N{i}", rotation=0.0)
        g.labels.append(lab)
        stub = WireSeg(a=(float(i), 0.0), b=(float(i), 5.0), net=lab.net)
        moves.append((lab, (float(i), 0.0), 0.0, (float(i), 5.0), 0.0, stub))
    return moves


def test_greedy_keeps_good_and_rejects_bad():
    """Move #1 raises the tuple (the ecc83 lethal-minter); the rest improve.
    Greedy keeps everything except #1, and the geometry holds exactly the kept
    stubs in order."""
    g = _geometry()
    moves = _mk_moves(g, 4)
    bad = moves[1][0]  # label N1

    def score():
        # One lethal while the bad label is at its slid position; otherwise
        # the tuple improves with every kept stub.
        lethal = 1 if bad.at == (1.0, 5.0) else 0
        return (lethal, 0, 0, 10 - len(g.wires))

    kept = _greedy_keep_slides(moves, g, score, (0, 0, 0, 10))
    assert kept == 3
    assert bad.at == (1.0, 0.0)          # reverted
    assert [w.net for w in g.wires] == ["N0", "N2", "N3"]
    for i in (0, 2, 3):
        assert moves[i][0].at == (float(i), 5.0)


def test_greedy_keep_on_equal_matches_guard_semantics():
    """A move that leaves the tuple EQUAL is kept — the global guard keeps an
    equal-tuple slide set, so per-move salvage must not be stricter."""
    g = _geometry()
    moves = _mk_moves(g, 1)
    kept = _greedy_keep_slides(moves, g, lambda: (0, 0, 0, 10), (0, 0, 0, 10))
    assert kept == 1


def test_greedy_over_cap_reverts_everything():
    """Above the cap the salvage declines (each probe is a full re-score) and
    leaves the pre-slide state untouched."""
    g = _geometry()
    moves = _mk_moves(g, _SLIDE_GREEDY_CAP + 1)
    kept = _greedy_keep_slides(moves, g, lambda: (0, 0, 0, 0), (9, 9, 9, 9))
    assert kept == 0
    assert not g.wires
    assert all(m[0].at == m[1] for m in moves)


def test_greedy_score_exception_rejects_that_move():
    g = _geometry()
    moves = _mk_moves(g, 2)

    calls = {"n": 0}

    def score():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError  # simulate serialize blowing up
        return (0, 0, 0, 1)

    kept = _greedy_keep_slides(moves, g, score, (0, 0, 0, 10))
    assert kept == 1
    assert moves[0][0].at == (0.0, 0.0)   # move 0 rejected on the exception
    assert moves[1][0].at == (1.0, 5.0)
    assert [w.net for w in g.wires] == ["N1"]
