"""Issue SR-592 — board thermal analysis.

The gates here are *known-answer controls*, per the SR-91 lesson: every physics
claim is checked against something derived independently.

* ``flux_tube_spreading_resistance`` -> the exact half-space isoflux
  constriction resistance ``8/(3*pi^2*k*a)``.
* ``solve_radial_network`` (finite volume) -> ``flux_tube_spreading_resistance``
  (Bessel eigenfunction series). Two independent derivations; they agree to
  better than 0.1 % in the thermally-thin regime where both are valid.
* the 1-D stack -> driftpin's ``thermal_composite_wall`` (values recorded live
  from the MCP tool, see the numbers in ``test_stack_matches_driftpin_*``).
* the convection correlation -> driftpin's ``h_estimate``.

The driftpin numbers are hard-coded rather than re-fetched so the suite has no
MCP dependency; regenerate them by calling those tools with the same arguments.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.analysis import thermal as T

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"


# --- convection -----------------------------------------------------------

def test_h_matches_driftpin_h_estimate():
    """driftpin h_estimate(vertical_plate, 50 mm, Ts=60, Ta=25) reported
    h_conv=6.7724, Nu=12.3396, Ra=324716, Pr=0.7035."""
    r = T.h_natural_vertical_plate(60.0, 25.0, 50.0)
    assert r["h_conv_w_m2k"] == pytest.approx(6.7724, rel=0.01)
    assert r["nusselt"] == pytest.approx(12.3396, rel=0.01)
    assert r["rayleigh"] == pytest.approx(324716.0, rel=0.01)
    assert r["prandtl"] == pytest.approx(0.7035, rel=0.01)


def test_h_zero_when_no_driving_temperature_difference():
    assert T.h_natural_vertical_plate(25.0, 25.0, 50.0)["h_conv_w_m2k"] == 0.0
    assert T.h_natural_vertical_plate(10.0, 25.0, 50.0)["h_conv_w_m2k"] == 0.0


def test_radiation_is_comparable_to_natural_convection():
    """Dropping radiation nearly doubles the predicted rise on a naked board —
    this is why it is on by default."""
    h_rad = T.h_radiation(60.0, 25.0, 0.90)
    assert 5.0 < h_rad < 8.0


def test_convection_fixed_point_converges_and_is_energy_consistent():
    c = T.solve_convection(1.0, 2500.0, ambient_c=25.0)
    assert c["converged"]
    # T_s - T_amb must equal P * R_conv exactly at the fixed point.
    assert c["t_surface_c"] - 25.0 == pytest.approx(1.0 * c["r_conv_k_w"], rel=1e-3)


# --- spreading: known-answer control against the half-space limit ---------

def test_flux_tube_converges_to_half_space_isoflux_constriction():
    """R_sp -> 8/(3*pi^2*k*a) as b/a -> inf and t -> inf."""
    k, a = 50.0, 1e-3
    exact = 8.0 / (3.0 * math.pi ** 2 * k * a)
    prev_err = None
    for b_mult in (50, 200, 1000):
        b = a * b_mult
        r = T.flux_tube_spreading_resistance(
            a, b, thickness_m=b * 20, k_through=k, h_sink=1e6, n_terms=3000)
        err = abs(r["r_spreading_k_w"] - exact) / exact
        assert err < 0.03
        if prev_err is not None:
            assert err <= prev_err     # monotone approach to the limit
        prev_err = err
    assert err < 0.01


def test_flux_tube_rejects_degenerate_geometry():
    with pytest.raises(ValueError):
        T.flux_tube_spreading_resistance(2e-3, 1e-3, 1e-3, 10.0, 10.0)
    with pytest.raises(ValueError):
        T.flux_tube_spreading_resistance(1e-3, 2e-3, 0.0, 10.0, 10.0)
    with pytest.raises(ValueError):
        T.flux_tube_spreading_resistance(1e-3, 2e-3, 1e-3, -1.0, 10.0)


# --- the two independent solvers must agree ------------------------------

@pytest.mark.parametrize("t_um", [35.0, 70.0])
@pytest.mark.parametrize("a_mm", [1.0, 1.69, 4.0])
@pytest.mark.parametrize("h", [6.0, 25.0])
def test_radial_network_matches_flux_tube(t_um, a_mm, h):
    """Finite-volume network vs Bessel eigenfunction series, thermally-thin
    regime (Bi = h*t/k ~ 1e-6), where both are valid. Independent derivations."""
    t, b, a = t_um * 1e-6, 28.2e-3, a_mm * 1e-3
    ft = T.flux_tube_spreading_resistance(
        a, b, t, k_through=385.0, h_sink=h, n_terms=1200)
    fd = T.solve_radial_network(
        layers=[{"name": "F.Cu", "t_cu_m": t, "coverage": 1.0}], gaps_m=[],
        board_radius_m=b, source_radius_m=a, power_w=1.0,
        h_top=0.0, h_bottom=h, ambient_c=0.0, n_inner=40, n_outer=220)
    assert fd["theta_ja_k_w"] == pytest.approx(
        ft["r_spreading_k_w"] + ft["r_1d_k_w"], rel=1e-3)


def test_radial_network_validates_its_inputs():
    ly = [{"name": "F.Cu", "t_cu_m": 35e-6, "coverage": 1.0}]
    with pytest.raises(ValueError):
        T.solve_radial_network(ly, [1e-3], 28e-3, 2e-3, 1.0, 5.0, 5.0)  # bad gaps
    with pytest.raises(ValueError):
        T.solve_radial_network(ly, [], 28e-3, 30e-3, 1.0, 5.0, 5.0)     # src >= board
    with pytest.raises(ValueError):
        T.solve_radial_network([], [], 28e-3, 2e-3, 1.0, 5.0, 5.0)      # no layers


# --- the 1-D stack vs driftpin thermal_composite_wall --------------------

def test_stack_matches_driftpin_composite_wall():
    """driftpin thermal_composite_wall(layers=[35um Cu k=385, 1.5mm FR4 k=0.3,
    35um Cu k=385], h_out=10.9, area=0.0025) reported
    r_total_m2k_w = 0.096743 => R = 38.6972 K/W."""
    stack = T.ThermalStack(
        copper_layers=["F.Cu", "B.Cu"],
        copper_thickness_m={"F.Cu": 35e-6, "B.Cu": 35e-6},
        copper_coverage={"F.Cu": 1.0, "B.Cu": 1.0},
        board_thickness_m=1.57e-3)
    area = 0.0025
    r = stack.board_thickness_m / (stack.k_through() * area) + 1.0 / (10.9 * area)
    assert r == pytest.approx(0.096743 / 0.0025, rel=1e-3)


def test_stack_is_strongly_orthotropic():
    """The whole reason a 1-D composite wall is the wrong model for a PCB."""
    stack = T.ThermalStack(
        copper_layers=["F.Cu", "B.Cu"],
        copper_thickness_m={"F.Cu": 35e-6, "B.Cu": 35e-6},
        copper_coverage={"F.Cu": 1.0, "B.Cu": 1.0},
        board_thickness_m=1.57e-3)
    assert stack.k_inplane() / stack.k_through() > 30.0
    assert 0.25 < stack.k_through() < 0.40


def test_coverage_scales_in_plane_conduction():
    """A sparse signal layer must not be credited as a plane."""
    def mk(cov):
        return T.ThermalStack(
            copper_layers=["F.Cu", "B.Cu"],
            copper_thickness_m={"F.Cu": 35e-6, "B.Cu": 35e-6},
            copper_coverage={"F.Cu": cov, "B.Cu": cov},
            board_thickness_m=1.57e-3)
    assert mk(0.05).k_inplane() < mk(1.0).k_inplane() / 10.0


# --- via arrays: the SR-592 ranking question -------------------------------

def test_via_array_ranking_is_monotone_and_saturating():
    r = T.rank_via_arrays(pad_size_mm=(3.0, 3.0), power_w=1.0,
                          via_counts=[0, 1, 4, 9, 16, 25, 36, 49])
    thetas = [c["theta_ja_k_w"] for c in r["candidates"]]
    # More vias never hurt.
    assert all(b <= a + 1e-9 for a, b in zip(thetas, thetas[1:]))
    # And they buy strictly less each time — diminishing returns.
    margins = [abs(c["marginal_k_w_per_via"]) for c in r["candidates"][1:]]
    assert all(b <= a + 1e-9 for a, b in zip(margins, margins[1:]))
    # A real but bounded win: the array is worth having, and is not a miracle.
    assert 0.10 < r["total_available_gain_k_w"] / thetas[0] < 0.50
    assert r["best"]["n_vias"] == 49
    assert r["knee_n_vias"] is not None and r["knee_n_vias"] < 25


def test_more_copper_layers_lower_theta_ja():
    def theta(nl):
        return T.rank_via_arrays(pad_size_mm=(3.0, 3.0), power_w=1.0,
                                 via_counts=[9], copper_layers=nl
                                 )["candidates"][0]["theta_ja_k_w"]
    assert theta(4) < theta(2)


def test_filled_vias_beat_plated_barrels():
    def theta(filled):
        return T.rank_via_arrays(pad_size_mm=(3.0, 3.0), power_w=1.0,
                                 via_counts=[25], filled=filled
                                 )["candidates"][0]["theta_ja_k_w"]
    assert theta(True) < theta(False)


def test_via_array_conductance_parallels_dielectric_and_copper():
    bare = T.via_array_through_conductance(9.0, 0, 0.3, 1.6e-3)
    with_vias = T.via_array_through_conductance(9.0, 25, 0.3, 1.6e-3)
    assert with_vias["g_total_w_k"] > bare["g_total_w_k"]
    assert with_vias["via_fraction"] > 0.5
    assert with_vias["g_vias_w_k"] > with_vias["g_dielectric_w_k"]


def test_rank_via_arrays_rejects_bad_inputs():
    with pytest.raises(ValueError):
        T.rank_via_arrays(pad_size_mm=(0.0, 3.0), power_w=1.0, via_counts=[9])
    with pytest.raises(ValueError):
        T.rank_via_arrays(pad_size_mm=(3.0, 3.0), power_w=1.0,
                          via_counts=[9], copper_layers=1)
    with pytest.raises(ValueError):     # pad not smaller than the board
        T.rank_via_arrays(pad_size_mm=(60.0, 60.0), power_w=1.0,
                          via_counts=[9], board_area_mm2=2500.0)


# --- geometry helpers -----------------------------------------------------

def test_polygon_area_shoelace():
    assert T._polygon_area_mm2([(0, 0), (10, 0), (10, 5), (0, 5)]) == pytest.approx(50.0)
    assert T._polygon_area_mm2([(0, 0), (1, 1)]) == 0.0


def test_vias_under_pad_respects_rotation():
    pad = T._pdn._Pad(ref="U1", number="1", world_at=(10.0, 10.0),
                      layers=["F.Cu"], size_mm=(4.0, 1.0), rot_deg=0.0)
    inside = T._pdn._Via(at=(11.5, 10.0), layers=["F.Cu"], net_id=1, drill_mm=0.3)
    outside = T._pdn._Via(at=(10.0, 11.5), layers=["F.Cu"], net_id=1, drill_mm=0.3)
    assert T.vias_under_pad(pad, [inside, outside]) == [inside]
    # Rotate the pad 90 deg and the membership swaps.
    rotated = T._pdn._Pad(ref="U1", number="1", world_at=(10.0, 10.0),
                          layers=["F.Cu"], size_mm=(4.0, 1.0), rot_deg=90.0)
    assert T.vias_under_pad(rotated, [inside, outside]) == [outside]


# --- end to end on the real testbed --------------------------------------

@pytest.mark.skipif(not SOLAR.exists(), reason="solar_charger board not present")
def test_analyze_thermal_on_solar_charger():
    r = T.analyze_thermal(SOLAR, {"U1": {"power_w": 0.8, "theta_jc_k_w": 5.0},
                                  "U2": {"power_w": 0.35, "theta_jc_k_w": 5.0}},
                          ambient_c=25.0, max_junction_c=125.0)
    assert r["board"]["outline_method"] == "outline_polygon"
    assert r["board"]["area_mm2"] == pytest.approx(1960.0, rel=0.02)
    assert len(r["stack"]["copper_layers"]) == 4
    assert r["convection"]["converged"]

    refs = {p["ref"] for p in r["parts"]}
    assert {"U1", "U2"} <= refs
    for p in r["parts"]:
        assert p["t_junction_c"] > 25.0
        assert p["theta_ja_k_w"] > 0.0
    # Hottest first.
    temps = [p["t_junction_c"] for p in r["parts"]]
    assert temps == sorted(temps, reverse=True)
    assert r["all_within_budget"] is True
    # Every pour is filled in the file, so the copper is read from the fills (#706): 78 %
    # of F.Cu, where the outlines overlap to more than the board.
    assert not any("outlines" in w for w in r["warnings"])
    assert r["stack"]["copper_coverage"]["F.Cu"] == pytest.approx(0.784, abs=0.01)


@pytest.mark.skipif(not SOLAR.exists(), reason="solar_charger board not present")
def test_theta_jc_raises_junction_above_pad():
    """Without theta_jc the number is a *pad* temperature; the result says so."""
    cold = T.analyze_thermal(SOLAR, {"U1": 0.8}, ambient_c=25.0)
    hot = T.analyze_thermal(
        SOLAR, {"U1": {"power_w": 0.8, "theta_jc_k_w": 20.0}}, ambient_c=25.0)
    c, h = cold["parts"][0], hot["parts"][0]
    assert "note" in c and "not the junction" in c["note"]
    assert "note" not in h
    assert h["t_junction_c"] == pytest.approx(c["t_junction_c"] + 0.8 * 20.0, rel=1e-3)


@pytest.mark.skipif(not SOLAR.exists(), reason="solar_charger board not present")
def test_missing_part_warns_rather_than_raising():
    r = T.analyze_thermal(SOLAR, {"U_NOPE": 1.0}, ambient_c=25.0)
    assert r["parts"] == []
    assert any("not found on the board" in w for w in r["warnings"])
