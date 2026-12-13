"""Closed-form microstrip conductor loss α_c (SR-1762) — pure math, no openEMS.

The Phase 7c D1 reference was ``α_c = 1.5·Rs/(Z0·w)``: the parallel-plate
result ``Rs/(Z0·w)`` (which *already* counts both the strip and the ground
plane, since a parallel-plate line of width w has series resistance 2·Rs/w)
with a further ×1.5 labelled "trace + ground plane". For the shipped 50 Ω
coupon (w 0.33 mm, h 0.2 mm, w/h 1.65) that is **3.3× the textbook value**:
6.51 dB/m at 1 GHz where Wheeler's incremental-inductance rule gives 1.95 and
the Pucel/Gupta closed form 1.83. The parallel-plate picture confines the
current to a width w on both conductors; a real microstrip spreads it — the
ground current over ~w + 2h, the strip current over both faces and the edges —
so it over-states the loss by the whole fringing factor, and the ×1.5 then
counts the ground a second time. That was the "4× gap" of SR-1762: the reference,
not the solver.

This module replaces it with **Wheeler's incremental-inductance rule** applied
to the Hammerstad–Jensen air-line impedance (with its finite-thickness width
correction) — the derivation Pucel, Massé & Hartwig used, evaluated
numerically so that the loss splits cleanly into the **strip** and **ground**
shares:

    R' = (Rs/η0)·∂Z0_air/∂n        α_c = R'/(2·Z0)

where ∂/∂n recedes every conducting wall into the metal by dn: the strip loses
dn on each side (w − 2dn) and on top and bottom (t − 2dn), its underside moves
away from the ground (h + dn), and the ground surface recedes (h + dn). The
ground share is the last term alone. For the coupon the strip carries 76 % of
the loss — which matters because ``simulate_microstrip`` models the ground as
the PEC z-min boundary, so its lossy-copper run can only ever see the strip
share.

Valid for t ≫ skin depth (35 µm Cu vs δ = 2.1 µm at 1 GHz) and smooth copper
(no roughness factor). Cross-checked against the Pucel/Gupta closed form in
``tests/test_openems_1762_conductor_loss.py`` (agrees within ~7 %).
"""
from __future__ import annotations

import math

_MU0 = 1.2566370614359173e-6   # H/m
_C0 = 299792458.0              # m/s
_ETA0 = _MU0 * _C0             # Ω, free-space wave impedance

NP_TO_DB = 20.0 / math.log(10.0)

_NEED_THICKNESS = "conductor loss needs a finite copper thickness t_m > 0"

#: What the openEMS 2-D conducting-sheet conductor does and does not validate
#: (SR-1762). Carried on every lossy-copper ``simulate_microstrip`` result as
#: ``loss_model["conductor_caveat"]``.
SHEET_LOSS_CAVEAT = (
    "conductor = openEMS 2-D ConductingSheet (zero-thickness surface-impedance "
    "strip). On the 40 mm 50-ohm coupon at the default lambda/50 mesh (~70 um "
    "cells across a 0.33 mm trace, 50 um in z) its strip loss reads ~1.13x the "
    "Wheeler/Hammerstad-Jensen strip share, but it is NOT mesh-converged: a "
    "zero-thickness strip's edge current is singular. Refining y across the "
    "trace alone raised it to 1.7x (1.8x at 10 GHz); refining z alone lowered "
    "it ~10 %; refining both together grows it ~4 % per halving. Here the "
    "ground is the PEC boundary, so ground-plane loss (~24 % of the physical "
    "total) is not modelled — compare with analytic_alpha_db_per_m, which is "
    "the strip share only."
)

#: The same sheet on the ``export_to_csxcad`` path (SR-1613): every copper layer
#: is a lossy sheet, so strip AND ground carry loss, but the magnitude is read
#: through lumped ports on the export mesh. Carried on every ``simulate_ports``
#: / ``simulate_ifa`` result whose sheets the engine actually applied, as
#: ``loss_model["conductor_caveat"]``.
EXPORT_SHEET_LOSS_CAVEAT = (
    "conductor = openEMS 2-D ConductingSheet on every copper layer (strip and "
    "ground both lossy; vias PEC by policy). On the 40 mm 50-ohm coupon "
    "this export path (lumped ports, export mesh) read 0.70 / 0.88 / 0.73 / "
    "0.61x the Wheeler/Hammerstad-Jensen strip+ground loss at 1 / 2 / 5 / 10 "
    "GHz, while the simulate_microstrip rig with a lossy ground read ~1.0x "
    " - so conductor loss here may be UNDER-stated ~1.1-1.6x (cause not "
    "isolated). The sheet is also not mesh-converged (singular edge current; "
    "~4 % more loss per joint y/z halving on the coupon), and its behaviour at "
    "gate-scale meshes is unmeasured."
)


def surface_resistance(f_hz: float, sigma: float) -> float:
    """Skin-effect surface resistance ``Rs = sqrt(π·f·µ0/σ)`` (Ω/sq)."""
    return math.sqrt(math.pi * f_hz * _MU0 / sigma)


def hj_z0_air(w_m: float, h_m: float, t_m: float) -> float:
    """Hammerstad–Jensen microstrip impedance with air dielectric (Ω), including
    the finite-thickness effective-width correction. Any consistent length unit."""
    u = w_m / h_m
    tn = t_m / h_m
    if tn > 0.0:
        coth = 1.0 / math.tanh(math.sqrt(6.517 * u))
        u += tn / math.pi * math.log(1.0 + 4.0 * math.e / (tn * coth * coth))
    fu = 6.0 + (2.0 * math.pi - 6.0) * math.exp(-((30.666 / u) ** 0.7528))
    return _ETA0 / (2.0 * math.pi) * math.log(fu / u + math.sqrt(1.0 + (2.0 / u) ** 2))


def wheeler_alpha_c_np(
    f_hz: float, *, z0: float, w_m: float, h_m: float, t_m: float, sigma: float,
) -> tuple[float, float]:
    """Conductor attenuation (Np/m) split as ``(strip, ground)``.

    Wheeler's incremental-inductance rule on :func:`hj_z0_air`; ``z0`` is the
    line's characteristic impedance in its dielectric. See the module docstring.

    ``t_m`` must be > 0: the strip's edge term ∂Z0_air/∂t diverges as ln(1/t),
    the closed-form face of the edge singularity of a zero-thickness strip
    (whose current density goes as 1/√distance, so ∫J² is log-divergent). The
    same singularity is why a 2-D conducting-sheet strip in FDTD has no
    mesh-converged loss — see :data:`SHEET_LOSS_CAVEAT`.
    """
    if t_m <= 0.0:
        raise ValueError(_NEED_THICKNESS)
    d = 1e-4 * min(w_m, h_m, t_m)

    def dz(dw: float, dh: float, dt: float) -> float:
        return (hj_z0_air(w_m + dw * d, h_m + dh * d, t_m + dt * d)
                - hj_z0_air(w_m - dw * d, h_m - dh * d, t_m - dt * d)) / (2.0 * d)

    dz_strip = dz(-2.0, 1.0, -2.0)   # sides, top+bottom faces, underside lifts
    dz_ground = dz(0.0, 1.0, 0.0)    # ground surface recedes
    k = surface_resistance(f_hz, sigma) / (2.0 * _ETA0 * z0)
    return k * dz_strip, k * dz_ground
