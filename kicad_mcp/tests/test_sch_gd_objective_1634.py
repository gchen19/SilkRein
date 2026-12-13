"""SR-1634 — the wire-quality objective term and its guard."""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.objective import (
    BEND_PENALTY_MM,
    wire_cost,
    wire_holds,
    wire_quality,
)


def _g(*segs):
    return SimpleNamespace(wires=[SimpleNamespace(a=a, b=b, net=n) for a, b, n in segs])


def test_length_and_bends():
    # an L: two segments meeting at a right angle = 1 bend
    q = wire_quality(_g(((0, 0), (10, 0), "A"), ((10, 0), (10, 5), "A")))
    assert q["length_mm"] == 15.0 and q["bends"] == 1 and q["segments"] == 2
    assert q["cost"] == 15.0 + BEND_PENALTY_MM


def test_t_and_cross_are_not_bends():
    q = wire_quality(_g(((0, 0), (10, 0), "A"), ((10, 0), (20, 0), "A"), ((10, 0), (10, 5), "A")))
    assert q["bends"] == 0                      # three segments meet: a junction
    q2 = wire_quality(_g(((0, 0), (10, 0), "A"), ((10, 0), (20, 0), "A")))
    assert q2["bends"] == 0                     # collinear continuation


def test_different_nets_do_not_share_a_corner():
    q = wire_quality(_g(((0, 0), (10, 0), "A"), ((10, 0), (10, 5), "B")))
    assert q["bends"] == 0


def test_guard_tolerance():
    assert wire_holds(100.0, 100.0)
    assert wire_holds(119.0, 100.0)             # within 10 % + 10 mm
    assert not wire_holds(121.0, 100.0)
    assert wire_holds(9.0, 0.0)                 # slack lets a first wire appear


def test_zero_length_segments_ignored():
    assert wire_cost(_g(((1, 1), (1, 1), "A"))) == 0.0


def test_wire_prefer_rerank_stays_in_floor_and_judges_ship_frame(monkeypatch):
    from kicad_mcp.authoring.sch_gd import objective as obj

    def build(combo, lex, wire, overlay=0, crossing=0):
        return (combo, None, 0.0, lex, 0, overlay, crossing, wire)

    chosen = build({"a": True}, (0, 1, 2), 200.0)
    cheap_in_floor = build({"b": True}, (0, 1, 2), 100.0)
    cheaper_but_hard = build({"c": True}, (0, 2, 2), 50.0)      # HARD above floor
    small_gain = build({"d": True}, (0, 1, 1), 190.0)           # < 15 % saving
    cache = {("K", i): b for i, b in enumerate(
        (chosen, cheap_in_floor, cheaper_but_hard, small_gain))}
    cache[("OTHER", 9)] = build({"e": True}, (0, 0, 0), 1.0)    # another spec
    ship = {"a": 210.0, "b": 120.0}
    monkeypatch.setattr(obj, "final_frame_wire",
                        lambda spec, combo, key: ship[next(iter(combo))])
    got = obj.wire_prefer_rerank("K", chosen, object(), cache, None, 0.15)
    assert got is cheap_in_floor
    # the SHIP frame vetoes: a candidate-frame saving that does not ship
    ship["b"] = 205.0
    assert obj.wire_prefer_rerank("K", chosen, object(), cache, None, 0.15) is chosen
    # a 7-slot tuple (no wire slot) is left untouched
    assert obj.wire_prefer_rerank("K", chosen[:7], object(), cache, None, 0.15) == chosen[:7]
