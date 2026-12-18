"""SR-1762 — the conductor-loss reference was 3.3× too high; grade conductor loss ALONE.

SR-1761's author measured the |S21| deficit that σ = 5.8e7 adds to the 40 mm
50 Ω coupon (lossless substrate) at ~1.4-5.4 dB/m from openEMS against
6.5-20.6 dB/m from ``expected_lossy.json`` — "about 4× less". The reference was
wrong, not the solver: it used ``1.5·Rs/(Z0·w)``, the parallel-plate loss
(which already counts strip AND ground) times a second 1.5 "for the ground".
Wheeler's incremental-inductance rule on the Hammerstad–Jensen line gives
1.98 / 2.80 / 4.43 / 6.26 dB/m at 1 / 2 / 5 / 10 GHz, and the Pucel/Gupta
closed form agrees within ~7 %. (Those figures used the coupon's IPC-2141A
Z0 of 50.04 Ω; with the 51.84 Ω the repo reads since SR-3037 they are 1.91 /
2.70 / 4.27 / 6.04, and the strip-only row below 1.46 / 2.06 / 3.25 / 4.60 —
α_c ∝ 1/Z0. The measured FDTD loss did not move.)

Nothing caught it because ``test_lossy_s21_in_analytic_ballpark`` grades
conductor + dielectric loss combined with ±0.5-1.5 dB, and constant-κ
dielectric loss dominates that sum. The solver test here isolates the
conductor share on ``simulate_microstrip`` — whose ground is the PEC z-min
boundary, so the comparator is the STRIP share of α_c alone.

Measured (2/3·L de-embedded span; see the PR for the full mesh table):

* default mesh (λ/50, 71 µm cells across the 0.33 mm trace): 1.6 / 2.4 / 3.8 /
  5.4 dB/m vs strip-only Wheeler 1.51 / 2.13 / 3.37 / 4.77 — ratio 1.05-1.15.
* the 2-D sheet's loss is NOT mesh-converged: refining y across the trace
  alone raises it to 1.7× (1.8× at 10 GHz), z alone lowers it ~10 %, both
  together grow it ~4 % per halving. A zero-thickness strip's edge current is
  singular (J ~ 1/√d, so ∫J² diverges logarithmically); a real 35 µm strip
  cuts that off at ~t, the sheet does not. The band below is wide on purpose
  — it is there to catch a factor-of-3 reference or model error, not to pin a
  mesh-dependent number.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.conductor_loss import (
    NP_TO_DB,
    SHEET_LOSS_CAVEAT,
    surface_resistance,
    wheeler_alpha_c_np,
)
from kicad_mcp.openems.run import _analytic_alpha
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
MICROSTRIP = EX / "microstrip_50ohm.kicad_pcb"
EXPECTED_LOSSY = EX / "expected_lossy.json"

SIGMA = 5.8e7
W, H, T = 0.33e-3, 0.2e-3, 0.035e-3
# expected_lossy.json inputs.z0_ohm (SR-3037: Hammerstad-Jensen; 50.0365 by IPC-2141A)
Z0 = 51.8427
SPAN_M = (2.0 / 3.0) * 0.040          # add_msl_port_pair de-embedded span
SPOT = (1e9, 2e9, 5e9, 10e9)

#: Band the FDTD strip-only conductor loss must land in, as a ratio to the
#: strip-only Wheeler α_c. Measured 1.05-1.15 at the default mesh; against the
#: old reference the same solve reads ≈ 0.25, far outside.
RATIO_BAND = (0.7, 1.6)


def _wheeler_db(f_hz: float) -> tuple[float, float]:
    a_s, a_g = wheeler_alpha_c_np(f_hz, z0=Z0, w_m=W, h_m=H, t_m=T, sigma=SIGMA)
    return a_s * NP_TO_DB, a_g * NP_TO_DB


def _pucel_gupta_db(f_hz: float) -> float:
    """Pucel/Massé/Hartwig closed form as tabulated by Gupta et al.
    (1/2π < w/h ≤ 2), strip + ground, dB per metre — an INDEPENDENT formula,
    not the numeric derivative the module takes."""
    rs = surface_resistance(f_hz, SIGMA)
    we = W + 1.25 * T / math.pi * (1.0 + math.log(2.0 * H / T))
    a = 1.0 + H / we * (1.0 + 1.25 / math.pi * math.log(2.0 * H / T))
    r = (we / H) ** 2
    return 1.38 * a * rs / (H * Z0) * (32.0 - r) / (32.0 + r)


# --- the reference itself (solver-free) --------------------------------------

@pytest.mark.parametrize("f_hz", SPOT)
def test_wheeler_agrees_with_the_pucel_closed_form(f_hz):
    """Two independent closed forms agree within 10 %; the old 1.5·Rs/(Z0·w)
    sits 3.3× above both — that factor was the whole SR-1762 gap."""
    s, g = _wheeler_db(f_hz)
    pucel = _pucel_gupta_db(f_hz)
    assert (s + g) == pytest.approx(pucel, rel=0.10), (s + g, pucel)
    old = 1.5 * surface_resistance(f_hz, SIGMA) / (Z0 * W) * NP_TO_DB
    assert old / (s + g) > 3.0


def test_strip_carries_about_three_quarters_of_the_loss():
    s, g = _wheeler_db(5e9)
    assert 0.65 < s / (s + g) < 0.85, s / (s + g)


def test_zero_thickness_is_refused():
    """∂Z0_air/∂t diverges as ln(1/t): a zero-thickness strip has no finite
    conductor loss, which is the closed-form face of the sheet's mesh
    dependence."""
    with pytest.raises(ValueError):
        wheeler_alpha_c_np(1e9, z0=Z0, w_m=W, h_m=H, t_m=0.0, sigma=SIGMA)


def test_expected_lossy_json_is_the_wheeler_reference():
    """The checked-in reference is regenerated from the module, not stale."""
    exp = json.loads(EXPECTED_LOSSY.read_text())
    for row in exp["analytic_alpha_db_per_m"]:
        s, g = _wheeler_db(row["freq_hz"])
        assert row["alpha_c_strip_db_per_m"] == pytest.approx(s, abs=1e-3)
        assert row["alpha_c_ground_db_per_m"] == pytest.approx(g, abs=1e-3)
        assert row["alpha_c_db_per_m"] == pytest.approx(s + g, abs=2e-3)
    rig = exp["known_answer_simulate_microstrip"]
    assert rig["ground"] == "PEC"
    assert rig["span_mm"] == pytest.approx(SPAN_M * 1e3, abs=1e-3)
    for row in rig["rows"]:
        s, _ = _wheeler_db(row["freq_ghz"] * 1e9)
        assert row["conductor_only_db"] == pytest.approx(s * SPAN_M, abs=1e-4)


def test_analytic_alpha_ground_lossy_switch():
    kw = {"f_max_hz": 10e9, "z0": Z0, "eps_r": 4.4, "eps_eff": 3.2911, "w_m": W,
          "t_m": T, "h_m": H, "sigma": SIGMA, "tan_delta": None}
    both = _analytic_alpha(**kw)
    strip = _analytic_alpha(**kw, ground_lossy=False)
    for b, s in zip(both, strip, strict=True):
        assert s["alpha_c_db_per_m"] == pytest.approx(s["alpha_c_strip_db_per_m"])
        assert b["alpha_c_db_per_m"] == pytest.approx(
            b["alpha_c_strip_db_per_m"] + b["alpha_c_ground_db_per_m"], abs=2e-4)
    with pytest.raises(ValueError):
        _analytic_alpha(**{**kw, "h_m": None})


# --- the solver, conductor loss alone ----------------------------------------

@pytest.mark.openems
@requires_openems_bindings
def test_conductor_only_deficit_matches_the_strip_share():
    """σ only, lossless substrate, default mesh: the |S21| deficit per metre
    of de-embedded span lands within RATIO_BAND of the strip-only Wheeler
    α_c at 2 / 5 / 10 GHz. The pre-SR-1762 reference would put the ratio at
    ~0.25 (and the combined-loss ballpark test passed anyway)."""
    from kicad_mcp.openems.run import simulate_microstrip

    common = {"f_max_hz": 10e9, "lambda_frac": 50, "nr_timesteps": 30000,
              "end_criteria": 1e-4, "n_freq": 401}
    r_pec = simulate_microstrip(MICROSTRIP, **common)
    r_cu = simulate_microstrip(MICROSTRIP, copper_conductivity_s_per_m=SIGMA, **common)
    assert r_pec["ok"] and r_cu["ok"]
    assert_run_healthy(r_pec)                   # #257: grade both runs first
    assert_run_healthy(r_cu)
    assert r_cu["loss_model"]["conductor_caveat"] == SHEET_LOSS_CAVEAT

    f = np.array(r_pec["freq_hz"])
    deficit = (np.array(r_pec["s21_db"]) - np.array(r_cu["s21_db"])) / SPAN_M
    rows = {r["freq_hz"]: r for r in r_cu["loss_model"]["analytic_alpha_db_per_m"]}
    report = []
    for f_hz in (2e9, 5e9, 10e9):
        got = float(np.interp(f_hz, f, deficit))
        want = rows[f_hz]["alpha_c_db_per_m"]          # strip only: ground is PEC
        assert want == pytest.approx(_wheeler_db(f_hz)[0], abs=1e-3)
        report.append((f_hz / 1e9, round(got, 2), round(want, 2), round(got / want, 2)))
    bad = [r for r in report if not RATIO_BAND[0] <= r[3] <= RATIO_BAND[1]]
    assert not bad, f"(GHz, FDTD dB/m, Wheeler strip dB/m, ratio): {report}"
