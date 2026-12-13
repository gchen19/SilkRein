"""SR-2999 — a power pair's rail / per-pin choice reads the pins and the obstacles, never
the length of the run the router happened to draw.

Until SR-2999 the choice was "the drawn run is > 10.16 mm longer than the pins' gap", so a
router that found a shorter way round a body silently turned per-pin grounds into a shared
wire (12 of 120 sheets, blind judge 1-4-8 against). The rule is now "a fan shape is clear
within 5.08 mm of the pins' rectangle": the old tolerance, restated, for the default router.
"""
from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch_gd.layer1_geometry import routing
from kicad_mcp.authoring.sch_gd.layer1_geometry.rail_decision import direct_run_is_clear

A, B = (0.0, 0.0), (15.24, 0.0)
BODY = (2.54, -2.54, 12.7, 2.54)          # stands on the line between the two pins


class _ShortChannel(routing.BendMinRouter):
    """Draws round BODY 5.08 mm off the line: 10.16 mm of overshoot, inside the old limit,
    on a channel the fan does not have (the fan's nearest is 15 mm off)."""

    def route(self, a, b, obstacles, *, diag=None, subject=""):
        return routing._route_of([a, (a[0], 5.08), (b[0], 5.08), b], obstacles)


def _rail(router, bodies):
    g = Geometry(part_poses={}, wires=[], labels=[], power_symbols=[], sheet="A4")
    pins = [("C1", "2", A), ("C2", "2", B)]
    routing._rail_power_net(
        SimpleNamespace(name="GND", nodes=[(r, p) for r, p, _ in pins]), pins, g, {},
        {"C1": 2, "C2": 2}, lambda *_: (0.0, 1.0), router, bodies, {}, None)
    return g


@pytest.mark.parametrize("router", [routing.BendMinRouter(), _ShortChannel()],
                         ids=["fan_15mm_detour", "short_channel"])
def test_a_body_between_the_pins_draws_per_pin_glyphs_whatever_the_router_draws(router):
    assert router.route(A, B, [BODY]).clear          # a wire WAS on offer
    g = _rail(router, {"U9": BODY})
    assert not g.wires
    assert len(g.power_symbols) == 2


def test_open_space_still_draws_one_rail_and_one_symbol():
    g = _rail(routing.BendMinRouter(), {})
    assert g.wires
    assert len(g.power_symbols) == 1


def test_for_the_default_router_the_rule_is_the_old_drawn_length_rule():
    """For ``BendMinRouter`` the new rule gives exactly the old answer ("drawn run more
    than 10.16 mm past the pins' gap"): the 5.08 mm reach is that tolerance restated."""
    rng = random.Random(2999)
    seen = {"rail": 0, "glyph": 0}
    for _ in range(4000):
        a, b = (0.0, 0.0), (rng.randint(-12, 12) * 1.27, rng.randint(-12, 12) * 1.27)
        if a == b:
            continue
        obs = []
        for _k in range(rng.randint(0, 3)):
            x, y = rng.uniform(-15, 15), rng.uniform(-15, 15)
            obs.append((x, y, x + rng.uniform(2, 18), y + rng.uniform(2, 18)))
        r = routing.BendMinRouter().route(a, b, obs)
        if not r.clear:
            assert not direct_run_is_clear(a, b, obs)
            continue
        old_rail = r.length - abs(b[0]) - abs(b[1]) <= 10.16
        assert direct_run_is_clear(a, b, obs) == old_rail, (b, obs)
        seen["rail" if old_rail else "glyph"] += 1
    assert min(seen.values()) > 20, seen
