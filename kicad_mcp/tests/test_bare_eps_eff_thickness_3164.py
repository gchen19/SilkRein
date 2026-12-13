"""SR-3164 — the bare-copper eps_eff of an outer layer carries the copper thickness.

Before: ``analyze_impedance``'s ``eps_eff`` / ``delay_ps`` and the delay
``analyze_length_match`` converts a length with were the thin-conductor
Hammerstad form, 1-8 % above the 2-D solver on the catalog outer layers (a
35-43 um trace on a thin prepreg sends a large share of its field from its
side walls into air). They now come from Hammerstad-Jensen's thick-strip form,
``line_models.microstrip_eps_eff_hj``, the one the shipped Z0 already implies.

The oracle is ``tests/_fd_line_oracle.py``: ``fd_line(...)[1]``, ``C / C_air``
on one mesh. The pass rule, posted on the issue before the
change:

* every catalog outer layer, 0.09-0.5 mm: within 1.5 % of the oracle and
  closer to it than the thin form (measured on 150 points: -0.87 .. -0.24 %,
  thin +1.27 .. +8.07 %);
* the microstrip model's ``LIMITS`` span: within 2.5 % (measured on 102
  points: worst -1.36 %, at er 10.2, w/h 3, t/h 1);
* Z0, the thin-form function itself, and inner-layer figures do not move.
"""
from __future__ import annotations

import math

import pytest

from kicad_mcp.analysis import line_models as lm
from kicad_mcp.analysis.impedance import (
    SolderMask,
    _sides,
    _z0_for,
    analyze_impedance,
    analyze_length_match,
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
from tests._fd_line_oracle import fd_line


def _oracle_eps_eff(w: float, h: float, t: float, er: float) -> float:
    return fd_line("microstrip", w, h, t, er)[1]


def _outer_geometries() -> dict[tuple, str]:
    """One F.Cu / B.Cu cross-section per distinct ``(h, t, er)`` of the catalog."""
    out: dict[tuple, str] = {}
    for name, entry in sorted(load_catalog().items()):
        for layer in ("F.Cu", "B.Cu"):
            geo = layer_geometry(stack_layers(entry.to_layers()), layer)
            key = (geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"])
            out.setdefault(key, f"{name}:{layer}")
    return out


_OUTER = _outer_geometries()


@pytest.mark.parametrize("key", sorted(_OUTER), ids=[_OUTER[k] for k in sorted(_OUTER)])
def test_catalog_outer_layers_are_within_1p5_percent_of_the_2d_solver(key):
    h, t, er = key
    geo = {"kind": "microstrip", "height_mm": h, "copper_thickness_mm": t, "eps_r": er}
    for w in (0.09, 0.2, 0.5):
        oracle = _oracle_eps_eff(w, h, t, er)
        got = _z0_for(geo, w)[1]
        thin = microstrip_eps_eff(w, h, er)
        assert got == lm.microstrip_eps_eff_hj(w, h, t, er)
        assert abs(got / oracle - 1.0) < 0.015, (w, got, oracle)
        # the delay error is half the eps_eff error
        assert abs(math.sqrt(got / oracle) - 1.0) < 0.0075
        assert abs(got / oracle - 1.0) < abs(thin / oracle - 1.0), (w, got, thin, oracle)
        assert thin > oracle * 1.01         # what the issue reported


@pytest.mark.parametrize(("er", "u", "tn"), [
    (10.2, 3.0, 1.0),       # the worst point of the 102-point sweep (-1.36 %)
    (10.2, 1.0, 1.0),       # thin form +23 % here
    (4.4, 0.1, 0.05),
    (2.2, 0.1, 0.01),
    (3.5, 30.0, 0.2),
    (10.2, 0.3, 0.2),
])
def test_limits_span_is_within_2p5_percent_of_the_2d_solver(er, u, tn):
    h = 0.2
    w, t = u * h, tn * h
    oracle = _oracle_eps_eff(w, h, t, er)
    assert abs(lm.microstrip_eps_eff_hj(w, h, t, er) / oracle - 1.0) < 0.025


@pytest.mark.parametrize(("w", "h", "t", "er"), [
    (0.09, 0.0764, 0.035, 3.91), (0.5, 1.53, 0.035, 4.5), (2.0, 0.2, 0.07, 10.2),
    (0.2, 0.1, 0.0, 4.5)])
def test_z0_and_eps_eff_are_one_model(w, h, t, er):
    """``microstrip_z0_hj`` is ``Z_air(u_r) / sqrt(eps0(u_r))``, which is
    ``Z_air(u_1) / sqrt(eps_eff_hj)``: one line, so ``Z0 * sqrt(eps_eff)``
    is the thickness-corrected air impedance."""
    u1, _ = lm._hj_widths(w / h, t / h, er)
    z0 = lm.microstrip_z0_hj(w, h, t, er)
    assert z0 * math.sqrt(lm.microstrip_eps_eff_hj(w, h, t, er)) == pytest.approx(
        lm._hj_air_z0(u1), rel=1e-12)


def test_z0_did_not_move():
    """The refactor into ``_hj_widths`` / ``_hj_air_z0`` / ``_hj_eps_eff0`` is
    bit for bit: values recorded on main a0c3b823d before the change."""
    assert lm.microstrip_z0_hj(0.2, 0.0994, 0.035, 4.1) == 46.454914709832494
    assert lm.microstrip_z0_hj(0.09, 1.53, 0.035, 4.5) == 159.48986888642784
    assert lm.microstrip_z0_hj(0.3, 0.2, 0.0, 4.5) == 56.98807551092776


def test_the_function_the_other_callers_use_is_now_the_same_form():
    """Until SR-3160 ``microstrip_eps_eff`` stayed the thin-conductor Hammerstad
    form with ``thickness_mm`` inert, for the openEMS sheet coupon and the
    distributed-element lengths. It is this model now: with a thickness it is
    ``microstrip_eps_eff_hj``; with none it is that model's zero-thickness
    figure, 0.3 % from the thin form here."""
    assert microstrip_eps_eff(0.2, 0.1, 4.5, 0.035) == lm.microstrip_eps_eff_hj(
        0.2, 0.1, 0.035, 4.5)
    assert microstrip_eps_eff(0.2, 0.1, 4.5) == lm.microstrip_eps_eff_hj(0.2, 0.1, 0.0, 4.5)
    assert microstrip_eps_eff(0.2, 0.1, 4.5) == pytest.approx(
        5.5 / 2 + 3.5 / 2 * (1 + 6.0) ** -0.5, rel=0.003)


def test_inner_layers_are_untouched():
    geo = layer_geometry(stack_layers(load_catalog()["JLC04161H-3313"].to_layers()), "In1.Cu")
    assert geo["kind"] == "stripline"
    h1, h2, e1, e2 = _sides(geo)
    assert _z0_for(geo, 0.13) == lm.offset_stripline(
        0.13, h1, h2, geo["copper_thickness_mm"], e1, e2)


def test_a_masked_line_now_reads_above_its_bare_line():
    """With both figures carrying the copper thickness (SR-3147 masked, SR-3164
    bare), a coat of dk > 1 always raises eps_eff. With the thin-conductor bare
    form a thin low-dk coat read below bare (0.993x on JLC-2L-1.6, 0.5 mm,
    10 um, dk 3.3); measured now: 1.0195x there, the catalog minimum."""
    geo = layer_geometry(stack_layers(load_catalog()["JLC-2L-1.6"].to_layers(),
                                      SolderMask(0.01, 3.3)), "F.Cu")
    for w in (0.09, 0.2, 0.5):
        assert masked_eps_eff_for(geo, w) > 1.015 * _z0_for(geo, w)[1]


# --- the readers --------------------------------------------------------------

_CLASSES = [{"name": "RF", "z0_ohm": 50, "layer": "F.Cu"},
            {"name": "INNER", "z0_ohm": 50, "layer": "In1.Cu"}]


@pytest.fixture(scope="module")
def coupon(tmp_path_factory):
    out = tmp_path_factory.mktemp("bare3164")
    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "J1", "value": "RF", "footprint": "0603", "at_mm": [110, 50]}],
        "nets": [{"name": "RF_FEED", "nodes": [["U1", "1"], ["J1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]}],
        "board": {"layers": 4, "controlled_impedance": True,
                  "impedance_targets": [{"net": "RF_FEED", "z0": 50, "layer": "F.Cu"}],
                  "impedance_solve": "width"}}
    build_project(spec, out, project_name="b", schematic=False)
    c = emit_impedance_coupons(out / "b.kicad_pcb", out / "coupon.kicad_pcb",
                               run_drc=False, classes=_CLASSES)
    assert c["ok"], c
    return c["coupon_pcb"]


def test_analyze_impedance_reports_the_thick_strip_eps_eff(coupon):
    rep = analyze_impedance(coupon, targets={"RF": 50.0})
    net = next(n for n in rep["nets"] if n["net"] == "RF")
    geo = layer_geometry(parse_stackup(coupon), "F.Cu")
    w, h, t, er = (net["width_mm"], geo["height_mm"], geo["copper_thickness_mm"],
                   geo["eps_r"])
    hj = lm.microstrip_eps_eff_hj(w, h, t, er)
    assert net["eps_eff"] == round(hj, 3)
    assert net["eps_eff"] < round(microstrip_eps_eff(w, h, er), 3)
    assert net["delay_ps"] == round(net["length_mm"] * propagation_delay_ps_per_mm(hj), 2)
    assert net["eps_eff"] == pytest.approx(_oracle_eps_eff(w, h, t, er), rel=0.015)


def test_a_length_match_takes_the_outer_legs_thick_strip_delay(coupon):
    rep = analyze_length_match(coupon, {"g": ["RF", "INNER"]})
    outer, inner = rep["groups"][0]["legs"]
    geo = layer_geometry(parse_stackup(coupon), "F.Cu")
    imp = next(n for n in analyze_impedance(coupon, targets={"RF": 50.0})["nets"]
               if n["net"] == "RF")
    hj = lm.microstrip_eps_eff_hj(imp["width_mm"], geo["height_mm"],
                                  geo["copper_thickness_mm"], geo["eps_r"])
    assert outer["delay_ps"] == round(outer["length_mm"] * propagation_delay_ps_per_mm(hj), 2)
    assert rep["groups"][0]["skew_ps"] == pytest.approx(
        abs(outer["delay_ps"] - inner["delay_ps"]), abs=0.011)
