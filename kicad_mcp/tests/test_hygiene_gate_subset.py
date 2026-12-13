"""S6-e (SR-197): detect_wire_hygiene(gate_counts_only=True) must return the four
refine-gate counts BYTE-IDENTICALLY to the full 7-scan run, while skipping (and
zeroing) the three the gate never reads — wire_on_no_connect, wire_over_pin_stub,
wire_cross (the second O(S²) scan)."""
from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool, make_body_obstacle, make_no_connect_obstacle,
    make_pin_stub_obstacle,
)
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
    detect_wire_hygiene,
)

_GATE = ("wire_through_body", "wire_on_body", "collinear_wire_overlap",
         "wire_over_foreign_pin")
_SKIP = ("wire_on_no_connect", "wire_over_pin_stub", "wire_cross")


def _pool_and_segs():
    pool = ObstaclePool()
    # A foreign body the horizontal wire cuts through (wire_through_body).
    pool.add(make_body_obstacle("b1", "U1", (2.0, -1.0, 4.0, 1.0)))
    # A no-connect the horizontal wire passes through (wire_on_no_connect).
    pool.add(make_no_connect_obstacle("nc1", "U1", "3", (8.0, 0.0)))
    # A pin stub the vertical wire rakes across (wire_over_pin_stub).
    pool.add(make_pin_stub_obstacle("ps1", "U1", "5",
                                    tip=(5.0, 3.0), root=(5.0, 1.0)))
    segs = [
        ((0.0, 0.0), (10.0, 0.0)),    # horizontal: cuts b1, hits nc1
        ((5.0, -5.0), (5.0, 5.0)),    # vertical: crosses horizontal at (5,0)
    ]
    return pool, segs


def test_gate_counts_identical_and_context_scans_skipped():
    pool, segs = _pool_and_segs()
    full = detect_wire_hygiene(pool=pool, segs=segs, gate_counts_only=False)
    sub = detect_wire_hygiene(pool=pool, segs=segs, gate_counts_only=True)

    # The full run actually exercises the three context scans...
    assert full.wire_cross >= 1
    assert full.wire_on_no_connect >= 1
    # ...and the gate scan caught the body cut.
    assert full.wire_through_body >= 1

    # The four gate counts are byte-identical.
    for k in _GATE:
        assert getattr(full, k) == getattr(sub, k), k
    # The subset zeroes exactly the three it skips.
    for k in _SKIP:
        assert getattr(sub, k) == 0, k


def test_default_is_full_report():
    # Default (no flag) must be the full 7-scan report — other callers rely on it.
    pool, segs = _pool_and_segs()
    default = detect_wire_hygiene(pool=pool, segs=segs)
    full = detect_wire_hygiene(pool=pool, segs=segs, gate_counts_only=False)
    assert default.as_counts() == full.as_counts()
    assert default.wire_cross >= 1  # context scan ran
