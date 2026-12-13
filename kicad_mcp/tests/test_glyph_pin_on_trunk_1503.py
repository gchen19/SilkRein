"""SR-1503 — a power glyph's PIN must never land on the INTERIOR of a drawn wire.

bus_with_third_consumer with `label_outward_justify`: the VCC glyph shipped at
`(97.79, 109.22)`, strictly inside its own trunk `95.25 → 100.33` at the same
y — the wire ran THROUGH the glyph's pin instead of terminating at it. The
exemption-free detector the selection guard reads (`detect_wire_hygiene`)
counts that as `wire_over_foreign_pin`, and that single graze was what declined
an otherwise strictly-better rescue rung (SR-1274).

Traced (PowerSym.__setattr__ trap): the PLACER put the glyph on a clear L-stub
at `(99.06, 114.3)`; it was the serializer's `_relocate_pierced_glyphs` that
moved it straight onto the trunk — its score gate reads the production scorer,
which exempts a same-net graze, so the pin-on-wire was invisible to it. That
pass now refuses a candidate whose pin tip is on a segment interior, judged
with the detector's own test (`pin_on_segment_interior`: `_PIN_NEAR_MM`,
endpoints exempt).

Measured and NOT shipped: the same refusal in `_place_power_keepout` moves 7
corpus fixtures at their recorded combos (signal_chain_3block +1 soft
annotation stack, max38641 +1 cosmetic, a routing loop on this very fixture)
for no gain on the target — the relocate-pass refusal alone is sufficient and
byte-identical everywhere else.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
    emitted_segments,
    pin_on_segment_interior,
)
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

_H = ((0.0, 0.0), (5.08, 0.0))     # a horizontal wire


def test_interior_is_refused_and_endpoints_are_exempt():
    assert pin_on_segment_interior((2.54, 0.0), [_H])          # mid-span
    assert pin_on_segment_interior((2.54, 0.15), [_H])         # within _PIN_NEAR_MM
    assert not pin_on_segment_interior((0.0, 0.0), [_H])       # an endpoint: attaches
    assert not pin_on_segment_interior((5.08, 0.0), [_H])
    assert not pin_on_segment_interior((2.54, 1.27), [_H])     # a grid step away
    assert not pin_on_segment_interior((7.62, 0.0), [_H])      # beyond the span


@pytest.mark.parametrize("extra", [{}, {"label_outward_justify": True}])
def test_bus_with_third_consumer_ships_no_glyph_pin_on_a_wire_interior(extra):
    """The fixture that carried the defect, at its recorded combo with and
    without the lever that exposed it. Judged on the same geometry surface the
    detector reads (wires + every glyph's stub), one emit each."""
    fx = "bus_with_third_consumer"
    combo = dict(json.loads(golden._combo_path(fx).read_text())["combo"], **extra)
    res = cached_run_once(golden.load_spec(fx), combo)
    segs = [(a, b) for a, b, _net in emitted_segments(res.geometry)]
    offenders = []
    for ps in res.geometry.power_symbols:
        pin = ps.sym_at if ps.sym_at is not None else ps.at
        own = (set(zip(ps.stub, ps.stub[1:], strict=False))
               | set(zip(ps.flag_stub, ps.flag_stub[1:], strict=False)))
        others = [s for s in segs if s not in own]
        if pin_on_segment_interior(pin, others):
            offenders.append((ps.net, pin))
    assert not offenders, (
        f"{fx} {sorted(combo)}: glyph pin(s) on a wire interior — {offenders} "
        f"(SR-1503: the wire runs THROUGH the pin instead of ending at it)")
