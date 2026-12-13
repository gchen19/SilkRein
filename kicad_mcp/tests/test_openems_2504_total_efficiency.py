"""SR-2504: η_rad is blind to mismatch by definition, so the IFA metrics also
report ``total_efficiency`` = η_rad · (1 − |Γ|²), at f0 and in the
``at_resonance`` twin, each with Γ read at ITS OWN frequency (SR-1183).

Solver-free: a fake ``nf2ff`` and a monkeypatched ``port_terms_at`` stand in
for openEMS.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from kicad_mcp.openems import ifa_sim
from kicad_mcp.openems.farfield import farfield_metrics, total_efficiency
from kicad_mcp.openems.ifa_sim import _efficiency_check, _ifa_control_checks

# --- the formula ---------------------------------------------------------------


def test_total_efficiency_is_eta_rad_times_mismatch():
    # The SR-2412 detuned BLE arm: η_rad 0.86437 at |S11| −3.29 dB.
    s11 = 10 ** (-3.29 / 20)
    assert total_efficiency(0.86437, s11) == pytest.approx(
        0.86437 * (1 - s11 ** 2))
    assert total_efficiency(0.86437, s11) == pytest.approx(0.4595, abs=5e-4)
    # A perfect match changes nothing; a total reflection leaves nothing.
    assert total_efficiency(0.9, 0.0) == pytest.approx(0.9)
    assert total_efficiency(0.9, 1.0) == 0.0


@pytest.mark.parametrize("eta,s11", [(None, 0.3), (0.9, None), (None, None)])
def test_total_efficiency_is_none_when_a_term_is_missing(eta, s11):
    assert total_efficiency(eta, s11) is None


def test_a_negative_eta_rad_passes_through_as_the_diagnostic():
    """The SR-583 rig break reads η_rad −0.083; clipping it to 0 would hide
    the sign that names the break."""
    assert total_efficiency(-0.08277, 0.1623) < 0.0


def test_an_active_port_reading_does_not_go_negative_on_mismatch():
    # |S11| > 1 (a non-passive read) clamps the mismatch term at 0, as
    # mismatch_efficiency already does.
    assert total_efficiency(0.9, 1.01) == 0.0


# --- farfield_metrics carries it -------------------------------------------------

class _FakeFF:
    """``nf2ff_results`` stand-in: one isotropic-ish pattern per frequency."""

    def __init__(self, freqs, prads, dmax=2.0):
        n_t, n_p = 19, 13
        self.theta = np.linspace(1e-6, math.pi - 1e-6, n_t)
        self.phi = np.linspace(0.0, 2 * math.pi, n_p)
        f = np.sin(self.theta) + 1e-3
        self.E_norm = [np.tile(f[:, None], (1, n_p)) for _ in freqs]
        self.Dmax = np.array([dmax] * len(freqs))
        self.Prad = np.array(prads, dtype=float)
        self.freq = np.array(freqs, dtype=float)


def test_farfield_metrics_reports_total_next_to_its_terms():
    m = farfield_metrics(_FakeFF([1e9], [0.5]), p_incident_w=1.0, s11_lin=0.5)
    assert m["mismatch_efficiency"] == pytest.approx(0.75)
    assert m["radiation_efficiency"] == pytest.approx(2.0 / 3.0, rel=1e-4)
    # P_rad / P_offered = 0.5 W / 1 W.
    assert m["total_efficiency"] == pytest.approx(0.5, rel=1e-4)
    assert m["total_efficiency"] == pytest.approx(
        m["radiation_efficiency"] * m["mismatch_efficiency"], rel=1e-4)
    # Realized gain is directivity × total efficiency.
    assert m["realized_gain_dbi"] == pytest.approx(
        m["directivity_dbi"] + 10 * math.log10(m["total_efficiency"]), abs=1e-3)


def test_farfield_metrics_total_is_none_without_port_terms():
    m = farfield_metrics(_FakeFF([1e9], [0.5]))
    assert "total_efficiency" in m
    assert m["total_efficiency"] is None
    m = farfield_metrics(_FakeFF([1e9], [0.5]), p_incident_w=1.0)
    assert m["total_efficiency"] is None


# --- the IFA's f0 block and its at_resonance twin -------------------------------

class _FakeNF2FF:
    def __init__(self, prads_by_f):
        self.prads_by_f = prads_by_f
        self.asked = None

    def CalcNF2FF(self, path, freqs, theta, phi, center, verbose):
        self.asked = [float(f) for f in freqs]
        return _FakeFF(self.asked, [self.prads_by_f[f] for f in self.asked])


def test_f0_and_at_resonance_each_use_their_own_port_terms(monkeypatch):
    f0, f_res = 2.44e9, 2.80e9
    s11_f0, s11_res = 0.6, 0.1           # detuned at f0, matched at f_res
    p_inc_f0, p_inc_res = 1.0, 2.0
    seen = []

    def fake_port_terms_at(port, path, f_hz):
        seen.append(f_hz)
        assert f_hz == f_res
        return s11_res, p_inc_res

    monkeypatch.setattr(ifa_sim, "port_terms_at", fake_port_terms_at)
    nf = _FakeNF2FF({f0: 0.5, f_res: 1.5})
    out = ifa_sim._ifa_farfield(
        nf, object(), "/nonexistent", f0_hz=f0,
        resonance={"f_res_hz": f_res, "detuning_pct": 14.75},
        s11=s11_f0, p_inc=p_inc_f0, centre=[0.0, 0.0, 0.0], n_theta=19,
        n_phi=13, at_resonance=True, verbose=0)
    assert nf.asked == [f0, f_res] and seen == [f_res]

    m0, mr = out["metrics"], out["metrics_at_resonance"]
    # f0: Γ at f0 — 0.5 W radiated of 1 W offered.
    assert m0["s11_lin"] == pytest.approx(s11_f0)
    assert m0["mismatch_efficiency"] == pytest.approx(1 - s11_f0 ** 2)
    assert m0["total_efficiency"] == pytest.approx(0.5 / p_inc_f0, rel=1e-4)
    assert m0["total_efficiency"] == pytest.approx(
        total_efficiency(m0["radiation_efficiency"], s11_f0), rel=1e-4)
    # f_res: Γ at f_res, never f0's — 1.5 W radiated of 2 W offered.
    assert mr["freq_hz"] == f_res
    assert mr["s11_lin"] == pytest.approx(s11_res)
    assert mr["mismatch_efficiency"] == pytest.approx(1 - s11_res ** 2)
    assert mr["total_efficiency"] == pytest.approx(1.5 / p_inc_res, rel=1e-4)
    # The mixing SR-1183 forbids would have given a different number.
    mixed = total_efficiency(mr["radiation_efficiency"], s11_f0)
    assert abs(mixed - mr["total_efficiency"]) > 0.1


def test_on_resonance_there_is_no_twin_and_f0_still_reports_total(monkeypatch):
    calls = []

    def boom(*a, **k):
        calls.append(a)
        return 0.0, 1.0

    monkeypatch.setattr(ifa_sim, "port_terms_at", boom)
    f0 = 2.44e9
    out = ifa_sim._ifa_farfield(
        _FakeNF2FF({f0: 0.9}), object(), "/x", f0_hz=f0,
        resonance={"f_res_hz": f0, "detuning_pct": 0.0}, s11=0.2, p_inc=1.0,
        centre=[0.0, 0.0, 0.0], n_theta=19, n_phi=13, at_resonance=True,
        verbose=0)
    assert "metrics_at_resonance" not in out
    assert calls == []          # no port re-read when f_res == f0
    assert out["metrics"]["total_efficiency"] == pytest.approx(0.9, rel=1e-4)


# --- the check says what η_rad leaves out, and still grades only η_rad ------------

_DIMS = {"arm_mm": 100.0, "arm_min_mm": 0.0, "arm_max_mm": 200.0}


@pytest.mark.parametrize("lossy", [False, True])
def test_the_check_detail_names_total_efficiency(lossy):
    lm = ({"lossless": False, "pec_conductor": True, "loss_tangent": 0.02,
           "dielectric_model": "constant_kappa"} if lossy else None)
    c = _efficiency_check(0.86437, lm, total=0.4595)
    assert "EXCLUDES mismatch" in c["detail"]
    assert "total_efficiency" in c["detail"] and "0.4595" in c["detail"]
    # Reported, not graded (SR-2504's open decision): a detuned arm still passes.
    assert c["pass"] is True


def test_the_check_detail_without_total_says_so():
    c = _efficiency_check(0.9, None)
    assert "total_efficiency" in c["detail"] and "not available" in c["detail"]


def test_control_checks_thread_the_metrics_total_into_the_detail():
    checks = _ifa_control_checks(
        _DIMS, {"s11_at_f0_db": -3.29},
        {"directivity_dbi": 2.0, "radiation_efficiency": 0.86437,
         "total_efficiency": 0.4595})
    eff = next(c for c in checks if c["name"].startswith("radiation_efficiency"))
    assert "0.4595" in eff["detail"]
    # matched_at_f0 is the check that fails the mismatch.
    assert next(c for c in checks if c["name"] == "matched_at_f0")["pass"] is False
