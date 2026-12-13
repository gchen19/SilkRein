"""Phase 7c D1 follow-up — multi-pole Djordjević–Sarkar (wideband Debye) tests.

The single-pole Debye model (``debye_params_from_dk_df``) reproduces (Dk, Df)
exactly at one frequency but rolls tan δ off on both sides — at the edges of a
1→10 GHz decade it is ~40-60 % low.  Real FR4 has an approximately *flat* tan δ.
The Djordjević–Sarkar construction (``djordjevic_sarkar_params``) stacks N
log-spaced Debye poles (with a guard overhang beyond the band, per the
continuous causal model) so the summed tan δ stays flat across the whole band.

Test layout
-----------
Pure math (no FDTD; always run in CI):
  - test_ds_matches_target_at_band_centre   — Re ε(f_c)==Dk and tan δ(f_c)==Df exactly
  - test_ds_flat_across_band                — tan δ within ±10 % of Df across 1-10 GHz
  - test_ds_beats_single_pole_at_edges       — at 1 & 10 GHz multi-pole closer to Df
  - test_ds_more_poles_flatter               — denser poles ⇒ smaller max deviation
  - test_ds_flatness_vs_n_poles_table        — (SR-1110) the measured n → max-error
                                                table, pinned, incl. the n=2 blow-up
  - test_ds_flatness_is_band_width_not_band_position — the table is scale-free
  - test_ds_convergence_is_not_monotonic     — (SR-1110) why a floor, not a nudge
  - test_min_poles_for_band_tracks_the_span  — (SR-1110) the floor formula
  - test_ds_refuses_underresolved_n_poles    — (SR-1110) the refusal, and what it says
  - test_ds_default_eight_poles_is_untouched — the floor changes no default number
  - test_ds_dispersion_monotonic             — Re ε(f) decreases with f (causal)
  - test_ds_eps_imag_sign_is_lossy           — Im ε < 0, tan δ ≥ 0 across band
  - test_ds_pole_count_and_taus              — N poles, equal Δε, τ log-spaced w/ guard
  - test_ds_params_round_trip                — varied laminates recover (Dk, Df) at f_c
  - test_ds_param_validation                 — bad inputs raise ValueError
  - test_ds_single_pole_degenerates          — n_poles=1 → single pole at f_c
  - test_csxcad_ds_material                   — (skip-guarded) attach_debye_material
                                                wires all N poles into CSPropDebyeMaterial
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from kicad_mcp.openems.debye import (
    MAX_POLE_SPACING_DECADES, DebyeParams, attach_debye_material, debye_eps,
    debye_params_from_dk_df, debye_tan_delta, djordjevic_sarkar_params,
    min_poles_for_band,
)
from tests.conftest import requires_openems_bindings

_DK = 4.4          # FR4 relative permittivity
_DF = 0.02         # FR4 loss tangent (flat target)
_FLO = 1e9         # band low edge
_FHI = 10e9        # band high edge
_FC = math.sqrt(_FLO * _FHI)   # geometric band centre ≈ 3.16 GHz

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


def _band_freqs(n=40):
    return np.geomspace(_FLO, _FHI, n)


def _max_band_err(n_poles, f_low=_FLO, f_high=_FHI, npts=60,
                  dk=_DK, df=_DF, **kw):
    """max |tan δ − Df| / Df over ``npts`` log-spaced points in the band.

    The single number the SR-1110 pole-count floor is about. ``allow_underresolved``
    is on so this can measure the regime the product code refuses.
    """
    p = djordjevic_sarkar_params(dk, df, f_low, f_high, n_poles=n_poles,
                                 allow_underresolved=True, **kw)
    tds = np.array([debye_tan_delta(f, p)
                    for f in np.geomspace(f_low, f_high, npts)])
    return float(np.max(np.abs(tds - df)) / df)


#: Issue SR-1110 — measured max band error vs ``n_poles`` for the 1-decade band
#: (3-decade guard-widened pole span), Dk 4.4 / Df 0.02, 60 log-spaced points.
#: Pinned so a change to the pole layout, the guard, or the strength solve has
#: to restate the physics rather than quietly re-shape tan δ.
_FLATNESS_TABLE = {
    1: 0.4343, 2: 0.7307, 3: 0.3063, 4: 0.1272, 5: 0.0452, 6: 0.0271,
    7: 0.0307, 8: 0.0323, 9: 0.0338, 10: 0.0348, 11: 0.0357, 12: 0.0365,
    16: 0.0386, 20: 0.0399,
}


# ---------------------------------------------------------------------------
# Pure-math Djordjević–Sarkar tests — no FDTD engine, run everywhere
# ---------------------------------------------------------------------------


def test_ds_matches_target_at_band_centre():
    """The multi-pole fit reproduces (Dk, Df) EXACTLY at the band centre f_c."""
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=8)
    eps = debye_eps(_FC, p)
    assert eps.real == pytest.approx(_DK, rel=1e-9)
    assert debye_tan_delta(_FC, p) == pytest.approx(_DF, rel=1e-9)
    assert p.f0_hz == pytest.approx(_FC)
    assert (p.target_dk, p.target_df) == (_DK, _DF)


def test_ds_flat_across_band():
    """tan δ stays within ±10 % of the flat target Df across the WHOLE band —
    where the single pole rolls off by 40-60 %."""
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=8)
    tds = np.array([debye_tan_delta(f, p) for f in _band_freqs()])
    max_dev = np.max(np.abs(tds - _DF)) / _DF
    assert max_dev < 0.10, f"max tan δ deviation {max_dev:.1%} should be < 10 %"
    # Sample several explicit frequencies the single pole gets badly wrong.
    for f in (1e9, 2e9, 5e9, 10e9):
        assert abs(debye_tan_delta(f, p) - _DF) / _DF < 0.10


def test_ds_beats_single_pole_at_edges():
    """At the band edges (where the single pole rolls off) the multi-pole fit
    is much closer to the flat target Df."""
    mp = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=8)
    sp = debye_params_from_dk_df(_DK, _DF, _FC)   # single pole at band centre
    for f in (_FLO, _FHI):
        err_mp = abs(debye_tan_delta(f, mp) - _DF)
        err_sp = abs(debye_tan_delta(f, sp) - _DF)
        assert err_mp < err_sp, (
            f"@{f/1e9:.1f}GHz multipole err {err_mp:.5f} should beat "
            f"single-pole {err_sp:.5f}")
    # The single pole is genuinely far off at the edges (>30 %); multipole near.
    assert abs(debye_tan_delta(_FHI, sp) - _DF) / _DF > 0.30
    assert abs(debye_tan_delta(_FHI, mp) - _DF) / _DF < 0.10


def test_ds_more_poles_flatter():
    """Denser pole spacing flattens the ripple: max band deviation falls (or
    holds) as n_poles grows past the under-resolved regime."""
    freqs = _band_freqs()

    def max_dev(n):
        # allow_underresolved: n=3 is below the SR-1110 floor on purpose here —
        # this test exists to show that it is under-resolved.
        p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=n,
                                     allow_underresolved=True)
        tds = np.array([debye_tan_delta(f, p) for f in freqs])
        return np.max(np.abs(tds - _DF)) / _DF

    d3, d5, d8 = max_dev(3), max_dev(5), max_dev(8)
    # Too few poles (3 over a guard-widened 3-decade span) is under-resolved
    # and droops at the edges; 5 and 8 are well-resolved and flat.
    assert d5 < d3, f"5 poles ({d5:.1%}) should beat under-resolved 3 ({d3:.1%})"
    assert d8 < 0.05 and d5 < 0.06
    # And the well-resolved fits are all comfortably flat.
    assert max(d5, d8) < 0.10


def test_ds_dispersion_monotonic():
    """Causal wideband Debye: Re ε(f) decreases monotonically with frequency."""
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=8)
    freqs = np.geomspace(1e7, 1e12, 80)
    re = np.array([debye_eps(f, p).real for f in freqs])
    assert np.all(np.diff(re) < 0), "Re ε(f) must fall monotonically (causal)"
    # Bounded by the static (Σ all Δε added) and ε_∞ limits.
    eps_static = p.eps_inf + sum(d for d, _ in p.poles)
    assert re[0] == pytest.approx(eps_static, rel=1e-2)
    assert re[-1] == pytest.approx(p.eps_inf, rel=1e-2)


def test_ds_eps_imag_sign_is_lossy():
    """ε = ε' − jε'' (Im ε < 0) and tan δ ≥ 0 everywhere in the band."""
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=8)
    for f in (_FLO, _FC, _FHI):
        eps = debye_eps(f, p)
        assert eps.imag < 0
        assert debye_tan_delta(f, p) > 0


def test_ds_pole_count_and_taus():
    """N equal-strength poles, τ log-spaced over the guard-widened band."""
    n = 8
    g = 1.0
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=n, guard_decades=g)
    assert isinstance(p, DebyeParams)
    assert p.order == n
    assert p.kappa == 0.0
    deltas = [d for d, _ in p.poles]
    taus = [t for _, t in p.poles]
    # equal Δε per pole (equal-weight discretization)
    assert all(d == pytest.approx(deltas[0]) for d in deltas)
    # τ are decreasing (highest-frequency pole has smallest τ) and log-spaced
    assert all(taus[i] > taus[i + 1] for i in range(len(taus) - 1))
    # pole frequencies span the guard-widened band exactly at the ends
    f_poles = [1.0 / (2 * math.pi * t) for t in taus]
    assert f_poles[0] == pytest.approx(_FLO / 10 ** g, rel=1e-9)
    assert f_poles[-1] == pytest.approx(_FHI * 10 ** g, rel=1e-9)
    # uniform in log
    log_steps = np.diff(np.log(f_poles))
    assert np.allclose(log_steps, log_steps[0])


@pytest.mark.parametrize("dk,df,flo,fhi", [
    (4.4, 0.02, 1e9, 10e9),
    (3.66, 0.0037, 1e9, 20e9),
    (10.2, 0.0023, 1e9, 6e9),
    (2.2, 0.0009, 5e9, 40e9),
])
def test_ds_params_round_trip(dk, df, flo, fhi):
    """(Dk, Df, band) → params → ε(f_c) recovers (Dk, Df) for varied laminates."""
    p = djordjevic_sarkar_params(dk, df, flo, fhi, n_poles=8)
    fc = math.sqrt(flo * fhi)
    eps = debye_eps(fc, p)
    assert eps.real == pytest.approx(dk, rel=1e-9)
    assert debye_tan_delta(fc, p) == pytest.approx(df, rel=1e-9)
    # and flat across the band to a few percent
    tds = np.array([debye_tan_delta(f, p) for f in np.geomspace(flo, fhi, 30)])
    assert np.max(np.abs(tds - df)) / df < 0.12


def test_ds_param_validation():
    """Non-physical inputs are rejected, not silently fudged."""
    with pytest.raises(ValueError):
        djordjevic_sarkar_params(4.4, 0.02, 0.0, 10e9)        # f_low <= 0
    with pytest.raises(ValueError):
        djordjevic_sarkar_params(4.4, 0.02, 10e9, 1e9)        # f_high <= f_low
    with pytest.raises(ValueError):
        djordjevic_sarkar_params(1.0, 0.02, 1e9, 10e9)        # dk <= 1
    with pytest.raises(ValueError):
        djordjevic_sarkar_params(4.4, -0.01, 1e9, 10e9)       # df < 0
    with pytest.raises(ValueError):
        djordjevic_sarkar_params(4.4, 1.5, 1e9, 10e9)         # df >= 1
    with pytest.raises(ValueError):
        djordjevic_sarkar_params(4.4, 0.02, 1e9, 10e9, n_poles=0)   # n_poles < 1
    with pytest.raises(ValueError):
        djordjevic_sarkar_params(4.4, 0.02, 1e9, 10e9, guard_decades=-1)


def test_ds_single_pole_degenerates():
    """n_poles=1 collapses to a single pole placed at the band centre, hitting
    (Dk, Df) exactly there like debye_params_from_dk_df(.., f_c)."""
    # Below the SR-1110 floor by construction — that is the point of the test.
    p1 = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=1,
                                  allow_underresolved=True)
    assert p1.order == 1
    eps = debye_eps(_FC, p1)
    assert eps.real == pytest.approx(_DK, rel=1e-9)
    assert debye_tan_delta(_FC, p1) == pytest.approx(_DF, rel=1e-9)
    # same pole as the single-pole entry point fit at f_c
    sp = debye_params_from_dk_df(_DK, _DF, _FC)
    assert p1.poles[0][0] == pytest.approx(sp.poles[0][0], rel=1e-9)
    assert p1.poles[0][1] == pytest.approx(sp.poles[0][1], rel=1e-9)


# ---------------------------------------------------------------------------
# Issue SR-1110 — the pole-count floor: flatness as a function of n, not plumbing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("n,expected", sorted(_FLATNESS_TABLE.items()))
def test_ds_flatness_vs_n_poles_table(n, expected):
    """The measured n → max-tan δ-error table, pinned (issue SR-1110).

    This is the assertion the old wiring test should have been making: the
    parameter's *physics*, not that ``params.order == n``. The table is what
    justifies :data:`MAX_POLE_SPACING_DECADES` — note n=2 at 73 % (tan δ 0.0346
    against a 0.020 target) sitting between n=1 at 43 % and n=3 at 31 %.
    """
    assert _max_band_err(n) == pytest.approx(expected, rel=0.02)


def test_ds_flatness_is_band_width_not_band_position():
    """The table is scale-free: only the band *width* in decades matters.

    So a floor expressed in decades-per-pole transfers to any band, and the
    1-10 GHz numbers here are the same numbers the 1.581-15.81 GHz default band
    produces in ``test_openems_djordjevic_wiring``.
    """
    for n in (2, 5, 8):
        assert _max_band_err(n, 1e9, 10e9) == pytest.approx(
            _max_band_err(n, 1.581e9, 15.81e9), rel=1e-6)


def test_ds_convergence_is_not_monotonic():
    """Why the guard is a floor and not "just use more poles".

    Both intuitions an agent would reach for are wrong: fewer poles does not
    degrade toward the single-pole answer (n=2 is worse than n=1 *and* on the
    other side of the target), and more poles is not monotonically better
    (error bottoms at n=6 then creeps back up to a guard-set plateau).
    """
    assert _max_band_err(2) > _max_band_err(1), "n=2 should be worse than n=1"
    # ...and wrong in the OPPOSITE direction — the reason it can't be mistaken
    # for pre-multipole behaviour.
    p2 = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=2,
                                  allow_underresolved=True)
    p1 = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=1,
                                  allow_underresolved=True)
    worst_2 = max((debye_tan_delta(f, p2) for f in _band_freqs()),
                  key=lambda t: abs(t - _DF))
    worst_1 = max((debye_tan_delta(f, p1) for f in _band_freqs()),
                  key=lambda t: abs(t - _DF))
    assert worst_2 > _DF * 1.7, f"n=2 should over-predict tan δ, got {worst_2}"
    assert worst_1 < _DF, f"n=1 should under-predict tan δ, got {worst_1}"
    # Past the knee more poles is worse, not better.
    assert _max_band_err(6) < _max_band_err(12) < _max_band_err(20)
    assert _max_band_err(6) == min(_max_band_err(n) for n in _FLATNESS_TABLE)


def test_min_poles_for_band_tracks_the_span():
    """The floor is a spacing rule over the guard-widened span, not a magic 5."""
    assert MAX_POLE_SPACING_DECADES == 0.75
    # 1 decade + 2×1 decade guard = 3 → ceil(3/0.75)+1 = 5.
    assert min_poles_for_band(_FLO, _FHI) == 5
    assert min_poles_for_band(1e9, 100e9) == 7        # 2-decade band, span 4
    assert min_poles_for_band(1e9, 1e12) == 8         # 3-decade band, span 5
    assert min_poles_for_band(1e9, 2e9) == 5          # narrow band, span ~3.3
    # Guard widening the span raises the floor with it.
    assert min_poles_for_band(_FLO, _FHI, guard_decades=0.0) == 3
    assert min_poles_for_band(_FLO, _FHI, guard_decades=2.0) == 8
    # Never below 2 — one pole is the "debye" model, not a flat fit.
    assert min_poles_for_band(1e9, 1.0001e9, guard_decades=0.0) == 2
    with pytest.raises(ValueError):
        min_poles_for_band(10e9, 1e9)
    with pytest.raises(ValueError):
        min_poles_for_band(1e9, 10e9, max_spacing_decades=0)


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_ds_refuses_underresolved_n_poles(n):
    """Below the floor the fit REFUSES rather than returning a wrong material.

    Every n this rejects is measured at ≥ 12 % max band error (n=2 at 73 %);
    every n it admits is measured at ≤ 4.6 %.
    """
    assert _max_band_err(n) > 0.12
    with pytest.raises(ValueError) as exc:
        djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=n)
    msg = str(exc.value)
    assert "n_poles >= 5" in msg, msg          # the actionable minimum
    assert "1.7x" in msg                       # the size of the error
    assert "allow_underresolved" in msg        # the deliberate way through
    assert "SR-1110" not in msg


@pytest.mark.parametrize("n", [5, 6, 8, 12, 20])
def test_ds_admitted_n_poles_are_flat(n):
    """Everything above the floor is flat to a few percent — the floor's claim."""
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=n)
    assert p.order == n
    assert _max_band_err(n) < 0.046


def test_ds_underresolved_escape_hatch_still_builds_the_same_fit():
    """``allow_underresolved`` only removes the refusal; it changes no number."""
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=8,
                                 allow_underresolved=True)
    assert p == djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=8)


def test_ds_default_eight_poles_is_untouched():
    """The floor must not perturb the default path — pinned to exact values.

    Recorded from the pre-SR-1110 code (``n_poles=8``, the shipped default): if
    any of these move, the floor changed a fit it had no business touching.
    """
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=8)
    assert p.order == 8
    deltas = [d for d, _ in p.poles]
    taus = [t for _, t in p.poles]
    assert p.eps_inf == 4.173473395986055                # exact, not approx
    assert deltas[0] == 0.0566316510034863
    assert all(d == deltas[0] for d in deltas)
    assert taus[0] == 1.5915494309189506e-09             # pole at f_low/10
    assert taus[-1] == 1.591549430918951e-12             # pole at f_high·10


# ---------------------------------------------------------------------------
# CSXCAD material wiring — skip-guarded (needs bindings, no FDTD run)
# ---------------------------------------------------------------------------


@requires_openems
def test_csxcad_ds_material():
    """attach_debye_material wires ALL N poles into a real CSPropDebyeMaterial
    and round-trips each (Δε_n, τ_n)."""
    from CSXCAD import ContinuousStructure
    from CSXCAD.CSProperties import CSPropDebyeMaterial

    n = 8
    p = djordjevic_sarkar_params(_DK, _DF, _FLO, _FHI, n_poles=n)
    csx = ContinuousStructure()
    prop = attach_debye_material(csx, "substrate_ds", p)
    assert isinstance(prop, CSPropDebyeMaterial)
    assert prop.GetDispersionOrder() == n
    assert prop.GetMaterialProperty("epsilon") == pytest.approx(p.eps_inf)
    for i, (eps_delta, tau) in enumerate(p.poles):
        assert prop.GetDispersiveMaterialProperty("eps_delta", i) == pytest.approx(
            eps_delta)
        assert prop.GetDispersiveMaterialProperty("eps_relax", i) == pytest.approx(
            tau)
    prop.AddBox([0, 0, 0], [1, 1, 1])
