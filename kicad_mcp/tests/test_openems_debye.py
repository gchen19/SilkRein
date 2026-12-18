"""Phase 7c D1 follow-up — single-pole Debye dispersive dielectric loss tests.

The shipped D1 dielectric model is a *constant* bulk conductivity κ set to hit
tan δ at one frequency; because κ is frequency-independent the implied tan δ
rolls as 1/f, under-predicting dielectric loss at the top of the band (~½ the
target tan δ at 10 GHz). The Debye model makes ε_r(f) dispersive so tan δ tracks
the datasheet across the band.

Test layout
-----------
Pure math (no FDTD; always run in CI):
  - test_debye_matches_target_at_f0       — tan δ(f0) == Df and Re ε(f0) == Dk exactly
  - test_debye_params_round_trip          — (Dk,Df,f0) → params → ε(f0) recovers (Dk,Df)
  - test_debye_dispersion_monotonic       — Re ε(f) decreases with f (causal Debye direction)
  - test_debye_loss_peaks_at_f0           — ε''(f) peaks at f0 (relaxation placed there)
  - test_debye_tracks_flat_tand_better    — at 10 GHz, Debye tan δ closer to flat Df than const-κ
  - test_debye_eps_imag_sign_is_lossy     — Im ε < 0 (ε = ε' − jε''), tan δ ≥ 0
  - test_debye_param_validation           — bad inputs raise ValueError
  - test_csxcad_debye_material            — (skip-guarded) attach_debye_material round-trips
                                            through CSXCAD's CSPropDebyeMaterial

Integration (runs the FDTD engine — slow, ~15 s each, skip without bindings):
  - test_debye_vs_constant_kappa_at_band_edge — dielectric-only: Debye S21 deficit at
        10 GHz is BOTH larger than constant-κ AND closer to the flat-tan δ analytic
        attenuation (the headline D1 fix). Sanity-checks 5 GHz where they agree.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.debye import (
    DebyeParams,
    attach_debye_material,
    constant_kappa_tan_delta,
    debye_eps,
    debye_params_from_dk_df,
    debye_tan_delta,
)
from kicad_mcp.openems.run import _analytic_alpha, simulate_microstrip
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
MICROSTRIP = (
    REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "microstrip_50ohm.kicad_pcb"
)

_DK = 4.4         # FR4 relative permittivity
_DF = 0.02        # FR4 loss tangent
_F0 = 5e9         # spec / fit frequency
_LINE_LEN_M = 0.040   # microstrip_50ohm.kicad_pcb trace length (40 mm)

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


# ---------------------------------------------------------------------------
# Pure-math Debye tests — no FDTD engine, run everywhere
# ---------------------------------------------------------------------------


def test_debye_matches_target_at_f0():
    """The single pole reproduces (Dk, Df) EXACTLY at the fit frequency."""
    p = debye_params_from_dk_df(_DK, _DF, _F0)
    eps = debye_eps(_F0, p)
    assert eps.real == pytest.approx(_DK, rel=1e-9)
    assert debye_tan_delta(_F0, p) == pytest.approx(_DF, rel=1e-9)
    # Derived params match the closed form: Δε = 2·Df·Dk, ε_∞ = Dk·(1−Df), τ=1/ω0.
    (eps_delta, tau), = p.poles
    assert eps_delta == pytest.approx(2 * _DF * _DK)
    assert p.eps_inf == pytest.approx(_DK * (1 - _DF))
    assert tau == pytest.approx(1.0 / (2 * math.pi * _F0))


@pytest.mark.parametrize("dk,df,f0", [
    (4.4, 0.02, 5e9), (3.66, 0.0037, 10e9), (10.2, 0.0023, 2.4e9),
    (4.5, 0.025, 1e9), (2.2, 0.0009, 28e9),
])
def test_debye_params_round_trip(dk, df, f0):
    """(Dk, Df, f0) → params → ε(f0) recovers (Dk, Df) for varied laminates."""
    p = debye_params_from_dk_df(dk, df, f0)
    eps = debye_eps(f0, p)
    assert eps.real == pytest.approx(dk, rel=1e-9)
    assert debye_tan_delta(f0, p) == pytest.approx(df, rel=1e-9)


def test_debye_dispersion_monotonic():
    """Causal Debye: real permittivity decreases monotonically with frequency."""
    p = debye_params_from_dk_df(_DK, _DF, _F0)
    freqs = np.geomspace(1e8, 1e11, 50)
    re = np.array([debye_eps(f, p).real for f in freqs])
    # strictly decreasing
    assert np.all(np.diff(re) < 0), "Re ε(f) must fall monotonically (Debye)"
    # bounded by the static (DC) and infinite limits
    assert re[0] == pytest.approx(p.eps_inf + p.poles[0][0], rel=1e-3)   # → ε_s
    assert re[-1] == pytest.approx(p.eps_inf, rel=1e-2)                  # → ε_∞


def test_debye_loss_peaks_at_f0():
    """ε''(f) is maximal at f0 (relaxation placed there ⇒ tan δ locally flat)."""
    p = debye_params_from_dk_df(_DK, _DF, _F0)
    def imag_loss(f):
        return -debye_eps(f, p).imag
    here = imag_loss(_F0)
    assert imag_loss(_F0 * 0.5) < here
    assert imag_loss(_F0 * 2.0) < here
    # locally flat: ε'' barely changes ±10 % around f0
    assert imag_loss(_F0 * 1.1) == pytest.approx(here, rel=0.02)
    assert imag_loss(_F0 * 0.9) == pytest.approx(here, rel=0.02)


def test_debye_tracks_flat_tand_better():
    """Headline fix: at the band edge the Debye tan δ is much closer to the flat
    datasheet Df than the constant-κ model, which has rolled off as 1/f.

    With the model fit at f0 = 5 GHz, at 10 GHz constant-κ gives ~½ the target
    tan δ (the ~5× α gap PHASES D1 calls out, since α_d ∝ f·tan δ and the low-f
    end is wildly over-predicted), while Debye stays within ~20 %.
    """
    p = debye_params_from_dk_df(_DK, _DF, _F0)
    f_hi = 10e9
    td_debye = debye_tan_delta(f_hi, p)
    td_ck = constant_kappa_tan_delta(f_hi, _DK, _DF, _F0)
    # constant-κ rolls to ~Df/2 at 2·f0
    assert td_ck == pytest.approx(_DF * _F0 / f_hi, rel=1e-6)
    assert td_ck < 0.6 * _DF                       # badly low
    assert td_debye > td_ck                         # Debye higher (more honest)
    # Debye within 20 % of the flat target; const-κ off by ~50 %.
    assert abs(td_debye - _DF) / _DF < 0.20
    assert abs(td_ck - _DF) / _DF > 0.45
    # And constant-κ over-predicts grossly at the LOW end (1 GHz → 5× target).
    assert constant_kappa_tan_delta(1e9, _DK, _DF, _F0) > 3 * _DF


def test_debye_eps_imag_sign_is_lossy():
    """ε = ε' − jε'' (negative imaginary part) ⇒ a lossy, passive material."""
    p = debye_params_from_dk_df(_DK, _DF, _F0)
    for f in (1e9, 5e9, 10e9):
        eps = debye_eps(f, p)
        assert eps.imag < 0, "lossy dielectric must have Im ε < 0"
        assert debye_tan_delta(f, p) > 0


def test_debye_param_validation():
    """Non-physical inputs are rejected, not silently fudged."""
    with pytest.raises(ValueError):
        debye_params_from_dk_df(4.4, 0.02, 0.0)      # f0 <= 0
    with pytest.raises(ValueError):
        debye_params_from_dk_df(1.0, 0.02, 5e9)      # dk <= 1
    with pytest.raises(ValueError):
        debye_params_from_dk_df(4.4, -0.01, 5e9)     # df < 0
    with pytest.raises(ValueError):
        debye_params_from_dk_df(4.4, 1.5, 5e9)       # df >= 1 → ε_∞ <= 0
    with pytest.raises(ValueError):
        debye_eps(0.0, debye_params_from_dk_df(4.4, 0.02, 5e9))


def test_debye_params_dataclass_shape():
    """DebyeParams carries provenance + the right pole count."""
    p = debye_params_from_dk_df(_DK, _DF, _F0)
    assert isinstance(p, DebyeParams)
    assert p.order == 1
    assert p.kappa == 0.0
    assert (p.target_dk, p.target_df, p.f0_hz) == (_DK, _DF, _F0)


@requires_openems
def test_csxcad_debye_material():
    """attach_debye_material builds a real CSPropDebyeMaterial that round-trips
    its (ε_∞, Δε, τ) through CSXCAD's accessors."""
    from CSXCAD import ContinuousStructure
    from CSXCAD.CSProperties import CSPropDebyeMaterial

    p = debye_params_from_dk_df(_DK, _DF, _F0)
    csx = ContinuousStructure()
    prop = attach_debye_material(csx, "substrate", p)
    assert isinstance(prop, CSPropDebyeMaterial)
    assert prop.GetDispersionOrder() == 1
    assert prop.GetMaterialProperty("epsilon") == pytest.approx(p.eps_inf)
    assert prop.GetDispersiveMaterialProperty("eps_delta", 0) == pytest.approx(
        p.poles[0][0])
    assert prop.GetDispersiveMaterialProperty("eps_relax", 0) == pytest.approx(
        p.poles[0][1])
    # It's attachable like a normal material.
    prop.AddBox([0, 0, 0], [1, 1, 1])


# ---------------------------------------------------------------------------
# Integration test — runs the FDTD engine (dielectric-only, ~15-30 s)
# ---------------------------------------------------------------------------


@pytest.mark.openems
@requires_openems
def test_debye_vs_constant_kappa_at_band_edge():
    """The validation that matters: dielectric-only, Debye reproduces the
    band-edge loss BETTER than constant-κ.

    Isolating the dielectric (``copper_conductivity`` left None ⇒ PEC trace) so
    the only difference between runs is the εr model. We compare three runs at
    5 GHz (where both models hit tan δ = Df by construction) and 10 GHz (where
    constant-κ has rolled to ~Df/2):

      * lossless (PEC + εr only)                          — baseline |S21|
      * constant-κ (the shipped D1 default)               — under-loss at 10 GHz
      * Debye dispersive (this work)                      — tracks tan δ

    Assertions:
      1. Both lossy runs sit below lossless (energy decays — sanity).
      2. At 10 GHz the Debye S21 deficit is LARGER than constant-κ's
         (constant-κ under-predicts there).
      3. At 10 GHz the Debye deficit is CLOSER to the flat-tan δ analytic
         dielectric attenuation (α_d·L ≈ 1.19 dB over 40 mm) than constant-κ.
      4. At 5 GHz the two models agree to within tolerance (both fit there).
    """
    assert MICROSTRIP.is_file(), "run examples/phase_7c_openems/make_microstrip.py"

    common = dict(
        f_max_hz=10e9, lambda_frac=50, nr_timesteps=30000,
        end_criteria=1e-4, n_freq=401,
    )
    r_ll = simulate_microstrip(MICROSTRIP, **common)
    r_ck = simulate_microstrip(
        MICROSTRIP, loss_tangent=_DF, dielectric_model="constant_kappa",
        df_f0_hz=_F0, **common,
    )
    r_db = simulate_microstrip(
        MICROSTRIP, loss_tangent=_DF, dielectric_model="debye",
        df_f0_hz=_F0, **common,
    )
    assert r_ll["ok"], r_ll.get("error")
    assert r_ck["ok"], r_ck.get("error")
    assert r_db["ok"], r_db.get("error")
    for r in (r_ll, r_ck, r_db):                # #257: grade every run first
        assert_run_healthy(r)

    # The Debye run reports the model + the tan δ it actually produces.
    assert r_db["loss_model"]["dielectric_model"] == "debye"
    assert "debye" in r_db["loss_model"]
    assert r_ck["loss_model"]["dielectric_model"] == "constant_kappa"

    freqs = np.array(r_ll["freq_hz"])
    s21_ll = np.array(r_ll["s21_db"])
    s21_ck = np.array(r_ck["s21_db"])
    s21_db = np.array(r_db["s21_db"])

    def deficit_at(s21_lossy, f_target):
        idx = np.argmin(np.abs(freqs - f_target))
        return float(s21_ll[idx] - s21_lossy[idx])   # +ve = below lossless

    # analytic flat-tan δ dielectric attenuation over the line (reference truth)
    rows = _analytic_alpha(
        f_max_hz=10e9, z0=r_ll["analytic"]["z0_ohm"], eps_r=_DK,
        eps_eff=r_ll["analytic"]["eps_eff"], w_m=0.33e-3, t_m=0.035e-3,
        sigma=None, tan_delta=_DF,
    )
    analytic_L = {r["freq_hz"]: r["alpha_d_db_per_m"] * _LINE_LEN_M for r in rows}

    # (1) both lossy below lossless at 10 GHz
    d_ck_10 = deficit_at(s21_ck, 10e9)
    d_db_10 = deficit_at(s21_db, 10e9)
    assert d_ck_10 > 0 and d_db_10 > 0, (
        f"lossy not below lossless @10GHz: ck={d_ck_10:.3f} db={d_db_10:.3f}")

    # (2) Debye predicts MORE loss than constant-κ at the band edge
    assert d_db_10 > d_ck_10 + 0.05, (
        f"@10GHz Debye deficit {d_db_10:.3f} dB should exceed constant-κ "
        f"{d_ck_10:.3f} dB — constant-κ under-predicts here")

    # (3) Debye deficit is closer to the flat-tan δ analytic α_d·L at 10 GHz
    target_10 = analytic_L[10e9]
    err_ck = abs(d_ck_10 - target_10)
    err_db = abs(d_db_10 - target_10)
    assert err_db < err_ck, (
        f"@10GHz Debye should be closer to analytic {target_10:.3f} dB: "
        f"|Debye−an|={err_db:.3f} vs |ck−an|={err_ck:.3f} dB "
        f"(Debye={d_db_10:.3f}, ck={d_ck_10:.3f})")

    # (4) at 5 GHz both models hit tan δ = Df, so deficits agree closely
    d_ck_5 = deficit_at(s21_ck, 5e9)
    d_db_5 = deficit_at(s21_db, 5e9)
    assert abs(d_db_5 - d_ck_5) < 0.25, (
        f"@5GHz models should agree (both fit tan δ there): "
        f"ck={d_ck_5:.3f} db={d_db_5:.3f} dB")
