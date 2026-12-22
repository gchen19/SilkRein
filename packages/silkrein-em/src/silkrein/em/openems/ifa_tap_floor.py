"""SR-2321 — the tap-to-short floor as a bound the search respects, not a
refusal it discovers.

:func:`ifa_geometry._ifa_layout` refuses a feed tap whose copper comes within
:data:`_MIN_TAP_GAP_MM` (0.2 mm) of the shorting strip: the two are parallel
conductors of width ``w``, so the hard rule is ``feed_offset_mm = feed_frac ×
arm_mm ≥ w + 0.2 mm``. Refusing is right (below it the "antenna" is a shorted
stub nobody can fabricate). Discovering it seven solves into a tune is not —
and that is what the SR-2272 A/B measured on SR-2184's Wi-Fi 5 board (5.5 GHz,
0.6 mm trace, 50 × 30 mm): R sat at 85–120 Ω at every reachable tap, the tap
stepped toward the short to lower it, the arm shortened to keep the dip on f0,
and both moves shrink ``feed_frac × arm_mm`` until ``_ifa_layout`` raised at
arm 5.24 mm / feed_frac 0.147 (gap 0.168 mm). ``tune_ifa`` came back
``ok: False`` with no ``best`` — the −8.7 dB / 5.30 GHz board of the pass
before was gone.

Neither search bound knew where the copper runs out: ``_TAP_FRAC_BOUNDS``
(0.05, 0.85) is a fraction of the arm, blind to the trace width (0.05 keeps a
20 mm arm at 2.4 GHz off the guard and a 5 mm arm at 5.5 GHz well inside
it); ``_min_buildable_arm_mm`` is the meander limb-gap floor and 0.0 on a
straight arm. This module gives both the geometric floor, exactly as SR-836 did
for the limb gap ("the step clamps here instead"). Folds are left to SR-1094's
reachable-segment logic (``_limb_bound_tap_step``), which already owns where
a tap on a fold may sit; the floor here is the straight arm's.
"""
from __future__ import annotations

import math

from .ifa_geometry import _MIN_TAP_GAP_MM

#: Clearance kept above the hard guard, so a tap placed AT the floor never
#: lands on the guard's own rounding (``_ifa_layout`` rounds every edge to
#: 1 µm; ``feed_offset_mm`` is rounded to 0.1 µm by ``ifa_dimensions_mm``).
TAP_FLOOR_MARGIN_MM = 0.01


def tap_floor_offset_mm(trace_width_mm: float) -> float:
    """The smallest ``feed_offset_mm`` the layout builds: ``w + 0.2 mm`` plus
    the margin."""
    return float(trace_width_mm) + _MIN_TAP_GAP_MM + TAP_FLOOR_MARGIN_MM


def tap_floor_frac(arm_mm: float | None, trace_width_mm: float,
                   meander: dict | None = None) -> float:
    """Smallest ``feed_frac`` the layout builds at this arm; ``0.0`` on a fold
    (the fold's reachable segments are SR-1094's) or without an arm."""
    if meander or not arm_mm or arm_mm <= 0.0:
        return 0.0
    return min(tap_floor_offset_mm(trace_width_mm) / float(arm_mm), 1.0)


def arm_floor_mm(feed_frac: float | None, trace_width_mm: float,
                 meander: dict | None = None) -> float:
    """Shortest arm the CURRENT tap can still be built at: the arm step's
    counterpart of :func:`tap_floor_frac`. ``0.0`` on a fold or without a
    tap."""
    if meander or not feed_frac or feed_frac <= 0.0:
        return 0.0
    return tap_floor_offset_mm(trace_width_mm) / float(feed_frac)


def floor_levers(trace_width_mm: float) -> str:
    """What moves the floor, for the step record and the stop reason. The
    tap cannot fix R here; the geometry can."""
    return (f"the floor is (trace_width_mm {trace_width_mm:g} + "
            f"{_MIN_TAP_GAP_MM:g} mm gap) / arm — a NARROWER trace lowers it, "
            f"more height_mm or a larger counterpoise changes the R the tap "
            f"has to reach, and R above the window at the floor is a "
            f"property of this radiator, not of the feed")


def arm_floor_why(feed_frac: float, trace_width_mm: float) -> str:
    return (f"below it the feed tap at feed_frac={feed_frac:g} sits under "
            f"{_MIN_TAP_GAP_MM:g} mm from the short with a {trace_width_mm:g} mm "
            f"trace")


def apply_tap_floor(step: dict, *, feed_frac: float, arm_mm: float,
                    height_mm: float, trace_width_mm: float,
                    meander: dict | None) -> dict:
    """Bound a tap step at the floor, the way :func:`_limb_bound_tap_step`
    bounds it at a segment edge.

    Three outcomes: the step stays above the floor and passes through; the
    step wants below it and the tap has room — **clamped to the floor**
    (``floor_clamped``), ``r_predicted_ohm`` re-evaluated there so the
    in-flight law grading judges the move taken; the tap is already at the
    floor and wants lower — ``next_feed_frac`` becomes ``None`` with the
    reason, which ends the search with ``best`` kept. A refused step
    (``next_feed_frac is None``) and a fold pass through untouched.
    """
    nxt = step.get("next_feed_frac")
    floor = tap_floor_frac(arm_mm, trace_width_mm, meander)
    if nxt is None or floor <= 0.0 or nxt >= floor - 1e-9:
        return step
    offset = tap_floor_offset_mm(trace_width_mm)
    if feed_frac <= floor + 1e-3:
        return {**step, "next_feed_frac": None, "floor_clamped": True,
                "tap_floor_frac": round(floor, 5),
                "detail": (step["detail"] +
                           f" — AT THE TAP FLOOR: feed_frac "
                           f"{feed_frac:.4g} already puts the tap "
                           f"{offset:.2f} mm from the short at arm "
                           f"{arm_mm:.2f} mm, the least the layout builds, "
                           f"and the law wants {nxt:.4g}; stopping with the "
                           f"best solve kept — {floor_levers(trace_width_mm)}")}
    r_ref = step.get("r_ref_ohm")
    r_pred = None
    if r_ref:
        total = float(arm_mm) + float(height_mm)
        r_pred = round(r_ref * math.sin(
            0.5 * math.pi * (floor * arm_mm) / total) ** 2, 2)
    return {**step, "next_feed_frac": round(floor, 5), "floor_clamped": True,
            "tap_floor_frac": round(floor, 5), "r_predicted_ohm": r_pred,
            "detail": (step["detail"] +
                       f" — CLAMPED AT THE TAP FLOOR: the wanted "
                       f"{nxt:.4g} would put the tap under "
                       f"{_MIN_TAP_GAP_MM:g} mm from the short at arm "
                       f"{arm_mm:.2f} mm; clamped to {floor:.4g} "
                       f"({offset:.2f} mm from the short) — "
                       f"{floor_levers(trace_width_mm)}")}
