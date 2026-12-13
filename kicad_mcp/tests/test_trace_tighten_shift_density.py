"""Phase 4d-trace-tighten-5 — density-aware shift direction tests.

Verifies ``shift_parallel_overlaps`` picks the orthogonal sign
whose resulting bucket has lower segment density. The shift
mechanic (Z-shape, iteration cap) is unchanged — only the sign.

See ``design/phase_4d_trace_tighten_strategy.md`` § 4d-trace-tighten-5.
"""
from __future__ import annotations

import re
import warnings
from pathlib import Path


from kicad_mcp.authoring.trace_solver import (
    PARALLEL_SHIFT_MM,
    PARALLEL_SHIFT_TOLERANCE_MM,
    WireSegment,
    shift_parallel_overlaps,
)


def _h(net: str, x0: float, x1: float, y: float) -> WireSegment:
    return WireSegment(a=(x0, y), b=(x1, y), net_name=net)


def _moved_body(out: list[WireSegment], net: str) -> WireSegment:
    """Return the horizontal-body segment for ``net`` (post-shift)."""
    return next(
        s for s in out
        if s.net_name == net
        and abs(s.a[0] - s.b[0]) > PARALLEL_SHIFT_TOLERANCE_MM
        and abs(s.a[1] - s.b[1]) < PARALLEL_SHIFT_TOLERANCE_MM
    )


# ----------------------------------------------------------------
# Synthetic canaries — clear-side sign picking
# ----------------------------------------------------------------


def test_shift_picks_clear_side():
    """+Y side has 2 busy buses, -Y is clear: loser shifts -Y."""
    a = _h("A", 0.0, 30.0, 0.0)
    b = _h("B", 5.0, 15.0, 0.0)
    bus1 = _h("bus1", -50.0, 50.0, PARALLEL_SHIFT_MM)
    bus2 = _h("bus2", -50.0, 50.0, 2.0 * PARALLEL_SHIFT_MM)
    out = shift_parallel_overlaps([a, b, bus1, bus2])
    assert _moved_body(out, "B").a[1] < 0


def test_shift_picks_clear_side_inverse():
    """Mirrored fixture: busy side is -Y → loser shifts +Y."""
    a = _h("A", 0.0, 30.0, 0.0)
    b = _h("B", 5.0, 15.0, 0.0)
    bus1 = _h("bus1", -50.0, 50.0, -PARALLEL_SHIFT_MM)
    bus2 = _h("bus2", -50.0, 50.0, -2.0 * PARALLEL_SHIFT_MM)
    out = shift_parallel_overlaps([a, b, bus1, bus2])
    assert _moved_body(out, "B").a[1] > 0


def test_shift_tiebreak_positive_on_uniform_density():
    """Equal density both signs → tie-break +1 (preserves prior
    behavior on isolated 2-segment overlaps + uniform fixtures)."""
    a = _h("A", 0.0, 30.0, 0.0)
    b = _h("B", 5.0, 15.0, 0.0)
    out = shift_parallel_overlaps([a, b])
    assert _moved_body(out, "B").a[1] > 0


def test_deterministic_output():
    """Same input → same output. Catches dict-iteration leakage."""
    segs = [
        _h("A", 0.0, 30.0, 0.0),
        _h("B", 5.0, 15.0, 0.0),
        _h("bus1", -50.0, 50.0, PARALLEL_SHIFT_MM),
        _h("bus2", -50.0, 50.0, 2.0 * PARALLEL_SHIFT_MM),
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out1 = shift_parallel_overlaps(segs)
        out2 = shift_parallel_overlaps(segs)
    assert out1 == out2


# ----------------------------------------------------------------
# Solar_charger benchmark — stub-on-bus crossings drop
# ----------------------------------------------------------------


SOLAR_CHARGER_DIR = (
    Path(__file__).parent.parent.parent / "solar_charger"
)
SOLAR_CHARGER_SHEETS = {
    "mcu_touch_display":
        SOLAR_CHARGER_DIR / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd":
        SOLAR_CHARGER_DIR / "charger_and_usb_pd.kicad_sch",
}

_WIRE_RE = re.compile(
    r"\(wire\s*\(pts\s*"
    r"\(xy\s+(-?[\d.]+)\s+(-?[\d.]+)\s*\)\s*"
    r"\(xy\s+(-?[\d.]+)\s+(-?[\d.]+)\s*\)\s*\)",
    re.DOTALL,
)


