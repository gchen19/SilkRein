"""pose_dsl (SR-688): the anchor-relative frame the Layer-2 poses are written
in. The ports themselves are covered by the per-motif tests + the golden
byte-identity harness; this file pins the DSL's own contract — grid
snapping by construction, outward-axis handling, decline conditions, and
call-order emission.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.layer2_templates.pose_dsl import (
    HORIZONTAL,
    VERTICAL,
    PoseFrame,
    snap,
)

_GRID = 1.27


class _Ctx:
    """Minimal TemplateContext stand-in: one consumer pin with a knowable
    outward direction (part_at / catalog only reached via monkeypatched
    geometry, so plain objects suffice)."""

    def __init__(self, pin_xy, part=None):
        self._pin_xy = pin_xy
        self.part_at = {} if part is None else {"U1": part}
        self.catalog = None

    def pin_world(self, ref, pad):
        return self._pin_xy


def test_snap_is_grid_native():
    assert snap(0.0) == 0.0
    assert snap(1.0) == _GRID          # nearest grid line
    assert snap(1.9) == _GRID          # 1.9/1.27 = 1.496 → rounds to 1
    assert snap(2.0) == 2 * _GRID      # 2.0/1.27 = 1.575 → rounds to 2
    assert snap(-0.7) == -_GRID
    # already-on-grid values are fixed points
    for k in range(-5, 6):
        assert snap(k * _GRID) == k * _GRID


def test_axis_rotation_pairs_match_the_kicad_passive_convention():
    """HORIZONTAL/VERTICAL are the DSL's public axis vocabulary — pin them.

    The mapping is counter-intuitive and load-bearing: a KiCad two-pin passive
    is drawn VERTICAL at rot 0, so lying it ALONG a horizontal axis needs 90/270,
    not 0/180. Every ``place(..., rotations=...)`` call in every pose depends on
    that. Swapping the two constants would lay every posed passive sideways while
    keeping the DSL's own geometry tests green, so assert the values rather than
    trusting the names.
    """
    assert HORIZONTAL == (90.0, 270.0)
    assert VERTICAL == (0.0, 180.0)
    # The two axes must stay disjoint and 90 deg apart — a pose picks one member
    # of one pair, and an overlap would make "along" and "below" ambiguous.
    assert not set(HORIZONTAL) & set(VERTICAL)
    assert {abs(h - v) % 180 for h in HORIZONTAL for v in VERTICAL} == {90.0}


def test_at_pin_declines_without_consumer():
    ctx = _Ctx((10.0, 10.0))
    assert PoseFrame.at_pin(ctx, None, None, net="N") is None


def test_at_pin_declines_when_pin_unresolvable():
    ctx = _Ctx(None)
    assert PoseFrame.at_pin(ctx, "U1", "1", net="N") is None


def test_at_pin_snaps_anchor_and_defaults_minus_x():
    # Consumer absent from part_at ⇒ outward falls back to -X (horizontal),
    # the frame anchors at the SNAPPED pin position.
    ctx = _Ctx((10.0, 10.0))
    f = PoseFrame.at_pin(ctx, "U1", "1", net="N")
    assert f is not None
    assert f.node == (snap(10.0), snap(10.0))
    assert f.ox == -1.0


def test_along_walks_outward_and_snaps():
    ctx = _Ctx((12.7, 12.7))
    f = PoseFrame.at_pin(ctx, "U1", "1", net="N")
    x, y = f.along(15.24)
    assert y == f.node[1]
    assert x == snap(f.node[0] - 15.24)      # ox = -1
    assert abs(x / _GRID - round(x / _GRID)) < 1e-9   # on-grid


def test_below_drops_plus_y_and_snaps():
    ctx = _Ctx((0.0, 0.0))
    f = PoseFrame.at_pin(ctx, "U1", "1", net="N")
    j = f.along(15.24)
    p = f.below(j, 3.81)
    assert p[0] == j[0]
    assert p[1] == snap(j[1] + 3.81)
    assert p[1] > j[1]                        # +Y is down


def test_wire_and_layout_preserve_call_order_and_net():
    ctx = _Ctx((0.0, 0.0))
    f = PoseFrame.at_pin(ctx, "U1", "1", net="MID")
    a, b, c = (0.0, 0.0), (1.27, 0.0), (1.27, 1.27)
    f.wire(a, b)
    f.wire(b, c)
    f.wire(c, a, net="OTHER")
    lay = f.layout()
    assert [(w.a, w.b) for w in lay.wires] == [(a, b), (b, c), (c, a)]
    assert [w.net for w in lay.wires] == ["MID", "MID", "OTHER"]
    assert lay.handled_nets == frozenset({"MID"})
    # explicit handled overrides the default claim
    assert f.layout(handled=frozenset()).handled_nets == frozenset()


def test_drop_clearing_falls_back_to_base_without_consumer_pins():
    ctx = _Ctx((0.0, 0.0))
    f = PoseFrame.at_pin(ctx, "U1", "1", net="N")
    # part_at has no U1 and catalog is None ⇒ the try-block bails ⇒ base.
    assert f.drop_clearing("U1") == 21.59
    assert f.drop_clearing(None, base=5.0) == 5.0
