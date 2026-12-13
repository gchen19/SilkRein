"""SR-2104 — the two places that CREATED zero-length wires no longer do.

SR-2077 (PR SR-2100) stopped the shipped file from writing a wire whose two ends
print identically, but only in the ship frame (``collapse_point_wires``). The
sources were left, so every in-pipeline scoring frame still wrote and scored
nine of them (6 fixtures). Measured sources:

1. ``_slide_clear_anchor``'s ``k = 0`` step returned ``_snap(pin)``, one ULP off
   an on-grid raw pin, so ``place_port_labels``' ``anchor != boundary`` held and a
   one-ULP stub was appended (8 wires).
2. ``_repair_floating_pins``' route had two consecutive vertices one ULP apart
   (opamp_summing NINV, 1 wire).

The wires are read through the S-expr parser, in a SCORING frame (plain
``serialize`` with ``SERIALIZE_KW``, no ``collapse_point_wires``).
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch_gd.layer1_geometry.port_label import _slide_clear_anchor
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

# The fixtures whose scoring frame carried one on main at 05020523 (count).
_CARRIERS = {
    "ams1117": 1, "led_bank4": 2, "lt8640s": 2, "mcu_dec_bank": 2,
    "mosfet_high_side_switch": 1, "opamp_summing": 1,
}

# The ams1117 VOUT pin tip as the pipeline carries it: on-grid, float noise.
_PIN = (132.07999999999998, 99.05999999999999)


def _w(p) -> tuple[str, str]:
    return (f"{float(p[0]):.4f}", f"{float(p[1]):.4f}")


def _point_wires(text: str) -> list:
    out = []
    for wire in sexpr.find_all(sexpr.loads(text), "wire"):
        pts = [_w((q[1], q[2])) for q in sexpr.find_all(wire, "xy")]
        assert len(pts) >= 2
        if len(set(pts)) == 1:
            out.append(pts[0])
    return out


def test_k0_slide_keeps_the_pin_exactly():
    """k = 0 means "stay at the pin": the anchor must BE the pin, or the caller's
    ``anchor != boundary`` draws a stub that prints as a point."""
    anchor = _slide_clear_anchor(_PIN, (1.0, 0.0), "VOUT", 0, "left", [], None)
    assert anchor == _PIN, f"k=0 anchor {anchor!r} is not the pin {_PIN!r}"


def test_k0_slide_still_snaps_an_off_grid_start():
    """The keep-the-pin rule only fires when the snap does not move the WRITTEN
    point: an off-grid start still snaps (a real, printable stub)."""
    start = (132.5, 99.06)
    anchor = _slide_clear_anchor(start, (1.0, 0.0), "VOUT", 0, "left", [], None)
    assert anchor is not None and _w(anchor) != _w(start)


def test_repair_polyline_drops_a_written_twin_vertex():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import (
        _drop_written_duplicate_vertices as drop,
    )
    m, tgt = (100.33, 50.8), (110.49, 60.96)
    mid = (110.49, 50.8)
    # interior twin of the END: the exact end is kept, the interior twin dropped
    assert drop([m, mid, (110.49000000000001, 60.96), tgt]) == [m, mid, tgt]
    # twin of the START: the exact start is kept
    assert drop([m, (100.33000000000001, 50.8), mid, tgt]) == [m, mid, tgt]
    # nothing to drop: unchanged, and a one-written-unit step is a real segment
    assert drop([m, mid, tgt]) == [m, mid, tgt]
    assert drop([m, (100.3301, 50.8)]) == [m, (100.3301, 50.8)]


@pytest.mark.parametrize("fx", sorted(_CARRIERS))
def test_scoring_frame_carries_no_point_wire(fx):
    """The frames the pipeline SCORES (no ship-frame rung) carry none either."""
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    res = cached_run_once(gh.load_spec(fx), combo)
    text = serialize(res.geometry, res.parts, res.catalog, **gh.SERIALIZE_KW)
    assert len(sexpr.find_all(sexpr.loads(text), "wire")) > 3
    assert _point_wires(text) == [], (
        f"{fx}: scoring frame still writes {len(_point_wires(text))} zero-length "
        f"wire(s) (main carried {_CARRIERS[fx]})")
