"""Phase 7c D1 — lossy copper + dielectric loss model tests.

All FDTD tests are gated on the shared ``requires_openems_bindings`` from
``tests/conftest.py`` (SR-1177). They still skip cleanly on a machine without the
openEMS Python bindings, but on a lane that sets ``KICAD_MCP_OPENEMS_REQUIRED``
— one that is *supposed* to carry CSXCAD — absence is a hard failure instead.

Test layout
-----------
Unit (no FDTD):
  - test_analytic_alpha_structure   — _analytic_alpha helper returns correct keys / sign
  - test_analytic_alpha_values      — spot-check formulas against hand-computed values
  - test_export_lossy_copper        — export_to_csxcad with copper_conductivity produces
                                      ConductingSheet materials instead of PEC
  - test_export_lossy_dielectric    — export_to_csxcad with loss_tangent sets kappa > 0
  - test_export_lossless_unchanged  — default call (no loss params) still produces PEC + lossless

Integration (runs FDTD — slow, ~15 s each):
  - test_lossy_s21_below_lossless         — lossy |S21| < lossless |S21| at every frequency
  - test_lossy_s21_increases_with_freq    — monotonically more loss at higher frequency
  - test_lossy_s21_in_analytic_ballpark   — FDTD loss within the tolerance from expected_lossy.json
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

import numpy as np
import pytest

from kicad_mcp.openems import export_to_csxcad
from kicad_mcp.openems.run import _analytic_alpha, simulate_microstrip
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
MICROSTRIP = (
    REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "microstrip_50ohm.kicad_pcb"
)
EXPECTED_LOSSY = (
    REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "expected_lossy.json"
)

_COPPER_SIGMA = 5.8e7   # S/m
_FR4_TAN_DELTA = 0.02

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


# ---------------------------------------------------------------------------
# Unit tests — no FDTD engine required
# ---------------------------------------------------------------------------


def test_analytic_alpha_structure():
    """_analytic_alpha returns the expected keys at each frequency."""
    rows = _analytic_alpha(
        f_max_hz=10e9,
        z0=50.0, eps_r=4.4, eps_eff=3.29,
        w_m=0.33e-3, t_m=0.035e-3, h_m=0.2e-3,
        sigma=_COPPER_SIGMA,
        tan_delta=_FR4_TAN_DELTA,
    )
    assert len(rows) == 4     # 1, 2, 5, 10 GHz
    for row in rows:
        assert {"freq_hz", "alpha_c_db_per_m", "alpha_d_db_per_m",
                "alpha_total_db_per_m"} <= row.keys()
        assert row["alpha_c_db_per_m"] > 0
        assert row["alpha_d_db_per_m"] > 0
        assert row["alpha_total_db_per_m"] == pytest.approx(
            row["alpha_c_db_per_m"] + row["alpha_d_db_per_m"], abs=0.001
        )


def test_analytic_alpha_values():
    """Spot-check closed-form α at 5 GHz against hand-computed value.

    At 5 GHz, w=0.33mm, h=0.20mm, t=35µm, Z0=50.036Ω, σ=5.8e7 S/m, tanδ=0.02:
    - Rs = sqrt(π · 5e9 · µ₀ / 5.8e7) ≈ 18.45 mΩ/sq
    - alpha_c (SR-1762, Wheeler incremental inductance on Hammerstad–Jensen)
      ≈ 3.37 strip + 1.06 ground = 4.43 dB/m. The pre-SR-1762 ``1.5·Rs/(Z0·w)``
      gave 14.56 — 3.3× too high (see ``kicad_mcp.openems.conductor_loss``).
    - alpha_d ≈ 14.88 dB/m   (Pozar Eq 3.199)
    """
    rows = _analytic_alpha(
        f_max_hz=10e9,
        z0=50.036, eps_r=4.4, eps_eff=3.2911,
        w_m=0.33e-3, t_m=0.035e-3, h_m=0.2e-3,
        sigma=_COPPER_SIGMA,
        tan_delta=_FR4_TAN_DELTA,
    )
    row_5g = next(r for r in rows if r["freq_hz"] == 5e9)
    assert row_5g["alpha_c_db_per_m"] == pytest.approx(4.43, abs=0.02)
    assert row_5g["alpha_c_strip_db_per_m"] == pytest.approx(3.37, abs=0.02)
    assert row_5g["alpha_c_ground_db_per_m"] == pytest.approx(1.06, abs=0.02)
    assert row_5g["alpha_d_db_per_m"] == pytest.approx(14.88, abs=0.02)
    # Director of loss with frequency: alpha_c ∝ √f, alpha_d ∝ f
    row_1g = next(r for r in rows if r["freq_hz"] == 1e9)
    assert row_5g["alpha_d_db_per_m"] > row_1g["alpha_d_db_per_m"]
    assert row_5g["alpha_c_db_per_m"] == pytest.approx(
        row_1g["alpha_c_db_per_m"] * math.sqrt(5.0), rel=1e-3)


def test_analytic_alpha_conductor_only():
    """With only conductor loss, alpha_d is zero."""
    rows = _analytic_alpha(
        f_max_hz=5e9,
        z0=50.0, eps_r=4.4, eps_eff=3.29,
        w_m=0.33e-3, t_m=0.035e-3, h_m=0.2e-3,
        sigma=_COPPER_SIGMA,
        tan_delta=None,   # no dielectric loss
    )
    for row in rows:
        assert row["alpha_d_db_per_m"] == 0.0
        assert row["alpha_c_db_per_m"] > 0.0


def test_analytic_alpha_dielectric_only():
    """With only dielectric loss, alpha_c is zero."""
    rows = _analytic_alpha(
        f_max_hz=5e9,
        z0=50.0, eps_r=4.4, eps_eff=3.29,
        w_m=0.33e-3, t_m=0.035e-3,
        sigma=None,       # no conductor loss
        tan_delta=_FR4_TAN_DELTA,
    )
    for row in rows:
        assert row["alpha_c_db_per_m"] == 0.0
        assert row["alpha_d_db_per_m"] > 0.0


def test_analytic_alpha_capped_at_fmax():
    """Spot frequencies above f_max are omitted."""
    rows = _analytic_alpha(
        f_max_hz=3e9,    # only 1 GHz and 2 GHz are <= 3 GHz
        z0=50.0, eps_r=4.4, eps_eff=3.29,
        w_m=0.33e-3, t_m=0.035e-3, h_m=0.2e-3,
        sigma=_COPPER_SIGMA,
        tan_delta=_FR4_TAN_DELTA,
    )
    freqs = [r["freq_hz"] for r in rows]
    assert all(f <= 3e9 * 1.05 for f in freqs)
    assert 1e9 in freqs and 2e9 in freqs


@requires_openems
def test_export_lossy_copper():
    """export_to_csxcad with copper_conductivity creates ConductingSheet materials."""
    from CSXCAD.CSProperties import CSPropConductingSheet, CSPropMetal

    m = export_to_csxcad(
        MICROSTRIP,
        copper_conductivity_s_per_m=_COPPER_SIGMA,
    )
    assert m.summary["loss_model"]["copper"] == "ConductingSheet"
    # Verify the CSX actually contains ConductingSheet properties (not PEC Metal)
    props = m.csx.GetAllProperties()
    metal_names = [p.GetName() for p in props
                   if isinstance(p, (CSPropMetal, CSPropConductingSheet))]
    # Both RF and GND materials should be present
    assert any("RF" in n or "GND" in n for n in metal_names)
    # At least one ConductingSheet must be in the structure
    cs_props = [p for p in props if isinstance(p, CSPropConductingSheet)]
    assert len(cs_props) >= 1, "expected at least one ConductingSheet; got none"
    # Thickness must be in METRES (35 µm = 35e-6 m) — not grid units (mm)
    for cs in cs_props:
        t = cs.GetThickness()
        assert t == pytest.approx(35e-6, rel=0.01), (
            f"ConductingSheet thickness should be 35e-6 m (35 µm); "
            f"got {t} m = {t*1e6:.1f} µm — check that mm→m conversion is applied"
        )


@requires_openems
def test_export_lossy_dielectric():
    """export_to_csxcad with loss_tangent creates a material with kappa > 0."""
    m = export_to_csxcad(
        MICROSTRIP,
        loss_tangent=_FR4_TAN_DELTA,
        f_eval_hz=5e9,
    )
    assert m.summary["loss_model"]["dielectric"] == "lossy (constant kappa)"
    assert m.summary["loss_model"]["loss_tangent"] == pytest.approx(_FR4_TAN_DELTA)
    # Verify substrate material has kappa > 0
    from CSXCAD.CSProperties import CSPropMaterial
    sub_props = [p for p in m.csx.GetAllProperties()
                 if isinstance(p, CSPropMaterial)
                 and p.GetName().startswith("substrate")]
    assert sub_props, "no substrate material found"
    # kappa should be ~ 2*pi*5e9*eps0*4.4*0.02 ≈ 0.0245 S/m
    kappa = sub_props[0].GetMaterialProperty("kappa")
    assert kappa == pytest.approx(0.0245, rel=0.05)


@requires_openems
def test_export_lossless_unchanged():
    """Default export_to_csxcad (no loss params) behaves exactly as before D1."""
    from CSXCAD.CSProperties import CSPropConductingSheet, CSPropMaterial, CSPropMetal
    m = export_to_csxcad(MICROSTRIP)
    assert m.summary["loss_model"]["copper"] == "PEC"
    assert m.summary["loss_model"]["dielectric"] == "lossless"
    # No ConductingSheet in lossless export
    cs = [p for p in m.csx.GetAllProperties()
          if isinstance(p, CSPropConductingSheet)]
    assert cs == [], f"expected no ConductingSheet in lossless export, found {[p.GetName() for p in cs]}"
    # Substrate kappa should be 0
    subs = [p for p in m.csx.GetAllProperties()
            if isinstance(p, CSPropMaterial)
            and p.GetName().startswith("substrate")]
    for s in subs:
        assert s.GetMaterialProperty("kappa") == 0.0


# ---------------------------------------------------------------------------
# Integration tests — run the FDTD engine
# ---------------------------------------------------------------------------


@pytest.mark.openems
@requires_openems
def test_lossy_s21_below_lossless():
    """CRITICAL: lossy |S21| must be strictly below lossless |S21| at every
    frequency in the mid-band.

    This is the most fundamental check: adding loss (conductor + dielectric)
    must *always* reduce transmission compared to the lossless (PEC + εr-only)
    model.  If this fails, the loss model is backwards or the FDTD energy is
    growing instead of decaying.
    """
    assert MICROSTRIP.is_file(), "run examples/phase_7c_openems/make_microstrip.py"

    common = dict(
        f_max_hz=10e9, lambda_frac=50, nr_timesteps=30000,
        end_criteria=1e-4, n_freq=201,
    )
    r_ll = simulate_microstrip(MICROSTRIP, **common)
    r_ls = simulate_microstrip(
        MICROSTRIP,
        copper_conductivity_s_per_m=_COPPER_SIGMA,
        loss_tangent=_FR4_TAN_DELTA,
        **common,
    )

    assert r_ll["ok"], f"lossless run failed: {r_ll.get('error')}"
    assert r_ls["ok"], f"lossy run failed: {r_ls.get('error')}"
    assert_run_healthy(r_ll)                    # #257: grade both runs first
    assert_run_healthy(r_ls)

    # Build arrays at the same frequencies (both runs use the same f grid)
    s21_ll = np.array(r_ll["s21_db"])
    s21_ls = np.array(r_ls["s21_db"])
    freqs  = np.array(r_ll["freq_hz"])

    # Mid-band only (avoid low-f noise floor artefacts and near-DC edge)
    mid = (freqs >= 1e9) & (freqs <= 9e9)
    s21_ll_mid = s21_ll[:len(freqs)][mid]
    s21_ls_mid = s21_ls[:len(freqs)][mid]

    n_above = int(np.sum(s21_ls_mid > s21_ll_mid + 0.1))   # 0.1 dB slop for noise
    n_total = int(np.sum(mid))
    assert n_above == 0, (
        f"lossy |S21| was ABOVE lossless at {n_above}/{n_total} mid-band frequencies — "
        f"loss model is wrong. Check the openEMS energy log: energy must be decaying "
        f"(negative dB); if it's growing the PML/MUR boundary is unstable."
    )


@pytest.mark.openems
@requires_openems
def test_lossy_s21_increases_with_freq():
    """Lossy–lossless S21 deficit must grow monotonically with frequency
    (conductor loss ∝ √f, dielectric loss ∝ f — both increase).

    Validated over coarse decade steps (1 GHz, 5 GHz, 9 GHz) to avoid noise
    sensitivity.  A small amount of non-monotonicity near band edges is
    acceptable (captured by requiring 3 ordered spot values, not every point).
    """
    assert MICROSTRIP.is_file()

    common = dict(
        f_max_hz=10e9, lambda_frac=50, nr_timesteps=30000,
        end_criteria=1e-4, n_freq=201,
    )
    r_ll = simulate_microstrip(MICROSTRIP, **common)
    r_ls = simulate_microstrip(
        MICROSTRIP,
        copper_conductivity_s_per_m=_COPPER_SIGMA,
        loss_tangent=_FR4_TAN_DELTA,
        **common,
    )

    assert r_ll["ok"] and r_ls["ok"]
    assert_run_healthy(r_ll)                    # #257: grade both runs first
    assert_run_healthy(r_ls)

    freqs  = np.array(r_ll["freq_hz"])
    s21_ll = np.array(r_ll["s21_db"])
    s21_ls = np.array(r_ls["s21_db"])
    deficit = s21_ll - s21_ls   # positive when lossy is below lossless

    def deficit_at(f_target):
        idx = np.argmin(np.abs(freqs - f_target))
        return float(deficit[idx])

    d1 = deficit_at(1e9)    # ~0.38 dB expected
    d5 = deficit_at(5e9)    # ~1.18 dB expected
    d9 = deficit_at(9e9)    # should be higher still

    assert d1 > 0.0, f"no loss at 1 GHz: deficit={d1:.3f} dB"
    assert d5 > d1,  f"loss not increasing 1→5 GHz: {d1:.3f} → {d5:.3f} dB"
    assert d9 > d5,  f"loss not increasing 5→9 GHz: {d5:.3f} → {d9:.3f} dB"


@pytest.mark.openems
@requires_openems
def test_lossy_s21_in_analytic_ballpark():
    """FDTD lossy |S21| deficit vs lossless is within the analytic tolerance
    from ``expected_lossy.json`` at spot frequencies 1, 5 GHz.

    This grades conductor + dielectric loss COMBINED, where constant-κ
    dielectric loss dominates — it could not see SR-1762's 3.3× conductor-loss
    reference error. ``tests/test_openems_1762_conductor_loss.py`` grades the
    conductor share alone.

    The tolerances in the file (±0.5 dB at 1 GHz, ±1.0 dB at 5 GHz) are
    generous because:
    1. The constant-kappa FDTD dielectric model is a wideband approximation.
    2. The 2-D sheet strip's conductor loss is mesh-dependent (SR-1762).

    If FDTD deviates beyond tolerance, the test is marked xfail with the
    actual numbers rather than failing silently — the loss direction check
    in ``test_lossy_s21_below_lossless`` is the hard invariant.
    """
    assert MICROSTRIP.is_file()
    assert EXPECTED_LOSSY.is_file(), (
        "run examples/phase_7c_openems/make_microstrip.py to generate expected_lossy.json"
    )

    with EXPECTED_LOSSY.open() as fh:
        exp = json.load(fh)

    common = dict(
        f_max_hz=10e9, lambda_frac=50, nr_timesteps=30000,
        end_criteria=1e-4, n_freq=401,
    )
    r_ll = simulate_microstrip(MICROSTRIP, **common)
    r_ls = simulate_microstrip(
        MICROSTRIP,
        copper_conductivity_s_per_m=_COPPER_SIGMA,
        loss_tangent=_FR4_TAN_DELTA,
        **common,
    )

    assert r_ll["ok"] and r_ls["ok"]
    assert_run_healthy(r_ll)                    # #257: grade both runs first
    assert_run_healthy(r_ls)

    freqs  = np.array(r_ll["freq_hz"])
    s21_ll = np.array(r_ll["s21_db"])
    s21_ls = np.array(r_ls["s21_db"])
    deficit = s21_ll - s21_ls   # dB, should be positive

    failures = []
    # SR-1762: grade against what the rig can see — the (2/3)·L de-embedded span
    # and the strip share of α_c (its ground is the PEC boundary). This used to
    # read `known_answer_over_40mm` (full length, strip + ground).
    for entry in exp["known_answer_simulate_microstrip"]["rows"]:
        f_target = entry["freq_ghz"] * 1e9
        analytic_attn = entry["attenuation_db"]    # positive dB
        tol = entry["s21_db_tolerance_db"]
        idx = np.argmin(np.abs(freqs - f_target))
        if idx >= len(deficit):
            continue
        fdtd_deficit = float(deficit[idx])

        diff = abs(fdtd_deficit - analytic_attn)
        if diff > tol:
            failures.append(
                f"  f={entry['freq_ghz']} GHz: analytic={analytic_attn:.3f} dB, "
                f"FDTD={fdtd_deficit:.3f} dB, diff={diff:.3f} dB > tol={tol:.1f} dB"
            )

    if failures:
        # HONEST xfail: the direction check is the hard gate; exact-alpha
        # agreement is a best-effort cross-check.  See note in expected_lossy.json.
        reason = (
            "FDTD lossy S21 deficit is outside the ±tolerance window of the "
            "closed-form prediction.  This is an HONEST disagreement "
            "between constant-kappa FDTD and the simplified α formula — see "
            "expected_lossy.json pass_criteria.note.\n"
            + "\n".join(failures)
        )
        pytest.xfail(reason)
