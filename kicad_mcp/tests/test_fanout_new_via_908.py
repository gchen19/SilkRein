"""#908 — a re-planned ball's new via is checked against the copper KRT kept.

On ``bga100_stm32f103`` KRT 0.25.0 runs PA5's escape under the balls it dropped
(PA0, PA1), 0.00 mm from the vias ``fanout_repair.repair`` puts there. It took
its first plan without looking, so the stage's judge threw the whole plan away
and both balls stayed open. The live board is ``test_fanout_block_order_3013``;
these need no KRT.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import fanout_repair

PITCH = 0.8
RULES = {"via_size": 0.6, "via_drill": 0.3, "track_width": 0.2, "clearance": 0.15}


def _ball(num: str, col: int, row: int):
    return SimpleNamespace(num=num, net=f"N_{num}", local_at=(col * PITCH, row * PITCH))


def _kept_via(ball) -> dict:
    return {"net": ball.net, "at": ball.local_at, "size": 0.6, "drill": 0.3,
            "layers": ("F.Cu", "B.Cu")}


def _track(net: str, a, b, layer: str = "B.Cu") -> dict:
    return {"net": net, "layer": layer, "width": 0.2, "start": a, "end": b}


def _maker(segs: list[dict], vias: list[dict], vip: list):
    """``make_planner`` as the stage builds it, on a 5 x 5 field without pads."""
    part = SimpleNamespace(to_world=lambda x, y: (x, y))
    arr = {"part": part, "box": (0.0, 0.0, 4 * PITCH, 4 * PITCH)}
    check = SimpleNamespace(
        floors={"min_clearance": 0.0, "min_hole_clearance": 0.25, "min_hole_to_hole": 0.5},
        classes={"Default": {"clearance": 0.15}})
    board = SimpleNamespace(net_class=lambda net: {"name": "Default"}, pads=[])

    def make(ripped: set[str]) -> fanout_repair.Planner:
        gone = {b.net for b in vip if b.num in ripped}
        return fanout_repair.Planner(arr, PITCH, ["B.Cu"], RULES, check, board,
                                     [s for s in segs if s["net"] not in gone], vias)
    return make


def _gap(at, seg: dict) -> float:
    """Copper gap of a 0.6 mm via at ``at`` to ``seg``, sampled."""
    (x1, y1), (x2, y2) = seg["start"], seg["end"]
    return min(math.hypot(x1 + (x2 - x1) * i / 400 - at[0], y1 + (y2 - y1) * i / 400 - at[1])
               for i in range(401)) - 0.3 - seg["width"] / 2.0


def test_a_kept_track_under_the_new_via_is_taken_up():
    """N's kept escape runs west half a pitch from the dropped ball D: 0.00 mm
    from D's via. D has a free way out, so the first plan "worked"."""
    d, n = _ball("D", 1, 2), _ball("N", 2, 3)
    y = 2.5 * PITCH
    segs = [_track(n.net, n.local_at, (1.5 * PITCH, y)),
            _track(n.net, (1.5 * PITCH, y), (-0.9, y))]
    assert _gap(d.local_at, segs[1]) == pytest.approx(0.0, abs=1e-4)
    got, ripped = fanout_repair.repair(_maker(segs, [_kept_via(n)], [n]), [d], [n],
                                       {n.local_at: n.net})
    # main @ caca515a: ({"D": ...}, []) — N's track kept, D's via on it
    assert ripped == ["N"] and set(got) == {"D", "N"}
    assert min(_gap(d.local_at, s) for s in got["N"]) >= 0.15 - 3e-3


@pytest.mark.parametrize("layer", ["B.Cu", "F.Cu"])
def test_a_via_on_copper_nobody_can_take_up_is_not_planned(layer):
    """The track belongs to no neighbour that may be ripped. A through via hits
    it on any layer, also one the planner lays no escape on. The other dropped
    ball still gets its escape: before, the judge refused both."""
    d, e = _ball("D", 1, 2), _ball("E", 3, 1)
    segs = [_track("OTHER", (1.2 * PITCH, 2.5 * PITCH), (-0.9, 2.5 * PITCH), layer)]
    got, ripped = fanout_repair.repair(_maker(segs, [], []), [d, e], [], {})
    assert set(got) == {"E"} and ripped == []


@pytest.mark.parametrize(("dx", "fits"), [(0.75, True), (0.74, False)])
def test_a_new_via_keeps_clear_of_a_kept_via(dx, fits):
    """Copper is the binding rule against another net: 0.6 + 0.15 mm."""
    d = _ball("D", 2, 2)
    x, y = d.local_at
    via = {"net": "OTHER", "at": (x + dx, y), "size": 0.6, "drill": 0.2,
           "layers": ("F.Cu", "B.Cu")}
    planner = _maker([], [via], [])(set())
    assert planner.via_fits(planner.via(d)) is fits


def test_a_new_via_keeps_the_hole_spacing_of_its_own_net():
    d = _ball("D", 2, 2)
    x, y = d.local_at
    for dx, fits in ((0.8, True), (0.79, False)):       # 0.3 + 0.5 mm hole to hole
        via = dict(_kept_via(d), at=(x + dx, y))
        planner = _maker([], [via], [])(set())
        assert planner.via_fits(planner.via(d)) is fits, dx
