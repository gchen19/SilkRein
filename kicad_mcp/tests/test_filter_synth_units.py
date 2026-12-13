"""Direct unit tests for the helpers the SR-1681 ``filter_synthesis.py`` split isolates.

Measured before writing these: 29 of the module's 40 definitions were never
named by any test — including all 8 functions of the biquad stage designer and
all 11 of the finite-GBW op-amp model. They were exercised only through
``synthesize_filter`` end to end, where a wrong design equation surfaces as "the
response missed the mask", not as a failure that names the stage.

The strongest check here needs no recorded numbers. This module holds THREE
independently written descriptions of each active stage:

  1. the design equations that pick R and C for a target (w0, Q);
  2. the ``f0_hz`` / ``q`` / ``gain`` the designer REPORTS for what it built;
  3. the component-level nodal model in ``_stage_response_finite``.

``test_reported_f0_q_match_the_nodal_model`` makes 2 and 3 agree to 1e-6 for
every topology, so a sign or a swapped R in any one of them is a failure.
External anchors are table values from Matthaei/Young/Jones and the IEC 60063
E-series. Helpers are imported from the ``filter_synth_*`` module that OWNS
them, which is also what makes a diff there select this file in ``ci_affected``.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from kicad_mcp.authoring import filter_synth_prototype, filter_synthesis
from kicad_mcp.authoring.filter_synth_biquad import (
    _biquad_response,
    _geffe_bp_pairs,
    _mfb_bp,
    _mfb_lp,
    _rc_stage,
    _sallen_key_hp,
    _sallen_key_lp,
    _snap_cap_at_least,
)
from kicad_mcp.authoring.filter_synth_opamp import (
    _cascade_finite,
    _opamp_open_loop,
    _passband_deviation_db,
    _passband_mask,
    _required_gbw,
    _stage_noise_gain,
    _stage_response_finite,
)
from kicad_mcp.authoring.filter_synth_prototype import (
    butterworth_g,
    chebyshev_g,
    lowpass_poles,
    required_order,
)
from kicad_mcp.authoring.filter_synth_values import (
    _geometric_series,
    e_series_values,
    format_value,
    snap_e_series,
)
from kicad_mcp.authoring.filter_synth_verify import _edge_down, _edge_up, _interp_crossing

W0 = 2 * math.pi * 1000.0                      # 1 kHz
FREQ = np.logspace(0, 6, 1201)


# --- filter_synth_values ---------------------------------------------------------------

def test_e_series_sizes_and_known_iec_60063_members():
    assert [len(e_series_values(s)) for s in ("E12", "E24", "E48", "E96")] == [12, 24, 48, 96]
    assert {1.0, 4.7, 8.2} <= set(e_series_values("e12"))            # case-insensitive
    assert {1.05, 2.49, 9.53} <= set(e_series_values("E48"))
    assert {1.02, 2.49, 4.99, 9.76} <= set(e_series_values("E96"))
    for s in ("E12", "E24", "E48", "E96"):
        v = e_series_values(s)
        assert v[0] == 1.0 and list(v) == sorted(set(v)) and v[-1] < 10.0


def test_geometric_series_is_three_significant_figures():
    assert all(float(f"{m:.3g}") == m for m in _geometric_series(96))


def test_snap_is_geometric_not_arithmetic():
    """1.1 | 1.2: the geometric midpoint is sqrt(1.32) = 1.1489, not 1.15."""
    assert snap_e_series(1.14, "E24") == 1.1
    assert snap_e_series(1.149, "E24") == 1.2
    assert snap_e_series(1.15, "E24") == 1.2


def test_snap_crosses_a_decade_and_keeps_the_unit():
    assert snap_e_series(9.76, "E24") == 10.0         # 9.1 is further away than 10
    assert snap_e_series(0.98e-9, "E12") == 1.0e-9
    assert snap_e_series(15.2e3, "E24") == 15e3
    assert snap_e_series(4.7e-9, "E12") == 4.7e-9     # already a member: unchanged, no float dust


@pytest.mark.parametrize("bad", [0.0, -1.0, math.inf, math.nan])
def test_snap_refuses_non_positive_and_non_finite(bad):
    with pytest.raises(ValueError, match="cannot snap"):
        snap_e_series(bad)


def test_unknown_series_names_the_valid_ones():
    with pytest.raises(ValueError, match=r"E12.*E24.*E48.*E96"):
        e_series_values("E192")


@pytest.mark.parametrize("value,unit,text", [
    (1.59e-8, "F", "15.9nF"), (4700.0, "", "4.7k"), (1e6, "", "1Meg"), (0, "F", "0"),
    (2.2e-12, "F", "2.2pF"), (0.01, "", "10m"), (999.95, "", "1k"), (1e-13, "F", "1e-13F"),
    (-3300.0, "", "-3.3k"),
])
def test_format_value_is_spice_safe(value, unit, text):
    assert format_value(value, unit) == text


def test_mega_is_never_a_bare_m():
    """SPICE reads ``M`` as milli; a 1 MΩ resistor emitted as ``1M`` is 1 mΩ."""
    assert format_value(2.2e6) == "2.2Meg" and not format_value(2.2e6).endswith("M")


# --- filter_synth_prototype -----------------------------------------------------------------

def test_butterworth_g_values():
    assert butterworth_g(1) == pytest.approx([2.0])
    assert butterworth_g(2) == pytest.approx([math.sqrt(2)] * 2)
    assert butterworth_g(3) == pytest.approx([1.0, 2.0, 1.0])
    g5 = butterworth_g(5)
    assert g5 == pytest.approx(g5[::-1]) and g5 == pytest.approx([0.618, 1.618, 2.0, 1.618, 0.618],
                                                                  abs=5e-4)


def test_chebyshev_g_matches_the_half_db_table():
    """Matthaei, Young & Jones, 0.5 dB ripple."""
    g, load = chebyshev_g(3, 0.5)
    assert g == pytest.approx([1.5963, 1.0967, 1.5963], abs=5e-4) and load == 1.0
    g, load = chebyshev_g(2, 0.5)
    assert g == pytest.approx([1.4029, 0.7071], abs=5e-4)
    assert load == pytest.approx(1.9841, abs=5e-4)               # even order: unequal termination


@pytest.mark.parametrize("fn,args", [(butterworth_g, (0,)), (chebyshev_g, (0, 0.5)),
                                     (chebyshev_g, (3, 0.0)), (chebyshev_g, (3, -1.0))])
def test_prototype_refusals(fn, args):
    with pytest.raises(ValueError):
        fn(*args)


def _mag_db_from_poles(half_poles, w: float) -> float:
    """|H(jw)| in dB, DC-normalized, from one-per-conjugate-pair poles."""
    poles = []
    for p in half_poles:
        poles += [p] if abs(p.imag) < 1e-9 else [p, p.conjugate()]
    h = np.prod([abs(p) for p in poles]) / np.prod([abs(1j * w - p) for p in poles])
    return 20 * math.log10(h)


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 6])
def test_butterworth_poles_are_3db_at_unity_and_on_the_unit_circle(n):
    poles = lowpass_poles("butterworth", n)
    assert all(abs(p) == pytest.approx(1.0) and p.real < 0 for p in poles)
    assert _mag_db_from_poles(poles, 1.0) == pytest.approx(-3.0103, abs=1e-3)
    assert len(poles) == (n + 1) // 2                       # one per pair, + the real pole


def test_poles_come_back_in_ascending_q_with_the_real_pole_last():
    poles = lowpass_poles("butterworth", 5)
    qs = [abs(p) / (2 * abs(p.real)) for p in poles[:-1]]
    assert qs == sorted(qs) and qs == pytest.approx([0.618, 1.618], abs=5e-4)
    assert poles[-1] == complex(-1.0, 0.0)


@pytest.mark.parametrize("n,ripple", [(3, 0.5), (3, 1.0), (5, 0.1), (5, 1.0)])
def test_chebyshev_poles_put_the_ripple_edge_at_unity(n, ripple):
    """Odd order: DC is a ripple peak, so the band edge sits exactly ``ripple`` down."""
    assert _mag_db_from_poles(lowpass_poles("chebyshev", n, ripple), 1.0) == \
        pytest.approx(-ripple, abs=1e-6)


@pytest.mark.parametrize("n", [2, 3, 4, 5])
def test_bessel_poles_are_normalized_to_3db_at_unity(n):
    assert _mag_db_from_poles(lowpass_poles("bessel", n), 1.0) == pytest.approx(-3.0103, abs=0.02)


def test_unknown_family_is_refused():
    with pytest.raises(ValueError, match="unknown family"):
        lowpass_poles("elliptic", 3)


def test_required_order():
    assert required_order("butterworth", 1e3, 1e4, 40.0) == 2        # 40 dB/decade per 2 poles
    assert required_order("butterworth", 1e3, 1e4, 40.1) == 3
    assert required_order("butterworth", 1e3, 2e3, 60.0) == 10
    assert required_order("chebyshev", 1e3, 2e3, 60.0, 0.5) < 10     # steeper skirt, fewer poles
    assert required_order("bessel", 1e3, 1e4, 40.0) == 2         # documented: butterworth estimate
    assert required_order("butterworth", 1e3, 1e6, 3.0) == 1         # never below first order
    with pytest.raises(ValueError, match="above the passband"):
        required_order("butterworth", 1e3, 1e3, 40.0)


# --- filter_synth_biquad: design equations ------------------------------------------------------

STAGES = {
    "sallen_key_lp": lambda q: _sallen_key_lp(W0, q, "E96", "E96"),
    "sallen_key_hp": lambda q: _sallen_key_hp(W0, q, "E96", "E96"),
    "mfb_lp": lambda q: _mfb_lp(W0, q, 2.0, "E96", "E96"),
    "mfb_bp": lambda q: _mfb_bp(W0, q, 1.0, "E96", "E96"),
}


@pytest.mark.parametrize("topology", sorted(STAGES))
@pytest.mark.parametrize("q", [0.5412, 0.7071, 1.3066, 3.0])
def test_a_designed_stage_lands_on_its_target(topology, q):
    """E96 parts are 2.4 % apart: four of them put f0 within ~5 % and Q within ~12 %."""
    st = STAGES[topology](q)
    assert st["type"] == topology
    assert st["f0_hz"] == pytest.approx(1000.0, rel=0.05)
    assert st["q"] == pytest.approx(q, rel=0.12)
    assert all(v > 0 and snap_e_series(v, "E96") == v for v in st["components"].values())


@pytest.mark.parametrize("topology", sorted(STAGES))
@pytest.mark.parametrize("q", [0.5412, 0.7071, 1.3066, 3.0])
def test_reported_f0_q_match_the_nodal_model(topology, q):
    """The REPORTED (f0, q, gain) and the component-level nodal equations are two
    separately written models of the same circuit. They must describe one curve."""
    st = STAGES[topology](q)
    nodal = np.abs(_stage_response_finite(st, FREQ, None))          # ideal op-amp
    shape = _biquad_response([st], FREQ)
    assert nodal == pytest.approx(st.get("gain", 1.0) * shape, rel=1e-6)


@pytest.mark.parametrize("q", [0.5412, 0.7071, 2.0, 5.0, 10.0])
def test_sallen_key_lp_stays_realizable_at_high_q(q):
    """C1 >= 4Q²·C2 or R1, R2 go complex; the snap must never round below it."""
    c = _sallen_key_lp(W0, q, "E24", "E12")["components"]
    assert c["C1"] >= 4 * q * q * c["C2"]


def test_sallen_key_hp_uses_equal_caps_and_sets_q_by_the_resistor_ratio():
    st = _sallen_key_hp(W0, 2.0, "E96", "E96")
    c = st["components"]
    assert c["C1"] == c["C2"]
    assert st["q"] == pytest.approx(math.sqrt(c["R2"] / c["R1"]) / 2)


def test_mfb_lp_reports_the_gain_it_built_not_the_gain_asked_for():
    st = _mfb_lp(W0, 0.7071, 4.0, "E24", "E24")
    assert st["gain"] == st["components"]["R2"] / st["components"]["R1"]
    assert st["gain"] == pytest.approx(4.0, rel=0.08)
    # gain 0 means unity; the sign is dropped (the stage inverts regardless)
    assert _mfb_lp(W0, 0.7071, 0.0, "E96", "E96")["gain"] == pytest.approx(1.0, rel=0.04)
    assert _mfb_lp(W0, 0.7071, -4.0, "E96", "E96")["gain"] == pytest.approx(4.0, rel=0.04)


def test_mfb_bp_clamps_a_gain_that_would_need_a_negative_r3():
    """R3 = 1/(C·w0·(2Q − H0/Q)) needs H0 < 2Q²; past that the design falls back to Q²."""
    q = 2.0
    asked = _mfb_bp(W0, q, 50.0, "E96", "E96")
    assert asked["gain"] == pytest.approx(q * q, rel=0.05)
    assert all(v > 0 for v in asked["components"].values())
    under = _mfb_bp(W0, q, 3.0, "E96", "E96")                  # 3 < 2Q² = 8: honoured as asked
    assert under["gain"] == pytest.approx(3.0, rel=0.05)


def test_rc_stage():
    st = _rc_stage("lowpass", W0, "E96", "E96")
    assert st["type"] == "rc_lowpass" and st["q"] is None
    r, c = st["components"]["R1"], st["components"]["C1"]
    assert st["f0_hz"] == pytest.approx(1 / (2 * math.pi * r * c))
    assert st["f0_hz"] == pytest.approx(1000.0, rel=0.03)


def test_snap_cap_at_least_never_returns_below_the_floor():
    cases = [(1.0e-9, 1.0e-9), (1.04e-9, 1.04e-9), (4.0e-9, 4.69e-9), (8.3e-9, 9.9e-9)]
    for target, floor in cases:
        got = _snap_cap_at_least(target, floor, "E12")
        assert got >= floor and snap_e_series(got, "E12") == got


def test_geffe_pairs_of_a_real_pole_are_one_resonator_at_w0():
    (w1, q1), (w2, q2) = _geffe_bp_pairs(complex(-1.0, 0.0), W0, W0 / 10)
    assert w1 == pytest.approx(W0) and w2 == pytest.approx(W0)
    assert q1 == pytest.approx(10.0) and q2 == pytest.approx(10.0)          # Q = w0 / bandwidth


def test_geffe_pairs_are_geometrically_symmetric_with_equal_q():
    (w1, q1), (w2, q2) = _geffe_bp_pairs(complex(-0.7071, 0.7071), W0, W0 / 5)
    assert w1 * w2 == pytest.approx(W0 ** 2)                # roots of s² − p·dw·s + w0²
    assert q1 == pytest.approx(q2)
    assert w1 != pytest.approx(w2, rel=1e-3) and q1 > 5.0   # split, and sharper than w0/dw


def test_biquad_response_landmarks():
    f0 = np.array([1000.0])
    def st(t, q):
        return {"type": t, "f0_hz": 1000.0, "q": q}
    # a 2nd-order LP / HP peaks at |H(f0)| = Q; a band-pass is unity at its centre
    assert _biquad_response([st("sallen_key_lp", 3.0)], f0) == pytest.approx([3.0])
    assert _biquad_response([st("sallen_key_hp", 3.0)], f0) == pytest.approx([3.0])
    assert _biquad_response([st("mfb_bp", 3.0)], f0) == pytest.approx([1.0])
    assert _biquad_response([st("rc_lowpass", None)], f0) == pytest.approx([2 ** -0.5])
    assert _biquad_response([st("rc_highpass", None)], f0) == pytest.approx([2 ** -0.5])
    ends = np.array([1e-3, 1e9])
    assert _biquad_response([st("mfb_lp", 0.7)], ends) == pytest.approx([1.0, 0.0], abs=1e-6)
    assert _biquad_response([st("sallen_key_hp", 0.7)], ends) == pytest.approx([0.0, 1.0], abs=1e-6)


def test_biquad_response_of_a_cascade_is_the_product():
    a, b = STAGES["sallen_key_lp"](0.5412), STAGES["mfb_lp"](1.3066)
    assert _biquad_response([a, b], FREQ) == pytest.approx(
        _biquad_response([a], FREQ) * _biquad_response([b], FREQ))


# --- filter_synth_opamp: the finite-GBW model ---------------------------------------------------

def test_open_loop_gain_is_aol_at_dc_and_unity_at_gbw():
    a = _opamp_open_loop(np.array([1e-3, 1e6, 1e7]), 1e6, 1e5)
    assert abs(a[0]) == pytest.approx(1e5, rel=1e-6)
    assert abs(a[1]) == pytest.approx(1.0, rel=1e-4)                # |A| = 1 at f = GBW
    assert abs(a[2]) == pytest.approx(0.1, rel=1e-3)                # −20 dB/decade beyond


@pytest.mark.parametrize("topology", sorted(STAGES))
def test_the_real_opamp_response_converges_to_ideal_as_gbw_grows(topology):
    st = STAGES[topology](1.3066)
    band = FREQ[FREQ < 2e4]
    ideal = np.abs(_stage_response_finite(st, band, None))
    err = [float(np.max(np.abs(np.abs(_stage_response_finite(st, band, gbw, 1e7)) / ideal - 1)))
           for gbw in (1e5, 1e7, 1e9, 1e11)]
    assert err == sorted(err, reverse=True) and err[0] > 1e-2 and err[-1] < 1e-4


def test_rc_stages_ignore_the_opamp():
    st = _rc_stage("highpass", W0, "E96", "E96")
    assert np.allclose(_stage_response_finite(st, FREQ, 1e3),
                       _stage_response_finite(st, FREQ, None))


def test_unknown_stage_type_is_refused():
    with pytest.raises(ValueError, match="unknown stage type"):
        _stage_response_finite({"type": "twin_t", "components": {}}, FREQ, None)


def test_cascade_is_the_running_product():
    stages = [STAGES["sallen_key_lp"](0.5412), STAGES["sallen_key_lp"](1.3066)]
    total, cumulative = _cascade_finite(stages, FREQ, 1e7)
    first = _stage_response_finite(stages[0], FREQ, 1e7)
    assert cumulative[0] == pytest.approx(np.abs(first))
    assert cumulative[1] == pytest.approx(np.abs(total))
    assert total == pytest.approx(first * _stage_response_finite(stages[1], FREQ, 1e7))


def test_passband_masks():
    f = np.array([10.0, 900.0, 1000.0, 1100.0, 5e4, 2e5])
    assert list(_passband_mask("lowpass", {"cutoff_hz": 1000.0}, f)) == [1, 1, 1, 0, 0, 0]
    # a high-pass "passband" is capped at 100·fc, where the op-amp — not the filter — rolls off
    assert list(_passband_mask("highpass", {"cutoff_hz": 1000.0}, f)) == [0, 0, 1, 1, 1, 0]
    bp = {"center_hz": 1000.0, "bandwidth_hz": 200.0}
    assert list(_passband_mask("bandpass", bp, f)) == [0, 1, 1, 1, 0, 0]


def test_required_gbw_is_the_bisected_limit_times_the_safety_factor():
    stages = [STAGES["sallen_key_lp"](0.7071)]
    req = {"cutoff_hz": 1000.0}
    need = _required_gbw(stages, "lowpass", req, max_deviation_db=0.5, safety=5.0)
    limit = need / 5.0
    assert _passband_deviation_db(stages, "lowpass", req, limit, 1e5) <= 0.5
    assert _passband_deviation_db(stages, "lowpass", req, limit / 2, 1e5) > 0.5
    assert _required_gbw(stages, "lowpass", req, max_deviation_db=0.5, safety=1.0) == \
        pytest.approx(limit)
    # A tighter budget can only ask for more bandwidth.
    assert _required_gbw(stages, "lowpass", req, max_deviation_db=0.1) > need


def test_required_gbw_is_none_when_no_single_pole_part_can_do_it():
    stages = [STAGES["mfb_lp"](0.7071)]
    # Aol = 10 cannot hold an inverting gain-of-2 stage within 0.01 dB at ANY bandwidth.
    assert _required_gbw(stages, "lowpass", {"cutoff_hz": 1000.0},
                         max_deviation_db=0.01, aol=10.0) is None


def test_stage_noise_gain():
    assert _stage_noise_gain(STAGES["sallen_key_lp"](1.0)) == 1.0           # unity follower
    assert _stage_noise_gain(_rc_stage("lowpass", W0, "E24", "E24")) == 0.0  # passive
    st = {"type": "mfb_lp", "components": {"R1": 10e3, "R2": 20e3, "R3": 10e3}}
    assert _stage_noise_gain(st) == pytest.approx(1 + 20e3 / 5e3)            # 1 + R2 / (R1 ∥ R3)


# --- filter_synth_verify: band-edge finders -------------------------------------------------------

def _first_order(kind: str, fc: float = 1000.0):
    f = np.logspace(0, 6, 601)
    x = f / fc
    mag = 1 / np.sqrt(1 + x * x) if kind == "lp" else x / np.sqrt(1 + x * x)
    return f, 20 * np.log10(mag)


def test_interp_crossing_interpolates_in_log_frequency():
    f, m = np.array([100.0, 1000.0]), np.array([0.0, -20.0])
    assert _interp_crossing(f, m, -10.0, 0, 1) == pytest.approx(10 ** 2.5)   # not 550
    assert _interp_crossing(f, m, 0.0, 0, 1) == pytest.approx(100.0)


def test_edge_down_finds_a_lowpass_corner_and_edge_up_a_highpass_corner():
    assert _edge_down(*_first_order("lp"), -3.0103) == pytest.approx(1000.0, rel=2e-3)
    assert _edge_up(*_first_order("hp"), -3.0103) == pytest.approx(1000.0, rel=2e-3)


def test_edges_at_the_grid_boundary_and_when_never_reached():
    f, m = _first_order("lp")
    assert _edge_up(f, m, -3.0103) == f[0]                  # already above the level at the start
    assert _edge_down(f, -m - 200.0, -3.0) is None          # never reaches it
    assert _edge_up(f, m - 200.0, -3.0) is None
    fh, mh = _first_order("hp")
    assert _edge_down(fh, mh, -3.0103) == fh[-1]            # still above the level at the end


def test_edge_down_scans_from_the_top_so_a_ripple_valley_is_not_the_edge():
    f = np.logspace(2, 4, 401)
    m = np.where(f < 3000.0, 0.0, -40.0)
    m[(f > 500.0) & (f < 600.0)] = -1.0                     # an equiripple valley grazing −0.5 dB
    assert _edge_down(f, m, -0.5) == pytest.approx(3000.0, rel=0.02)


# --- the façade contract ------------------------------------------------------------------

def test_facade_reexports_the_same_objects_and_keeps_its_public_api():
    assert filter_synthesis._sallen_key_lp is _sallen_key_lp
    assert filter_synthesis._stage_response_finite is _stage_response_finite
    assert filter_synthesis.snap_e_series is snap_e_series
    # hoisted out of the "top-level" section to break a verify -> design cycle (SR-1681)
    assert filter_synthesis._KINDS is filter_synth_prototype._KINDS
    assert {"lowpass", "highpass", "bandpass"} <= set(filter_synthesis._KINDS)
    assert [n for n in filter_synthesis.__all__ if not hasattr(filter_synthesis, n)] == []
