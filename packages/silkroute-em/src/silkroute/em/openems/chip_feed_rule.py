"""The chip-antenna rig's feed-width RULE: a frozen formula, not a line model.

The surrogate rig (``2270-v1``) draws its GCPW feed at "the 50 Ω width for the
0.3 mm slot", and every calibration record was fitted on the rig drawn that
way (1.0741 mm on the 2450AT18 EVB stack). That width came from the
conformal-mapping closed form the impedance readers used until SR-3331, which is
-16..+30 % in Z0 from a 2-D field solve of the same cross-section. The readers
moved to the solve (:func:`silkroute.core.analysis.coplanar_mask.coplanar_bare`);
the rig cannot move with them without re-fitting its records, so the formula
is kept here, verbatim, as what it now is — the rule that sizes the recorded
rig. It is not exactly 50 Ω: on the solve the 1.0741 mm line reads 51.8 Ω at
its 0.3 mm slot on the EVB stack (the 50 Ω width there is 1.170 mm), and
``feed_z0_model_ohm`` in the layout reads the drawn line on the solve.
Re-deriving the rig on the corrected width is SR-3344.

Do not use this for anything else.
"""
from __future__ import annotations

import math

from silkroute.core.analysis.tline import _ellipk


def _ratio(k: float) -> float:
    return _ellipk(k) / _ellipk(math.sqrt(max(0.0, 1.0 - k * k)))


def _closed_form_z0(width_mm: float, gap_mm: float, height_mm: float,
                    thickness_mm: float, eps_r: float) -> float:
    """The pre-SR-3331 ``coplanar_z0``: Ghione's conductor-backed CPW with the
    strip-widening thickness correction (Simons §3.5)."""
    w, s = width_mm, gap_mm
    if thickness_mm > 0.0:
        delta = 1.25 * thickness_mm / math.pi * (
            1.0 + math.log(4.0 * math.pi * width_mm / thickness_mm))
        w, s = width_mm + delta, max(gap_mm - delta, 1e-4)
    k1 = w / (w + 2.0 * s)
    k3 = (math.tanh(math.pi * w / (4.0 * height_mm))
          / math.tanh(math.pi * (w + 2.0 * s) / (4.0 * height_mm)))
    q = _ratio(k3) / _ratio(k1)
    eps_eff = (1.0 + eps_r * q) / (1.0 + q)
    if thickness_mm > 0.0:
        r = _ratio(k1)
        eps_eff -= (0.7 * (eps_eff - 1.0) * (thickness_mm / s)) / (
            r + 0.7 * thickness_mm / s)
    return (60.0 * math.pi / math.sqrt(eps_eff)) / (_ratio(k1) + _ratio(k3))


def rig_rule_gcpw_width(target_ohm: float, gap_mm: float, height_mm: float,
                        thickness_mm: float, eps_r: float) -> float:
    """The width (mm) the rig rule draws for ``target_ohm`` at ``gap_mm``: the
    pre-SR-3331 ``solve_coplanar_width_for_z0``, bisection and bracket included."""
    lo, hi = 0.02, 20.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _closed_form_z0(mid, gap_mm, height_mm, thickness_mm, eps_r) > target_ohm:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)
