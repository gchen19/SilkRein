"""SR-3037 — one impedance model per cross-section, shared by the solver and every reader.

Before: ``analyze_impedance``, the coupons, the stackup order note, the
differential width solve and the height back-solve read IPC-2141A (microstrip
6-11 % low on thin prepreg) and a CENTRED stripline (+25..+170 % on the catalog
inner layers), while ``impedance_solve: "width"`` solved with other models.

The oracle is ``tests/_fd_line_oracle.py``: a finite-difference volume solve
that shares nothing with the boundary-element models under test.

The pass rule, as fixed in the issue before any result was seen:

* every reader figure on every catalog stackup layer, 0.09-0.5 mm wide, is
  within 3 % of the 2-D solver (single-ended);
* a reader's figure for a width ``impedance_solve: "width"`` produced is within
  1 % of the solve's own;
* outside the validated range a reader refuses — a record, never a number.
"""
from __future__ import annotations

import json
import math

import pytest

from kicad_mcp.analysis import line_models as lm
from kicad_mcp.analysis.impedance import (
    OutsideModelRange,
    StackLayer,
    _z0_for,
    analyze_impedance,
    differential_z0_for,
    differential_z0_microstrip,
    differential_z0_stripline,
    geometry_out_of_range,
    layer_geometry,
    line_z0_for,
    microstrip_z0,
    solve_height_for_z0,
    solve_width_for_geometry,
    solve_width_for_z0,
    stack_layers,
    stripline_z0,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.board_spec import parse_board_spec, solve_impedance_stackup
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from kicad_mcp.authoring.impedance_coupon import emit_impedance_coupons
from kicad_mcp.fab_stackup import stackup_record
from tests._fd_line_oracle import fd_z0

CATALOG = sorted(load_catalog())
WIDTHS_MM = (0.09, 0.2, 0.5)


def _stack(name: str) -> list[StackLayer]:
    return [StackLayer(name=ly.name, kind=ly.kind, thickness_mm=ly.thickness_mm,
                       eps_r=ly.epsilon_r) for ly in load_catalog()[name].to_layers()]


def _board_stack(name: str) -> list[StackLayer]:
    """The entry as a board built on it declares it (SR-3120): dielectric types,
    and the solder mask its fab publishes — what a reader of that board sees."""
    entry = load_catalog()[name]
    return stack_layers(entry.to_layers(), entry.mask())


def _oracle(geo: dict, width: float, gap: float | None = None, n: int = 6) -> float:
    """The 2-D solver on ``geo``: bare copper, or under the mask ``geo`` carries;
    an inner trace embedded where ``geo`` says (``_stack`` records no type, so
    that is the dielectric toward the top, as SR-3037 had it)."""
    t = geo["copper_thickness_mm"]
    if geo["kind"] == "microstrip":
        m = geo.get("mask")
        kw = {} if m is None else {"mask": (m["thickness_mm"], m["eps_r"]),
                                   "mask_base": m.get("over_laminate_mm")}
        return fd_z0("microstrip", width, geo["height_mm"], t, geo["eps_r"], gap=gap, n=n,
                     **kw)
    (h1, h2), (e1, e2) = geo["heights_mm"], geo["eps_r_sides"]
    return fd_z0("stripline", width, h1, t, e1, h2, e2, gap=gap, n=n,
                 embedded="h2" if geo.get("embedded_in") else "h1")


def _layers(name: str) -> list[str]:
    """The top half of the copper: the bottom half mirrors it."""
    copper = [ly.name for ly in _stack(name) if ly.kind == "copper"]
    return copper[:len(copper) // 2]


# --- the pass rule: readers against the 2-D solver ----------------------------

@pytest.mark.parametrize("name", CATALOG)
def test_every_catalog_layer_reads_within_3_percent_of_the_2d_solver(name):
    stack = _stack(name)
    for layer in _layers(name):
        geo = layer_geometry(stack, layer)
        for w in WIDTHS_MM:
            assert not geometry_out_of_range(geo, w), (name, layer, w)
            got = _z0_for(geo, w)[0]
            assert got == pytest.approx(_oracle(geo, w), rel=0.03), (name, layer, w)


def test_the_catalog_has_the_offset_cavities_the_centred_model_could_not_read():
    """Guard on the premise: the 4-layer inner layers are 5:1 to 17:1 off centre."""
    ratios = {}
    for name in CATALOG:
        geo = layer_geometry(_stack(name), "In1.Cu")
        if geo is not None and geo["kind"] == "stripline":
            ratios[name] = max(geo["heights_mm"]) / min(geo["heights_mm"])
    assert ratios["JLC04161H-1080"] > 16 and ratios["JLC04161H-3313"] > 12
    assert max(ratios.values()) < lm.LIMITS[lm.STRIPLINE_MODEL]["h_max/h_min"][1]


@pytest.mark.parametrize(("h1", "ratio", "t", "e1", "e2", "w"), [
    (0.0764, 16.6, 0.0152, 3.91, 4.6, 0.09),     # JLC04161H-1080 In1
    (0.06, 20.0, 0.0152, 3.6, 4.3, 0.5),         # the limit of the range
    (0.06, 20.0, 0.035, 4.3, 3.6, 2.0),
    (0.1, 5.0, 0.07, 4.1, 4.6, 0.15),            # 2 oz inner copper
    (0.2, 3.0, 0.15, 4.2, 4.2, 0.3),             # t/b = 0.16
    (0.05, 10.0, 0.0152, 4.0, 4.0, 2.5),         # w/b = 4.1
    (0.5, 2.0, 0.0152, 4.0, 4.0, 0.03),          # w/b = 0.02
    (0.3, 1.0, 0.0152, 1.0, 1.0, 3.0),           # air, centred
])
def test_offset_stripline_model_over_its_range(h1, ratio, t, e1, e2, w):
    h2 = h1 * ratio
    assert not lm.out_of_range("stripline", w, h1, t, e1, h2, e2)
    got = lm.offset_stripline(w, h1, h2, t, e1, e2)[0]
    assert got == pytest.approx(fd_z0("stripline", w, h1, t, e1, h2, e2, n=8),
                                rel=lm.ACCURACY_PCT[lm.STRIPLINE_MODEL] / 100)


@pytest.mark.parametrize(("h", "t", "er", "w_over_h"), [
    (1.53, 0.035, 4.5, 0.03), (1.53, 0.07, 4.5, 0.05),    # a hair on a 2-layer core
    (0.0764, 0.035, 3.91, 20), (0.0764, 0.07, 4.5, 40),   # a pour-wide trace
    (0.2, 0.035, 1.0, 1), (0.1, 0.035, 10.2, 30)])
def test_microstrip_model_over_its_widened_range(h, t, er, w_over_h):
    """SR-2555 held it over 0.1 <= w/h <= 10; a reader meets every routed width."""
    w = w_over_h * h
    assert not lm.out_of_range("microstrip", w, h, t, er)
    assert microstrip_z0(w, h, t, er) == pytest.approx(
        fd_z0("microstrip", w, h, t, er), rel=lm.ACCURACY_PCT[lm.MICROSTRIP_MODEL] / 100)


def test_offset_stripline_is_the_exact_centred_line_when_centred():
    """Cohn, zero thickness: 30*pi/sqrt(er) * K(k)/K(k'). A 0.1 um trace is
    0.1 % below it."""
    from kicad_mcp.analysis.impedance import _ellipk
    k = 1.0 / math.cosh(math.pi * 0.25)
    exact = 30 * math.pi / math.sqrt(4.4) * _ellipk(k) / _ellipk(math.sqrt(1 - k * k))
    assert stripline_z0(0.2, 0.4, 0.0001, 4.4) == pytest.approx(exact, rel=0.003)


def test_a_mixed_cavity_is_weighted_by_where_the_field_is():
    """Thin 3.91 prepreg under the trace, thick 4.6 core over it: nearly all of
    the field is in the prepreg, so eps_eff sits near 3.91, not at the 4.26 mean."""
    geo = layer_geometry(_stack("JLC04161H-1080"), "In1.Cu")
    z, eps_eff = _z0_for(geo, 0.127)
    assert geo["eps_r"] == pytest.approx(4.255, abs=0.001)
    assert 3.91 < eps_eff < 4.1
    assert z == pytest.approx(44.9, abs=0.3)


# --- differential pairs --------------------------------------------------------

PAIRS = [("JLC04161H-3313", "F.Cu", 0.127, 0.127), ("JLC04161H-3313", "F.Cu", 0.3, 0.3),
         ("JLC04161H-7628", "F.Cu", 0.15, 0.2), ("JLC06161H-2116", "F.Cu", 0.2, 0.15),
         ("JLC04161H-3313", "In1.Cu", 0.127, 0.127), ("JLC04161H-1080", "In1.Cu", 0.3, 0.3),
         ("JLC06161H-2116", "In1.Cu", 0.15, 0.2), ("JLC06161H-3313", "In2.Cu", 0.2, 0.15),
         ("OSHPark-6L-FR408HR", "In2.Cu", 0.127, 0.3)]


@pytest.mark.parametrize(("name", "layer", "w", "gap"), PAIRS)
def test_differential_reads_within_3_percent_of_the_2d_solver(name, layer, w, gap):
    geo = layer_geometry(_stack(name), layer)
    got = differential_z0_for(geo, w, gap)
    assert got == pytest.approx(2 * _oracle(geo, w, gap), rel=0.03)


def test_a_pair_on_a_thick_two_layer_board():
    """s/h = 0.13: where the IPC-2141A coupling term read the pair 22 % high."""
    assert differential_z0_microstrip(0.3, 0.4, 0.035, 0.05, 4.5) == pytest.approx(
        2 * fd_z0("microstrip", 0.3, 0.4, 0.035, 4.5, gap=0.05), rel=0.03)


def test_a_wide_gap_pair_is_twice_the_single_ended_line():
    """One model per trace: the pair tends to the single-ended figure, on both
    kinds of layer."""
    # (a surface pair decouples only as (h/s)^2: 0.2 % is left at s/h = 20)
    assert differential_z0_microstrip(0.15, 0.1, 0.035, 2.0, 4.1) == pytest.approx(
        2 * microstrip_z0(0.15, 0.1, 0.035, 4.1), rel=0.004)
    assert differential_z0_stripline(0.15, 0.4, 0.0152, 4.0, 4.4) == pytest.approx(
        2 * stripline_z0(0.15, 0.4, 0.0152, 4.4), rel=0.002)


# --- solver and readers agree ---------------------------------------------------

def _width_board(name: str, layer: str, layers: int, profile: str, z0: float):
    return parse_board_spec({
        "layers": layers, "fab_profile": profile, "fab_stackup": name,
        "controlled_impedance": True, "impedance_solve": "width",
        "impedance_targets": [{"net": "S", "z0": z0, "layer": layer}]})


@pytest.mark.parametrize(("name", "layer", "layers", "profile", "z0"), [
    ("JLC04161H-3313", "F.Cu", 4, "jlcpcb_4layer", 50.0),
    ("JLC04161H-3313", "In1.Cu", 4, "jlcpcb_4layer", 50.0),
    ("JLC04161H-7628", "In1.Cu", 4, "jlcpcb_4layer", 50.0),
    ("JLC04161H-2116", "In1.Cu", 4, "jlcpcb_4layer", 50.0),
    ("JLC04161H-1080", "In1.Cu", 4, "jlcpcb_4layer", 40.0),   # 50 ohm is under the floor
    ("JLC06161H-3313", "In1.Cu", 6, "jlcpcb_6layer", 45.0),
    ("JLC06161H-3313", "In2.Cu", 6, "jlcpcb_6layer", 50.0)])
def test_a_solved_width_reads_back_within_1_percent(name, layer, layers, profile, z0):
    """The 4-layer inner layers were ``outside_model_range`` before SR-3037. The
    reader is on the board as built (SR-3120): under JLCPCB's mask on F.Cu, and
    with In2 of the 6-layer board embedded in its prepreg."""
    t = solve_impedance_stackup(_width_board(name, layer, layers, profile, z0))["targets"][0]
    assert t["status"] == "solved" and t["feasible"]
    reader = line_z0_for(layer_geometry(_board_stack(name), layer), t["width_mm"])
    assert reader == pytest.approx(t["achieved_z0_ohm"], rel=0.01)
    assert t["analysis_z0_ohm"] == pytest.approx(t["achieved_z0_ohm"], abs=0.011)
    assert reader == pytest.approx(z0, rel=0.01)       # 1 um of width rounding


def test_an_inner_50_ohm_trace_under_the_floor_says_so():
    """JLC04161H-1080 In1: 50 ohm needs 0.100 mm, the fab floor is 0.127 mm.
    Before SR-3037 this layer could not be modelled at all."""
    t = solve_impedance_stackup(
        _width_board("JLC04161H-1080", "In1.Cu", 4, "jlcpcb_4layer", 50.0))["targets"][0]
    assert t["status"] == "below_width_floor" and t["width_mm"] is None
    assert t["required_width_mm"] == pytest.approx(0.100, abs=0.003)
    assert t["z0_at_floor_ohm"] == pytest.approx(44.9, abs=0.3)


def _spec(targets, **board):
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "J1", "value": "RF", "footprint": "0603", "at_mm": [110, 50]}],
        "nets": [{"name": "RF_FEED", "nodes": [["U1", "1"], ["J1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]}],
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
                  "impedance_targets": targets, **board}}


def test_coupon_and_order_note_read_what_the_width_solve_wrote(tmp_path):
    """End to end on the default 4-layer stackup: the build solves 50 ohm on an
    inner layer, and the coupon (re-read by ``analyze_impedance``) and the order
    note read 50 ohm for that width. On main the three disagreed by 80 %."""
    r = build_project(_spec([{"net": "RF_FEED", "z0": 50, "layer": "In1.Cu"}],
                            impedance_solve="width"),
                      tmp_path, project_name="w", schematic=False)
    t = r["controlled_impedance"]["targets"][0]
    assert t["status"] == "solved" and t["kind"] == "stripline"
    assert t["width_mm"] == pytest.approx(0.130, abs=0.002)
    assert not [w for w in r["warnings"] if "will read" in w]

    pcb = tmp_path / "w.kicad_pcb"
    c = emit_impedance_coupons(
        pcb, tmp_path / "c" / "coupon.kicad_pcb", run_drc=False,
        classes=[{"name": "RF", "width_mm": t["width_mm"], "z0_ohm": 50, "layer": "In1.Cu"},
                 {"name": "SOLVED", "z0_ohm": 50, "layer": "In1.Cu"}])
    assert c["ok"], c
    declared, solved = c["classes"]
    assert declared["analyzed_ohm"] == pytest.approx(t["achieved_z0_ohm"], rel=0.01)
    assert solved["width_mm"] == pytest.approx(t["width_mm"], abs=0.001)

    # the order note prices its reference line with the same model: what it
    # calls 50 ohm on this board, and what that copper is on the fab's default
    note = stackup_record(pcb, "jlcpcb_4layer")["impedance"]
    assert "line_models" in note["model"]
    [ref] = note["reference"]
    # (SR-3120: F.Cu is read under the mask JLCPCB publishes, on both stackups)
    here = layer_geometry(_board_stack("JLC04161H-3313"), "F.Cu")
    there = layer_geometry(_board_stack("JLC04161H-7628"), "F.Cu")
    assert line_z0_for(here, ref["width_mm"]) == pytest.approx(50.0, rel=0.001)
    assert ref["on"]["JLC04161H-7628"] == pytest.approx(
        line_z0_for(there, ref["width_mm"]), abs=0.06)
    assert line_z0_for(there, ref["width_for_target_on"]["JLC04161H-7628"]) == \
        pytest.approx(50.0, rel=0.001)
    assert _z0_for(here, ref["width_mm"])[0] == pytest.approx(ref["bare_ohm"], abs=0.06)


def test_analyze_impedance_reads_an_inner_layer_at_its_own_offset(tmp_path):
    r = build_project(_spec([{"net": "RF_FEED", "z0": 50, "layer": "In1.Cu"}],
                            impedance_solve="width"),
                      tmp_path, project_name="w", schematic=False)
    width = r["controlled_impedance"]["targets"][0]["width_mm"]
    c = emit_impedance_coupons(
        tmp_path / "w.kicad_pcb", tmp_path / "c" / "coupon.kicad_pcb", run_drc=False,
        classes=[{"name": "RF", "width_mm": width, "layer": "In1.Cu"}])
    rep = analyze_impedance(c["coupon_pcb"])
    net = next(n for n in rep["nets"] if n["layer"] == "In1.Cu")
    assert net["kind"] == "stripline" and net["status"] == "ok"
    assert net["z0_ohm"] == pytest.approx(50.0, rel=0.01)       # main: 89 ohm
    assert rep["model"] == "hammerstad_jensen_microstrip / offset_stripline_bem"
    assert rep["outside_model_range"] == []


def test_the_height_back_solve_reads_back_with_the_readers_model():
    """A back-solved cavity is symmetric, so the centred solve and the offset
    reader agree on it — and on the outer layer the microstrip does."""
    for layer, kind in (("F.Cu", "microstrip"), ("In1.Cu", "stripline")):
        board = parse_board_spec({
            "layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
            "impedance_solve": "height",
            "impedance_targets": [{"net": "S", "z0": 50, "layer": layer, "width_mm": 0.15}]})
        r = solve_impedance_stackup(board)
        t = r["targets"][0]
        assert t["kind"] == kind and t["ok"]
        # (the mixed 4.1 / 4.6 cavity is solved on its mean and read by side)
        assert t["achieved_z0_ohm"] == pytest.approx(50.0, rel=0.01)
        # SR-3120: jlcpcb_4layer declares JLCPCB's mask, so the outer-layer height
        # is solved, and checked in the 2-D solver, under it
        stack = stack_layers(r["stackup"], load_catalog()["JLC04161H-3313"].mask())
        geo = layer_geometry(stack, layer)
        assert ("mask" in geo) == (layer == "F.Cu")
        assert _oracle(geo, 0.15) == pytest.approx(50.0, rel=0.03)


def test_the_inverse_functions_invert_the_forward_ones():
    assert microstrip_z0(solve_width_for_z0(50, 0.0994, 0.035, 4.1),
                         0.0994, 0.035, 4.1) == pytest.approx(50.0, abs=1e-4)
    b = solve_height_for_z0(50, 0.15, 0.0152, 4.4, kind="stripline")
    assert stripline_z0(0.15, b, 0.0152, 4.4) == pytest.approx(50.0, abs=1e-4)
    geo = layer_geometry(_stack("JLC04161H-3313"), "In1.Cu")
    w = solve_width_for_geometry(geo, 90.0, 0.15)
    assert differential_z0_for(geo, w, 0.15) == pytest.approx(90.0, abs=1e-3)
    # the positional numbers mean a CENTRED trace; ``geometry=`` is the real one
    centred = solve_width_for_z0(50, geo["height_mm"], 0.0152, geo["eps_r"], kind="stripline")
    real = solve_width_for_z0(50, geo["height_mm"], 0.0152, geo["eps_r"], kind="stripline",
                              geometry=geo)
    assert real == pytest.approx(0.130, abs=0.002) and centred > 4 * real


# --- outside the validated range: a refusal, never a number ----------------------

def test_readers_refuse_outside_the_validated_range():
    stack = _stack("JLC04161H-3313")
    outer, inner = layer_geometry(stack, "F.Cu"), layer_geometry(stack, "In1.Cu")
    with pytest.raises(OutsideModelRange, match=r"w/h = 50\.3") as exc:
        _z0_for(outer, 5.0)
    assert exc.value.status == "outside_model_range" and exc.value.reasons
    with pytest.raises(OutsideModelRange, match="w/b"):
        _z0_for(inner, 8.0)
    with pytest.raises(OutsideModelRange, match="s/h"):
        differential_z0_for(outer, 0.15, 0.002)
    lopsided = {**inner, "heights_mm": (0.05, 1.3)}
    with pytest.raises(OutsideModelRange, match="h_max/h_min = 26"):
        _z0_for(lopsided, 0.127)
    contrast = {**inner, "eps_r_sides": (3.0, 4.6)}
    with pytest.raises(OutsideModelRange, match="eps_max/eps_min"):
        _z0_for(contrast, 0.127)
    assert isinstance(exc.value, ValueError)


def test_analyze_impedance_refuses_a_net_it_cannot_model(tmp_path):
    """A 6 mm bus bar on 0.0994 mm prepreg (w/h = 60): listed, flagged, no Z0."""
    r = build_project(_spec([]), tmp_path, project_name="w", schematic=False)
    assert r["ok"]
    c = emit_impedance_coupons(
        tmp_path / "w.kicad_pcb", tmp_path / "c" / "coupon.kicad_pcb", run_drc=False,
        classes=[{"name": "OKAY", "width_mm": 0.15, "layer": "F.Cu"}])
    assert c["ok"], c
    text = (tmp_path / "c" / "coupon.kicad_pcb").read_text()
    wide = tmp_path / "wide.kicad_pcb"
    assert "(width 0.1500)" in text
    wide.write_text(text.replace("(width 0.1500)", "(width 6.0000)"))
    rep = analyze_impedance(wide)
    net = rep["nets"][0]
    assert net["width_mm"] == 6.0
    assert (net["z0_ohm"], net["deviation_pct"], net["status"]) == (
        None, None, "outside_model_range")
    assert "w/h" in net["reason"] and net["within_tolerance"] is False
    # (0.175 mm bare copper before SR-3120; the board declares JLCPCB's mask)
    assert net["suggested_width_mm"] == pytest.approx(0.155, abs=0.003)
    assert net["delay_ps"] > 0                      # the delay has no such range
    assert rep["outside_model_range"] == [net["net"]]
    assert rep["all_within_tolerance"] is False and rep["worst"] is None
    assert any("no impedance figure" in w for w in rep["warnings"])
    json.dumps(rep)


def test_the_coupon_refuses_a_class_no_model_can_price(tmp_path):
    r = build_project(_spec([]), tmp_path, project_name="w", schematic=False)
    assert r["ok"]
    c = emit_impedance_coupons(
        tmp_path / "w.kicad_pcb", tmp_path / "c" / "coupon.kicad_pcb", run_drc=False,
        classes=[{"name": "BAR", "width_mm": 6.0, "layer": "F.Cu"}])
    assert (c["ok"], c["error"]) == (False, "outside_model_range")
    assert c["classes"][0]["net_class"] == "BAR" and "w/h" in c["reason"]
    assert not (tmp_path / "c" / "coupon.kicad_pcb").exists()


def test_a_differential_class_that_cannot_be_solved_keeps_its_template():
    """15 ohm differential needs a trace wider than the bracket: a record with a
    warning and no ``width_mm``, where the old solve returned the 10 mm bracket
    end as if it were a match."""
    from kicad_mcp.authoring.diff_pair_impedance import _unsolved
    geo = layer_geometry(_stack("JLC04161H-3313"), "F.Cu")
    tgt = {"netclass": "D", "zdiff_ohm": 2.0, "gap_mm": 0.15, "layer": "F.Cu"}
    rec = _unsolved(tgt, geo, round(solve_width_for_geometry(geo, 2.0, 0.15), 3))
    assert rec["status"] == "outside_model_range" and "width_mm" not in rec
    assert "not solved" in rec["warning"]
    ok = {**tgt, "zdiff_ohm": 90.0}
    assert _unsolved(ok, geo, round(solve_width_for_geometry(geo, 90.0, 0.15), 3)) is None


# --- cost and determinism ---------------------------------------------------------

def test_the_field_solve_is_deterministic_and_cached():
    lm.offset_stripline.cache_clear()
    a = lm._stripline_modes(0.127, None, 0.0994, 1.265, 0.0152, 4.1, 4.6)
    b = lm._stripline_modes(0.127, None, 0.0994, 1.265, 0.0152, 4.1, 4.6)
    assert a == b                                   # bit for bit, uncached
    lm.offset_stripline(0.127, 0.0994, 1.265, 0.0152, 4.1, 4.6)
    lm.offset_stripline(0.127, 0.0994, 1.265, 0.0152, 4.1, 4.6)
    assert lm.offset_stripline.cache_info().hits == 1


def test_a_width_solve_is_a_handful_of_field_solves():
    lm.offset_stripline.cache_clear()
    geo = layer_geometry(_stack("JLC04161H-3313"), "In1.Cu")
    solve_width_for_geometry(geo, 50.0)
    assert lm.offset_stripline.cache_info().misses <= 16
