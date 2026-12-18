"""Far-field (nf2ff) antenna oracle — issue SR-583 slice A.

Two tiers, following the openEMS marker convention:

* Fast pure-math tests — always on: wavelength / air-margin arithmetic, the
  setup grader, patch cavity-model synthesis, and pattern/metric extraction on
  a synthetic ``nf2ff_results`` stand-in.
* ``@pytest.mark.openems`` known-answer controls that run the engine. **Both**
  are the acceptance bar: the dipole (a bare wire in vacuum, 2.15 dBi from
  theory) and the patch (grounded, substrate-loaded — what a PCB antenna
  actually is). The patch was xfail through slice A; it is not any more, and
  the two bugs it took to close it are asserted at their signatures below,
  because both left a perfectly plausible-looking pattern behind.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from kicad_mcp.openems.farfield import (
    ANTENNA_BC,
    DIPOLE_DIRECTIVITY_DBI,
    NF2FF_STANDOFF_CELLS,
    PATCH_DIRECTIVITY_DBI_RANGE,
    PML_CELLS,
    antenna_defaults_check,
    farfield_metrics,
    lambda0_mm,
    min_air_margin_mm,
    patch_dimensions_mm,
    pattern_cut,
    simulate_dipole_farfield,
    simulate_patch_farfield,
)
from tests._fdtd_gate_health import assert_run_healthy

# --- wavelength + air margin ------------------------------------------------

def test_lambda0_is_c_over_f():
    assert lambda0_mm(1e9) == pytest.approx(299.792458, rel=1e-9)
    assert lambda0_mm(2.45e9) == pytest.approx(122.364, abs=1e-3)
    for bad in (0.0, -1.0):
        with pytest.raises(ValueError, match="f_hz must be > 0"):
            lambda0_mm(bad)


def test_air_margin_without_resolution_is_the_wavelength_rule_only():
    assert min_air_margin_mm(2.45e9) == pytest.approx(122.364 / 4, abs=1e-3)


def test_air_margin_takes_the_LARGER_of_wavelength_and_pml_depth():
    """The measured trap: at lambda/30 the lambda/4 margin is 7.5 cells while
    PML_8 is 8, so the structure lands inside the absorber. A patch run that
    way returned NEGATIVE radiated power. The mesh term has to win there."""
    f0 = 2.45e9
    lam = lambda0_mm(f0)

    coarse = lam / 30
    need = min_air_margin_mm(f0, resolution_mm=coarse)
    assert need > lam / 4, "at lambda/30 the PML term must dominate"
    assert need == pytest.approx((PML_CELLS + NF2FF_STANDOFF_CELLS) * coarse)
    assert need / coarse >= PML_CELLS + NF2FF_STANDOFF_CELLS

    fine = lam / 80
    assert min_air_margin_mm(f0, resolution_mm=fine) == pytest.approx(lam / 4)

    # The crossover is lambda_frac = 4*(pml+standoff), as documented.
    cross = lam / (4 * (PML_CELLS + NF2FF_STANDOFF_CELLS))
    assert min_air_margin_mm(f0, resolution_mm=cross) == pytest.approx(lam / 4)


def test_air_margin_always_clears_the_pml_at_any_resolution():
    for lambda_frac in (10, 20, 30, 40, 60, 100):
        res = lambda0_mm(2.45e9) / lambda_frac
        margin = min_air_margin_mm(2.45e9, resolution_mm=res)
        assert margin / res >= PML_CELLS + NF2FF_STANDOFF_CELLS - 1e-9, (
            f"lambda/{lambda_frac}: {margin/res:.2f} cells of margin vs "
            f"{PML_CELLS} cells of PML — copper would sit in the absorber")


# --- the setup grader -------------------------------------------------------

def test_defaults_check_rejects_the_transmission_line_defaults():
    """simulate_ports' own defaults (MUR, 5 mm, z untouched) must be refused
    outright: each fails silently, producing a plausible pattern."""
    r = antenna_defaults_check(2.45e9, air_margin_mm=5.0, boundary="MUR",
                               end_criteria=1e-4, resolution_mm=122.364 / 40)
    assert r["ok"] is False
    joined = " ".join(r["problems"])
    assert "PML_8" in joined
    assert "air_margin_mm" in joined
    assert "z_air_above_mm" in joined and "z_air_below_mm" in joined
    assert any("end_criteria" in w for w in r["warnings"])


def test_defaults_check_accepts_a_correct_antenna_setup():
    res = 122.364 / 40
    need = min_air_margin_mm(2.45e9, resolution_mm=res)
    r = antenna_defaults_check(
        2.45e9, air_margin_mm=need, boundary="PML_8", z_air_above_mm=need,
        z_air_below_mm=need, end_criteria=1e-5, resolution_mm=res)
    assert r["ok"] is True
    assert r["problems"] == [] and r["warnings"] == []
    assert r["margin_cells"] >= PML_CELLS + NF2FF_STANDOFF_CELLS


def test_defaults_check_flags_xy_only_margin_as_a_z_problem():
    """The specific trap: air_margin_mm has NEVER controlled z. Setting it
    generously and stopping there leaves an absorbing boundary ~5 mm above the
    copper, and nothing else in the package says so."""
    res = 122.364 / 40
    r = antenna_defaults_check(2.45e9, air_margin_mm=40.0, boundary="PML_8",
                               resolution_mm=res)
    assert r["ok"] is False
    assert all("z_air_" in p for p in r["problems"]), r["problems"]


def test_defaults_check_warns_when_it_cannot_see_the_resolution():
    r = antenna_defaults_check(2.45e9, air_margin_mm=200.0, boundary="PML_8",
                               z_air_above_mm=200.0, z_air_below_mm=200.0)
    assert r["ok"] is True
    assert any("PML_8 absorber is 8 CELLS" in w for w in r["warnings"])


# --- patch cavity-model synthesis (pure math; the rig is deferred) ----------

def test_patch_dimensions_match_the_cavity_model():
    """Balanis synthesis for the canonical 2.45 GHz / RT5880 patch. Hand
    figures: W 48.4 mm, eps_eff 2.11, dL 0.83 mm, L 40.5 mm."""
    d = patch_dimensions_mm(2.45e9, 2.2, 1.575)
    assert d["width_mm"] == pytest.approx(48.37, abs=0.05)
    assert d["eps_eff"] == pytest.approx(2.109, abs=0.005)
    assert d["delta_l_mm"] == pytest.approx(0.830, abs=0.005)
    assert d["length_mm"] == pytest.approx(40.47, abs=0.05)
    # A patch is always electrically longer than it is physically: L + 2*dL is
    # the half-wave in the effective medium.
    half_wave = lambda0_mm(2.45e9) / (2 * math.sqrt(d["eps_eff"]))
    # abs=1e-3: the returned values are rounded to 4 dp, so the identity can
    # only be checked to that precision.
    assert d["length_mm"] + 2 * d["delta_l_mm"] == pytest.approx(half_wave,
                                                                 abs=1e-3)
    # The 50 ohm point sits between the (high-Z) edge and the (zero-Z) centre.
    assert 0 < d["inset_mm"] < d["length_mm"] / 2


def test_patch_dimensions_shrink_with_permittivity():
    lo = patch_dimensions_mm(2.45e9, 2.2, 1.575)
    hi = patch_dimensions_mm(2.45e9, 10.2, 1.575)
    assert hi["length_mm"] < lo["length_mm"]
    assert hi["width_mm"] < lo["width_mm"]


def test_patch_dimensions_validation():
    for args in ((0.0, 2.2, 1.6), (2.45e9, 0.5, 1.6), (2.45e9, 2.2, 0.0)):
        with pytest.raises(ValueError):
            patch_dimensions_mm(*args)


# --- metrics + pattern extraction on a synthetic result ---------------------

class _FakeFF:
    """Minimal stand-in for ``nf2ff_results`` carrying an analytic pattern."""

    def __init__(self, e_norm, dmax, prad, theta, phi):
        self.E_norm = [e_norm]
        self.Dmax = np.array([dmax])
        self.Prad = np.array([prad])
        self.theta = theta
        self.phi = phi
        self.freq = np.array([1e9])


def _ideal_dipole_ff(n_theta=181, n_phi=73, dmax=1.643, prad=1.0):
    theta = np.linspace(1e-6, math.pi - 1e-6, n_theta)
    phi = np.linspace(0.0, 2 * math.pi, n_phi)
    f = np.cos(math.pi / 2 * np.cos(theta)) / np.sin(theta)
    return _FakeFF(np.tile(f[:, None], (1, n_phi)), dmax, prad, theta, phi)


def test_metrics_recover_dipole_directivity_and_peak():
    m = farfield_metrics(_ideal_dipole_ff())
    assert m["directivity_dbi"] == pytest.approx(DIPOLE_DIRECTIVITY_DBI,
                                                 abs=0.02)
    assert m["peak_theta_deg"] == pytest.approx(90.0, abs=1.0)
    # Broadside's antipode is also broadside ⇒ F/B is 0 dB for a dipole.
    assert m["front_to_back_db"] == pytest.approx(0.0, abs=0.1)


def test_efficiency_chain_is_reported_term_by_term():
    """Directivity, radiation efficiency and mismatch fail for different
    reasons; collapsing them into one 'gain' hides which one is wrong."""
    ff = _ideal_dipole_ff(prad=0.5)
    bare = farfield_metrics(ff)
    assert bare["radiation_efficiency"] is None
    assert bare["mismatch_efficiency"] is None
    assert bare["realized_gain_dbi"] is None

    # 1 W offered, |S11| = 0.5 ⇒ 0.75 W accepted, 0.5 W radiated ⇒ eta = 2/3.
    full = farfield_metrics(ff, p_incident_w=1.0, s11_lin=0.5)
    assert full["mismatch_efficiency"] == pytest.approx(0.75)
    assert full["radiation_efficiency"] == pytest.approx(2.0 / 3.0, rel=1e-4)
    assert full["realized_gain_dbi"] == pytest.approx(
        full["directivity_dbi"] + 10 * math.log10(0.5), abs=1e-3)
    # Realized gain is strictly below directivity whenever either term bites.
    assert full["realized_gain_dbi"] < full["directivity_dbi"]


def test_front_to_back_uses_the_antipode():
    theta = np.linspace(1e-6, math.pi - 1e-6, 181)
    phi = np.linspace(0.0, 2 * math.pi, 73)
    # Forward-only lobe: cos(theta/2)^2 peaks at theta=0, nulls at theta=pi.
    f = np.cos(theta / 2.0) ** 2 + 1e-3
    ff = _FakeFF(np.tile(f[:, None], (1, len(phi))), 4.0, 1.0, theta, phi)
    m = farfield_metrics(ff)
    assert m["peak_theta_deg"] == pytest.approx(0.0, abs=1.0)
    assert m["front_to_back_db"] > 20.0


def test_pattern_cut_is_normalized_and_matches_theory():
    cut = pattern_cut(_ideal_dipole_ff(), phi_deg=0.0)
    assert cut["normalized"] is True
    assert max(cut["amplitude_db"]) == pytest.approx(0.0, abs=1e-6)
    by_theta = dict(zip(cut["theta_deg"], cut["amplitude_db"], strict=True))
    for deg, want in ((60.0, -1.76), (40.0, -5.04), (20.0, -11.20)):
        assert by_theta[deg] == pytest.approx(want, abs=0.05)


def test_pattern_cut_unnormalized_keeps_absolute_amplitude():
    raw = pattern_cut(_ideal_dipole_ff(), phi_deg=0.0, normalize=False)
    assert raw["normalized"] is False
    assert max(raw["amplitude_db"]) == pytest.approx(0.0, abs=0.05)  # |E|max=1


def test_antenna_bc_is_pml_on_all_six_faces():
    assert ANTENNA_BC == ("PML_8",) * 6
    assert len(ANTENNA_BC) == 6


# --- known-answer controls (engine) ----------------------------------------

@pytest.mark.openems
def test_dipole_control_reproduces_2p15_dbi():
    """THE acceptance bar for slice A. A half-wave dipole in free space is
    2.15 dBi with a figure-8 pattern — textbook, no fitted constant. If this
    fails, every antenna number this package could ever quote is void."""
    r = simulate_dipole_farfield(f0_hz=1e9, lambda_frac=40)
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["engine_health"]["verdict"] == "decayed", r["engine_health"]

    for c in r["control"]["checks"]:
        assert c["pass"], f"{c['name']}: {c['detail']}"
    assert r["control"]["passed"]

    m = r["metrics"]
    assert m["directivity_dbi"] == pytest.approx(DIPOLE_DIRECTIVITY_DBI,
                                                 abs=0.5)
    assert m["peak_theta_deg"] == pytest.approx(90.0, abs=2.0)
    assert 0.8 <= m["radiation_efficiency"] <= 1.2

    # Corroboration: the shape, not just the scalar. A rig returning 2.15 dBi
    # with an isotropic pattern would be broken in a way Dmax alone cannot see.
    ep = dict(zip(r["e_plane"]["theta_deg"], r["e_plane"]["amplitude_db"],
                  strict=True))
    for deg, want in ((60.0, -1.76), (40.0, -5.04), (20.0, -11.20)):
        assert ep[deg] == pytest.approx(want, abs=0.6), (
            f"E-plane at {deg} deg: {ep[deg]} vs theory {want}")
    assert min(ep[0.0], ep[180.0]) < -15.0


@pytest.mark.openems
def test_patch_control_reproduces_a_textbook_patch():
    """The second acceptance control — a grounded, substrate-loaded radiator,
    which is what every PCB antenna actually is. The dipole cannot stand in for
    it: a rig can reproduce 2.15 dBi on a bare wire in vacuum and still be
    wrong about a patch, and both bugs SR-583 found were exactly that shape."""
    r = simulate_patch_farfield()
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["engine_health"]["verdict"] == "decayed", r["engine_health"]

    for c in r["control"]["checks"]:
        assert c["pass"], f"{c['name']}: {c['detail']}"
    assert r["control"]["passed"]

    lo, hi = PATCH_DIRECTIVITY_DBI_RANGE
    m = r["metrics"]
    assert lo <= m["directivity_dbi"] <= hi
    assert m["peak_theta_deg"] <= 5.0, "a patch radiates broadside (+z)"

    # The two SR-583 bugs, asserted at their signatures rather than through the
    # scalars they corrupted — both left the pattern looking entirely fine.
    assert r["engine_health"]["dropped_primitives"] == [], (
        "the radiator was dropped as an unused primitive; see mesh.snap_lines_to")
    assert m["radiated_power_w"] > 0, (
        "negative Prad means the nf2ff surface normals are inverted — check "
        "the CalcNF2FF phase centre is in METRES (farfield.MM_TO_M)")

    # The cheap intermediate gate: a real resonance, not a flat open circuit.
    # Loose on frequency on purpose — the cavity model lands ~4 % low once
    # discretised, and that fact is the point, not an error to hide.
    res = r["resonance"]
    assert res["s11_min_db"] < -3.0, res
    assert abs(res["detuning_pct"]) < 10.0, res
