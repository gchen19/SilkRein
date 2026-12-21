"""Transmission-line formulas and the board-stackup reader.

Microstrip / stripline impedance, grounded coplanar, edge-coupled differential
pairs and crosstalk coupling, the width / height back-solves, and the
``(stackup)`` reader they run on (:class:`StackLayer`, :func:`parse_stackup`,
:func:`layer_geometry`). Pure math over a stackup: nothing here reads a routed
board or a solver.

The impedance figures come from :mod:`.line_models` (SR-3037) — the same models
``board.impedance_solve: "width"`` solves with, so a reader and a solver never
disagree about one trace. The IPC-2141A forms that used to be here read 6-11 %
low on thin prepreg (microstrip) and assumed a centred trace (stripline,
+25..+170 % on the catalog inner layers). The IPC-2141A *coupling* fits below
(crosstalk spacing) are unchanged.

Split out of :mod:`kicad_mcp.analysis.impedance` (SR-3087) so the board spec can
resolve a controlled-impedance stackup without importing the board analysis
above it. :mod:`~kicad_mcp.analysis.impedance` re-exports every name, so
existing imports keep working.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .. import sexpr
from . import coplanar_mask, line_models
from .line_models import OutsideModelRange  # re-exported

# Speed of light in mm/ps — propagation delay = √εeff / c.
_C_MM_PER_PS = 0.299792458



# --- single-ended models (:mod:`.line_models`) ------------------------------


def microstrip_z0(width_mm: float, height_mm: float,
                  thickness_mm: float, eps_r: float) -> float:
    """Surface-microstrip characteristic impedance (Ω), Hammerstad-Jensen with
    its finite-thickness correction (within 1.5 % of a 2-D solver over
    0.03 ≤ w/h ≤ 40). Bare copper: solder mask is not modelled."""
    return line_models.microstrip_z0_hj(width_mm, height_mm, thickness_mm, eps_r)


def stripline_z0(width_mm: float, sep_mm: float,
                 thickness_mm: float, eps_r: float) -> float:
    """CENTRED-stripline characteristic impedance (Ω); ``sep_mm`` is the
    plane-to-plane separation ``b``, copper included.

    A real inner layer is rarely centred — resolve it with
    :func:`layer_geometry` and read it with :func:`_z0_for`, which uses the
    trace's own offset. This form is for a cavity that IS symmetric (the height
    back-solve builds one)."""
    h = 0.5 * (sep_mm - thickness_mm)
    return line_models.offset_stripline(width_mm, h, h, thickness_mm, eps_r, eps_r)[0]


# --- grounded coplanar waveguide (SR-497, SR-3331) ------------------------------
#
# CPWG — a strip with coplanar ground either side AND a ground plane below
# (a.k.a. conductor-backed CPW / GCPW). It is the standard way to get 50 Ω on a
# 2-layer board: plain microstrip needs 2.8 mm of width for 50 Ω on 1.6 mm FR4,
# which is unusable next to a fine-pitch pad, whereas CPWG hits 50 Ω at a sane
# width on the same stackup by letting the coplanar gap carry the field.
#
# The figure is a 2-D boundary-element solve of the bare cross-section, copper
# of real thickness included (:func:`.coplanar_mask.coplanar_bare`): within
# 2.5 % of a 2-D finite-difference solver in Z0 and in eps_eff over
# :data:`.coplanar_mask.BARE_LIMITS`, 1.3 % on the catalog outer layers. Until
# SR-3331 it was the conformal-mapping closed form (Ghione / Simons §3) with a
# strip-widening thickness correction, described here as exact; MEASURED
# against the same solver on the catalog outer layers with 1 oz copper it read
# Z0 -16..+30 % and eps_eff -70..+11 % (the correction closes a fab-floor slot
# beside a wide trace, and its eps_eff term is 10-50 % low at t/s 0.2-0.4).
# Outside the limits the functions below raise :class:`OutsideModelRange`, as
# the microstrip and stripline models do: copper of no thickness, or a slot of
# 100 h, has no figure here.


def _agm(a: float, b: float) -> float:
    """Arithmetic-geometric mean — converges quadratically."""
    for _ in range(60):
        if abs(a - b) <= 1e-16 * abs(a):
            break
        a, b = 0.5 * (a + b), math.sqrt(a * b)
    return 0.5 * (a + b)


def _ellipk(k: float) -> float:
    """Complete elliptic integral of the first kind ``K(k)``, modulus ``k``.

    ``K(k) = π / (2·AGM(1, √(1−k²)))`` — exact to machine precision in a
    handful of iterations. No model here reads it since SR-3331; the exact Cohn
    stripline and the ungrounded-CPW limit the tests hold the solvers to do.
    """
    kp = math.sqrt(max(0.0, 1.0 - k * k))
    return math.pi / (2.0 * _agm(1.0, kp))


def _coplanar_bare(width_mm: float, gap_mm: float, height_mm: float,
                   thickness_mm: float, eps_r: float) -> tuple[float, float]:
    """``(Z0, εeff)`` of the bare coplanar solve, refused outside its range."""
    bad = coplanar_mask.bare_out_of_range(width_mm, gap_mm, height_mm, thickness_mm, eps_r)
    if bad:
        raise OutsideModelRange(coplanar_mask.COPLANAR_MODEL, bad)
    return coplanar_mask.coplanar_bare(width_mm, gap_mm, height_mm, thickness_mm, eps_r)


def coplanar_eps_eff(width_mm: float, gap_mm: float, height_mm: float,
                     eps_r: float, thickness_mm: float) -> float:
    """Effective permittivity of a bare grounded coplanar waveguide
    (1 < εeff < εr), from the solve that gives :func:`coplanar_z0`. Sets the
    propagation delay — feed it to :func:`propagation_delay_ps_per_mm` exactly
    like the microstrip value. Raises :class:`OutsideModelRange` outside
    :data:`.coplanar_mask.BARE_LIMITS`."""
    return _coplanar_bare(width_mm, gap_mm, height_mm, thickness_mm, eps_r)[1]


def coplanar_z0(width_mm: float, gap_mm: float, height_mm: float,
                thickness_mm: float, eps_r: float) -> float:
    """Grounded-coplanar-waveguide characteristic impedance (Ω), bare copper.

    ``gap_mm`` is the slot **each side** of the strip, ``height_mm`` the
    dielectric to the backing plane. A 2-D boundary-element solve of the
    cross-section with copper of ``thickness_mm``
    (:func:`.coplanar_mask.coplanar_bare`): within 2.5 % of a 2-D
    finite-difference solver over :data:`.coplanar_mask.BARE_LIMITS` (1.3 % on
    the catalog outer layers). Raises :class:`OutsideModelRange` outside them.

    **Validity.** Quasi-static, so below roughly a few GHz on FR4 where
    dispersion is negligible; the coplanar grounds must be stitched to the
    backing plane (unstitched, the structure supports a parasitic
    parallel-plate mode this model does not describe).

    As the slot widens the figure tends to the microstrip's (the copper beside
    the trace stops mattering): on 1.51 mm FR4, w = 1 mm, 1 oz it reads within
    1 % of :func:`microstrip_z0` from a 6 mm slot. The limits end at
    ``s/h = 100``; a slot that wide is a microstrip — read it as one.

    Argument order matches :func:`microstrip_z0` (width, then the separation
    terms, then copper thickness, then ``εr``) with ``gap_mm`` inserted after
    the width, since it is the second geometric degree of freedom.
    """
    return _coplanar_bare(width_mm, gap_mm, height_mm, thickness_mm, eps_r)[0]


def solve_coplanar_width_for_z0(target_ohm: float, gap_mm: float,
                                height_mm: float, thickness_mm: float,
                                eps_r: float) -> float:
    """Strip width (mm) that hits ``target_ohm`` for a FIXED coplanar gap (Z0
    falls with the width). Raises :class:`OutsideModelRange` when no width
    inside :data:`.coplanar_mask.BARE_LIMITS` gives it — it used to return the
    end of a 0.02-20 mm bracket, a width that was not the target's."""
    width = coplanar_mask.solve_bare_width(target_ohm, gap_mm, height_mm, thickness_mm,
                                           eps_r)
    if width is None:
        reason = (f"no trace width inside the model's range reads {target_ohm:g} ohm "
                  f"beside a {gap_mm:g} mm slot on {height_mm:g} mm of eps_r {eps_r:g}")
        raise OutsideModelRange(coplanar_mask.COPLANAR_MODEL, [reason])
    return width


def solve_coplanar_gap_for_z0(target_ohm: float, width_mm: float,
                              height_mm: float, thickness_mm: float,
                              eps_r: float) -> float:
    """Coplanar gap (mm) that hits ``target_ohm`` for a FIXED strip width.

    Z0 rises monotonically with the gap (pulling the coplanar grounds away
    reduces the strip's capacitance to them). This is usually the knob you
    actually want: the width is set by the pad pitch you are launching from,
    and the gap is free. Raises :class:`OutsideModelRange` when no slot inside
    :data:`.coplanar_mask.BARE_LIMITS` gives the target.
    """
    gap = coplanar_mask.solve_bare_gap(target_ohm, width_mm, height_mm, thickness_mm, eps_r)
    if gap is None:
        reason = (f"no slot inside the model's range reads {target_ohm:g} ohm beside a "
                  f"{width_mm:g} mm trace on {height_mm:g} mm of eps_r {eps_r:g}")
        raise OutsideModelRange(coplanar_mask.COPLANAR_MODEL, [reason])
    return gap


def solve_coplanar_for_z0(target_ohm: float, height_mm: float,
                          thickness_mm: float, eps_r: float, *,
                          width_mm: Optional[float] = None,
                          gap_mm: Optional[float] = None,
                          min_gap_mm: float = 0.15) -> tuple[float, float]:
    """The ``(width, gap)`` pair that hits ``target_ohm`` on this stackup.

    One degree of freedom has to be pinned — the equation has two unknowns:

    * ``width_mm`` given  → solves the gap (the usual case: the width is set by
      the pad you launch from).
    * ``gap_mm`` given    → solves the width.
    * neither given       → pins the gap at ``min_gap_mm``, the fab's minimum
      spacing, and solves the width. That is the pair a real layout wants: the
      tightest gap the process allows gives the narrowest 50 Ω strip, which is
      the whole reason to reach for CPWG on a 2-layer board.

    Returns ``(width_mm, gap_mm)``. Raises ``ValueError`` if both are pinned.
    """
    if width_mm is not None and gap_mm is not None:
        raise ValueError(
            "pin at most one of width_mm / gap_mm — with both fixed there is "
            "no free variable left to solve for")
    if width_mm is not None:
        return width_mm, solve_coplanar_gap_for_z0(
            target_ohm, width_mm, height_mm, thickness_mm, eps_r)
    gap = min_gap_mm if gap_mm is None else gap_mm
    return (solve_coplanar_width_for_z0(
        target_ohm, gap, height_mm, thickness_mm, eps_r), gap)


# NB: ``microstrip_eps_eff`` has had two thickness terms. The first, a t/h-gated
# "thick-core" bump (+15 % at t/h 0.35, SR-302/SR-375), was REVERTED in SR-476: the
# SR-378 core-resolved sweep proved it a mesh under-resolution artifact — a
# coupon that read 3.933 at ~0.5 cell/gap converges to 3.33, the
# thin-conductor value, at >= 2 cells/gap
# (design/openems_378_coreres_sweep_2026-07-24.md). That coupon's copper was a
# SHEET, so the thin value was the right answer for it. The second (SR-3160) has
# the opposite sign and a full-wave solve of real copper behind it: a line
# drawn with a 35 um PEC box, on a mesh keyed on the copper and refined from 2
# to 10 cells in its thickness (every rung lower than the last), reads 5 %
# BELOW the thin form and within 0.8 % of Hammerstad-Jensen's thick-strip form
# (design/openems_3160_thick_copper_eps_eff_2026-12-10.md).


def microstrip_eps_eff(width_mm: float, height_mm: float, eps_r: float,
                       thickness_mm: float = 0.0) -> float:
    """Effective permittivity of a bare microstrip (1 < εeff < εr),
    Hammerstad-Jensen with its finite-thickness correction
    (:func:`.line_models.microstrip_eps_eff_hj`): the figure the Z0 beside it
    (:func:`microstrip_z0`) implies, so impedance and delay are one model.

    Part of the field is in air, so the wave travels faster than in solid
    dielectric; this is the value that sets propagation delay, and with it
    every length that is a fraction of a wavelength.

    ``thickness_mm`` is the copper thickness and it MATTERS (SR-3160): the side
    walls of a real trace put more of its field in air, so on a thin laminate
    the figure is well below the thin-strip one (35 um on 0.1 mm of prepreg:
    -6 % at 50 ohm, -12 % at 100 ohm; 0.8-1.5 % on a 1.5 mm core). Pass the
    copper of the layer. The default ``0.0`` is a strip with no thickness —
    right only for copper that is DRAWN as a sheet, which is what the openEMS
    MSL-port coupon does; there it agrees with the thin-conductor Hammerstad
    form ``(er+1)/2 + (er-1)/2 (1+12h/w)^-0.5`` this function used to be to
    within 1.4 % for w/h >= 0.2 (0.7 % for w/h >= 1; 3.4 % at w/h 0.03).
    """
    return line_models.microstrip_eps_eff_hj(width_mm, height_mm, thickness_mm, eps_r)


# IPC-2141A edge-coupled coupling coefficient ``k`` (the term in
# ``Zdiff = 2·Z0·(1 − k)``): ``k = A·e^(−B·s/h)``. It is the fraction by which a
# neighbour pulls the odd/even-mode impedance apart — i.e. how strongly the two
# traces couple — and is also the natural **crosstalk** proxy (Phase 16 C).
# Note: the *form* depends on the spacing/height ratio (s/h or s/b) only — the
# "3·W spacing" rule of thumb assumes width sets the spacing, but height
# dominates (see ``crosstalk_min_spacing``). The 2026-07-12 FDTD calibration
# (design/openems_next_fext_calibration_2026-07-11.md) showed width is NOT
# fully negligible: at constant s/h=1, halving w/h moved measured k by
# ~±25–40% — an irreducible residual of the width-blind form.
_MS_COUPLING_A, _MS_COUPLING_B = 0.48, 0.96   # microstrip, vs s/h
_SL_COUPLING_A, _SL_COUPLING_B = 0.347, 2.9   # stripline,  vs s/b

# FDTD-calibrated microstrip terms for the CROSSTALK use of k (issue SR-91,
# 7-point openEMS study, design/openems_next_fext_calibration_2026-07-11.md +
# design/data/openems_xtalk_calibration_2026-07-11.json): k_fdtd = max_f|S21|
# on matched 40 mm coupled pairs, FR4, s/h ∈ 0.5–3. Shipped A,B overestimate
# measured near-end coupling (mean |rel err| 71.8%, max 152.6%); the fit below
# brings that to 14.0% / 41.9% — ⚠ both figures are **in-sample** (scored on the
# points the fit was anchored on). Issue SR-590 re-scored this fit leave-one-out
# at 20.3% mean / 51.6% max; still far better than the IPC terms, but that is
# the number to quote for an unmeasured geometry, and it is the enrollment bar
# in openems.xtalk.crosstalk_calibration_report. The shipped 0.48/0.96 pair is
# the published IPC-2141A *Zdiff* term and stays authoritative for
# ``differential_z0_microstrip`` — the calibration measured coupling, not
# differential impedance. Stripline was NOT calibrated (no study points).
_MS_XTALK_A, _MS_XTALK_B = 0.2129, 0.7237     # microstrip crosstalk, vs s/h

# WIDTH-AWARE microstrip crosstalk terms (issue SR-590 work item 4, 17-point
# openEMS grid, design/data/openems_xtalk_width_2026-07-27.json). The SR-91 grid
# was a *cross* — four s/h points at w/h=1 plus two lone off-width points — so a
# width term could not be fit from it. A full 3 w/h x 4 s/h grid shows BOTH
# coefficients move with w/h, as clean power laws:
#
#     k = A(w/h) * exp(-B(w/h) * s/h)
#     A(w/h) = 0.2067 * (w/h)^-0.4817      B(w/h) = 0.7141 * (w/h)^-0.1666
#
# Measured accuracy vs the same FDTD points: 7.8% mean / 13.5% max on the 13
# anchors, and **4.6% mean / 9.9% max on 3 HELD-OUT geometries** the fit was
# never anchored on (w/h = 1.5 and 0.7, s/h = 0.75/1.5/2.5) — out-of-sample
# error LOWER than in-sample, i.e. the form is not overfitted. The width-blind
# calibrated terms score 16.2% / 16.0% on the same two sets.
#
# Physically the width effect is strongest at tight spacing and fades as the
# traces separate: k(w/h=0.5)/k(w/h=2.0) runs 1.82, 1.64, 1.38, 1.21 at
# s/h = 0.5, 1, 2, 3.
#
# Wired (opt-in) into crosstalk_min_spacing / crosstalk_spacing_for_layer /
# build_project(crosstalk_rules=True) via model="width_aware" since SR-702. The
# DEFAULT is still "ipc"; flipping a spacing default gates on the full floor
# set (validate_levers_over_full_floor_set).
_MS_XTALK_W_A, _MS_XTALK_W_PA = 0.2067, -0.4817
_MS_XTALK_W_B, _MS_XTALK_W_QB = 0.7141, -0.1666


def coupled_microstrip_coupling_width_aware(
    height_mm: float, spacing_mm: float, width_mm: float,
) -> float:
    """Width-aware edge-coupled microstrip coupling ``k`` (issue SR-590).

    ``k = A(w/h)·e^(−B(w/h)·s/h)`` with both coefficients power laws in ``w/h``
    — the correction for the width-blindness that the shipped
    :func:`coupled_microstrip_coupling` carries as a ±25–40 % residual.
    Measured 4.6 % mean error on held-out geometries vs 16.0 % for the
    width-blind calibrated terms.

    Validity: fitted over **s/h ∈ [0.5, 3.0], w/h ∈ [0.5, 2.0]** on FR4
    microstrip; use :func:`~kicad_mcp.openems.xtalk.envelope_check` to test a
    geometry against it. ⚠ The s/h = 3 end of that range sits only ~7× above the
    measured FDTD instrument floor (see
    :data:`~kicad_mcp.openems.xtalk.MEASURED_NEXT_FLOOR_LIN`), so the largest
    separations carry extra uncertainty in the underlying data.

    Reachable from the router path since SR-702:
    ``crosstalk_min_spacing(..., model="width_aware", width_mm=...)`` and
    ``build_project(crosstalk_rules=True, crosstalk_model="width_aware")``.
    The *default* model is still ``"ipc"``; flipping the default is a
    separate, floor-set-gated decision.
    """
    if height_mm <= 0 or width_mm <= 0:
        msg = "height_mm and width_mm must be > 0"
        raise ValueError(msg)
    w_over_h = width_mm / height_mm
    a = _MS_XTALK_W_A * w_over_h ** _MS_XTALK_W_PA
    b = _MS_XTALK_W_B * w_over_h ** _MS_XTALK_W_QB
    return a * math.exp(-b * spacing_mm / height_mm)


def coupled_microstrip_coupling(height_mm: float, spacing_mm: float,
                                *, calibrated: bool = False) -> float:
    """Edge-coupled microstrip coupling coefficient ``k = A·e^(−B·s/h)``.

    Default (``calibrated=False``): the IPC-2141A Zdiff term A=0.48, B=0.96 —
    a fast crosstalk proxy that the 2026-07-12 FDTD study measured as ~72%
    pessimistic on near-end coupling. ``calibrated=True`` uses the
    FDTD-fitted A=0.2129, B=0.7237 (mean |rel err| 14% vs full-wave; the
    width-blind form still carries up to ~42% residual at extreme w/h — see
    design/openems_next_fext_calibration_2026-07-11.md)."""
    a, b = (_MS_XTALK_A, _MS_XTALK_B) if calibrated else \
        (_MS_COUPLING_A, _MS_COUPLING_B)
    return a * math.exp(-b * spacing_mm / height_mm)


def coupled_stripline_coupling(sep_mm: float, spacing_mm: float) -> float:
    """Edge-coupled stripline coupling coefficient ``k = 0.347·e^(−2.9·s/b)``.

    ⚠ The IPC terms this uses were never measured, and the SR-590 study now shows
    they **over-predict full-wave coupling by 24–351 %**, worsening with trace
    width. Prefer :func:`coupled_stripline_coupling_width_aware` where the
    width is known; this is kept as the shipped default because the router's
    spacing rules are pessimistic-by-design and flipping them gates on the floor
    set.
    """
    return _SL_COUPLING_A * math.exp(-_SL_COUPLING_B * spacing_mm / sep_mm)


# WIDTH-AWARE stripline crosstalk terms (issue SR-590 work item 2, 16-point
# openEMS grid on the SR-609 rig, design/data/openems_xtalk_stripline_2026-07-27.json).
# The first stripline coupling points ever measured here — LIMITATIONS.md had
# said "stripline terms are uncalibrated (no study points)" since SR-91.
#
#     k = A(w/b) * exp(-B * s/b)
#     A(w/b) = 0.1143 * (w/b)^-0.6960        B = 3.1012
#
# ⚠ Note the CONTRAST with microstrip, which is a physical result rather than a
# fitting choice: here B is width-INDEPENDENT (3.0795-3.1218 across the grid,
# 1.4% spread) so width enters as a pure prefactor, whereas microstrip's B
# varies 23% with width. A stripline is a homogeneous TEM medium, so the decay
# rate is set by the geometry ratio alone; microstrip's quasi-TEM inhomogeneity
# couples width into the decay as well.
#
# Accuracy vs the same FDTD points: 5.4% mean / 11.5% max on the 12 anchors and
# **2.2% mean / 5.9% max on 3 HELD-OUT geometries** — again out-of-sample better
# than in-sample. The shipped IPC terms score 145.8% / 163.6% on those sets.
#
# The measured decay rate 3.10 is within 7% of IPC's 2.9; essentially all of the
# error is in the prefactor (0.347 vs 0.114 at w/b = 1).
_SL_XTALK_W_A, _SL_XTALK_W_PA = 0.1143, -0.6960
_SL_XTALK_W_B = 3.1012


def coupled_stripline_coupling_width_aware(
    sep_mm: float, spacing_mm: float, width_mm: float,
) -> float:
    """Width-aware edge-coupled stripline coupling ``k`` (issue SR-590 item 2).

    ``k = A(w/b)·e^(−B·s/b)``, ``b`` = plane-to-plane separation. Measured
    2.2 % mean error on held-out geometries, against 163.6 % for the shipped
    IPC stripline terms, which had no measured basis at all.

    Validity: **s/b ∈ [0.25, 2.0], w/b ∈ [0.25, 1.0]** on FR4 stripline — the
    span of the grid. The upper s/b bound is where the instrument stops being
    trustworthy, not where the physics stops: at s/b = 3 reciprocity degrades
    past 1 dB.

    Like its microstrip sibling this is reachable from
    ``crosstalk_min_spacing`` / the router rules via ``model="width_aware"``
    since SR-702, but is not the default model.
    """
    if sep_mm <= 0 or width_mm <= 0:
        msg = "sep_mm and width_mm must be > 0"
        raise ValueError(msg)
    a = _SL_XTALK_W_A * (width_mm / sep_mm) ** _SL_XTALK_W_PA
    return a * math.exp(-_SL_XTALK_W_B * spacing_mm / sep_mm)


#: The coupling models a spacing rule can be sized from, worst-accuracy first.
#: ``"ipc"`` is the default and what every shipped board has been routed
#: against; the other two are MEASURED to be better and are reachable but not
#: default (issue SR-702). See ``COUPLING_MODEL_ACCURACY`` for the numbers.
COUPLING_MODELS = ("ipc", "calibrated", "width_aware")

#: Held-out mean |rel err| per model per kind, from the SR-590 grids — the reason
#: this selector exists. ``None`` = that combination has no fitted model.
COUPLING_MODEL_ACCURACY: dict[str, dict[str, float | None]] = {
    "microstrip": {"ipc": 0.72, "calibrated": 0.160, "width_aware": 0.046},
    "stripline": {"ipc": 1.636, "calibrated": None, "width_aware": 0.022},
}


def _resolve_coupling_model(model: str | None, calibrated: bool) -> str:
    """Normalise the ``model=`` / legacy ``calibrated=`` pair to a model name."""
    if model is not None and calibrated:
        msg = ("pass either model= or the legacy calibrated=, not both — "
               "calibrated=True is model='calibrated'")
        raise ValueError(msg)
    if model is None:
        return "calibrated" if calibrated else "ipc"
    if model not in COUPLING_MODELS:
        msg = f"model must be one of {COUPLING_MODELS}, got {model!r}"
        raise ValueError(msg)
    return model


def crosstalk_min_spacing(height_mm: float, k_target: float,
                          *, kind: str = "microstrip",
                          model: str | None = None,
                          width_mm: float | None = None,
                          calibrated: bool = False) -> float:
    """Minimum edge-to-edge spacing (mm) to hold the coupling coefficient at or
    below ``k_target`` for a ``microstrip`` (over ``height_mm`` to its plane) or
    ``stripline`` (``height_mm`` = plane-to-plane separation b).

    Inverts the coupling law ``s = (h/B)·ln(A/k_target)``. Returns 0 when even
    zero spacing already meets the target (``k_target ≥ A``). Sizing from the
    stackup this way — not the geometry-blind "3·W" rule — is what achieves a
    *constant* coupling across stackups (Phase 16 C finding).

    ``model`` selects which measured coupling model sizes the spacing (SR-702):

    * ``"ipc"`` (default) — the IPC-2141A Zdiff terms. Measured ~72 % pessimistic
      on microstrip and **163.6 %** on stripline, i.e. it over-spaces. That is
      wasteful but *conservative*, which is why it remains the default for a
      clearance rule; an under-spacing rule would give false assurance.
    * ``"calibrated"`` — the width-blind FDTD-fitted microstrip terms (16.0 %
      held out). Microstrip only; stripline raises, since no width-blind
      stripline calibration was ever fitted.
    * ``"width_aware"`` — the SR-590 width-aware surfaces (4.6 % microstrip /
      2.2 % stripline held out), the most accurate models available. Requires
      ``width_mm``, and **raises without it** rather than quietly falling back:
      a width-aware request that silently returns a width-blind number is
      precisely the failure this arc exists to stop.

    ``calibrated=True`` is the deprecated spelling of ``model="calibrated"``;
    passing both raises.
    """
    resolved = _resolve_coupling_model(model, calibrated)
    if k_target <= 0:
        raise ValueError("k_target must be > 0")
    if height_mm <= 0:
        msg = "height_mm must be > 0"
        raise ValueError(msg)
    if kind not in ("microstrip", "stripline"):
        msg = f"kind must be 'microstrip' or 'stripline', got {kind!r}"
        raise ValueError(msg)

    if resolved == "width_aware":
        if width_mm is None or width_mm <= 0:
            msg = ("model='width_aware' needs width_mm > 0 — both coefficients "
                   "depend on w/h; refusing to silently size from the "
                   "width-blind terms instead")
            raise ValueError(msg)
        w_over_h = width_mm / height_mm
        if kind == "stripline":
            a = _SL_XTALK_W_A * w_over_h ** _SL_XTALK_W_PA
            b = _SL_XTALK_W_B
        else:
            a = _MS_XTALK_W_A * w_over_h ** _MS_XTALK_W_PA
            b = _MS_XTALK_W_B * w_over_h ** _MS_XTALK_W_QB
    elif resolved == "calibrated":
        if kind != "microstrip":
            raise ValueError(
                "calibrated coupling terms exist for microstrip only — no "
                "width-BLIND stripline calibration was ever fitted; use "
                "model='width_aware' (2.2% held out) or 'ipc'")
        a, b = _MS_XTALK_A, _MS_XTALK_B
    else:
        a, b = (_MS_COUPLING_A, _MS_COUPLING_B) if kind == "microstrip" else \
            (_SL_COUPLING_A, _SL_COUPLING_B)

    if k_target >= a:
        return 0.0
    return (height_mm / b) * math.log(a / k_target)


def crosstalk_spacing_for_layer(
    stackup: "list[StackLayer]", layer_name: str, k_target: float,
    *, model: str | None = None, width_mm: float | None = None,
    calibrated: bool = False,
) -> float | None:
    """Aggressor↔victim edge-to-edge spacing (mm) that holds coupling ≤
    ``k_target`` for a signal on ``layer_name``, resolving microstrip-vs-stripline
    and the dielectric height from the board ``stackup`` (Phase 16 C). ``None``
    when the stackup can't resolve the layer's geometry. This is the
    router-consumable number — a clearance/keepout between high-dV/dt and
    sensitive nets — sized from the *stackup*, not the geometry-blind 3·W rule.

    ``model`` is as in :func:`crosstalk_min_spacing` (SR-702). The **layer kind
    decides how a request degrades**, so mixed stackups stay usable:
    ``model="calibrated"`` on a stripline layer falls back to ``"ipc"``, because
    a width-blind stripline calibration does not exist and the alternative would
    be refusing to size half the board. ``model="width_aware"`` never degrades —
    both kinds have a fitted width-aware surface, so a missing ``width_mm`` is a
    caller error, not a geometry limitation.

    Use :func:`crosstalk_spacing_report` when you also want the envelope verdict
    and the model actually used; this returns the bare number.
    """
    geo = layer_geometry(stackup, layer_name)
    if geo is None:
        return None
    resolved = _resolve_coupling_model(model, calibrated)
    if resolved == "calibrated" and geo["kind"] != "microstrip":
        resolved = "ipc"
    return crosstalk_min_spacing(geo["height_mm"], k_target, kind=geo["kind"],
                                 model=resolved, width_mm=width_mm)


def differential_z0_microstrip(width_mm: float, height_mm: float,
                               thickness_mm: float, spacing_mm: float,
                               eps_r: float) -> float:
    """Edge-coupled microstrip differential impedance (Ω), ``2·Z_odd``
    (s = edge-to-edge spacing): :func:`microstrip_z0` times the odd-mode to
    single-ended ratio of a 2-D boundary-element solve
    (:func:`.line_models.microstrip_pair`). Tends to ``2·Z0`` as the gap opens."""
    return 2.0 * line_models.microstrip_pair(
        width_mm, spacing_mm, height_mm, thickness_mm, eps_r)[0]


def differential_z0_stripline(width_mm: float, sep_mm: float,
                              thickness_mm: float, spacing_mm: float,
                              eps_r: float) -> float:
    """Edge-coupled differential impedance (Ω) of a pair CENTRED between planes
    ``sep_mm`` apart. For a real (offset) inner layer use
    :func:`differential_z0_for` on its :func:`layer_geometry`."""
    h = 0.5 * (sep_mm - thickness_mm)
    return 2.0 * line_models.offset_stripline_pair(
        width_mm, spacing_mm, h, h, thickness_mm, eps_r, eps_r)[0]


def propagation_delay_ps_per_mm(eps_eff: float) -> float:
    """Trace propagation delay (ps per mm) for an effective permittivity."""
    return math.sqrt(eps_eff) / _C_MM_PER_PS


_EPS0_F_PER_M = 8.854187817e-12

# Excess group delay of a pad-launch beyond the ideal shunt-C model (SR-302). An
# SMD launch pad is a copper plate over the reference plane, so it presents a
# parallel-plate shunt capacitance C = ε0·εr·A/h; on a line of characteristic
# impedance Z0 a small shunt C adds Z0·C/2 of group delay. The FDTD two-length
# de-embed (design/openems_thin_trace_launch_2026-07-17.md; solar's own two
# launch pads on a 0.1 mm core) measured the real combined launch at 11.11 ps
# vs the 7.03 ps that Z0·C/2 predicts — a 1.580× excess, the vertical port
# transition the flat-plate C omits. Calibrated on solar's launches; a
# single-regime fit (an MSL-style de-embed is the documented refinement).
#
# The ratio is tied to the Z0 model it was taken against. It was 1.764 while
# ``microstrip_z0`` was IPC-2141A (40.1 Ω for that 0.2 mm line, 6.30 ps); SR-3037
# moved the line to 44.8 Ω (a 2-D solver reads 44.6), so the same measured
# 11.11 ps is now 1.580× the ideal term. The measurement did not move.
_PAD_LAUNCH_EXCESS = 1.580   # FDTD-intercept / closed-form ratio, SR-302 coupon


def pad_shunt_capacitance_f(pad_area_mm2: float, dielectric_h_mm: float,
                            eps_r: float) -> float:
    """Parallel-plate shunt capacitance (F) of a launch pad over its reference
    plane: ``C = ε0·εr·A/h`` with ``A`` the pad area and ``h`` the pad→plane
    dielectric height."""
    return _EPS0_F_PER_M * eps_r * (pad_area_mm2 * 1e-6) / (dielectric_h_mm * 1e-3)


def pad_launch_delay_ps(pad_area_mm2: float, dielectric_h_mm: float,
                        eps_r: float, z0_ohm: float) -> float:
    """Group delay (ps) a single launch pad adds to a matched line of impedance
    ``z0_ohm``: the ideal ``Z0·C/2`` shunt-C delay scaled by the FDTD-measured
    :data:`_PAD_LAUNCH_EXCESS` (issue SR-302). ``z0_ohm`` is the *line's* own
    characteristic impedance — the local impedance the pad shunts — not the
    50 Ω port reference; the excess factor was calibrated against the closed
    form evaluated at that line Z0, so the two must stay consistent to
    reproduce the coupon's 11.11 ps intercept."""
    c = pad_shunt_capacitance_f(pad_area_mm2, dielectric_h_mm, eps_r)
    return _PAD_LAUNCH_EXCESS * z0_ohm * c / 2.0 * 1e12


def solve_width_for_z0(target_ohm: float, height_mm: float,
                       thickness_mm: float, eps_r: float, *,
                       kind: str = "microstrip",
                       geometry: dict | None = None) -> float:
    """Trace width (mm) that hits ``target_ohm`` on the given geometry.

    Z0 decreases monotonically with width. The actionable inverse of the
    forward models — "for 50 Ω, route 0.34 mm".

    ``kind="stripline"`` with bare numbers means a CENTRED trace between planes
    ``height_mm`` apart. An inner layer of a real board is not centred: pass its
    :func:`layer_geometry` as ``geometry`` (or call
    :func:`solve_width_for_geometry`) and the trace's own offset is used; the
    positional numbers are then ignored.
    """
    if geometry is not None:
        return solve_width_for_geometry(geometry, target_ohm)
    f = microstrip_z0 if kind == "microstrip" else stripline_z0
    return line_models.solve_monotone(
        lambda w: f(w, height_mm, thickness_mm, eps_r), target_ohm, 0.02, 10.0)


def solve_width_for_geometry(geo: dict, target_ohm: float,
                             gap_mm: float | None = None) -> float:
    """Width (mm) that gives ``target_ohm`` on a :func:`layer_geometry`: Z0, or
    Zdiff at the edge-to-edge ``gap_mm``. Not range-checked — ask
    :func:`geometry_out_of_range` about the width that comes back.

    The target is the LINE's impedance (SR-3120): on an outer layer whose stackup
    declares a solder mask the width is solved for the masked figure
    (:func:`impedance_basis` says which), otherwise for bare copper."""
    masked = impedance_basis(geo) == BASIS_MASKED
    if gap_mm is None:
        def f(w: float) -> float:
            return _line_z0(geo, w)[0] * (_mask_ratio(geo, w) if masked else 1.0)
    else:
        def f(w: float) -> float:
            return _pair_zdiff(geo, w, gap_mm) * (
                _mask_ratio(geo, w, gap_mm) if masked else 1.0)
    return line_models.solve_monotone(f, target_ohm, 0.02, 10.0)


def solve_height_for_z0(target_ohm: float, width_mm: float,
                        thickness_mm: float, eps_r: float, *,
                        kind: str = "microstrip",
                        mask: SolderMask | None = None) -> float:
    """Dielectric height (mm) that hits ``target_ohm`` for a fixed trace width.

    The companion to :func:`solve_width_for_z0`, inverting the *height* axis
    instead of the width: given the routed trace width + copper + εr, how much
    dielectric is needed between the signal layer and its reference plane to
    land on the target impedance? This is the knob a controlled-impedance
    *stackup* turns — the fab picks the prepreg/core heights, not the trace.

    Z0 increases monotonically with the dielectric height. For ``microstrip``
    the result is the signal-layer → plane gap ``h``; for ``stripline`` it is
    the plane-to-plane separation ``b`` of a cavity with the trace CENTRED in
    it (the caller builds that cavity). The bracket [0.01, 10] mm spans every
    realistic FR4 stackup; the caller should sanity-check the returned height
    against fab limits and re-derive the achieved Z0.

    ``mask`` (SR-3120, microstrip only): the declared solder mask over the layer.
    The height is then solved for the MASKED impedance, which is the line's. A
    mask outside the mask model's range is not solved for: the height is the
    bare-copper one, as every reader of that board will say.
    """
    if kind == "microstrip" and mask is not None and not line_models.mask_out_of_range(
            thickness_mm, mask.thickness_mm, mask.eps_r, mask.base_mm):
        def masked(h: float) -> float:
            return microstrip_z0(width_mm, h, thickness_mm, eps_r) * (
                line_models.microstrip_mask_ratio(
                    width_mm, h, thickness_mm, eps_r, mask.thickness_mm,
                    mask.eps_r, mask.over_laminate_mm))
        return line_models.solve_monotone(masked, target_ohm, 0.01, 10.0)
    if kind == "microstrip":
        return line_models.solve_monotone(
            lambda h: microstrip_z0(width_mm, h, thickness_mm, eps_r),
            target_ohm, 0.01, 10.0)
    lo = thickness_mm + 0.01          # b must leave dielectric either side
    return line_models.solve_monotone(
        lambda b: stripline_z0(width_mm, b, thickness_mm, eps_r),
        target_ohm, lo, 10.0)


# --- stackup parsing -------------------------------------------------------


@dataclass(frozen=True)
class SolderMask:
    """The solder mask over one outer copper layer, as a stackup DECLARES it
    (SR-3120): a thickness and a dielectric constant, both. A mask layer with a
    thickness and no ``epsilon_r`` (what the emitter and a new KiCad board
    write) declares nothing an impedance can be computed from.

    ``thickness_mm`` is the coat over the copper — KiCad's one ``(thickness)``
    for the layer. ``over_laminate_mm`` is the coat over the bare laminate
    beside a trace, where a fab states it separately (JLCPCB: 1.2 mil there,
    0.6 mil on the copper); ``None`` = the same thickness everywhere.
    """
    thickness_mm: float
    eps_r: float
    over_laminate_mm: float | None = None
    #: SR-3151: set by the board reader when the layer's ``material`` gives no
    #: second thickness on a board that should state one — the layer, the
    #: string found and the figure used instead (:mod:`.mask_material`).
    #: ``None`` on every mask that parses, or never had a second thickness.
    material_warning: dict | None = field(default=None, compare=False)

    @property
    def base_mm(self) -> float:
        return self.thickness_mm if self.over_laminate_mm is None else self.over_laminate_mm

    def to_dict(self) -> dict:
        out = {"thickness_mm": self.thickness_mm, "eps_r": self.eps_r}
        if self.over_laminate_mm is not None:
            out["over_laminate_mm"] = self.over_laminate_mm
        if self.material_warning is not None:
            out["material_warning"] = self.material_warning
        return out


#: How the over-laminate thickness rides in a KiCad file: the stackup format
#: has one ``(thickness)`` per mask layer, so the second figure is written into
#: the layer's free-text ``(material "…")`` and read back from there. A string
#: that no longer matches is warned about, not silently dropped (SR-3151,
#: :mod:`.mask_material`).
_OVER_LAMINATE_RE = re.compile(r"([0-9]*\.?[0-9]+)\s*mm over laminate")


def mask_material(mask: SolderMask) -> str | None:
    """The ``(material …)`` string that carries ``over_laminate_mm``; ``None``
    when the mask is one thickness."""
    if mask.over_laminate_mm is None:
        return None
    return f"solder mask, {mask.over_laminate_mm:g} mm over laminate"


def over_laminate_in(material) -> float | None:
    """The positive over-laminate thickness (mm) a mask ``material`` string
    states, else ``None`` — the one pattern read of that string (SR-3151)."""
    found = _OVER_LAMINATE_RE.search(str(material)) if material else None
    value = float(found.group(1)) if found else 0.0
    return value if value > 0.0 else None


def declared_mask(thickness, eps_r, material: str | None = None,
                  over_laminate_mm=None) -> SolderMask | None:
    """A :class:`SolderMask` when both a positive thickness and a dielectric
    constant are given, else ``None``."""
    try:
        t, e = float(thickness), float(eps_r)
    except (TypeError, ValueError):
        return None
    if t <= 0.0 or e <= 0.0:
        return None
    if over_laminate_mm is None:
        over_laminate_mm = over_laminate_in(material)
    over = float(over_laminate_mm) if over_laminate_mm else None
    return SolderMask(t, e, None if over is None or abs(over - t) < 1e-9 else over)


@dataclass
class StackLayer:
    name: str
    kind: str                 # "copper" | "dielectric"
    thickness_mm: float
    eps_r: Optional[float] = None
    #: Dielectric tan δ as the board declares it (issue SR-1182). KiCad writes
    #: it beside ``epsilon_r`` in the stackup and we used to drop it on the
    #: floor, so every solve off a real board was lossless while the file said
    #: FR4. ``None`` means the board did not declare one — not that it is zero.
    loss_tangent: Optional[float] = None
    #: ``"core"`` | ``"prepreg"`` as the stackup records it (SR-3120); ``None``
    #: when it does not. Inner copper is etched on a core and the prepreg flows
    #: round it, so this decides which dielectric an inner trace is embedded in.
    dielectric_type: str | None = None
    #: The solder mask over this OUTER copper layer when the stackup declares
    #: one (SR-3120). It rides on the copper layer so the list stays copper +
    #: dielectric for every consumer that walks it.
    mask: SolderMask | None = None


def stack_layers(layers, mask: SolderMask | None = None) -> list[StackLayer]:
    """Board-spec ``StackupLayer`` entries as the analysis' :class:`StackLayer`
    list — thickness, dielectric constant, loss tangent and core / prepreg
    type — with ``mask`` on both outer copper layers (SR-3120). Every solver and
    reader that starts from a spec or a catalog entry converts through here, so
    none of them can drop a field the others read."""
    out = [StackLayer(name=ly.name, kind=ly.kind, thickness_mm=float(ly.thickness_mm),
                      eps_r=ly.epsilon_r, loss_tangent=ly.loss_tangent,
                      dielectric_type=(ly.dielectric_type if ly.kind == "dielectric"
                                       else None))
           for ly in layers]
    copper = [ly for ly in out if ly.kind == "copper"]
    if mask is not None and len(copper) >= 2:
        copper[0].mask = copper[-1].mask = mask
    return out


def dielectric_layer_sexpr(
    name: str, *, thickness_mm: float, epsilon_r: float,
    loss_tangent: float | None = None, material: str | None = None,
    dielectric_type: str = "core", indent: str = "\t\t\t",
) -> str:
    """One ``(layer ...)`` dielectric entry for a hand-built ``(stackup ...)``.

    The point of this function is the omission rule, which is the house rule
    :func:`kicad_mcp.authoring.pcb.board_features._emit_stackup_layer` already
    applies on the spec path: **declare only what the caller actually knows.**
    ``material`` and ``loss_tangent`` are written only when supplied, so a
    board never claims a laminate name or a Df that nobody chose.

    That is not a style preference. The fixture emitters used to write the
    literal ``(material "FR4") (loss_tangent 0.02)`` beside an ``epsilon_r``
    the caller *had* chosen, so asking for a Rogers 4350B coupon
    (eps_r 3.48, tan d 0.0037) produced a file declaring FR4 and a Df **5.4x**
    too large -- three fields, of which the one the caller picked was the only
    true one (SR-1286, the same asymmetry SR-1220 measured on the IFA emitter).

    Emitted on one line to match the surrounding fixture style; the S-expr is
    equivalent to the multi-line spec-path form and round-trips through
    :func:`parse_stackup` identically.
    """
    parts = [f'(layer "{sexpr.escape(name)}" (type "{sexpr.escape(dielectric_type)}") '
             f'(thickness {thickness_mm:g})']
    if material:
        parts.append(f'(material "{sexpr.escape(material)}")')
    parts.append(f'(epsilon_r {epsilon_r:g})')
    if loss_tangent is not None and float(loss_tangent) > 0:
        parts.append(f'(loss_tangent {float(loss_tangent):g})')
    return indent + " ".join(parts) + ")"


def parse_stackup(pcb_path: Path | str) -> list[StackLayer]:
    """Read the ``(setup (stackup …))`` block top-to-bottom.

    Returns the ordered copper + dielectric layers (silk/mask/paste dropped).
    Empty list when the board carries no stackup (e.g. a minimal spec-emitted
    board) — callers fall back to explicit dielectric overrides.
    """
    return stackup_from_doc(sexpr.load(pcb_path))


def stackup_from_doc(doc: list) -> list[StackLayer]:
    """:func:`parse_stackup` on an already-loaded board S-expression (SR-2554:
    the board-stackup accessor reads the layer table from the same load)."""
    setup = sexpr.first(doc, "setup")
    stackup = sexpr.first(setup, "stackup") if setup is not None else None
    out: list[StackLayer] = []
    if stackup is None:
        return out
    masks: dict[str, SolderMask] = {}
    materials: dict[str, str | None] = {}
    for child in stackup:
        if sexpr.tag_of(child) != "layer" or len(child) < 2:
            continue
        name = str(child[1]).strip('"')
        thickness = sexpr.value_of(child, "thickness")
        eps = sexpr.value_of(child, "epsilon_r")
        tand = sexpr.value_of(child, "loss_tangent")
        type_s = str(sexpr.value_of(child, "type", "")).lower()
        if name in ("F.Mask", "B.Mask"):
            # SR-3120: a mask with a thickness AND a dielectric constant is
            # declared; it is carried on the outer copper layer it covers.
            materials[name] = sexpr.value_of(child, "material")
            found = declared_mask(thickness, eps, materials[name])
            if found is not None:
                masks[name] = found
            continue
        if "solder paste" in type_s or "silk screen" in type_s:
            # #132: a board whose layer table lacks the paste layer its stackup names
            # comes back from a KiCad 10.0.8+ save with that entry renamed
            # "dielectric N", given (thickness 0) (material "FR4") (epsilon_r 4.5),
            # and still typed "Top Solder Paste". The type says what it is.
            continue
        if name.endswith(".Cu"):
            kind = "copper"
        elif eps is not None or type_s in ("prepreg", "core") or "dielectric" in name.lower():
            kind = "dielectric"
        else:
            continue  # silkscreen / paste — irrelevant to impedance
        out.append(StackLayer(
            name=name, kind=kind,
            thickness_mm=float(thickness) if thickness is not None else 0.0,
            eps_r=float(eps) if eps is not None else None,
            loss_tangent=float(tand) if tand is not None else None,
            dielectric_type=(type_s if kind == "dielectric"
                             and type_s in ("prepreg", "core") else None),
        ))
    copper = [ly for ly in out if ly.kind == "copper"]
    if len(copper) >= 2:
        if masks:
            # SR-3151: a material that states no second thickness where the board
            # says there should be one is carried on the mask, never dropped.
            from .mask_material import flag_unparsed
            masks = flag_unparsed(
                masks, materials,
                {n: over_laminate_in(m) is not None for n, m in materials.items()}, out)
        copper[0].mask, copper[-1].mask = masks.get("F.Mask"), masks.get("B.Mask")
    return out


def layer_geometry(stackup: list[StackLayer], layer_name: str) -> Optional[dict]:
    """Resolve the transmission-line geometry for a signal copper layer.

    Returns ``{"kind", "height_mm", "eps_r", "copper_thickness_mm"}`` where
    ``height_mm`` is the dielectric height to the reference plane (microstrip)
    or the plane-to-plane separation ``b`` (stripline), or ``None`` if the
    stackup can't resolve it. The reference is the adjacent copper layer.

    A stripline also carries ``heights_mm`` and ``eps_r_sides`` — the dielectric
    ``(toward the top of the board, toward the bottom)`` of the trace — because
    an inner layer is rarely centred and the impedance models need the offset
    (SR-3037); ``eps_r`` stays the mean of the two. Several plies in one gap
    combine in series, ``h / Σ(h_i / εr_i)``, as
    :func:`.single_ended_line.line_geometry` does. ``embedded_in`` (SR-3120) is
    the index into those pairs of the dielectric the trace is embedded in: the
    prepreg side when the stackup records one side as prepreg and the other as
    core, else 0 (toward the top), the rule before the type was read.

    A microstrip carries ``mask`` — ``{"thickness_mm", "eps_r"[,
    "over_laminate_mm"]}`` — when the stackup declares a solder mask over that
    outer layer (SR-3120); see :func:`line_reading`.
    """
    copper_idx = [i for i, l in enumerate(stackup) if l.kind == "copper"]
    idx = next(
        (i for i, l in enumerate(stackup)
         if l.kind == "copper" and l.name == layer_name),
        None,
    )
    if idx is None or len(copper_idx) < 2:
        return None
    pos = copper_idx.index(idx)
    n = len(copper_idx)
    t = stackup[idx].thickness_mm or 0.035

    def dielectric_between(a: int, b: int) -> tuple[float, Optional[float]]:
        lo, hi = sorted((a, b))
        total, known, inv = 0.0, 0.0, 0.0
        for k in range(lo + 1, hi):
            if stackup[k].kind == "dielectric":
                total += stackup[k].thickness_mm
                if stackup[k].eps_r and stackup[k].thickness_mm > 0:
                    known += stackup[k].thickness_mm
                    inv += stackup[k].thickness_mm / stackup[k].eps_r
        return total, (known / inv if inv > 0 else None)

    if pos == 0 or pos == n - 1:
        neighbour = copper_idx[1] if pos == 0 else copper_idx[n - 2]
        h, eps = dielectric_between(idx, neighbour)
        if h <= 0 or eps is None:
            return None
        geo = {"kind": "microstrip", "height_mm": h, "eps_r": eps,
               "copper_thickness_mm": t}
        if stackup[idx].mask is not None:
            geo["mask"] = stackup[idx].mask.to_dict()
        return geo

    h_above, eps_a = dielectric_between(copper_idx[pos - 1], idx)
    h_below, eps_b = dielectric_between(idx, copper_idx[pos + 1])
    b = h_above + t + h_below
    eps_vals = [e for e in (eps_a, eps_b) if e]
    eps = sum(eps_vals) / len(eps_vals) if eps_vals else None
    if b <= 0 or eps is None:
        return None
    geo = {"kind": "stripline", "height_mm": b, "eps_r": eps,
           "copper_thickness_mm": t}
    if h_above > 0 and h_below > 0:
        geo["heights_mm"] = (h_above, h_below)
        geo["eps_r_sides"] = (eps_a or eps, eps_b or eps)
        geo["embedded_in"] = embedded_side(stackup[idx - 1].dielectric_type,
                                           stackup[idx + 1].dielectric_type)
    return geo


def embedded_side(type_above: str | None, type_below: str | None) -> int:
    """0 when an inner trace is embedded in the dielectric above it, 1 when in
    the one below (SR-3120). Copper is etched on a core and the prepreg flows
    round it at lamination, so the answer is the prepreg side when the stackup
    records exactly one side as prepreg and the other as core. Anything else —
    a type not recorded, or the same type on both sides — keeps 0."""
    return 1 if (type_above, type_below) == ("core", "prepreg") else 0


def _sides(geo: dict) -> tuple[float, float, float, float]:
    """``(h1, h2, eps1, eps2)`` of a stripline geometry, the dielectric the
    trace is embedded in FIRST (the models put the side walls in ``eps1``); a
    hand-built one with only ``height_mm`` (= b) is the centred cavity it
    describes."""
    t = geo["copper_thickness_mm"]
    h1, h2 = geo.get("heights_mm") or (0.5 * (geo["height_mm"] - t),) * 2
    e1, e2 = geo.get("eps_r_sides") or (geo["eps_r"],) * 2
    # (with one dielectric constant on both sides the embedding changes nothing
    # physical, and the order is left alone so such a board reads bit for bit
    # what it read before SR-3120)
    if geo.get("embedded_in") == 1 and e1 != e2:
        return h2, h1, e2, e1
    return h1, h2, e1, e2


# --- solder mask over an outer layer (SR-3120) -------------------------------

BASIS_MASKED = "masked"
BASIS_BARE = "bare_copper"


def geometry_mask(geo: dict) -> SolderMask | None:
    """The declared solder mask of a :func:`layer_geometry`, else ``None``."""
    m = geo.get("mask") if geo.get("kind") == "microstrip" else None
    return None if not m else SolderMask(m["thickness_mm"], m["eps_r"],
                                         m.get("over_laminate_mm"),
                                         m.get("material_warning"))


def mask_out_of_range(geo: dict) -> list[str]:
    """What puts the declared mask outside the mask model's validated range."""
    mask = geometry_mask(geo)
    if mask is None:
        return []
    return line_models.mask_out_of_range(
        geo["copper_thickness_mm"], mask.thickness_mm, mask.eps_r, mask.base_mm)


def impedance_basis(geo: dict, coplanar_gap_mm: float | None = None,
                    width_mm: float | None = None) -> str | None:
    """Which figure is the LINE's impedance on ``geo``: ``"masked"`` on an
    outer layer whose stackup declares a solder mask the model can read,
    ``"bare_copper"`` on any other outer layer, ``None`` on an inner layer
    (there is no mask to speak of). A grounded-coplanar trace
    (``coplanar_gap_mm``, with its ``width_mm``) is masked where the coated
    cross-section is inside :data:`.coplanar_mask.LIMITS` (SR-3304), which
    contain the bare line's."""
    if geo.get("kind") != "microstrip":
        return None
    if geometry_mask(geo) is None:
        return BASIS_BARE
    if coplanar_gap_mm:
        bad = width_mm is None or coplanar_mask_out_of_range(geo, width_mm, coplanar_gap_mm)
        return BASIS_BARE if bad else BASIS_MASKED
    return BASIS_BARE if mask_out_of_range(geo) else BASIS_MASKED


def _coplanar_mask_args(geo: dict, gap_mm: float) -> tuple:
    mask = geometry_mask(geo)
    return (gap_mm, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"],
            mask.thickness_mm, mask.eps_r, mask.over_laminate_mm)


def coplanar_mask_out_of_range(geo: dict, width_mm: float, gap_mm: float) -> list[str]:
    """What puts a grounded-coplanar trace under the declared mask outside the
    coated-coplanar solve's validated range (the coat's own limits included);
    ``[]`` when it is inside, or no mask is declared."""
    if geometry_mask(geo) is None:
        return []
    return coplanar_mask.out_of_range(width_mm, *_coplanar_mask_args(geo, gap_mm))


def coplanar_reading(geo: dict, width_mm: float, gap_mm: float) -> dict:
    """:func:`line_reading` and :func:`delay_reading` of a grounded-coplanar
    trace, ``gap_mm`` the slot each side (SR-3304): ``z0_ohm`` / ``eps_eff`` are
    the boundary-element solve of the bare cross-section (SR-3331); under a
    declared mask ``z0_masked_ohm`` and ``eps_eff_masked`` are the same solve
    of the coated one (:func:`.coplanar_mask.coplanar_masked` — its own
    panels, not a ratio on the bare figure) and are the line's
    (``impedance_basis`` / ``delay_basis`` ``"masked"``, ``line_ohm``,
    ``line_eps_eff``; ``mask_model`` names the solve). A coated section
    outside that solve's
    range gives ``z0_masked_ohm: None`` with ``mask_status`` and
    ``mask_reason``, and both bases stay bare. Unrounded. Raises
    :class:`OutsideModelRange` when the bare cross-section itself is outside
    :data:`.coplanar_mask.BARE_LIMITS`, as :func:`line_reading` does."""
    bare, eps = _z0_for(geo, width_mm, gap_mm)
    out: dict = {"z0_ohm": bare, "line_ohm": bare, "eps_eff": eps, "line_eps_eff": eps,
                 "impedance_basis": BASIS_BARE, "delay_basis": BASIS_BARE}
    mask = geometry_mask(geo)
    if mask is None:
        return out
    out["mask"] = mask.to_dict()
    bad = coplanar_mask_out_of_range(geo, width_mm, gap_mm)
    if bad:
        out.update(z0_masked_ohm=None, mask_status=OutsideModelRange.status,
                   mask_reason="; ".join(bad))
        return out
    z0, eps_masked = coplanar_mask.coplanar_masked(width_mm, *_coplanar_mask_args(geo, gap_mm))
    out.update(z0_masked_ohm=z0, line_ohm=z0, eps_eff_masked=eps_masked,
               line_eps_eff=eps_masked, impedance_basis=BASIS_MASKED,
               delay_basis=BASIS_MASKED, mask_model=coplanar_mask.COPLANAR_MASK_MODEL)
    return out


def _mask_ratio(geo: dict, width_mm: float, gap_mm: float | None = None) -> float:
    mask = geometry_mask(geo)
    args = (geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"],
            mask.thickness_mm, mask.eps_r, mask.over_laminate_mm)
    if gap_mm is None:
        return line_models.microstrip_mask_ratio(width_mm, *args)
    return line_models.microstrip_pair_mask_ratio(width_mm, gap_mm, *args)[0]


def masked_z0_for(geo: dict, width_mm: float) -> float | None:
    """Z0 (Ω) under the solder mask ``geo`` declares: the bare-copper figure of
    :func:`_z0_for` times the masked / bare ratio of a 2-D boundary-element
    solve of the conformal coat (:func:`.line_models.microstrip_mask_ratio`).
    ``None`` when no mask is declared, or it is outside the mask model's range.
    Raises :class:`OutsideModelRange` as :func:`_z0_for` does."""
    if impedance_basis(geo) != BASIS_MASKED:
        return None
    return _z0_for(geo, width_mm)[0] * _mask_ratio(geo, width_mm)


def masked_zdiff_for(geo: dict, width_mm: float, gap_mm: float) -> float | None:
    """Zdiff (Ω) of an edge-coupled pair under the declared mask; ``None`` as
    :func:`masked_z0_for`."""
    if impedance_basis(geo) != BASIS_MASKED:
        return None
    return differential_z0_for(geo, width_mm, gap_mm) * _mask_ratio(geo, width_mm, gap_mm)


def line_z0_for(geo: dict, width_mm: float) -> float:
    """The LINE's impedance on ``geo`` — masked where the stackup declares a
    mask (:func:`impedance_basis`), bare copper otherwise. What a solve targets
    and what a verdict is taken on."""
    masked = masked_z0_for(geo, width_mm)
    return _z0_for(geo, width_mm)[0] if masked is None else masked


def line_zdiff_for(geo: dict, width_mm: float, gap_mm: float) -> float:
    """:func:`line_z0_for` for an edge-coupled pair."""
    masked = masked_zdiff_for(geo, width_mm, gap_mm)
    return differential_z0_for(geo, width_mm, gap_mm) if masked is None else masked


def masked_eps_eff_for(geo: dict, width_mm: float) -> float | None:
    """Effective permittivity under the solder mask ``geo`` declares (SR-3147),
    from the boundary-element solve that gives :func:`masked_z0_for` its ratio
    (:func:`.line_models.microstrip_mask_eps_eff`): what sets the DELAY of a
    masked outer-layer line. ``None`` when no mask is declared, the mask is
    outside the mask model's range, or the width is outside the microstrip
    model's (the delay then stays on the bare-copper figure)."""
    if impedance_basis(geo) != BASIS_MASKED or geometry_out_of_range(geo, width_mm):
        return None
    mask = geometry_mask(geo)
    return line_models.microstrip_mask_eps_eff(
        width_mm, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"],
        mask.thickness_mm, mask.eps_r, mask.over_laminate_mm)


def _coplanar_masked_eps_eff(geo: dict, width_mm: float, gap_mm: float) -> float | None:
    """``eps_eff_masked`` of :func:`coplanar_reading`; ``None`` where the bare
    cross-section is refused as well as where the coated one is."""
    try:
        return coplanar_reading(geo, width_mm, gap_mm).get("eps_eff_masked")
    except OutsideModelRange:
        return None


def delay_reading(geo: dict, width_mm: float, eps_eff: float,
                  coplanar_gap_mm: float | None = None) -> dict:
    """What a reader reports for the DELAY of one trace beside its bare-copper
    ``eps_eff`` (SR-3147), the way :func:`line_reading` does for the impedance:

    * on an outer layer, ``delay_basis`` — ``"masked"`` | ``"bare_copper"``,
      the figure that is the line's — and, under a declared mask the model can
      read, ``eps_eff_masked``;
    * ``line_eps_eff`` — the figure the basis names (``eps_eff`` itself on an
      inner layer and where the mask or the width is outside the model).

    A grounded-coplanar trace (``coplanar_gap_mm``) reads its masked figure
    from :func:`coplanar_reading` (SR-3304). Unrounded; never raises (a delay is
    reportable for a trace whose impedance was refused)."""
    out: dict = {"line_eps_eff": eps_eff}
    if geo.get("kind") != "microstrip":
        return out
    masked = (_coplanar_masked_eps_eff(geo, width_mm, coplanar_gap_mm)
              if coplanar_gap_mm else masked_eps_eff_for(geo, width_mm))
    out["delay_basis"] = BASIS_BARE if masked is None else BASIS_MASKED
    if masked is not None:
        out["eps_eff_masked"] = out["line_eps_eff"] = masked
    return out


def reading_fields(reading: dict, digits: int = 2) -> dict:
    """The keys a READER adds beside its bare ``z0_ohm`` / ``z0_diff_ohm``,
    rounded, from a :func:`line_reading`: ``impedance_basis`` on an outer
    layer and, when a mask is declared, the masked figure, the ``mask`` and
    any ``mask_status`` / ``mask_reason`` (``mask_model`` on a grounded-coplanar
    trace, SR-3304). ``{}`` on an inner layer."""
    out = {k: reading[k] for k in ("impedance_basis", "mask", "mask_model", "mask_status",
                                   "mask_reason") if k in reading}
    for key in ("z0_masked_ohm", "z0_diff_masked_ohm"):
        if key in reading:
            out[key] = None if reading[key] is None else round(reading[key], digits)
    return out


def solved_for_fields(reading: dict, digits: int = 2) -> dict:
    """What a SOLVE record says about the figure it targeted, from the
    :func:`line_reading` of the solved geometry: on an outer layer
    ``solved_for`` (``"masked"`` | ``"bare_copper"``) and, when a mask is
    declared, ``mask`` plus the two figures side by side
    (``achieved_bare_ohm``, ``achieved_masked_ohm``). ``{}`` on an inner layer."""
    if "impedance_basis" not in reading:
        return {}
    out = {"solved_for": reading["impedance_basis"]}
    if "mask" in reading:
        bare = reading.get("z0_ohm", reading.get("z0_diff_ohm"))
        masked = reading.get("z0_masked_ohm", reading.get("z0_diff_masked_ohm"))
        out.update(mask=reading["mask"], achieved_bare_ohm=round(bare, digits),
                   achieved_masked_ohm=None if masked is None else round(masked, digits))
        if "mask_reason" in reading:
            out["mask_reason"] = reading["mask_reason"]
    return out


def line_reading(geo: dict, width_mm: float, gap_mm: float | None = None) -> dict:
    """What a reader reports for one trace (or one pair, with ``gap_mm``):

    * ``z0_ohm`` (``z0_diff_ohm`` for a pair) — bare copper, always;
    * on an outer layer, ``impedance_basis`` — ``"masked"`` | ``"bare_copper"``,
      the figure that is the line's impedance — and, when the stackup declares
      a mask, ``z0_masked_ohm`` (``z0_diff_masked_ohm``) and the ``mask``. A
      declared mask the mask model cannot read gives ``None`` with a
      ``mask_status`` and ``mask_reason``, and the basis falls back to bare;
    * ``line_ohm`` — the figure the basis names (the bare one on an inner layer).

    Unrounded. Raises :class:`OutsideModelRange` when the bare cross-section
    itself is refused."""
    key = "z0_ohm" if gap_mm is None else "z0_diff_ohm"
    bare = (_z0_for(geo, width_mm)[0] if gap_mm is None
            else differential_z0_for(geo, width_mm, gap_mm))
    out: dict = {key: bare, "line_ohm": bare}
    basis = impedance_basis(geo)
    if basis is None:
        return out
    out["impedance_basis"] = basis
    mask = geometry_mask(geo)
    if mask is None:
        return out
    masked_key = "z0_masked_ohm" if gap_mm is None else "z0_diff_masked_ohm"
    out["mask"] = mask.to_dict()
    if basis == BASIS_MASKED:
        out[masked_key] = out["line_ohm"] = bare * _mask_ratio(geo, width_mm, gap_mm)
    else:
        out.update({masked_key: None, "mask_status": OutsideModelRange.status,
                    "mask_reason": "; ".join(mask_out_of_range(geo))})
    return out


def geometry_out_of_range(geo: dict, width_mm: float | None,
                          gap_mm: float | None = None) -> list[str]:
    """What puts a trace of ``width_mm`` (a pair at ``gap_mm``) on ``geo``
    outside its impedance model's validated range; ``[]`` when it is inside."""
    t = geo["copper_thickness_mm"]
    if geo["kind"] == "microstrip":
        return line_models.out_of_range(
            "microstrip", width_mm, geo["height_mm"], t, geo["eps_r"], gap_mm=gap_mm)
    h1, h2, e1, e2 = _sides(geo)
    return line_models.out_of_range("stripline", width_mm, h1, t, e1, h2, e2, gap_mm)


def geometry_model(geo: dict, differential: bool = False) -> str:
    """The name of the model that reads ``geo`` (a :mod:`.line_models` constant)."""
    if geo["kind"] == "microstrip":
        return (line_models.DIFF_MICROSTRIP_MODEL if differential
                else line_models.MICROSTRIP_MODEL)
    return (line_models.DIFF_STRIPLINE_MODEL if differential
            else line_models.STRIPLINE_MODEL)


def _line_z0(geo: dict, width_mm: float) -> tuple[float, float]:
    """``(Z0, εeff)`` on ``geo``, no range check."""
    t = geo["copper_thickness_mm"]
    if geo["kind"] == "microstrip":
        # εeff from the same Hammerstad-Jensen model as Z0, copper thickness
        # included (SR-3164; the thin form read 1-8 % high on catalog boards).
        return (microstrip_z0(width_mm, geo["height_mm"], t, geo["eps_r"]),
                line_models.microstrip_eps_eff_hj(width_mm, geo["height_mm"], t,
                                                  geo["eps_r"]))
    h1, h2, e1, e2 = _sides(geo)
    return line_models.offset_stripline(width_mm, h1, h2, t, e1, e2)


def _pair_zdiff(geo: dict, width_mm: float, gap_mm: float) -> float:
    t = geo["copper_thickness_mm"]
    if geo["kind"] == "microstrip":
        return differential_z0_microstrip(width_mm, geo["height_mm"], t, gap_mm,
                                          geo["eps_r"])
    h1, h2, e1, e2 = _sides(geo)
    return 2.0 * line_models.offset_stripline_pair(width_mm, gap_mm, h1, h2, t, e1, e2)[0]


def differential_z0_for(geo: dict, width_mm: float, gap_mm: float) -> float:
    """Zdiff (Ω) of an edge-coupled pair on a :func:`layer_geometry`, at the
    trace's own offset. Raises :class:`OutsideModelRange` rather than return a
    figure the model was never validated for."""
    bad = geometry_out_of_range(geo, width_mm, gap_mm)
    if bad:
        raise OutsideModelRange(geometry_model(geo, differential=True), bad)
    return _pair_zdiff(geo, width_mm, gap_mm)


def _z0_for(geo: dict, width_mm: float,
            coplanar_gap_mm: Optional[float] = None) -> tuple[float, float]:
    """(Z0 Ω, εeff) for a single trace on the resolved geometry.

    ``coplanar_gap_mm`` (SR-497) switches a surface trace to the grounded-coplanar
    model. It has to be supplied by the caller: coplanar-ness is not derivable
    from the stackup, and recognising a flanking same-layer pour from the routed
    geometry is a separate problem (see ``openems/region.py``'s note on
    carved-coplanar strips).

    Raises :class:`OutsideModelRange` (a ``ValueError``) when the microstrip /
    stripline / coplanar cross-section is outside the range its model was
    validated on (SR-3037, SR-3331): a reader reports that as a refusal, never as
    a number.
    """
    t = geo["copper_thickness_mm"]
    eps_r = geo["eps_r"]
    if coplanar_gap_mm and geo["kind"] == "microstrip":
        return _coplanar_bare(width_mm, coplanar_gap_mm, geo["height_mm"], t, eps_r)
    bad = geometry_out_of_range(geo, width_mm)
    if bad:
        raise OutsideModelRange(geometry_model(geo), bad)
    return _line_z0(geo, width_mm)
