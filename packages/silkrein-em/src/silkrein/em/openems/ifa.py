"""Inverted-F antenna (IFA) synthesis + FDTD tuning — issue SR-583 slice B.

Slice A built the oracle (:mod:`.farfield`): given a radiator, what does it
radiate. This is the generator: given ``{f0, substrate, board room}``, what
copper. The two are deliberately separate, because a generator that graded
itself would be unfalsifiable.

**The closed form is not the deliverable — the tune loop is.** SR-583 says it
outright: *"iterate arm length on the measured resonance rather than trusting
the closed form — the closed forms for IFAs are crude and ground-plane
dependent."* That is not pessimism. An IFA's resonance is set by the arm, the
height above the ground edge, the counterpoise size and shape, and the
proximity of everything else on the board; the textbook ``L + H = λ/4`` knows
about the first two. So :func:`ifa_dimensions_mm` deliberately returns a
**bracket** rather than a number — the shortest arm any plausible dielectric
loading could want, and the longest — and :func:`tune_ifa` finds the answer
inside it by measuring.

Reporting a bracket makes the model falsifiable in a way a point estimate is
not: a point estimate can only be "close", a bracket can be *missed*. If the
tuned arm lands outside it the ``arm_within_synthesis_bracket`` check fails,
and what that means is the synthesis model is wrong — not the antenna.

**Why the arm is not simply λ/4 in the microstrip ε_eff.** The whole point of
an IFA's keepout is that there is *no reference plane under the radiator*. The
Hammerstad ``ε_eff`` assumes one, so it over-states the loading badly — it
would size the arm for a wave that is never that slow. The real loading is a
thin dielectric slab with air on both sides, somewhere between ``ε_eff = 1``
(no loading) and ``(ε_r+1)/2`` (the fully-loaded surface-wave limit). Those two
are the bracket; nothing in between is defensible without measuring, which is
what this module does.

Geometry, in board coordinates (``+x`` right, ``+y`` up, ``+z`` out of board):

    y                       arm, length L, width W
    ^        short  +---------------------------+   y = y_gnd + H
    |          |    |         |feed
    |          +----+---------+                     keepout: NO bottom copper
    +---------------+---------+-------------------  y = y_gnd  (ground edge)
    |###############|#########|#################|
    |####  BOTTOM GROUND (the counterpoise) ####|
    |###############|#########|#################|
    +---------------+----50Ω--+-----------------+   y = 0
                        microstrip feed

The short is a via wall to the bottom ground, and the feed strip continues
below the ground edge as a real 50 Ω microstrip — which is where the port
goes. That follows the SR-668 recipe's hard-won rule: **put the port where a
reference plane still exists.** A port inside the keepout has no reference,
so it is part of the radiator rather than a transmission line, and its ``Zin``
is meaningless. ``|S11|`` magnitude is invariant to an intervening lossless
line, so resonance still reads correctly at that plane.

It is also how TI draws it: in ``RF_Antenna:Texas_SWRA117D_2.4GHz_Left`` pad 1
(feed) is F.Cu only and pad 2 (ground) is a **thru_hole** — the short is a via
to the plane, not an in-plane connection.

**Measured, FR4 ε_r 4.4 / 0.8 mm, 5 mm height, 40 × 30 mm counterpoise**
(:func:`tune_ifa` at its defaults, 310 k cells, ~2 min per solve):

* converges in **2 solves**: arm 18.87 → 22.71 mm,
* ``|S11|`` at 2.45 GHz **−5.3 → −36.3 dB**, ``Zin`` 48.6 − 0.5j Ω,
* **−10 dB bandwidth 294 MHz** (2.321–2.615 GHz), covering all of
  2.400–2.4835 GHz ISM,
* directivity **2.20 dBi**, η_rad 0.987, realized gain 2.14 dBi, front-to-back
  1.0 dB — i.e. essentially omnidirectional, which is what a board-edge IFA is
  supposed to be and the opposite of the patch control's 17.9 dB.

The quarter-wave law the tuner rides on was checked over a **deliberate arm
sweep**, not just the tuner's own two points: arms 16 / 20 / 24 / 28 mm gave
resonances 3.304 / 2.689 / 2.367 / 2.119 GHz, and ``f_res × (L+H)`` held to
**3.9 %** across a 75 % change in length. That is the physics, measured.

⚠ **The substrate is modelled lossless** (``epsilon`` only, no loss tangent),
so ``radiation_efficiency`` here is an upper bound that excludes laminate loss
— on FR4 at 2.4 GHz that is not a rounding error. See SR-593.

⚠ **This rig is a control, not a board.** Its counterpoise is a clean
rectangle with nothing else on it. A real design puts a battery, a shield can
and a hand next to the antenna, all of which detune it. The generator's answer
is a starting geometry and a tuning method, not a finished antenna.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .debye import DIELECTRIC_MODELS
from .farfield import (
    ANTENNA_BC,
    MM_TO_M,
    farfield_metrics,
    lambda0_mm,
    min_air_margin_mm,
    pattern_cut,
    port_terms_at,
)
from .workdir import manages_sim_workdir

__all__ = [
    "IFA_DIRECTIVITY_DBI_RANGE",
    "emit_ifa_board",
    "ifa_dimensions_mm",
    "match_window_ohm",
    "simulate_ifa",
    "tune_ifa",
]

# SR-1834: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (geometry -> sim -> laws -> tune). Every moved name
# is re-exported so ``ifa.X`` keeps resolving for every import site. Rebinding
# a MOVED name HERE changes nothing the moved code calls: each sibling binds
# what it uses at import, so a monkeypatch must target the module whose code
# makes the call (e.g. ``ifa_tune._arm_loop``).
# ruff: noqa: F401
from .ifa_fit import _min_buildable_arm_mm
from .ifa_geometry import (
    _ARM_EXPONENT_BOUNDS,
    _ARM_LAW_BREAK_RATIO,
    _IFA_NS,
    _MAX_ARM_STEP_FRAC,
    _MAX_TAP_STEP_FRAC,
    _MEANDER_LIMB_ETA,
    _MIN_MEANDER_GAP_MM,
    _MIN_TAP_GAP_MM,
    _MIN_USABLE_EXPONENT,
    _TAP_FRAC_BOUNDS,
    _TAP_LAW_BREAK_RATIO,
    IFA_DIRECTIVITY_DBI_RANGE,
    IFA_ETA_RAD_FLOOR,
    IFA_ETA_RAD_FLOOR_LOSSY,
    _feed_width_mm,
    _ifa_layout,
    _meander_hidden_mm,
    _reachable_taps,
    emit_ifa_board,
    ifa_dimensions_mm,
    meander_arm_mm,
    meander_effective_arm_mm,
)
from .ifa_laws import (
    _cross_on_law_break,
    _grade_tap_law,
    _joint_cost,
    _limb_bound_tap_step,
    _record_law_break_cross,
    _scaling_law,
    _tap_law,
    _tap_step,
    _usable_points,
    match_window_ohm,
)
from .ifa_sim import (
    _EPS0,
    _arm_connectivity,
    _build_ifa,
    _ifa_control_checks,
    _ifa_farfield,
    _ifa_loss_model,
    _resolved_dims,
    _substrate_material,
    _touching,
    simulate_ifa,
)
from .ifa_tune import (
    _arm_loop,
    _arm_step,
    _folded_start_mm,
    _polish_on_verdict_mesh,
    _tune_arm_and_tap,
    _tune_arm_only,
    tune_ifa,
)
