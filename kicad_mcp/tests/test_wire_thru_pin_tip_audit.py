"""Unit tests for the wire-interior-through-pin-tip audit helper.

This audit catches the class of bug fixed in the Phase 4g rotation
slice: an L-detour H-leg that runs along a chip's pin row at y=pin_y,
crossing every other pin's tip coord and silently bonding the wire's
net to each pin's net via KiCad's connect-by-coord rule. Different
from a bbox-based ``pin_text × wire_segment`` overlap — that's too
noisy because wire endpoints legitimately terminate at pin tips
(touching the pin_text bbox edge). The helper only counts wires whose
interior strictly passes through a pin tip.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.obstacle_pool import (
    Obstacle, ObstaclePool,
    Mutability, Kind,
    make_pin_tip_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)
from tests.util.pool_audit import count_wire_interior_through_pin_tips


def _wire(uuid: str, a: tuple[float, float], b: tuple[float, float]):
    return make_wire_obstacle(uuid=uuid, net_name="N", start=a, end=b)


def test_wire_endpoint_at_pin_tip_does_NOT_count():
    """Legitimate connection: wire endpoint lands AT a pin tip. The
    audit must not flag this — wires connecting to pins is the whole
    point. Only wire INTERIOR through a tip is a bug."""
    pool = ObstaclePool()
    pool.add(make_pin_tip_obstacle(
        uuid="tip-1", ref="U1", pin_number="1", tip=(50.0, 50.0)))
    pool.add(_wire("w1", (50.0, 50.0), (50.0, 55.0)))
    pool.add(_wire("w2", (50.0, 50.0), (55.0, 50.0)))
    assert count_wire_interior_through_pin_tips(pool) == []


def test_wire_interior_through_pin_tip_IS_flagged():
    """The mixed_orientations bug shape: a long horizontal wire passes
    through a pin tip at its interior (not at either endpoint)."""
    pool = ObstaclePool()
    pool.add(make_pin_tip_obstacle(
        uuid="tip-7", ref="U1", pin_number="7", tip=(50.0, 81.28)))
    # Wire from (30, 81.28) to (70, 81.28) — pin 7 at (50, 81.28) is
    # strictly between the endpoints.
    pool.add(_wire("offender", (30.0, 81.28), (70.0, 81.28)))
    violations = count_wire_interior_through_pin_tips(pool)
    assert len(violations) == 1
    wire_uuid, pin_name, a, b = violations[0]
    assert wire_uuid == "offender"
    assert pin_name == "U1.7"


def test_wire_off_axis_from_pin_tip_does_NOT_count():
    """Wire passes near but not through a pin tip — different y. No
    overlap, no bond."""
    pool = ObstaclePool()
    pool.add(make_pin_tip_obstacle(
        uuid="tip-1", ref="U1", pin_number="1", tip=(50.0, 81.28)))
    # Wire at y=83.82 (1 grid below the pin tip — the L-detour escape
    # path that the Phase 4g fix produces).
    pool.add(_wire("escape", (30.0, 83.82), (70.0, 83.82)))
    assert count_wire_interior_through_pin_tips(pool) == []


def test_vertical_wire_interior_through_pin_tip():
    """Same bug shape but with the wire vertical instead of horizontal
    — exercises the other branch of the segment-passes-through check."""
    pool = ObstaclePool()
    pool.add(make_pin_tip_obstacle(
        uuid="tip-1", ref="U1", pin_number="1", tip=(50.0, 60.0)))
    pool.add(_wire("vert", (50.0, 40.0), (50.0, 80.0)))
    violations = count_wire_interior_through_pin_tips(pool)
    assert len(violations) == 1
    assert violations[0][1] == "U1.1"


def test_same_net_wire_thru_power_symbol_anchor_does_NOT_count():
    """A wire whose endpoint is at a +3V3 rail anchor AND whose
    interior passes through ANOTHER +3V3 rail anchor is a same-net
    crossing — KiCad bonds them by connect-by-coord + connect-by-name
    consistently, no electrical mismatch. The audit must not flag
    these (otherwise every multi-rail-on-one-trace case fires).
    """
    pool = ObstaclePool()
    table = {
        0: (49.0, 49.0, 51.0, 50.0),
        90: (49.0, 49.0, 51.0, 50.0),
        180: (49.0, 49.0, 51.0, 50.0),
        270: (49.0, 49.0, 51.0, 50.0),
    }
    # Two +3V3 power symbols (wire endpoints + an interior pin).
    pool.add(make_power_symbol_obstacle(
        uuid="rail-left", net_name="+3V3",
        anchor=(30.0, 50.0), rotation_deg=0, bbox_at_rotation=table))
    pool.add(make_power_symbol_obstacle(
        uuid="rail-mid", net_name="+3V3",
        anchor=(45.0, 50.0), rotation_deg=0, bbox_at_rotation=table))
    pool.add(make_power_symbol_obstacle(
        uuid="rail-right", net_name="+3V3",
        anchor=(60.0, 50.0), rotation_deg=0, bbox_at_rotation=table))
    # PIN_TIP at the mid rail's coord.
    pool.add(make_pin_tip_obstacle(
        uuid="mid-tip", ref="#PWR_+3V3", pin_number="1", tip=(45.0, 50.0)))
    # PIN_TIPs at endpoint coords too.
    pool.add(make_pin_tip_obstacle(
        uuid="left-tip", ref="#PWR_+3V3", pin_number="1", tip=(30.0, 50.0)))
    pool.add(make_pin_tip_obstacle(
        uuid="right-tip", ref="#PWR_+3V3", pin_number="1", tip=(60.0, 50.0)))
    # Wire from left-rail to right-rail, passing through mid-rail.
    pool.add(_wire("offender", (30.0, 50.0), (60.0, 50.0)))
    # No violations — same +3V3 net.
    assert count_wire_interior_through_pin_tips(pool) == []


def test_cross_net_wire_thru_power_symbol_IS_flagged():
    """The mixed_orientations bug shape: a wire whose endpoint is at
    a +3V3 rail crosses through a GND rail's interior. Different
    nets — KiCad would silently short them. Must flag."""
    pool = ObstaclePool()
    table = {
        0: (49.0, 49.0, 51.0, 50.0),
        90: (49.0, 49.0, 51.0, 50.0),
        180: (49.0, 49.0, 51.0, 50.0),
        270: (49.0, 49.0, 51.0, 50.0),
    }
    pool.add(make_power_symbol_obstacle(
        uuid="vcc-rail", net_name="+3V3",
        anchor=(30.0, 50.0), rotation_deg=0, bbox_at_rotation=table))
    pool.add(make_power_symbol_obstacle(
        uuid="gnd-rail", net_name="GND",
        anchor=(45.0, 50.0), rotation_deg=0, bbox_at_rotation=table))
    pool.add(make_pin_tip_obstacle(
        uuid="vcc-tip", ref="#PWR_+3V3", pin_number="1", tip=(30.0, 50.0)))
    pool.add(make_pin_tip_obstacle(
        uuid="gnd-tip", ref="#PWR_GND", pin_number="1", tip=(45.0, 50.0)))
    pool.add(_wire("offender", (30.0, 50.0), (60.0, 50.0)))
    violations = count_wire_interior_through_pin_tips(pool)
    # The wire's left endpoint is at +3V3, right endpoint at no power
    # symbol (just an arbitrary coord). Interior crosses GND tip
    # (45, 50). Cross-net → must flag.
    assert len(violations) == 1
    assert violations[0][1] == "#PWR_GND.1"


def test_multiple_pin_tips_along_one_wire():
    """The smoking-gun case from mixed_orientations: ONE wire crosses
    multiple pin tips. Audit reports each as a separate violation."""
    pool = ObstaclePool()
    for i, x in enumerate([35.0, 40.0, 45.0]):
        pool.add(make_pin_tip_obstacle(
            uuid=f"tip-{i}", ref="U1", pin_number=str(i + 2),
            tip=(x, 50.0)))
    # Wire from (30, 50) to (60, 50) — crosses all three pin tips.
    pool.add(_wire("offender", (30.0, 50.0), (60.0, 50.0)))
    violations = count_wire_interior_through_pin_tips(pool)
    assert len(violations) == 3
    assert {v[1] for v in violations} == {"U1.2", "U1.3", "U1.4"}
