"""Matching-network synthesis (SR-95 standalone slice): L / pi / T.

Pure math — the verifier recomputes Γ from the synthesized (and snapped)
component values, so a wrong design equation cannot pass.
"""

from __future__ import annotations

import math

import pytest

from kicad_mcp.authoring.matching_network import (
    _s_params,
    synthesize_matching_network,
)


def _rl(sol, exact=False):
    key = "verification_exact" if exact else "verification"
    return sol[key]["return_loss_db_at_f0"]


# --- L networks -------------------------------------------------------------------


def test_l_match_real_to_real_textbook():
    """50Ω → 200Ω at 100 MHz: Q = √3; lowpass arm values are textbook."""
    res = synthesize_matching_network({
        "frequency_hz": 100e6, "source": 50, "load": 200,
    })
    assert res["ok"] and res["meets_spec"], res
    # Rs < Rl: only the shunt-at-load orientation is realizable → exactly
    # the lowpass and highpass duals, both near-perfect before snapping.
    assert len(res["solutions"]) == 2
    assert {s["character"] for s in res["solutions"]} == {"lowpass", "highpass"}
    for sol in res["solutions"]:
        assert _rl(sol, exact=True) > 40, sol
    lp = [s for s in res["solutions"] if s["character"] == "lowpass"]
    assert lp, res["solutions"]
    arms = {s["position"]: s for s in lp[0]["sections"]}
    q = math.sqrt(200 / 50 - 1)  # 1.732
    w0 = 2 * math.pi * 100e6
    l_exact = q * 50 / w0        # series arm on the 50Ω side: 137.8 nH
    c_exact = q / (200 * w0)     # shunt arm across 200Ω: 13.78 pF
    assert arms["series"]["kind"] == "L"
    assert arms["series"]["exact_si"] == pytest.approx(l_exact, rel=1e-6)
    assert arms["shunt"]["kind"] == "C"
    assert arms["shunt"]["exact_si"] == pytest.approx(c_exact, rel=1e-6)


def test_l_match_complex_load_absorption():
    """A complex load (20+j30 Ω at 1 GHz) is matched exactly to 50 Ω."""
    res = synthesize_matching_network({
        "frequency_hz": 1e9, "source": 50, "load": {"r": 20, "x": 30},
    })
    assert res["solutions"], res
    assert _rl(res["solutions"][0], exact=True) > 40, res["solutions"][0]


def test_l_match_complex_source_and_load():
    res = synthesize_matching_network({
        "frequency_hz": 433e6,
        "source": {"r": 35, "x": 10}, "load": {"r": 120, "x": -40},
    })
    assert res["solutions"]
    assert _rl(res["solutions"][0], exact=True) > 40


def test_snapped_values_still_meet_bar():
    res = synthesize_matching_network({
        "frequency_hz": 100e6, "source": 50, "load": 200,
        "e_series": "E96",
    })
    assert res["meets_spec"]
    assert _rl(res["best"]) >= 15.0


def test_already_matched():
    res = synthesize_matching_network({
        "frequency_hz": 1e6, "source": {"r": 50, "x": 5},
        "load": {"r": 50, "x": -5},
    })
    assert res["already_matched"] is True
    assert res["best"] is None


def test_bad_inputs():
    with pytest.raises(ValueError, match="frequency_hz"):
        synthesize_matching_network({"source": 50, "load": 100})
    with pytest.raises(ValueError, match="positive real"):
        synthesize_matching_network({"frequency_hz": 1e6, "source": 50,
                                     "load": {"r": 0, "x": 10}})
    with pytest.raises(ValueError, match="topology"):
        synthesize_matching_network({"frequency_hz": 1e6, "source": 50,
                                     "load": 100, "topology": "banana"})


# --- pi / T -----------------------------------------------------------------------


def test_pi_network_matches_and_is_narrower_than_l():
    l_res = synthesize_matching_network({
        "frequency_hz": 10e6, "source": 50, "load": 200, "e_series": "E96",
    })
    pi_res = synthesize_matching_network({
        "frequency_hz": 10e6, "source": 50, "load": 200,
        "topology": "pi", "q": 8, "e_series": "E96",
    })
    assert pi_res["meets_spec"], pi_res
    (pi_sol,) = pi_res["solutions"]
    assert _rl(pi_sol, exact=True) > 40
    # lowpass pi = shunt C / series L / shunt C
    kinds = [(s["position"], s["kind"]) for s in pi_sol["sections"]]
    assert kinds == [("shunt", "C"), ("series", "L"), ("shunt", "C")]
    # the whole point of the Q knob: pi at Q=8 is narrower than the L match
    l_bw = l_res["best"]["verification"]["bandwidth_10db_rl_fractional"]
    pi_bw = pi_sol["verification"]["bandwidth_10db_rl_fractional"]
    assert pi_bw < l_bw, (pi_bw, l_bw)


def test_t_network_matches():
    res = synthesize_matching_network({
        "frequency_hz": 7e6, "source": 10, "load": 100,
        "topology": "t", "q": 6, "e_series": "E96",
    })
    assert res["meets_spec"], res
    (sol,) = res["solutions"]
    assert _rl(sol, exact=True) > 40
    kinds = [(s["position"], s["kind"]) for s in sol["sections"]]
    assert kinds == [("series", "L"), ("shunt", "C"), ("series", "L")]


def test_highpass_variant_swaps_arms():
    res = synthesize_matching_network({
        "frequency_hz": 10e6, "source": 50, "load": 200,
        "topology": "pi", "q": 8, "variant": "highpass",
    })
    (sol,) = res["solutions"]
    kinds = [(s["position"], s["kind"]) for s in sol["sections"]]
    assert kinds == [("shunt", "L"), ("series", "C"), ("shunt", "L")]
    assert _rl(sol, exact=True) > 40


def test_pi_q_floor_is_enforced_with_helpful_minimum():
    with pytest.raises(ValueError, match="L-match minimum 1.732"):
        synthesize_matching_network({
            "frequency_hz": 10e6, "source": 50, "load": 200,
            "topology": "pi", "q": 1.0,
        })


def test_pi_rejects_complex_terminations():
    with pytest.raises(ValueError, match="real terminations"):
        synthesize_matching_network({
            "frequency_hz": 10e6, "source": 50, "load": {"r": 100, "x": 20},
            "topology": "pi", "q": 5,
        })


# --- real component parameters (no "works virtually") ------------------------------


def _pi8(**extra):
    return synthesize_matching_network({
        "frequency_hz": 10e6, "source": 50, "load": 200,
        "topology": "pi", "q": 8, "e_series": "E96", **extra,
    })


def _l50_200(**extra):
    return synthesize_matching_network({
        "frequency_hz": 10e6, "source": 50, "load": 200, "e_series": "E96",
        **extra,
    })


def test_ideal_run_carries_warning_and_requirements():
    res = _pi8()
    assert res["component_model"] == "ideal"
    assert any("IDEAL L/C" in w for w in res["warnings"])
    reqs = res["component_requirements"]
    assert reqs["min_component_q"] and reqs["min_component_q"] > 10
    assert reqs["min_srf_hz"] and reqs["min_srf_hz"] > 10e6
    assert reqs["tolerance_class_pct"] in (10.0, 5.0, 2.0, 1.0)


def test_huge_q_reduces_to_ideal():
    res = _pi8(components={"l_q": 1e6, "c_q": 1e6,
                           "l_srf_hz": 1e12, "c_srf_hz": 1e12,
                           "l_tol_pct": 1.0, "c_tol_pct": 1.0})
    chk = res["component_check"]
    # 0.011 dB residual = MISMATCH loss from the E96 snap (RL 25.9 dB ->
    # -10log10(1-|G|^2)), not dissipation — transducer gain counts both.
    assert chk["response"]["insertion_loss_db"] < 0.02
    assert abs(chk["response"]["return_loss_db_real"]
               - chk["response"]["return_loss_db_ideal"]) < 1.0
    assert chk["ok"] and res["meets_spec"]


def test_lossy_inductor_burns_power_and_gates():
    """Loaded Q=8 through Q=20 inductors: IL ~ 4.34*Q_l/Q_u ~ 1.7 dB —
    fails the 1 dB bar; Q=200 parts pass with ~0.2 dB."""
    tight = {"l_tol_pct": 1.0, "c_tol_pct": 1.0}  # isolate the Q effect
    bad = _pi8(components={"l_q": 20, "c_q": 1000, **tight})
    good = _pi8(components={"l_q": 200, "c_q": 1000, **tight})
    il_bad = bad["component_check"]["response"]["insertion_loss_db"]
    il_good = good["component_check"]["response"]["insertion_loss_db"]
    assert 1.0 < il_bad < 4.0, il_bad
    assert il_good < 0.4, il_good
    assert not bad["component_check"]["response"]["ok"]
    assert not bad["meets_spec"]
    assert good["meets_spec"]
    # loss also detunes: realized RL below ideal
    assert (bad["component_check"]["response"]["return_loss_db_real"]
            < bad["component_check"]["response"]["return_loss_db_ideal"])


def test_srf_too_close_detunes_and_flags():
    close = _l50_200(components={"l_q": 1e6, "c_q": 1e6,
                                 "l_srf_hz": 15e6, "c_srf_hz": 1e9})
    far = _l50_200(components={"l_q": 1e6, "c_q": 1e6,
                               "l_srf_hz": 500e6, "c_srf_hz": 1e9})
    assert not close["component_check"]["srf"]["ok"]      # 1.5x f0
    assert not close["meets_spec"]
    assert far["component_check"]["srf"]["ok"]
    # the parasitic is modeled, not just flagged: realized RL drops
    assert (close["best"]["verification_real"]["return_loss_db_at_f0"]
            < far["best"]["verification_real"]["return_loss_db_at_f0"])


def test_high_q_network_is_tolerance_fragile():
    """The same 5% parts: worst corner of the Q=8 pi is far worse than the
    L match's — quantified, per corner."""
    pi = _pi8(components={"l_q": 1e6, "c_q": 1e6})
    lm = _l50_200(components={"l_q": 1e6, "c_q": 1e6})
    # measured: the Q=8 pi's worst 5% corner is ~5 dB RL — a real fail
    assert not pi["component_check"]["tolerance"]["ok"]
    pi_worst = pi["component_check"]["tolerance"]["worst_rl_db"]
    lm_worst = lm["component_check"]["tolerance"]["worst_rl_db"]
    assert pi_worst < lm_worst
    assert lm["component_check"]["tolerance"]["ok"]
    # tightening the parts rescues the pi network
    pi1 = _pi8(components={"l_q": 1e6, "c_q": 1e6,
                           "l_tol_pct": 1.0, "c_tol_pct": 1.0})
    assert (pi1["component_check"]["tolerance"]["worst_rl_db"] > pi_worst)


def test_arm_stress_shows_q_multiplication_and_gates_on_rating():
    """1 W into the Q=8 pi: arm voltages well above the 50 Ohm terminal
    level (10 V peak) — a 16 V cap rating fails, 100 V passes."""
    res = _pi8(power_w=1.0, components={"l_q": 1e6, "c_q": 1e6})
    arms = res["component_check"]["stress"]["arms"]
    assert max(a["v_peak"] for a in arms if a["kind"] == "C") > 15.0
    rated_bad = _pi8(power_w=1.0,
                     components={"l_q": 1e6, "c_q": 1e6, "c_v_rating_v": 16})
    rated_ok = _pi8(power_w=1.0,
                    components={"l_q": 1e6, "c_q": 1e6, "c_v_rating_v": 100})
    assert not rated_bad["component_check"]["stress"]["ok"]
    assert not rated_bad["meets_spec"]
    assert rated_ok["component_check"]["stress"]["ok"]


def test_required_q_is_honest():
    res = _pi8()
    need = res["component_requirements"]["min_component_q"]  # x2 safety
    ok = _pi8(components={"l_q": need, "c_q": need})
    bad = _pi8(components={"l_q": need / 20, "c_q": need / 20})
    assert ok["component_check"]["response"]["ok"]
    assert not bad["component_check"]["response"]["ok"]


def test_skipped_checks_reported_not_silently_passed():
    res = _l50_200(components={"l_q": 100, "c_q": 1000})
    chk = res["component_check"]
    assert set(chk["skipped"]) == {"srf", "stress"}
    assert chk["ok"] is True  # response + tolerance ran and passed


# --- 2-port S-parameters / Touchstone (.s2p) --------------------------------------


def test_s_params_series_impedance_closed_form():
    """A lone series impedance Z in a Z0 system is the textbook check:
    S11 = Z/(Z+2Z0), S21 = 2Z0/(Z+2Z0), and it is reciprocal + symmetric."""
    z0 = 50.0
    z = complex(30.0, 40.0)
    # ABCD of a series impedance is [[1, Z], [0, 1]].
    s11, s21, s12, s22 = _s_params(1.0, z, 0.0, 1.0, z0, z0)
    assert s11 == pytest.approx(z / (z + 2 * z0))
    assert s21 == pytest.approx(2 * z0 / (z + 2 * z0))
    assert s12 == pytest.approx(s21)   # reciprocal (A·D − B·C = 1)
    assert s22 == pytest.approx(s11)   # a series element is symmetric


def test_s_params_unequal_reference_reduces_to_equal_case():
    """Generalized (z01≠z02) conversion still matches the equal-Z0 form when
    the two references coincide — no hidden asymmetry in the formula."""
    a, b, c, d = 1.2, 8.0, 0.004j, 0.9
    equal = _s_params(a, b, c, d, 50.0, 50.0)
    # equal-Z0 textbook expressions
    dn = a + b / 50.0 + c * 50.0 + d
    assert equal[0] == pytest.approx((a + b / 50.0 - c * 50.0 - d) / dn)
    assert equal[1] == pytest.approx(2.0 / dn)


def test_matched_l_network_s_params_are_ideal():
    """Matched L (50→200): |S11| tiny, |S21| ≈ 0 dB, reciprocity S12==S21,
    port references are the source/load real parts."""
    res = synthesize_matching_network({
        "frequency_hz": 100e6, "source": 50, "load": 200, "e_series": "E96",
    })
    sp = res["best"]["s_params"]
    assert sp["z0_port1_ohms"] == pytest.approx(50.0)
    assert sp["z0_port2_ohms"] == pytest.approx(200.0)
    assert sp["s11"]["mag_db"] < -20.0            # near-perfect match
    assert abs(sp["s21"]["mag_db"]) < 0.1         # lossless -> 0 dB thru
    # reciprocity on the realized (snapped) network
    assert sp["s12"]["re"] == pytest.approx(sp["s21"]["re"], abs=1e-9)
    assert sp["s12"]["im"] == pytest.approx(sp["s21"]["im"], abs=1e-9)
    # every solution carries an S-matrix, not just the best one
    assert all("s_params" in s for s in res["solutions"])


def test_touchstone_s2p_roundtrip_and_format():
    """Opt-in .s2p: valid Touchstone option line, one data row per swept
    point with 9 columns, and a round-trip of the row nearest f0 that
    rebuilds a reciprocal S-matrix."""
    res = synthesize_matching_network({
        "frequency_hz": 100e6, "source": 50, "load": 200,
        "touchstone": True,
    })
    assert res["touchstone_ref_ohms"] == pytest.approx(50.0)
    lines = res["touchstone_s2p"].splitlines()

    opt = [ln for ln in lines if ln.startswith("#")]
    assert len(opt) == 1
    toks = opt[0].split()
    assert [t.upper() for t in toks[1:5]] == ["HZ", "S", "RI", "R"]
    assert float(toks[5]) == pytest.approx(50.0)

    data = [ln for ln in lines if ln and not ln.startswith(("!", "#"))]
    assert len(data) == 1601
    assert all(len(ln.split()) == 9 for ln in data)

    freqs = [float(ln.split()[0]) for ln in data]
    i0 = min(range(len(freqs)), key=lambda i: abs(freqs[i] - 100e6))
    cols = [float(x) for x in data[i0].split()]
    s11 = complex(cols[1], cols[2])
    s21 = complex(cols[3], cols[4])
    s12 = complex(cols[5], cols[6])
    assert s12 == pytest.approx(s21, abs=1e-9)   # reciprocal network
    # single-ref (R=50) reflection is the physical 50 Ω measurement — with a
    # 200 Ω load it is decidedly non-zero, unlike the port-renormalized
    # s_params on the solution.
    assert abs(s11) > 0.1


def test_touchstone_absent_unless_requested():
    res = synthesize_matching_network({
        "frequency_hz": 100e6, "source": 50, "load": 200,
    })
    assert "touchstone_s2p" not in res
