"""SR-497 — grounded coplanar waveguide (CPWG / conductor-backed CPW) Z0.

CPWG is the standard way to reach 50 Ω on a 2-layer board: plain microstrip
needs 2.8 mm of width for 50 Ω on 1.6 mm FR4, which is unusable next to a
0.65 mm-pitch pad. Since SR-3331 the model is a 2-D boundary-element solve of
the cross-section (``tests/test_coplanar_bare_3331.py`` holds it to the 2-D
oracle and to the exact coplanar waveguide); these tests hold its limits,
its monotonicity in both geometric axes, the inverses and the board reader.
Until then it was a conformal-mapping closed form described as exact, which
read -16..+30 % from that oracle; the pins that moved are marked.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.analysis.impedance import (
    OutsideModelRange,
    _ellipk,
    coplanar_eps_eff,
    coplanar_z0,
    microstrip_z0,
    propagation_delay_ps_per_mm,
    solve_coplanar_for_z0,
    solve_coplanar_gap_for_z0,
    solve_coplanar_width_for_z0,
    solve_width_for_z0,
)

# 1.6 mm 2-layer FR4: 1.51 mm core, 1 oz copper.
H, T, ER = 1.51, 0.035, 4.5


# --- the elliptic-integral core --------------------------------------------

@pytest.mark.parametrize("k, expected", [
    (0.0, math.pi / 2),                 # K(0) = pi/2
    (1 / math.sqrt(2), 1.8540746773),   # lemniscatic constant
    (0.5, 1.6857503548),
    (0.9, 2.2805491384),
])
def test_ellipk_matches_known_values(k, expected):
    """AGM evaluation is exact to machine precision — no Hilberg-style fit."""
    assert _ellipk(k) == pytest.approx(expected, rel=1e-9)


# --- analytic limits --------------------------------------------------------

def test_a_wide_gap_is_the_microstrip_and_past_the_range_it_is_refused():
    """As the slot widens the copper beside the trace stops mattering and the
    figure is the microstrip's — two models that share nothing (this solve,
    Hammerstad-Jensen) within 1 % of each other from a slot of 4 h. The closed
    form this replaced ran toward the FILLED-dielectric case instead (98.6 ohm
    and eps_eff 3.86 at a 1000 mm slot, pinned here as a documented non-limit
    until SR-3331); that slot is outside the solve's range and is refused."""
    micro = microstrip_z0(1.0, H, T, ER)
    assert coplanar_z0(1.0, 0.5, H, T, ER) < 0.8 * micro           # 64.1 against 83.1 ohm
    for gap in (6.0, 12.0):
        assert coplanar_z0(1.0, gap, H, T, ER) == pytest.approx(micro, rel=0.01)
    assert 3.0 < coplanar_eps_eff(1.0, 12.0, H, ER, T) < 3.15       # microstrip: 3.10
    with pytest.raises(OutsideModelRange, match="s/h = 662"):
        coplanar_z0(1.0, 1000.0, H, T, ER)


# --- monotonicity (the bisection preconditions) -----------------------------

def test_z0_falls_monotonically_with_width():
    zs = [coplanar_z0(w, 0.25, H, T, ER) for w in (0.2, 0.4, 0.8, 1.6, 3.2)]
    assert all(a > b for a, b in zip(zs, zs[1:])), zs


def test_z0_rises_monotonically_with_gap():
    zs = [coplanar_z0(0.6, g, H, T, ER) for g in (0.1, 0.2, 0.4, 0.8, 1.6)]
    assert all(a < b for a, b in zip(zs, zs[1:])), zs


# --- inverses round-trip ----------------------------------------------------

@pytest.mark.parametrize("w, g", [(0.5, 0.2), (1.2, 0.4), (0.3, 0.15)])
def test_solvers_invert_the_forward_model(w, g):
    """A field solve whose panel counts step with the geometry: the inverse
    is held to 0.1 % of the impedance, so the dimension to 0.5 % (it was
    1e-4 on the closed form; measured here it is still under 1e-6)."""
    z = coplanar_z0(w, g, H, T, ER)
    assert solve_coplanar_width_for_z0(z, g, H, T, ER) == pytest.approx(w, rel=5e-3)
    assert solve_coplanar_gap_for_z0(z, w, H, T, ER) == pytest.approx(g, rel=5e-3)


def test_solve_pair_modes():
    w, g = solve_coplanar_for_z0(50.0, H, T, ER, min_gap_mm=0.15)
    assert g == 0.15
    assert coplanar_z0(w, g, H, T, ER) == pytest.approx(50.0, rel=1e-3)

    w2, g2 = solve_coplanar_for_z0(50.0, H, T, ER, width_mm=0.6)
    assert w2 == 0.6
    assert coplanar_z0(w2, g2, H, T, ER) == pytest.approx(50.0, rel=1e-3)

    w3, g3 = solve_coplanar_for_z0(50.0, H, T, ER, gap_mm=0.25)
    assert g3 == 0.25
    assert coplanar_z0(w3, g3, H, T, ER) == pytest.approx(50.0, rel=1e-3)


def test_solve_pair_rejects_over_constrained_request():
    with pytest.raises(ValueError, match="at most one"):
        solve_coplanar_for_z0(50.0, H, T, ER, width_mm=0.6, gap_mm=0.25)


# --- the reason the issue was filed -----------------------------------------

def test_cpwg_reaches_50r_at_a_routable_width_on_2layer_fr4():
    """The whole point: 50 Ω on a standard 1.6 mm 2-layer board at a width you
    can actually land on a fine-pitch pad. Microstrip needs 2.80 mm
    (Hammerstad-Jensen, SR-3037; 2.75 mm by IPC-2141A before)."""
    ms_width = solve_width_for_z0(50.0, H, T, ER)
    assert ms_width == pytest.approx(2.80, abs=0.02)

    # SR-3331: 1.02 mm at a 0.2 mm slot and 0.77 mm at 0.15 mm — the closed form
    # said 0.83 and 0.57 mm, lines that read 53 and 54 ohm on this solve. The
    # old bounds here (under 1.0 mm, under a third of the microstrip) held
    # only for that figure.
    cpwg_width, gap = solve_coplanar_for_z0(50.0, H, T, ER, min_gap_mm=0.2)
    assert cpwg_width == pytest.approx(1.022, abs=0.01)
    assert cpwg_width < ms_width / 2.5
    assert coplanar_z0(cpwg_width, gap, H, T, ER) == pytest.approx(50.0, rel=1e-3)
    narrow, _ = solve_coplanar_for_z0(50.0, H, T, ER, min_gap_mm=0.15)
    assert narrow == pytest.approx(0.768, abs=0.01)


def test_eps_eff_is_physical_for_the_50r_solutions():
    """Between air and FR4, and below the microstrip value — more of a CPWG's
    field rides the coplanar gaps than a microstrip's."""
    for gap in (0.15, 0.2, 0.25, 0.3, 0.5):
        w = solve_coplanar_width_for_z0(50.0, gap, H, T, ER)
        eps_eff = coplanar_eps_eff(w, gap, H, ER, T)
        assert 1.0 < eps_eff < ER, (gap, eps_eff)
        assert eps_eff < 3.0, (gap, eps_eff)
        # and it feeds the existing delay model unchanged
        assert propagation_delay_ps_per_mm(eps_eff) > 0.0


def test_copper_of_no_thickness_has_no_figure():
    """The closed form took t = 0 as its exact case. The solve needs the wall
    the slot's field ends on, and was compared with the 2-D solver from
    t/h 0.005 and t/s 0.0025 up: below that it refuses."""
    for t in (0.0, 1e-12):
        with pytest.raises(OutsideModelRange):
            coplanar_z0(0.6, 0.25, H, t, ER)


def test_thicker_copper_lowers_impedance():
    """Taller walls facing the slot — more capacitance, so a lower Z0
    (64.7 / 62.6 / 59.1 ohm at 0.5 / 1 / 2 oz)."""
    half, one, two = (coplanar_z0(0.6, 0.25, H, t, ER) for t in (0.0175, 0.035, 0.070))
    assert two < one < half
    assert one == pytest.approx(62.57, abs=0.1)


# --- reachable from the board analysis path ---------------------------------

def test_analyze_impedance_honours_coplanar_gaps(tmp_path):
    """SR-497 second seam — a net declared coplanar is modelled as CPWG, and its
    remediation width is solved against the CPWG form, not microstrip."""
    from kicad_mcp.analysis.impedance import analyze_impedance
    from tests.test_impedance import _write_impedance_pcb

    pcb = tmp_path / "imp.kicad_pcb"
    _write_impedance_pcb(pcb)

    plain = {n["net"]: n for n in analyze_impedance(pcb)["nets"]}
    cpwg = {n["net"]: n for n in
            analyze_impedance(pcb, coplanar_gaps={"HS_CLK": 0.2})["nets"]}

    assert plain["HS_CLK"]["kind"] == "microstrip"
    assert cpwg["HS_CLK"]["kind"] == "coplanar"
    # Coplanar ground either side adds capacitance -> lower Z0 at equal width.
    assert cpwg["HS_CLK"]["z0_ohm"] < plain["HS_CLK"]["z0_ohm"]
    # Untouched nets are unaffected.
    assert cpwg["STRIP"] == plain["STRIP"]


def test_coplanar_gaps_default_is_a_no_op(tmp_path):
    from kicad_mcp.analysis.impedance import analyze_impedance
    from tests.test_impedance import _write_impedance_pcb

    pcb = tmp_path / "imp.kicad_pcb"
    _write_impedance_pcb(pcb)
    assert analyze_impedance(pcb) == analyze_impedance(pcb, coplanar_gaps=None)
    assert analyze_impedance(pcb) == analyze_impedance(pcb, coplanar_gaps={})
