"""Phase 7c D1 follow-up — single-pole Debye dispersive dielectric loss.

The shipped D1 loss model approximates dielectric loss with a *constant* bulk
conductivity (``kappa = 2π·f_eval·ε₀·εr·tanδ``).  That fixes tan δ at exactly
one frequency (``f_eval``) but is badly wrong elsewhere: because
``kappa`` is frequency-independent, the constant-κ tan δ goes as ``1/f`` —
roughly **5× too high near DC and 2× too low at the top of the band**
(at ``f_eval = 5 GHz`` it reads 0.10 at 1 GHz and 0.010 at 10 GHz against a
datasheet-flat 0.020).  Dielectric attenuation ``α_d ∝ f·tan δ`` therefore
under-predicts at the band edge — the ~5× gap PHASES D1 calls out.

The honest fix is a **dispersive** permittivity ``ε_r(f)`` so that tan δ is
reproduced *across* the band, not only at one point.  openEMS/CSXCAD has a
native first-class Debye material (``CSPropDebyeMaterial``), so we don't have to
fake dispersion with a static κ.  Its convention (verified against
``CSXCAD/matlab/CalcDebyeMaterial.m``) is

    ε(f) = ε_∞  −  j·κ/(2π f ε₀)  +  Σ_n  Δε_n / (1 + j·2π f·τ_n)

i.e. a high-frequency permittivity ``ε_∞`` plus, per pole ``n``, a relaxation
strength ``Δε_n`` and relaxation time ``τ_n`` (the optional κ DC-conductivity
term we leave at 0 — conductor loss is modelled separately by the
ConductingSheet trace).  This module is **pure math + the openEMS convention**,
no FDTD: it derives the single-pole ``(ε_∞, Δε, τ)`` from a datasheet
``(Dk, Df, f0)`` and evaluates the complex ε_r(f), so the model is fully
unit-testable without the engine.

Single-pole derivation
-----------------------
Write ``x = ω₀·τ`` with ``ω₀ = 2π f0``.  For one pole,

    ε'(ω)  = ε_∞ + Δε / (1 + (ωτ)²)            (real part)
    ε''(ω) = Δε · ωτ / (1 + (ωτ)²)             (loss part)
    tan δ  = ε'' / ε'

We have two datasheet targets (``ε'(ω₀) = Dk`` and ``tan δ(ω₀) = Df``) and three
unknowns, so one convention fixes the pole.  We place the relaxation **at f0**
(``τ = 1/ω₀`` ⇒ ``x = 1``).  That is the frequency of maximum ε'' where
``dε''/dx = Δε(1−x²)/(1+x²)² = 0`` — so tan δ is *locally flat* around f0,
the best a single pole can do against a flat-tan δ laminate.  At ``x = 1``:

    ε''(ω₀) = Δε/2 = Df·Dk   ⇒   Δε   = 2·Df·Dk
    ε'(ω₀)  = ε_∞ + Δε/2 = Dk ⇒   ε_∞  = Dk·(1 − Df)

This hits ``Dk`` and ``Df`` exactly at f0 and gives the correct (causal) Debye
dispersion: ε' falls monotonically with frequency, ε'' peaks at f0.

Honest accuracy note
---------------------
A single Debye pole is *not* a flat-tan δ model — real FR4 is closer to flat,
which needs the wideband Djordjević–Sarkar (multi-pole / log) form.  Across a
1→10 GHz decade the single pole still tracks a flat ``Df`` far better than
constant-κ (e.g. at 10 GHz: flat target 0.020, Debye 0.0162, constant-κ 0.010),
but it rolls tan δ off on both sides of f0.  Pick ``f0`` at the band centre (or
the frequency you care most about) for the best fit.  Multi-pole / Djordjević is
left as the next refinement (``debye_params_*`` already returns a list of poles
so a future caller can stack them).

Multi-pole Djordjević–Sarkar (wideband Debye)
---------------------------------------------
The single-pole limitation above is removed by :func:`djordjevic_sarkar_params`,
which stacks **N log-spaced Debye poles** across a target band ``[f_low, f_high]``
to hold tan δ approximately *flat* (as real FR4 is), instead of peaking at one
f0.  The construction is the standard causal **Djordjević–Sarkar wideband Debye**
model:

  A. Djordjević, R. Biljić, V. Likar-Smiljanić, T. Sarkar, "Wideband
     frequency-domain characterization of FR-4 and time-domain causality,"
     IEEE Trans. EMC, vol. 43, no. 4, pp. 662-667, Nov. 2001.
  (See also the closed-form continuous-spectrum result reproduced in many SI
   texts, e.g. Simonovich, "Practical Fiber-Weave Effect Modeling," and the
   continuous → discrete-pole discretization used by ADS / Polar Si9000.)

Idea.  A *continuous* uniform distribution of relaxation times between
``τ_high = 1/(2π f_high)`` and ``τ_low = 1/(2π f_low)`` produces a complex ε(ω)
whose loss part ε''(ω) is constant (flat tan δ) across the band — the integral

    ε(ω) = ε_∞ + Δε_tot · [ ln((1 + jωτ_low)/(1 + jωτ_high)) / ln(τ_low/τ_high) ]

has, for ``ω`` inside the band, ε'' ≈ (π/2)·Δε_tot / ln(τ_low/τ_high) = const.
We discretize that continuous log-distribution into ``n_poles`` equal-weight
Debye poles at log-spaced frequencies; each pole carries the same ``Δε_n`` and a
``τ_n = 1/(2π f_n)``.  The total strength ``Δε_tot`` is then solved so the summed
tan δ equals ``Df`` at the band-geometric-centre, and ε_∞ is solved so Re ε
equals ``Dk`` there.  This is the discrete-pole form actually accepted by
CSXCAD's ``CSPropDebyeMaterial`` (which the engine integrates as a sum of poles),
and the discretization error shows up as a tan δ *ripple* between adjacent poles
plus a droop at the edges of the pole span.

How many poles — measured (issue SR-1110)
---------------------------------------
The controlling variable is **not** ``n_poles`` but the log-frequency *spacing*
between adjacent poles, ``span/(n_poles − 1)`` decades over the guard-widened
span ``span = log10(f_high/f_low) + 2·guard_decades``.  Max
``|tan δ − Df| / Df`` over the default band (Dk 4.4 / Df 0.02, 1.581-15.81 GHz,
so a 3-decade pole span), 60 log-spaced sample points:

    n_poles     1     2     3     4     5     6     7     8    12    20
    max err   43%   73%   31%   13%  4.5%  2.7%  3.1%  3.2%  3.6%  4.0%
    dec/pole    —  3.00  1.50  1.00  0.75  0.60  0.50  0.43  0.27  0.16

Two things there are not intuitive, and together they are why
:data:`MAX_POLE_SPACING_DECADES` exists:

* **``n_poles=2`` is worse than one pole and wrong in the other direction** —
  it reads tan δ 0.0346 against a 0.020 target, over-predicting dielectric loss
  by 1.7×.  An under-resolved fit does not degrade toward "the old single-pole
  behaviour"; it invents a lossier laminate.
* **Convergence is non-monotonic**, so "more poles is safer" is false.  The
  error bottoms at ~0.5-0.6 decades/pole and then creeps back *up* to a plateau
  set by the ``guard_decades`` overhang, not by the pole count.

:func:`djordjevic_sarkar_params` therefore **refuses** a pole spacing coarser
than :data:`MAX_POLE_SPACING_DECADES` instead of returning a silently-2×-wrong
material; :func:`min_poles_for_band` computes the floor for a given band.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# Vacuum permittivity (F/m) — matches CalcDebyeMaterial.m's EPS0.
_EPS0 = 8.854187817620389e-12

#: The ``dielectric_model`` selectors the solver entry points accept (issue
#: SR-593).  ``"constant_kappa"`` is the default and stays the default; ``"debye"``
#: is the single-pole fit; ``"djordjevic"`` is the multi-pole
#: Djordjević–Sarkar wideband fit built by :func:`djordjevic_sarkar_params`.
#: Kept here so :mod:`kicad_mcp.openems.run` and :mod:`kicad_mcp.openems.export`
#: cannot drift apart on what is reachable.
DIELECTRIC_MODELS = ("constant_kappa", "debye", "djordjevic")

#: Default width of the ``"djordjevic"`` flat-tan δ band, in decades, when the
#: caller gives a fit frequency but no explicit band.
DEFAULT_DF_BAND_DECADES = 1.0

#: Coarsest log-frequency spacing between adjacent Djordjević–Sarkar poles, in
#: decades, that still keeps the *discretization* out of the tan δ error budget
#: (issue SR-1110).  Measured over Dk 4.4 / Df 0.02 and bands 0.3-3 decades wide:
#: at ≥ 1 decade/pole the max band error is 12-73 %; at ≤ 0.75 decades/pole it
#: falls to the few-percent plateau that ``guard_decades`` (not the pole count)
#: sets.  0.75 decades/pole ≈ 1.33 poles per decade of the guard-widened span,
#: which is ``n_poles >= 5`` for the default 1-decade band.
MAX_POLE_SPACING_DECADES = 0.75


def min_poles_for_band(f_low_hz: float, f_high_hz: float,
                       guard_decades: float = 1.0,
                       max_spacing_decades: float = MAX_POLE_SPACING_DECADES,
                       ) -> int:
    """Fewest Djordjević–Sarkar poles that *resolve* ``[f_low_hz, f_high_hz]``.

    The poles are log-spaced over the span widened by ``guard_decades`` on each
    side, so ``span = log10(f_high/f_low) + 2·guard_decades`` decades carry
    ``n_poles`` poles at ``span/(n_poles − 1)`` decades apart.  This returns the
    smallest ``n_poles`` holding that spacing at or under
    ``max_spacing_decades`` — the floor
    :func:`djordjevic_sarkar_params` enforces (issue SR-1110).  Never returns less
    than 2: one pole is a single relaxation at the band centre, which is the
    ``"debye"`` model, not a flat-tan δ fit.
    """
    if f_low_hz <= 0 or f_high_hz <= f_low_hz:
        msg = (f"min_poles_for_band needs 0 < f_low < f_high, got "
               f"({f_low_hz}, {f_high_hz})")
        raise ValueError(msg)
    if max_spacing_decades <= 0:
        msg = f"max_spacing_decades must be > 0, got {max_spacing_decades}"
        raise ValueError(msg)
    span = math.log10(f_high_hz / f_low_hz) + 2.0 * guard_decades
    return max(2, math.ceil(span / max_spacing_decades - 1e-9) + 1)


def resolve_df_band(df_band_hz, f_center_hz: float,
                    decades: float = DEFAULT_DF_BAND_DECADES,
                    ) -> tuple[float, float]:
    """Normalize the ``"djordjevic"`` flat-tan δ band to ``(f_low, f_high)``.

    ``df_band_hz`` is either an explicit ``(f_low, f_high)`` pair or ``None``.
    When it is ``None`` the band is the ``decades``-wide span **geometrically
    centred** on ``f_center_hz`` — i.e. ``sqrt(f_low·f_high) == f_center_hz``,
    which is exactly the frequency :func:`djordjevic_sarkar_params` matches
    (Dk, Df) at.  That keeps the multi-pole model pinned to the same single
    frequency the constant-κ and single-pole paths pin to, so the only thing
    that changes between models is the behaviour *away* from it.

    Raises ``ValueError`` for a malformed or non-physical band.
    """
    if df_band_hz is None:
        if f_center_hz <= 0:
            msg = f"f_center_hz must be > 0 to derive a band, got {f_center_hz}"
            raise ValueError(msg)
        if decades <= 0:
            msg = f"decades must be > 0, got {decades}"
            raise ValueError(msg)
        half = 10.0 ** (decades / 2.0)
        return (f_center_hz / half, f_center_hz * half)
    try:
        f_low, f_high = (float(df_band_hz[0]), float(df_band_hz[1]))
    except (TypeError, IndexError, ValueError) as exc:
        msg = (f"df_band_hz must be a (f_low_hz, f_high_hz) pair, "
               f"got {df_band_hz!r}")
        raise ValueError(msg) from exc
    if f_low <= 0 or f_high <= f_low:
        msg = (f"df_band_hz must satisfy 0 < f_low < f_high, "
               f"got ({f_low}, {f_high})")
        raise ValueError(msg)
    return (f_low, f_high)


@dataclass(frozen=True)
class DebyeParams:
    """openEMS single-/multi-pole Debye parameters.

    ``eps_inf`` is the ε_∞ base permittivity; ``poles`` is a list of
    ``(eps_delta, tau)`` pairs (one per relaxation).  ``kappa`` is the optional
    static-conductivity term (S/m), left at 0 here — conductor loss is the
    ConductingSheet's job.  These map directly onto CSXCAD's
    ``CSPropDebyeMaterial``: base ``epsilon = eps_inf`` + per-order
    ``eps_delta`` / ``eps_relax``.
    """
    eps_inf: float
    poles: tuple[tuple[float, float], ...]   # (eps_delta, tau_seconds) per pole
    kappa: float = 0.0
    # Provenance (the datasheet target this was fit to) for reporting.
    target_dk: float = 0.0
    target_df: float = 0.0
    f0_hz: float = 0.0

    @property
    def order(self) -> int:
        return len(self.poles)


def debye_params_from_dk_df(dk: float, df: float, f0_hz: float) -> DebyeParams:
    """Single-pole Debye ``(ε_∞, Δε, τ)`` from a datasheet ``(Dk, Df, f0)``.

    ``dk`` is the relative permittivity (real part) quoted at ``f0_hz``; ``df``
    is the loss tangent (tan δ) quoted at the same frequency.  Returns a
    :class:`DebyeParams` whose single pole reproduces both *exactly* at ``f0``
    (verify with :func:`debye_eps`) with the relaxation placed at ``f0`` so
    tan δ is locally flat there.

    Raises ``ValueError`` for non-physical inputs (``dk ≤ 1``, ``df < 0``,
    ``f0 ≤ 0``) or if the loss is so large that ε_∞ would go non-physical
    (``df ≥ 1`` ⇒ ε_∞ ≤ 0).
    """
    if f0_hz <= 0:
        raise ValueError(f"f0_hz must be > 0, got {f0_hz}")
    if dk <= 1.0:
        raise ValueError(f"dk (relative permittivity) must be > 1, got {dk}")
    if df < 0:
        raise ValueError(f"df (loss tangent) must be >= 0, got {df}")
    if df >= 1.0:
        raise ValueError(
            f"df={df} >= 1 would drive ε_∞ <= 0 — single-pole Debye can't "
            "represent a loss tangent that large at this Dk"
        )
    w0 = 2.0 * math.pi * f0_hz
    tau = 1.0 / w0                 # x = ω0·τ = 1 → tan δ locally flat at f0
    eps_delta = 2.0 * df * dk      # ε'' = Δε/2 = Df·Dk at x=1
    eps_inf = dk - eps_delta / 2.0  # = Dk·(1 − Df)
    return DebyeParams(
        eps_inf=eps_inf,
        poles=((eps_delta, tau),),
        kappa=0.0,
        target_dk=dk,
        target_df=df,
        f0_hz=f0_hz,
    )


def djordjevic_sarkar_params(
    dk: float,
    df: float,
    f_low_hz: float,
    f_high_hz: float,
    n_poles: int = 8,
    guard_decades: float = 1.0,
    allow_underresolved: bool = False,
) -> DebyeParams:
    """Multi-pole Djordjević–Sarkar (wideband Debye) fit for a *flat* tan δ.

    Stacks ``n_poles`` equal-strength Debye relaxations at log-spaced
    frequencies so the summed tan δ stays approximately flat ≈ ``df`` across the
    whole evaluation band ``[f_low_hz, f_high_hz]`` (unlike the single-pole
    :func:`debye_params_from_dk_df`, which peaks at one f0 and rolls off either
    side).  ``dk`` (Re ε) and ``df`` (tan δ) are the datasheet values, taken to
    hold across the band; they are matched exactly at the band **geometric
    centre** ``f_c = sqrt(f_low·f_high)`` and held near-flat elsewhere.

    Construction — discrete form of the continuous Djordjević–Sarkar
    log-distribution (Djordjević et al., IEEE T-EMC 2001; see module docstring):

    1. The continuous model's flat ε'' comes from relaxation times *uniformly
       distributed in log* over a span that extends **beyond** the evaluation
       band — without that overhang the edge poles have no neighbours to hold up
       the loss and tan δ droops at the band edges.  We therefore log-space the
       poles over ``[f_low/10^g, f_high·10^g]`` where ``g = guard_decades`` (1
       decade by default), and only require flatness on the *interior*
       ``[f_low, f_high]``.  ``τ_n = 1/(2π f_n)``.
    2. Each pole carries the *same* relaxation strength ``δ`` (equal-weight
       discretization of the uniform-in-log relaxation-time density that makes
       ε'' flat).  Total strength ``Δε_tot = n_poles·δ``.
    3. Solve at the band centre ``f_c`` so the *summed* model reproduces
       (Dk, Df):  with unit-strength basis sums
       ``S' = Σ Re[1/(1+jω_c τ_n)]`` and ``S'' = Σ −Im[1/(1+jω_c τ_n)]``,

           ε'(f_c)  = ε_∞ + δ·S'  = Dk
           ε''(f_c) =        δ·S'' = Df·Dk

       gives ``δ = Df·Dk / S''`` and ``ε_∞ = Dk − δ·S'``.

    Returns a :class:`DebyeParams` with ``n_poles`` poles.  Raises ``ValueError``
    on non-physical inputs (mirrors :func:`debye_params_from_dk_df`), if the fit
    drives ε_∞ ≤ 0, or if ``n_poles`` under-resolves the band (below).

    Pole-count floor (issue SR-1110)
    ------------------------------
    ``n_poles`` is **not** a free accuracy/cost knob.  What controls the fit is
    the spacing ``span/(n_poles − 1)`` in decades, and convergence in
    ``n_poles`` is *non-monotonic*: measured on the default band, ``n_poles=2``
    over-predicts tan δ by 1.7× (0.0346 vs a 0.020 target) — worse than one pole
    **and in the opposite direction**, so it will not read as "the old
    behaviour".  A spacing coarser than :data:`MAX_POLE_SPACING_DECADES`
    therefore raises ``ValueError`` naming :func:`min_poles_for_band`'s minimum
    rather than returning a silently-wrong material.  On the default 1-decade
    band (3-decade pole span) that floor is ``n_poles >= 5``; the measured
    optimum is 6-8 (2.7-3.2 % max error), and past ~10 poles the error creeps
    *up* toward a plateau set by ``guard_decades``, not by the pole count — more
    poles is not safer, only more expensive (one CSXCAD Debye order each).

    ``allow_underresolved=True`` builds the coarse fit anyway; it exists so the
    SR-1110 flatness tests can *measure* the under-resolved regime, and is
    deliberately not reachable from the MCP tool surface.  For a deliberate
    single relaxation use ``dielectric_model="debye"`` /
    :func:`debye_params_from_dk_df`, which is what ``n_poles=1`` degenerates to
    (a single pole at f_c).
    """
    if f_low_hz <= 0 or f_high_hz <= 0:
        raise ValueError(
            f"f_low_hz/f_high_hz must be > 0, got {f_low_hz}, {f_high_hz}")
    if f_high_hz <= f_low_hz:
        raise ValueError(
            f"f_high_hz ({f_high_hz}) must be > f_low_hz ({f_low_hz})")
    if dk <= 1.0:
        raise ValueError(f"dk (relative permittivity) must be > 1, got {dk}")
    if df < 0:
        raise ValueError(f"df (loss tangent) must be >= 0, got {df}")
    if df >= 1.0:
        raise ValueError(
            f"df={df} >= 1 would drive ε_∞ <= 0 — Debye can't represent a loss "
            "tangent that large at this Dk")
    if n_poles < 1:
        raise ValueError(f"n_poles must be >= 1, got {n_poles}")
    if guard_decades < 0:
        raise ValueError(f"guard_decades must be >= 0, got {guard_decades}")

    n_min = min_poles_for_band(f_low_hz, f_high_hz, guard_decades)
    if n_poles < n_min and not allow_underresolved:
        span = math.log10(f_high_hz / f_low_hz) + 2.0 * guard_decades
        if n_poles == 1:
            detail = ("a single relaxation sits at the band centre and rolls "
                      "tan δ off on both sides (43 % low at the band edge)")
        else:
            detail = (f"{n_poles} poles over a {span:.3g}-decade pole span is "
                      f"{span / (n_poles - 1):.3g} decades/pole, coarser than "
                      f"the {MAX_POLE_SPACING_DECADES}-decade floor")
        msg = (
            f"n_poles={n_poles} under-resolves the flat-tan δ fit over "
            f"[{f_low_hz:.4g}, {f_high_hz:.4g}] Hz: {detail}. The result is "
            "NOT flat — measured up to 73 % off, and n_poles=2 over-predicts "
            "tan δ by 1.7x (worse than one pole, and in the opposite "
            f"direction). Use n_poles >= {n_min}, or narrow df_band_hz, or "
            "select dielectric_model='debye' for a deliberate single pole. "
            "(allow_underresolved=True measures the coarse fit on purpose)"
        )
        raise ValueError(msg)

    f_c = math.sqrt(f_low_hz * f_high_hz)
    w_c = 2.0 * math.pi * f_c

    # Poles log-spaced over the band *widened* by the guard overhang on each
    # side (the continuous Djordjević–Sarkar distribution extends beyond the
    # evaluation band so the interior stays flat).  ``n_poles==1`` collapses to
    # a single pole at the band centre.
    f_pole_lo = f_low_hz / (10.0 ** guard_decades)
    f_pole_hi = f_high_hz * (10.0 ** guard_decades)
    if n_poles == 1:
        f_poles = [f_c]
    else:
        log_lo = math.log(f_pole_lo)
        log_hi = math.log(f_pole_hi)
        step = (log_hi - log_lo) / (n_poles - 1)
        f_poles = [math.exp(log_lo + k * step) for k in range(n_poles)]
    taus = [1.0 / (2.0 * math.pi * fp) for fp in f_poles]

    # Unit-strength basis sums of the pole responses at the band centre.
    s_real = 0.0   # Σ Re[1/(1+jω_c τ)]
    s_imag = 0.0   # Σ −Im[1/(1+jω_c τ)]  (loss, positive)
    for tau in taus:
        denom = 1.0 + (w_c * tau) ** 2
        s_real += 1.0 / denom
        s_imag += (w_c * tau) / denom

    if s_imag <= 0:
        raise ValueError("degenerate pole layout produced zero loss sum")

    delta = (df * dk) / s_imag          # equal strength per pole
    eps_inf = dk - delta * s_real
    if eps_inf <= 0:
        raise ValueError(
            f"fit drove ε_∞={eps_inf:.4g} <= 0 (Df too large for this Dk/band "
            "with this pole count)")

    poles = tuple((delta, tau) for tau in taus)
    return DebyeParams(
        eps_inf=eps_inf,
        poles=poles,
        kappa=0.0,
        target_dk=dk,
        target_df=df,
        f0_hz=f_c,
    )


def layer_debye_params(layer, *, f0_hz: float | None = None) -> DebyeParams:
    """Single-pole Debye fit for a resolved dielectric ``layer``.

    Exposes :func:`debye_params_from_dk_df` for a board-spec ``StackupLayer``
    (here since SR-3087, not in the spec model: core may not import em). Uses the
    layer's (possibly material-resolved) ``epsilon_r``/``loss_tangent`` as the
    datasheet Dk/Df. ``f0_hz`` defaults
    to the layer's material-preset characterization frequency (or 1 GHz).
    Raises ``ValueError`` if the layer has no resolved Dk/Df.
    """
    from silkroute.core.authoring.board_spec_model import _MATERIALS

    if layer.epsilon_r is None or layer.loss_tangent is None:
        raise ValueError(
            f"layer {layer.name!r} has no resolved epsilon_r/loss_tangent to "
            f"fit a Debye model (set them explicitly or via a material preset)")
    if f0_hz is None:
        preset = _MATERIALS.get(layer.material) if layer.material else None
        f0_hz = (preset or {}).get("f0_hz") or 1.0e9
    return debye_params_from_dk_df(layer.epsilon_r, layer.loss_tangent, f0_hz)


def debye_eps(f_hz: float, params: DebyeParams) -> complex:
    """Complex relative permittivity ε_r(f) of a Debye material.

    Uses openEMS's convention (``CalcDebyeMaterial.m``):

        ε(f) = ε_∞ − j·κ/(2π f ε₀) + Σ_n Δε_n / (1 + j·2π f·τ_n)

    The returned complex value has a **negative imaginary part** for a lossy
    dielectric (``ε = ε' − j·ε''`` with ε'' > 0), so tan δ = −Im/Re ≥ 0.
    """
    if f_hz <= 0:
        raise ValueError(f"f_hz must be > 0, got {f_hz}")
    w = 2.0 * math.pi * f_hz
    eps = complex(params.eps_inf, 0.0)
    if params.kappa:
        eps -= 1j * params.kappa / (w * _EPS0)
    for eps_delta, tau in params.poles:
        eps += eps_delta / (1.0 + 1j * w * tau)
    return eps


def debye_tan_delta(f_hz: float, params: DebyeParams) -> float:
    """Loss tangent tan δ(f) = ε''/ε' = −Im(ε)/Re(ε) for the Debye material."""
    eps = debye_eps(f_hz, params)
    return -eps.imag / eps.real


def constant_kappa_tan_delta(f_hz: float, dk: float, df: float,
                             f_eval_hz: float) -> float:
    """tan δ(f) of the legacy *constant-κ* model, for comparison/reporting.

    The shipped D1 path sets ``κ = 2π·f_eval·ε₀·Dk·Df`` and holds it constant,
    so tan δ(f) = κ/(2π f ε₀ Dk) = Df·(f_eval/f) — exact at ``f_eval``, rolling
    as ``1/f`` everywhere else.  Provided here so tests/reports can show the
    band-edge error the Debye model removes without re-deriving κ by hand.
    """
    kappa = 2.0 * math.pi * f_eval_hz * _EPS0 * dk * df
    return kappa / (2.0 * math.pi * f_hz * _EPS0 * dk)


def attach_debye_material(csx, name: str, params: DebyeParams):
    """Create a CSXCAD ``CSPropDebyeMaterial`` from :class:`DebyeParams`.

    Returns the property handle (call ``.AddBox(...)`` on it like any material).
    Imports CSXCAD lazily so this module stays importable without the bindings;
    raises ``RuntimeError`` with the install pointer if they're absent.
    """
    try:
        from CSXCAD.CSProperties import CSPropDebyeMaterial
    except Exception as exc:   # pragma: no cover - only without bindings
        raise RuntimeError(
            "CSXCAD not importable — see OpenEMSBackend.available() / "
            "design/phase_7c_openems_scope.md for the install recipe"
        ) from exc
    pset = csx.GetParameterSet()
    prop = CSPropDebyeMaterial(pset, order=params.order)
    prop.SetName(name)
    prop.SetMaterialProperty(epsilon=params.eps_inf, kappa=params.kappa)
    for n, (eps_delta, tau) in enumerate(params.poles):
        prop.SetDispersiveMaterialProperty(n, eps_delta=eps_delta, eps_relax=tau)
    csx.AddProperty(prop)
    return prop


def max_timestep_for_poles(params: DebyeParams) -> float:
    """Largest FDTD timestep at which openEMS still integrates EVERY pole (SR-1183).

    ``Operator_Ext_LorentzMaterial`` enables a Debye pole only when
    ``tau > 2*dt`` and **silently skips** the rest — one line on stderr, then a
    material that is *less lossy than the one you asked for*, reported as a
    successful solve. A multi-pole stack spans decades of tau (the flat-tan δ
    band is guard-widened by a decade on each side), so it is always the fastest
    pole that is at risk, and the wider the band the worse it gets.

    Margins on the shipped rigs are real but not generous — the default band at
    a 5 GHz fit needs ``dt < 5.0e-13 s`` against the coupon's 9.7e-14 s (5×),
    and at a 2.45 GHz fit it needs ``dt < 1.0e-12 s`` against the IFA rig's
    ~6.5e-13 s (1.6×). Coarsen the mesh or widen ``df_band_hz`` and the top
    poles go quietly.

    Returns ``inf`` for a pole-free (pure-kappa) material.
    """
    if not params.poles:
        return float("inf")
    return min(tau for _, tau in params.poles) / 2.0


def tan_delta_profile(
    dk: float,
    df: float,
    *,
    dielectric_model: str,
    f_eval_hz: float,
    f_min_hz: float,
    f_max_hz: float,
    df_band_hz: tuple | None = None,
    n_poles: int = 8,
    n_samples: int = 41,
) -> dict:
    """What tan δ the chosen model *actually presents* over ``[f_min, f_max]``.

    Every loss model here matches the datasheet ``(Dk, Df)`` exactly at
    ``f_eval_hz`` and differs only away from it, so a caller who reads only
    ``loss_tangent`` back out of a result learns nothing about the loss that was
    simulated. This is the number that makes the choice legible at the call
    site instead of in a docstring (issue SR-593): the tan δ at band edges and
    spot frequencies, the worst-case error against the flat datasheet ``Df``,
    and a one-line ``caveat`` naming it.

    Measured on the shipped 50 Ω coupon (SR-593, dielectric loss only, α from the
    de-embedded |S21| deficit) this table predicts the FDTD α_d it describes:
    constant-κ came back frequency-*flat* — 4.9× the flat-tan δ answer at 1 GHz
    and 0.50× at 10 GHz — while the 8-pole Djordjević fit tracked it to within
    ~10 % across the whole decade.

    Returns ``{model, f_eval_hz, band_hz, tan_delta_target, tan_delta_at,
    tan_delta_at_band_edges, max_err_pct, worst_at_hz, caveat}``.
    """
    if dielectric_model not in DIELECTRIC_MODELS:
        msg = (f"dielectric_model must be one of "
               f"{', '.join(repr(m) for m in DIELECTRIC_MODELS)}, "
               f"got {dielectric_model!r}")
        raise ValueError(msg)
    lo, hi = (float(f_min_hz), float(f_max_hz))
    if lo <= 0 or hi <= lo:
        msg = f"need 0 < f_min < f_max, got ({f_min_hz}, {f_max_hz})"
        raise ValueError(msg)

    params = None
    if dielectric_model == "debye":
        params = debye_params_from_dk_df(dk, df, f_eval_hz)
    elif dielectric_model == "djordjevic":
        band = resolve_df_band(df_band_hz, f_eval_hz)
        params = djordjevic_sarkar_params(dk, df, band[0], band[1],
                                          n_poles=n_poles)

    def at(f: float) -> float:
        if params is None:
            return constant_kappa_tan_delta(f, dk, df, f_eval_hz)
        return debye_tan_delta(f, params)

    # Log-spaced sweep: the error of every one of these models is a function of
    # log f, so a linear grid would under-sample exactly where it is worst.
    step = (math.log10(hi) - math.log10(lo)) / max(1, n_samples - 1)
    grid = [10.0 ** (math.log10(lo) + i * step) for i in range(n_samples)]
    worst_f, worst_err = lo, 0.0
    for f in grid:
        err = abs(at(f) - df) / df * 100.0
        if err > worst_err:
            worst_f, worst_err = f, err

    spots = {f"{f / 1e9:g}GHz": round(at(f), 6)
             for f in (1e8, 1e9, 2e9, 5e9, 10e9) if lo <= f <= hi}
    edge_lo, edge_hi = at(lo), at(hi)

    def ratio(v: float) -> str:
        return f"{v / df:.2f}x"

    if dielectric_model == "constant_kappa":
        caveat = (
            f"constant_kappa holds κ fixed, so tan δ rolls as 1/f: "
            f"{ratio(edge_lo)} the {df:g} target at {lo / 1e9:.3g} GHz and "
            f"{ratio(edge_hi)} at {hi / 1e9:.3g} GHz (exact only at "
            f"{f_eval_hz / 1e9:.3g} GHz). A datasheet-flat laminate wants "
            f"dielectric_model='djordjevic'.")
    elif dielectric_model == "debye":
        caveat = (
            f"a single Debye pole peaks at {f_eval_hz / 1e9:.3g} GHz and rolls "
            f"tan δ off on BOTH sides: {ratio(edge_lo)} the {df:g} target at "
            f"{lo / 1e9:.3g} GHz and {ratio(edge_hi)} at {hi / 1e9:.3g} GHz. "
            f"A datasheet-flat laminate wants dielectric_model='djordjevic'.")
    else:
        caveat = (
            f"djordjevic holds tan δ flat to within {worst_err:.1f}% of the "
            f"{df:g} target over {lo / 1e9:.3g}-{hi / 1e9:.3g} GHz "
            f"({n_poles} poles).")

    extra: dict = {}
    if params is not None:
        # SR-1183: the engine drops poles faster than 2*dt without failing.
        extra["max_timestep_s"] = max_timestep_for_poles(params)
        extra["n_poles"] = params.order
        caveat = (f"{caveat} Needs an FDTD timestep below "
                  f"{extra['max_timestep_s']:.2e} s or openEMS silently drops "
                  f"its fastest pole; its realized loss also runs "
                  f"~10% above the requested tan δ.")

    return {
        "model": dielectric_model,
        "f_eval_hz": float(f_eval_hz),
        **extra,
        "band_hz": [lo, hi],
        "tan_delta_target": float(df),
        "tan_delta_at": spots,
        "tan_delta_at_band_edges": [round(edge_lo, 6), round(edge_hi, 6)],
        "max_err_pct": round(worst_err, 1),
        "worst_at_hz": float(worst_f),
        "caveat": caveat,
    }
