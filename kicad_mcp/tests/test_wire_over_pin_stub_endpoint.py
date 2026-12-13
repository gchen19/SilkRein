"""SR-127 regression: the wire_over_pin_stub detector must NOT count a wire whose
own endpoint (L-route corner) merely TOUCHES a pin stub's row as a rake — only a
wire that passes strictly THROUGH the stub band is a rake.

Reproduces the x/y-mirrored single-unit connector false positive: a pin's own
GND/signal drop wire turns at a corner that lands on that pin's stub line
(same-net, endpoint-only) and was mis-scored LETHAL. The genuine "collector bus
routed down the pin column" through-rake must still flag.

Twin coverage: boundary_score._wire_crosses_pin_stub AND its exemption-free
wire_hygiene._seg_crosses_stub twin (kept consistent by SR-127)."""
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Obstacle, _PIN_STUB_HALF_MM
from kicad_mcp.authoring.sch.boundary_score import _wire_crosses_pin_stub
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
    _seg_crosses_stub,
    pin_stub_segment,
)

# A right-side horizontal pin stub: tip at x=114.30, drawn back to the body edge
# at x=110.49 (3.81 mm pin), row y=104.14 — the signal_bus_crossing U1.5 geometry.
TIP = (114.30, 104.14)
BODY_X1 = 110.49                      # body edge (stub root)
STUB = Obstacle(
    uuid="U1.5", kind=Kind.PIN_STUB, name="U1.5", anchor=TIP,
    bbox=(BODY_X1 - _PIN_STUB_HALF_MM, 104.14 - _PIN_STUB_HALF_MM,
          114.30 + _PIN_STUB_HALF_MM, 104.14 + _PIN_STUB_HALF_MM),
)
# body_bbox for the wire_hygiene twin (needs the body edge to build the stub seg)
BODY_BBOX = (100.0, 90.0, BODY_X1, 120.0)
STUB_SEG = pin_stub_segment(TIP, BODY_BBOX)


def test_endpoint_touch_is_not_a_rake_boundary_score():
    # Vertical drop wire whose TOP endpoint sits on the stub row (the pin's own
    # L-corner): (111.76, 104.14) -> (111.76, 120.65). x is interior to the stub
    # span, but the crossing is at the wire's endpoint -> NOT a rake.
    a, b = (111.76, 104.14), (111.76, 120.65)
    assert _wire_crosses_pin_stub(a, b, STUB) is False


def test_endpoint_touch_is_not_a_rake_wire_hygiene():
    seg = ((111.76, 104.14), (111.76, 120.65))
    assert _seg_crosses_stub(seg, STUB_SEG, TIP) is False


def test_through_rake_still_flags_boundary_score():
    # A foreign bus running vertically THROUGH the stub row (endpoints above AND
    # below the row) at x interior to the stub band -> genuine rake, still LETHAL.
    a, b = (111.76, 100.0), (111.76, 120.65)
    assert _wire_crosses_pin_stub(a, b, STUB) is True


def test_through_rake_still_flags_wire_hygiene():
    seg = ((111.76, 100.0), (111.76, 120.65))
    assert _seg_crosses_stub(seg, STUB_SEG, TIP) is True
