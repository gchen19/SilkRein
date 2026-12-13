"""SR-1626 item 2 — a foreign wire no label names, drawn across a power glyph's ink.

The geometry is led_single_source's ``{}`` sheet: the PA0/STAT net (U1.5 to R1,
wires only) runs through the point where the +3V3 PWR_FLAG's stem meets its
diamond. ``WIRE_OVER_POWER_GLYPH`` cannot see it under ink pricing (SR-1536: an
uncoloured wire is "unknown", not "foreign"); the spec's pin nets prove it foreign.
"""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch import unnamed_glyph_short as UGS
from kicad_mcp.authoring.sch.boundary_score import Tier, ViolationKind, score_schematic
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)

FLAG_ANCHOR = (149.86, 90.17)
PIN_NETS = {"U1.5": "STAT", "R1.1": "STAT", "U1.7": "+3V3"}
HAND = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"


def _flag(anchor=FLAG_ANCHOR, name="+3V3") -> Obstacle:
    ax, ay = anchor
    # the parser's PWR_FLAG bbox: anchor on the bottom edge, glyph grows up
    return Obstacle(uuid="pwr-flag", kind=Kind.POWER_SYMBOL, name=name, anchor=anchor,
                    bbox=(ax - 1.51, ay - 3.04, ax + 1.52, ay),
                    mutability=Mutability.ANCHOR_LOCKED, lib_id="power:PWR_FLAG")


def _pool(pa0_y=88.9, *extra) -> ObstaclePool:
    p = ObstaclePool()
    for ob in (
        _flag(),
        # the flag's own +3V3 run to U1.7
        make_wire_obstacle("w-3v3", "", FLAG_ANCHOR, (154.94, 90.17)),
        make_pin_tip_obstacle(uuid="t-u1.7", ref="U1", pin_number="7", tip=(154.94, 90.17)),
        # the STAT run, R1.1 -> U1.5, across the flag
        make_wire_obstacle("w-stat", "", (127.0, pa0_y), (165.1, pa0_y)),
        make_pin_tip_obstacle(uuid="t-r1.1", ref="R1", pin_number="1", tip=(127.0, pa0_y)),
        make_pin_tip_obstacle(uuid="t-u1.5", ref="U1", pin_number="5", tip=(165.1, pa0_y)),
        *extra,
    ):
        p.add(ob)
    return p


def test_led_single_source_geometry_is_priced_lethal():
    vs = UGS.detect_unnamed_wire_glyph_shorts(_pool(), PIN_NETS)
    assert [(v.tier, v.kind) for v in vs] == [
        (Tier.LETHAL, ViolationKind.UNNAMED_WIRE_OVER_POWER_GLYPH)]
    assert set(vs[0].items) == {"pwr-flag", "w-stat"}
    assert "STAT" in vs[0].description and "+3V3" in vs[0].description


def test_spec_less_proves_nothing():
    """SR-1536's rule stands without a spec: an unknown net is not a different net."""
    assert UGS.detect_unnamed_wire_glyph_shorts(_pool(), {}) == []


def test_same_net_wire_is_not_a_short():
    nets = dict(PIN_NETS, **{"U1.5": "+3V3", "R1.1": "+3V3"})
    assert UGS.detect_unnamed_wire_glyph_shorts(_pool(), nets) == []


def test_coloured_wire_is_left_to_wire_over_power_glyph():
    """A label on the run colours it — then the pairwise rule owns the pair, and
    this one must not count it a second time."""
    lab = Obstacle(uuid="lab-stat", kind=Kind.LABEL, name="STAT", anchor=(127.0, 88.9),
                   bbox=(122.0, 87.9, 127.0, 89.9), mutability=Mutability.ANCHOR_LOCKED)
    assert UGS.detect_unnamed_wire_glyph_shorts(_pool(88.9, lab), PIN_NETS) == []


def test_wire_clear_of_the_diamond_is_not_priced():
    # diamond tip is 2.54 mm above the anchor (87.63); 0.4 mm above it is clear ink
    assert UGS.detect_unnamed_wire_glyph_shorts(_pool(87.23), PIN_NETS) == []


def test_wire_through_the_diamond_is_priced():
    assert len(UGS.detect_unnamed_wire_glyph_shorts(_pool(88.2), PIN_NETS)) == 1


def test_reporter_only_flag_shape():
    """Default OFF in the production/selector entry point; ON in the eyeball lens."""
    from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS
    assert inspect.signature(score_schematic).parameters[
        "detect_unnamed_glyph_short"].default is False
    assert EYEBALL_SCORE_KWARGS["detect_unnamed_glyph_short"] is True


@pytest.mark.parametrize("ink,overlay,runs", [(True, True, True), (False, True, False),
                                               (True, False, False)])
def test_runs_only_in_the_ink_frame(monkeypatch, ink, overlay, runs):
    """Every emission-deciding ``diagnose`` call pins ``ink_overlaps=False``; the
    detector must not run there even with its flag on."""
    sch = next(iter(sorted(HAND.glob("*/good_placement.kicad_sch"))))
    called = []
    monkeypatch.setattr(UGS, "detect_unnamed_wire_glyph_shorts",
                        lambda pool, pin_nets: called.append(1) or [])
    score_schematic(sch, detect_unnamed_glyph_short=True,
                    detect_ink_overlaps=ink, detect_overlay_short=overlay)
    assert bool(called) is runs
