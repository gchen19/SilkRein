"""SR-2384 — L3's crossing-trunk -> label actor breaks a pierce-count tie by trial.

After SR-2375 refused a ±15 mm detour whose shipped rounding laid LX1 on BST1,
tps65263's L3 walk reached a BST2 / LX2 tie. The name picked BST2 (crossings
3 -> 1) and left LX2's long run past C12; converting LX2 takes them to 0. The
tie now goes to a conversion that clears every crossing when the name's would
not (a finishing move, nothing broader), which puts tps65263 back on main's
sheet byte for byte.
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.trunk_pick import pick_trunk_target


def _rig(post_by_net: dict, pre=((0, 2, 7, 28), 3, 0)):
    """A geometry whose wires are one tag per net; converting a net drops its
    tag, and the score reads the crossing count assigned to the dropped net."""
    g = SimpleNamespace(wires=[f"w:{n}" for n in post_by_net], labels=[])
    calls = []

    def convert(net):
        calls.append(net)
        removed = [w for w in g.wires if w == f"w:{net}"]
        g.wires[:] = [w for w in g.wires if w != f"w:{net}"]
        g.labels.append(f"l:{net}")
        return removed, [net]

    def score():
        gone = [n for n in post_by_net if f"w:{n}" not in g.wires]
        return post_by_net[gone[0]] if gone else pre

    return g, convert, score, calls


def test_single_most_pierced_is_picked_without_a_trial():
    g, convert, score, calls = _rig({"A": ((0, 0, 0, 0), 0, 0), "B": ((0, 0, 0, 0), 0, 0)})
    assert pick_trunk_target({"A": 3, "B": 2}, g, score, convert) == "A"
    assert calls == []


def test_tie_goes_to_fewest_crossings_left_not_the_name():
    # tps65263 after SR-2375: BST2 leaves 1 crossing, LX2 leaves 0.
    g, convert, score, calls = _rig({"BST2": ((0, 2, 5, 31), 1, 0),
                                     "LX2": ((0, 2, 4, 30), 0, 0)})
    before = (list(g.wires), list(g.labels))
    assert pick_trunk_target({"BST2": 2, "LX2": 2}, g, score, convert) == "LX2"
    assert sorted(calls) == ["BST2", "LX2"]
    assert (g.wires, g.labels) == before          # every trial is reverted


def test_a_trial_the_gate_refuses_cannot_win():
    # LX2 would clear every crossing but adds a short; the name keeps BST2.
    g, convert, score, _ = _rig({"BST2": ((0, 2, 5, 31), 1, 0),
                                 "LX2": ((0, 2, 4, 30), 0, 1)})
    assert pick_trunk_target({"BST2": 2, "LX2": 2}, g, score, convert) == "BST2"


def test_no_acceptable_trial_keeps_the_name_order():
    g, convert, score, _ = _rig({"B": ((0, 3, 0, 0), 0, 0), "A": ((0, 3, 0, 0), 0, 0)})
    assert pick_trunk_target({"B": 1, "A": 1}, g, score, convert) == "A"


def test_two_finishers_fall_back_to_the_name():
    g, convert, score, _ = _rig({"B": ((0, 2, 4, 30), 0, 0), "A": ((0, 2, 4, 30), 0, 0)})
    assert pick_trunk_target({"B": 2, "A": 2}, g, score, convert) == "A"


def test_fewer_crossings_short_of_zero_keep_the_name():
    # tps59124 at {pin_anchor, port_labels, power_glyph_avoid_pierce}: PGND1
    # clears 4 crossings where the name's DRVL1 clears 3. Taking it left DRVL1
    # wired across a GND glyph and the selector picked that combo, so only a
    # conversion that clears EVERY crossing may beat the name.
    g, convert, score, _ = _rig({"DRVL1": ((0, 1, 10, 48), 7, 0),
                                 "PGND1": ((0, 1, 9, 49), 6, 0),
                                 "V5FILT": ((0, 0, 10, 55), 7, 0)})
    assert pick_trunk_target({"DRVL1": 3, "PGND1": 3, "V5FILT": 3}, g, score,
                             convert) == "DRVL1"
