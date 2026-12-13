"""SR-3147 — the delay of a masked outer-layer line.

Before: ``eps_eff``, ``delay_ps`` and every skew were bare-copper figures,
1-12 % short under a declared solder mask. The masked effective permittivity
now comes from the solve that gives the masked impedance its ratio
(``line_models.microstrip_mask_eps_eff``), and the readers report it beside
the bare figure with the basis named, as they do for Z0 since SR-3120.

The oracle is ``tests/_fd_line_oracle.py`` (``fd_line`` returns the effective
permittivity beside Z0). The pass rule, as fixed in the brief before any
result was seen:

* masked ``eps_eff`` and delay on every catalog outer layer, 0.09-0.5 mm wide,
  mask 10-40 um thick with dk 3.3-4.2: within 3 % of the oracle (measured over
  2340 points: 0.24 %; the delay 0.12 %);
* with no mask declared, every delay and ``eps_eff`` figure is unchanged.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.analysis import line_models as lm
from kicad_mcp.analysis.ibis_link import line_from_board
from kicad_mcp.analysis.impedance import (
    BASIS_BARE,
    BASIS_MASKED,
    SolderMask,
    _z0_for,
    analyze_impedance,
    analyze_length_match,
    delay_reading,
    layer_geometry,
    masked_eps_eff_for,
    microstrip_eps_eff,
    parse_stackup,
    propagation_delay_ps_per_mm,
    stack_layers,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from kicad_mcp.authoring.impedance_coupon import emit_impedance_coupons
from tests._fd_line_oracle import fd_line, fd_z0

CATALOG = sorted(load_catalog())
#: (thickness over copper mm, dk): the corners and the middle of the pass rule's
#: 10-40 um x 3.3-4.2 box.
MASKS = ((0.010, 3.3), (0.040, 4.2), (0.020, 3.8), (0.010, 4.2), (0.040, 3.3))
JLC = SolderMask(0.01524, 3.8, 0.03048)


def _outer(name: str, mask: SolderMask | None, layer: str = "F.Cu") -> dict:
    return layer_geometry(stack_layers(load_catalog()[name].to_layers(), mask), layer)


def _oracle(geo: dict, width: float, mask: SolderMask, gap: float | None = None
            ) -> tuple[float, float]:
    return fd_line("microstrip", width, geo["height_mm"], geo["copper_thickness_mm"],
                   geo["eps_r"], gap=gap, mask=(mask.thickness_mm, mask.eps_r),
                   mask_base=mask.over_laminate_mm)


# --- the oracle -------------------------------------------------------------

def test_the_oracle_returns_the_effective_permittivity_beside_the_same_z0():
    """``fd_z0`` is ``fd_line``'s first figure, on the same mesh; the second is
    ``C / C_air``, which a single dielectric makes the dielectric constant."""
    args = ("microstrip", 0.15, 0.1107, 0.0432, 3.23)
    z, eps = fd_line(*args)
    assert z == fd_z0(*args)
    assert 1.0 < eps < 3.23
    assert fd_line("stripline", 0.2, 0.2, 0.035, 4.4, 0.3, 4.4)[1] == pytest.approx(4.4, rel=1e-9)
    # the mask raises the capacitance and leaves the inductance alone: on one
    # mesh (a coat of air has the mask's mesh lines) eps_eff goes up by exactly
    # what Z0 squared goes down
    z_air, eps_air = fd_line(*args, mask=(0.02, 1.0))
    zm, em = fd_line(*args, mask=(0.02, 3.8))
    assert em / eps_air == pytest.approx((z_air / zm) ** 2, rel=1e-9)
    assert eps_air == pytest.approx(eps, rel=0.005)


# --- the pass rule ----------------------------------------------------------

@pytest.mark.parametrize("name", CATALOG)
def test_masked_eps_eff_and_delay_are_within_3_percent_of_the_2d_solver(name):
    for tm, er in MASKS:
        mask = SolderMask(tm, er)
        geo = _outer(name, mask)
        for w in (0.09, 0.2, 0.5):
            got = masked_eps_eff_for(geo, w)
            want = _oracle(geo, w, mask)[1]
            assert got == pytest.approx(want, rel=0.03), (name, w, tm, er)
            assert propagation_delay_ps_per_mm(got) == pytest.approx(
                propagation_delay_ps_per_mm(want), rel=0.03)


@pytest.mark.parametrize("name", CATALOG)
def test_the_delay_under_each_fabs_own_mask_is_within_3_percent(name):
    mask = load_catalog()[name].mask()
    for layer in ("F.Cu", "B.Cu"):
        geo = _outer(name, mask, layer)
        for w in (0.09, 0.15, 0.3, 0.5):
            assert masked_eps_eff_for(geo, w) == pytest.approx(
                _oracle(geo, w, mask)[1], rel=0.03), (name, layer, w)


@pytest.mark.parametrize(("name", "w", "gap"), [
    ("JLC04161H-1080", 0.09, 0.1), ("JLC04161H-7628", 0.2, 0.2),
    ("OSHPark-4L-FR408HR", 0.127, 0.127), ("JLC-2L-1.6", 0.5, 0.3)])
def test_the_odd_mode_of_a_masked_pair_is_within_3_percent(name, w, gap):
    for tm, er in MASKS[:3]:
        mask = SolderMask(tm, er)
        geo = _outer(name, mask)
        odd, even = lm.microstrip_pair_mask_eps_eff(
            w, gap, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"], tm, er)
        assert odd == pytest.approx(_oracle(geo, w, mask, gap)[1], rel=0.03), (name, tm, er)
        assert odd < even            # the odd mode has more of its field in the air


def test_the_masked_permittivity_is_the_ratios_own_solve():
    """One solve, three dielectric fillings of the same panels: the masked
    capacitance over the bare one is the impedance ratio squared, over the one
    in air it is the effective permittivity. A coat of air is the bare line of
    that solve, and a thicker or denser coat slows the line further."""
    args = (0.155, 0.0994, 0.035, 4.1)
    masked = lm.microstrip_mask_eps_eff(*args, 0.01524, 3.8, 0.03048)
    air_coat = lm.microstrip_mask_eps_eff(*args, 0.01524, 1.0, 0.03048)
    ratio = lm.microstrip_mask_ratio(*args, 0.01524, 3.8, 0.03048)
    assert masked == pytest.approx(air_coat / ratio**2, rel=1e-12)
    assert 1.0 < air_coat < masked < 4.1
    assert masked < lm.microstrip_mask_eps_eff(*args, 0.01524, 4.5, 0.03048)
    assert masked < lm.microstrip_mask_eps_eff(*args, 0.030, 3.8, 0.03048)
    assert masked == lm.microstrip_mask_eps_eff(*args, 0.01524, 3.8, 0.03048)   # cached, exact
    with pytest.raises(ValueError, match="must be lower"):
        lm.microstrip_mask_eps_eff(*args, 0.01, 3.8, 0.05)


def test_the_bare_figure_is_the_thick_strip_form():
    """No mask: ``eps_eff`` is the bare copper's. Since SR-3164 it is
    Hammerstad-Jensen's thick-strip form (:func:`.line_models.microstrip_eps_eff_hj`),
    which carries the copper thickness as the masked solve does: within 1.5 %
    of the 2-D solver's bare line where the thin-conductor form read 5-10 %
    above it. Both figures are reported; ``delay_basis`` names the line's."""
    geo = _outer("JLC04161H-1080", None)
    for w in (0.09, 0.2, 0.5):
        assert _z0_for(geo, w)[1] == lm.microstrip_eps_eff_hj(
            w, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"])
        assert masked_eps_eff_for(geo, w) is None
        assert delay_reading(geo, w, 3.0) == {"line_eps_eff": 3.0, "delay_basis": BASIS_BARE}
    bare_2d = fd_line("microstrip", 0.09, geo["height_mm"], geo["copper_thickness_mm"],
                      geo["eps_r"])[1]
    assert abs(_z0_for(geo, 0.09)[1] / bare_2d - 1.0) < 0.015
    assert 1.05 < microstrip_eps_eff(0.09, geo["height_mm"], geo["eps_r"]) / bare_2d < 1.10


def test_a_delay_reading_names_its_basis():
    masked = _outer("JLC04161H-3313", JLC)
    r = delay_reading(masked, 0.155, 2.9)
    assert r["delay_basis"] == BASIS_MASKED
    assert r["line_eps_eff"] == r["eps_eff_masked"] == masked_eps_eff_for(masked, 0.155)
    # grounded coplanar reads its own coated solve since SR-3304 (it was bare);
    # without a declared mask it still is; an inner layer has no mask
    cpw = delay_reading(masked, 0.155, 2.9, coplanar_gap_mm=0.2)
    assert cpw["delay_basis"] == BASIS_MASKED and cpw["line_eps_eff"] == cpw["eps_eff_masked"]
    assert delay_reading(_outer("JLC04161H-3313", None), 0.155, 2.9, coplanar_gap_mm=0.2) == {
        "line_eps_eff": 2.9, "delay_basis": BASIS_BARE}
    inner = layer_geometry(stack_layers(load_catalog()["JLC04161H-3313"].to_layers(), JLC),
                           "In1.Cu")
    assert delay_reading(inner, 0.13, 4.0) == {"line_eps_eff": 4.0}
    # a mask or a width the models were not validated on: bare, not a guess
    thick = _outer("JLC04161H-3313", SolderMask(0.2, 3.8))
    assert delay_reading(thick, 0.155, 2.9)["delay_basis"] == BASIS_BARE
    assert delay_reading(masked, 0.001, 2.9) == {"line_eps_eff": 2.9,
                                                 "delay_basis": BASIS_BARE}


# --- the readers --------------------------------------------------------------

def _spec(targets, **board):
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "J1", "value": "RF", "footprint": "0603", "at_mm": [110, 50]}],
        "nets": [{"name": "RF_FEED", "nodes": [["U1", "1"], ["J1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]}],
        "board": {"layers": 4, "controlled_impedance": True,
                  "impedance_targets": targets, **board}}


_CLASSES = [{"name": "RF", "z0_ohm": 50, "layer": "F.Cu"},
            {"name": "INNER", "z0_ohm": 50, "layer": "In1.Cu"}]


def _coupon(tmp_path_factory, label: str, **board):
    out = tmp_path_factory.mktemp(label)
    build_project(_spec([{"net": "RF_FEED", "z0": 50, "layer": "F.Cu"}],
                        impedance_solve="width", **board),
                  out, project_name="b", schematic=False)
    c = emit_impedance_coupons(out / "b.kicad_pcb", out / "coupon.kicad_pcb",
                               run_drc=False, classes=_CLASSES)
    assert c["ok"], c
    return c["coupon_pcb"]


@pytest.fixture(scope="module")
def masked_coupon(tmp_path_factory):
    return _coupon(tmp_path_factory, "masked", fab_profile="jlcpcb_4layer")


@pytest.fixture(scope="module")
def bare_coupon(tmp_path_factory):
    return _coupon(tmp_path_factory, "bare")


def test_analyze_impedance_reports_both_delays_and_says_which_is_the_lines(masked_coupon):
    rep = analyze_impedance(masked_coupon, targets={"RF": 50.0})
    assert "delay_masked_ps are the line's" in rep["impedance_basis_note"]
    net = next(n for n in rep["nets"] if n["net"] == "RF")
    geo = layer_geometry(stack_layers(load_catalog()["JLC04161H-3313"].to_layers(), JLC),
                         "F.Cu")
    w = net["width_mm"]
    # bare copper (the thick-strip form since SR-3164)
    bare = lm.microstrip_eps_eff_hj(w, geo["height_mm"], geo["copper_thickness_mm"],
                                    geo["eps_r"])
    assert net["eps_eff"] == round(bare, 3)
    assert net["delay_ps"] == pytest.approx(
        net["length_mm"] * propagation_delay_ps_per_mm(bare), abs=0.02)
    # the line's, under JLCPCB's mask
    assert net["delay_basis"] == BASIS_MASKED
    assert net["eps_eff_masked"] == round(masked_eps_eff_for(geo, w), 3)
    assert net["eps_eff_masked"] == pytest.approx(_oracle(geo, w, JLC)[1], rel=0.03)
    assert net["delay_masked_ps"] == pytest.approx(
        net["length_mm"] * math.sqrt(masked_eps_eff_for(geo, w)) / 0.299792458, abs=0.02)
    assert net["delay_masked_ps_per_mm"] > net["delay_ps_per_mm"]
    inner = next(n for n in rep["nets"] if n["layer"] == "In1.Cu")
    assert not {"delay_basis", "eps_eff_masked", "delay_masked_ps"} & set(inner)


def test_a_board_without_a_mask_reports_the_delays_it_reported(masked_coupon, bare_coupon):
    """No mask declared: the figures are the bare ones, with the basis named and
    nothing else added. (The masked board's bare figures differ only because its
    stackup and its solved width do.)"""
    rep = analyze_impedance(bare_coupon, targets={"RF": 50.0})
    net = next(n for n in rep["nets"] if n["net"] == "RF")
    assert net["delay_basis"] == BASIS_BARE
    assert not {"eps_eff_masked", "delay_masked_ps", "delay_masked_ps_per_mm"} & set(net)
    assert net["delay_ps"] == round(net["length_mm"] * propagation_delay_ps_per_mm(
        _z0_for(layer_geometry(parse_stackup(bare_coupon), "F.Cu"), net["width_mm"])[1]), 2)
    lm_rep = analyze_length_match(bare_coupon, {"g": ["RF", "INNER"]})
    assert lm_rep["solder_mask"] is None and lm_rep["delay_basis"] == BASIS_BARE
    group = lm_rep["groups"][0]
    assert "skew_bare_ps" not in group and group["delay_basis"] == BASIS_BARE
    delays = [leg["delay_ps"] for leg in group["legs"]]
    assert group["skew_ps"] == round(max(delays) - min(delays), 2)
    assert all("delay_masked_ps" not in leg for leg in group["legs"])


def test_a_length_match_between_an_outer_and_an_inner_leg_is_on_the_lines_delay(
        masked_coupon):
    """The case the issue names: an outer-layer leg against an inner-layer one.
    The outer leg is slower under the mask than bare copper said, so the skew —
    and the verdict taken on it — moves; the bare spread rides beside it."""
    rep = analyze_length_match(masked_coupon, {"g": ["RF", "INNER"]}, tolerance_ps=1000.0)
    assert rep["delay_basis"] == BASIS_MASKED
    assert rep["solder_mask"] == {"F.Cu": JLC.to_dict(), "B.Cu": JLC.to_dict()}
    assert "delay_masked_ps is the line's delay" in rep["delay_basis_note"]
    group = rep["groups"][0]
    outer, inner = group["legs"]
    assert outer["delay_basis"] == BASIS_MASKED and "delay_basis" not in inner
    assert outer["delay_masked_ps"] > outer["delay_ps"] * 1.005
    assert "delay_masked_ps" not in inner
    assert group["delay_basis"] == BASIS_MASKED
    assert group["skew_ps"] == pytest.approx(
        abs(outer["delay_masked_ps"] - inner["delay_ps"]), abs=0.011)
    assert group["skew_bare_ps"] == pytest.approx(
        abs(outer["delay_ps"] - inner["delay_ps"]), abs=0.011)
    assert group["skew_ps"] != group["skew_bare_ps"]
    assert rep["worst"]["skew_ps"] == group["skew_ps"] and group["matched"] is True
    # the verdict is on the line's figure: a tolerance between the two spreads
    lo, hi = sorted((group["skew_ps"], group["skew_bare_ps"]))
    tight = analyze_length_match(masked_coupon, {"g": ["RF", "INNER"]},
                                 tolerance_ps=(lo + hi) / 2)
    assert tight["groups"][0]["matched"] is (group["skew_ps"] == lo)


def test_the_ibis_link_takes_the_lines_delay(masked_coupon, bare_coupon):
    line = line_from_board(str(masked_coupon), "RF")
    assert line["ok"] and line["delay_basis"] == BASIS_MASKED
    rep = analyze_impedance(masked_coupon, targets={"RF": 50.0}, include_power=True)
    net = next(n for n in rep["nets"] if n["net"] == "RF")
    assert line["delay_ps"] == net["delay_masked_ps"] > line["delay_bare_ps"] == net["delay_ps"]
    assert line["eps_eff"] == net["eps_eff_masked"] and line["eps_eff_bare"] == net["eps_eff"]
    bare = line_from_board(str(bare_coupon), "RF")
    assert bare["delay_basis"] == BASIS_BARE
    assert "delay_bare_ps" not in bare and "eps_eff_bare" not in bare
    inner = line_from_board(str(masked_coupon), "INNER")
    assert "delay_basis" not in inner and "delay_bare_ps" not in inner
