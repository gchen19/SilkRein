"""Role-driven placement zones.

Each entry in :data:`ROLE_ZONES` maps a role string to a normalised
``(x_lo, x_hi, y_lo, y_hi)`` rectangle within a sheet's usable area —
expressed as fractions of ``(sheet_width, sheet_height)``. The placer
seeds roled parts at the centre of their zone and adds a soft pull
during force-directed relaxation; at the end of every FR iteration the
zone bounds are also a *hard* clamp so the role grammar can't be
overrun by attractive forces from neighbouring parts.

Zones intentionally overlap (e.g. decoupling caps share Y with their
MCU/regulator consumers, sensors share Y with the MCU). Force-directed
within zones lets them settle around each other.

Roles not in :data:`ROLE_ZONES` (decoupling, filter, passive, digital,
analog) fall back to pure force-directed placement — they cluster near
their attractors via the net graph.
"""
from __future__ import annotations

from typing import Optional

# K14: lane-based X zones — narrow vertical bands per role so parts
# spread across the full page width instead of stacking centre-right.
# Mirrors the human single-sheet convention of left-to-right power-
# flow direction:
#   connector (input I/O) → power_in → power_mgmt → mcu → sensor → indicator (output)
#
# Each lane is ~15-25% of page width; adjacent lanes overlap slightly
# so attractive forces can still pull related parts toward each other
# when net topology suggests proximity. Y zones unchanged from the
# initial 4c-1c definition (top-to-bottom power-flow within a lane).
ROLE_ZONES: dict[str, tuple[float, float, float, float]] = {
    "connector":    (0.00, 0.12, 0.20, 0.80),  # leftmost lane (input I/O)
    "power_in":     (0.10, 0.30, 0.00, 0.30),  # left, top — between connector and regulator
    "power_mgmt":   (0.20, 0.45, 0.30, 0.65),  # left-of-centre, mid-vertical
    "mcu":          (0.40, 0.65, 0.30, 0.70),  # centre stage
    "sensor":       (0.60, 0.85, 0.30, 0.70),  # right-of-centre
    "indicator":    (0.85, 0.98, 0.30, 0.95),  # rightmost lane (output)
    "protection":   (0.10, 0.30, 0.30, 0.65),  # near power_in
    "test_pad":     (0.10, 0.85, 0.85, 1.00),  # bottom strip, full-ish width
}


def role_zone_center(
    role: str,
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
) -> Optional[tuple[float, float]]:
    """World-coord centre of the role's zone, or ``None`` if role has no zone."""
    zone = ROLE_ZONES.get(role)
    if zone is None:
        return None
    x_lo, x_hi, y_lo, y_hi = zone
    cx = sheet_origin[0] + sheet_size[0] * (x_lo + x_hi) / 2.0
    cy = sheet_origin[1] + sheet_size[1] * (y_lo + y_hi) / 2.0
    return (cx, cy)


def role_zone_bounds(
    role: str,
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
) -> Optional[tuple[float, float, float, float]]:
    """World-coord ``(x_lo, y_lo, x_hi, y_hi)`` of the role's zone, or ``None``."""
    zone = ROLE_ZONES.get(role)
    if zone is None:
        return None
    x_lo, x_hi, y_lo, y_hi = zone
    return (
        sheet_origin[0] + sheet_size[0] * x_lo,
        sheet_origin[1] + sheet_size[1] * y_lo,
        sheet_origin[0] + sheet_size[0] * x_hi,
        sheet_origin[1] + sheet_size[1] * y_hi,
    )
