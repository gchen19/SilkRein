"""The matching search against closed forms and an ABCD chain written here:
nothing below compares the module with itself except where it says so."""
from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from silkroute.em.openems import chip_matching as cm
from silkroute.em.openems import match_tuner as mt
from silkroute.em.openems.ifa_real_part import cascade_real, part_z

IDEAL = mt.Rig(model="ideal")
REAL = mt.Rig(pad_pf=0.05, via_nh=0.7)
PI, T = mt.LAYOUTS["pi"][0], mt.LAYOUTS["t"][0]


def series_rlc(f, r, q, f_res):
    """R in series with L and C of the given Q, resonant at ``f_res``."""
    f = np.asarray(f, dtype=float)
    return r + 1j * r * q * (f / f_res - f_res / f)


def abcd(f, z_ant, slots, parts, rig):
    """(Γ, delivered ratio) by 2×2 matrices, one frequency at a time."""
    gammas, power = [], []
    for fk, za in zip(np.atleast_1d(f), np.atleast_1d(z_ant), strict=True):
        w = 2 * math.pi * fk
        pad = 1j * w * rig.pad_pf * 1e-12

        def shunt(y):
            return np.array([[1, 0], [y, 1]], dtype=complex)

        m = np.eye(2, dtype=complex)
        for slot, p in zip(slots, parts, strict=True):
            if p.kind in ("L", "C"):
                z = complex(part_z(p._asdict(), [fk], rig.model)[0])
            else:
                z = (0.0 if rig.model == "ideal" else
                     mt.JUMPER_R_OHM + 1j * w * mt.JUMPER_L_NH * 1e-9)
            if slot.startswith("series"):
                m = m @ shunt(pad) @ np.array([[1, z], [0, 1]], dtype=complex) @ shunt(pad)
            else:
                y = 0.0 if p.kind == "DNP" else 1 / (z + 1j * w * rig.via_nh * 1e-9)
                m = m @ shunt(pad + y)
        (a, b), (c, d) = m
        zin = (a * za + b) / (c * za + d)
        gammas.append((zin - 50) / (zin + 50))
        i_l = 1 / (a * za + b + 50 * (c * za + d))      # 1 V behind 50 ohm
        power.append(abs(i_l) ** 2 * za.real / (1 / (4 * 50)))
    return np.array(gammas), np.array(power)


# --- values ---------------------------------------------------------------------

@pytest.mark.parametrize(("text", "kind", "si"), [
    ("2.7nH", "L", 2.7e-9), ("2n7H", "L", 2.7e-9), ("1.2 pF C0G 50V", "C", 1.2e-12),
    ("1p5", "C", 1.5e-12), ("0.3pF", "C", 0.3e-12), ("0R", "0R", 0), ("0", "0R", 0),
    ("0 ohm", "0R", 0), ("DNP", "DNP", 0), ("nc", "DNP", 0),
    ("DNI", "DNP", 0), ("do not fit", "DNP", 0), ("0.1uF", "C", 1e-7)])
def test_part_values_read(text, kind, si):
    p = mt.parse_part(text)
    assert p.kind == kind and p.value_si == pytest.approx(si)
    assert mt.parse_part(p.label) == p


@pytest.mark.parametrize("text", ["2.7", "2R2", "", "abc", "2n7", "0pF", "10k", "-1pF", "1.2n5H",
                                  "0 pF", "0 nH", "2.7nH DNP", "1.2pF (DNP)", "0R DNP"])
def test_part_values_refused(text):
    with pytest.raises(ValueError, match="part value"):
        mt.parse_part(text)


def test_a_designator_settles_a_value_with_no_unit():
    assert mt.parse_part("2n7", hint="L").kind == "L"
    assert mt.parse_part("2n7", hint="C").kind == "C"


@pytest.mark.parametrize(("h_mm", "eps_r", "pf"), [(1.0, 4.4, 0.040), (0.1, 4.4, 0.171),
                                                   (0.2, 4.4, 0.099)])
def test_a_pad_is_a_length_of_microstrip(h_mm, eps_r, pf):
    """Wheeler / Hammerstad by hand for w = 0.6 mm: at h = 0.1 mm Z0 = 22.4 ohm and
    eps_eff = 3.68, so 284 pF/m. Scaling the parallel plate by a fringe factor
    fitted at 1 mm gives 0.40 pF there."""
    assert mt.pad_capacitance_pf(h_mm, eps_r) == pytest.approx(pf, rel=0.05)


# --- one network ----------------------------------------------------------------

@pytest.mark.parametrize("rig", [IDEAL, REAL])
@pytest.mark.parametrize(("slots", "values"), [
    (PI, ("1.2pF", "3.3nH", "0.8pF")), (PI, ("DNP", "0R", "DNP")), (PI, ("5.6nH", "2pF", "DNP")),
    (T, ("1pF", "2.7nH", "3.9nH")), (T, ("0R", "DNP", "3.9nH")),
    (mt.LAYOUTS["l"][0], ("3.3nH", "1.5pF")), (mt.LAYOUTS["l"][1], ("1.5pF", "3.3nH"))])
def test_a_network_reads_as_an_independent_abcd_chain(rig, slots, values):
    f = np.array([0.9e9, 2.45e9, 5.5e9])
    z = np.array([12 - 40j, 35 + 22j, 150 + 80j])
    parts = tuple(mt.parse_part(v) for v in values)
    got = mt.evaluate(f, z, slots, parts, rig)
    gamma, power = abcd(f, z, slots, parts, rig)
    np.testing.assert_allclose(got["s11_db"], 20 * np.log10(abs(gamma)), atol=1e-9)
    np.testing.assert_allclose(got["delivered_db"], 10 * np.log10(power), atol=1e-9)
    # delivered = what is not reflected, less what the parts burn
    np.testing.assert_allclose(got["delivered_db"],
                               10 * np.log10(1 - abs(gamma) ** 2) - got["loss_db"], atol=1e-9)
    np.testing.assert_allclose(mt.remove_network(f, got["z_in_ohm"], slots, parts, rig), z,
                               rtol=1e-9)


def test_a_full_footprint_is_the_real_part_cascade():
    f = np.array([2.4e9, 2.48e9])
    parts = tuple(mt.parse_part(v) for v in ("1.2pF", "3.3nH", "0.8pF"))
    els = [{"role": s.split("_")[0], **p._asdict()} for s, p in zip(PI, parts, strict=True)]
    z = mt.evaluate(f, np.array([20 + 5j, 22 + 9j]), PI, parts, REAL)["z_in_ohm"]
    np.testing.assert_allclose(z, cascade_real(f, [20 + 5j, 22 + 9j], els, pad_pf=0.05,
                                               via_nh=0.7), rtol=1e-12)


# --- the search -----------------------------------------------------------------

def test_the_closed_form_l_match_is_found_when_the_kit_holds_it():
    """20 + j15 Ω to 50 Ω: Q = √(50/20 − 1), so 20·Q − 15 Ω in line at the
    antenna and 50/Q Ω to ground at the source, as L then C."""
    f0, q = 2.45e9, math.sqrt(50 / 20 - 1)
    w = 2 * math.pi * f0
    l_exact, c_exact = (20 * q - 15) / w, q / (50 * w)
    parts = [mt.make_part("C", c_exact * k) for k in (0.5, 1, 2)]
    parts += [mt.make_part("L", l_exact * k) for k in (0.5, 1, 2)]
    nets, n = mt.search([f0], [20 + 15j], mt.LAYOUTS["pi"], parts, IDEAL)
    assert n == 7 ** 3
    assert [(p.kind, p.value_si) for p in nets[0]["parts"]] == [
        ("C", c_exact), ("L", l_exact), ("DNP", 0.0)]
    assert nets[0]["delivered_worst_db"] == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("layout", ["pi", "t", "l"])
def test_the_search_misses_nothing(layout):
    """Every combination of a small kit by the ABCD chain above, over a band."""
    band = [(2.3e9, 2.6e9)]
    f = mt.band_grid(band)
    z = series_rlc(f, 15.0, 12.0, 2.3e9)
    parts, _ = mt.catalog_parts(2.6e9, REAL, {"C_pf": [0.5, 1.5, 4.7], "L_nh": [2.2, 5.6]})
    nets, n = mt.search(f, z, mt.LAYOUTS[layout], parts, REAL)
    best, count = -math.inf, 0
    for slots in mt.LAYOUTS[layout]:
        states = [[mt.JUMPER if s.startswith("series") else mt.DNP, *parts] for s in slots]
        for combo in itertools.product(*states):
            count += 1
            best = max(best, 10 * math.log10(abcd(f[::8], z[::8], slots, combo, REAL)[1].min()))
    # The brute force reads every eighth frequency, both edges among them.
    got = nets[0]["delivered_worst_db"]
    assert n == count and got == pytest.approx(best, abs=0.02) and got <= best + 1e-9


def test_a_lossy_part_that_only_flatters_s11_loses():
    """1 − j300 Ω with Q-15 inductors: the lowest |S11| and the most delivered
    power are different networks, and the search returns the second."""
    rig = mt.Rig(inductor_q=15.0)
    parts, _ = mt.catalog_parts(0.9e9, rig)
    f, z = np.array([0.868e9]), np.array([1 - 300j])
    nets, _ = mt.search(f, z, mt.LAYOUTS["pi"], parts, rig, keep_per_arrangement=200)
    s11 = [float(mt.evaluate(f, z, n["slots"], n["parts"], rig)["s11_db"][0]) for n in nets]
    k = int(np.argmin(s11))
    assert nets[0]["delivered_worst_db"] > nets[k]["delivered_worst_db"] + 0.1
    assert s11[0] > s11[k]


def test_the_stock_range_stops_where_parts_stop_being_parts():
    low, _ = mt.catalog_parts(0.9e9, REAL)
    high, _ = mt.catalog_parts(5.8e9, REAL)
    assert {"0.2pF", "0.9pF", "1.1pF", "12nH"} <= {p.label for p in low}
    # 0.32 nH with 1.5 pF resonates at 7.3 GHz, under 1.5 x 5.8.
    assert "1.5pF" not in {p.label for p in high} and "0.9pF" in {p.label for p in high}
    # Two bands: the margin at the low one, and still a part at the high one.
    both, _ = mt.catalog_parts([0.96e9, 2.5e9], REAL)
    assert "12pF" in {p.label for p in both} and "13pF" not in {p.label for p in both}
    kit, notes = mt.catalog_parts(5.8e9, REAL, {"C_pf": [1.5, 0.5]})
    assert [p.label for p in kit] == ["0.5pF", "1.5pF"] and "1.5pF" in notes[0]


# --- limits and tolerance -------------------------------------------------------

@pytest.mark.parametrize("f_res", [2.45e9, 2.9e9])
def test_antenna_q_and_the_bode_fano_limit_of_a_series_rlc(f_res):
    """Off resonance the tuning part stores energy too: Q is the larger of
    ωL/R and 1/ωCR."""
    f = np.linspace(2e9, 3.2e9, 121)
    q = mt.antenna_q(f, series_rlc(f, 30.0, 25.0, f_res), 2.45e9, 40e6)
    assert q == pytest.approx(25.0 * max(2.45e9 / f_res, f_res / 2.45e9), rel=0.01)
    # ln(1/Γ) = π/(Q·FBW): Q 25 over 10 % is Γ = e^(-1.2566) = 0.2846.
    assert 10 ** (mt.bode_fano_s11_db(25.0, 0.1) / 20) == pytest.approx(0.28461, rel=1e-4)


def test_no_lossless_network_beats_the_bode_fano_limit():
    band = [(2.2e9, 2.7e9)]
    f = mt.band_grid(band)
    fc = math.sqrt(2.2 * 2.7) * 1e9
    limit = mt.bode_fano_s11_db(20.0, 0.5e9 / fc)
    parts, _ = mt.catalog_parts(2.7e9, IDEAL)
    nets, _ = mt.search(f, series_rlc(f, 12.0, 20.0, fc), mt.LAYOUTS["pi"], parts, IDEAL)
    # Lossless: delivered = 1 − Γ², so the best delivered is the best worst |S11|.
    s11 = 10 * math.log10(1 - 10 ** (nets[0]["delivered_worst_db"] / 10))
    assert limit < s11 < limit / 2


def test_tolerance_run_brackets_its_own_corners_and_repeats():
    f = mt.band_grid([(2.4e9, 2.4835e9)])
    z = series_rlc(f, 15.0, 10.0, 2.7e9)
    tol = {"c_pct": 5.0, "c_pf": 0.1, "l_pct": 5.0, "l_nh": 0.1}
    parts = (mt.DNP, mt.parse_part("0R"), mt.parse_part("0.5pF"))

    def run(seed):
        return mt.tolerance_run(f, z, PI, parts, REAL, tol, bar_db=-6.0, n=500, seed=seed)

    # ±0.1 pF is the wider of the two at 0.5 pF: the corners are 0.4 and 0.6.
    corners = [mt.evaluate(f, z, PI, (*parts[:2], mt.make_part("C", c * 1e-12)), REAL)
               ["delivered_db"].min() for c in (0.4, 0.6)]
    got = run(1)
    assert got == run(1)
    assert got["delivered_worst_db_min"] == pytest.approx(min(corners), abs=1e-3)
    assert got["delivered_worst_db_min"] <= got["delivered_worst_db_p5"] <= max(corners) + 1e-3


# --- a network the caller wrote down --------------------------------------------

@pytest.mark.parametrize(("text", "says"), [
    ("0 ohm series, 2.7 nH shunt", "0 ohm series"), ("1.0 pF series, 2.7 nH", "2.7 nH"),
    ("1,5 pF series", "'1'"), ("0 pF shunt, 1 nH series", "0 pF"),
    ("C1: 1 pF series", "C1:")])
def test_a_callers_network_is_read_whole_or_refused(text, says):
    with pytest.raises(ValueError, match="matching") as exc:
        cm.resolve_network(None, text)
    assert says in str(exc.value)


def test_separators_and_part_numbers_are_not_leftovers():
    net, _ = cm.resolve_network(None, "1 pF series (A, B) -> 2.7 nH shunt; 3.9 nH series")
    assert [e["kind"] for e in net["elements"]] == ["C", "L", "L"]
    # the catalog's prose is still skipped, not refused
    assert len(cm.parse_evb_values("Layout #1: 2.2 pF shunt + 0 ohm series")) == 1
