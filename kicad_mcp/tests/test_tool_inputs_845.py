"""#845 — a misspelt key, a wrong unit, a negative, zero or NaN figure is refused by name.

Each row of ``REFUSED`` is one call that answered "within budget" (or never answered)
before; every tool is asked through the MCP boundary, as an agent asks it. The valid
calls beside them keep the figures they had.
"""
from __future__ import annotations

import asyncio
import json
import math
import shutil
import time
from pathlib import Path

import pytest
from silkrein.core import inputs as shared
from silkrein.server import design_review as table
from silkrein.server import (
    review_entry,  # noqa: F401  (adds its rows to the table)
    server,  # noqa: F401  (registers the tools)
)
from silkrein.server.mcp_app import mcp

from kicad_mcp.authoring import build_pcb

BUCK = Path(__file__).resolve().parents[2] / "evals/fixtures/planted_defects/buck_5v_2a/project"
NAN = float("nan")


def call(tool: str, **args) -> dict:
    got = asyncio.run(mcp.call_tool(tool, args))
    blocks = got[0] if isinstance(got, tuple) else got
    return json.loads("".join(getattr(b, "text", "") for b in blocks))


def refused(got: dict, *says: str) -> None:
    """The structured refusal every tool gives, naming what was wrong."""
    assert got["ok"] is False, got
    text = str(got.get("reason") or got.get("error"))
    for part in says:
        assert part in text, text
    assert "all_within_budget" not in got


@pytest.fixture
def review(buck, monkeypatch):
    """One row of ``design_review``, on its own: the whole table runs ERC and DRC each time."""
    checks = dict(table.CHECKS)

    def row(name: str, given: dict, **kw) -> dict:
        monkeypatch.setattr(table, "CHECKS", {name: checks[name]})
        got = call("design_review", project_path=str(buck), inputs={name: given}, **kw)
        return got["checks"][name]
    return row


def _board(path: Path, net: str, items: str, *, stackup: str = "") -> str:
    def part(i: int, ref: str, x: float) -> str:
        return (f'(footprint "t:{ref}" (layer "F.Cu") (at {x} 20) (property "Reference" "{ref}" '
                f'(at 0 -2 0) (layer "F.SilkS")) (attr smd) (pad "1" smd rect (at 0 0) '
                f'(size 3 3) (layers "F.Cu") (net 1 "{net}")))')
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0") '
        '(general (thickness 1.6)) (paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) '
        f'(25 "Edge.Cuts" user)) (setup {stackup})\n(net 0 "") (net 1 "{net}") (net 2 "GND")\n'
        + part(1, "J1", 5) + part(2, "U1", 55) + items
        + '(gr_rect (start 0 0) (end 60 40) (stroke (width 0.05) (type default)) (fill no) '
        '(layer "Edge.Cuts")))\n')
    path.with_suffix(".kicad_pro").write_text("{}")
    return str(path)


def _seg(x0: float, x1: float, width: float) -> str:
    return (f'(segment (start {x0} 20) (end {x1} 20) (width {width}) (layer "F.Cu") (net 1))\n')


_STACK = ('(stackup (layer "F.Cu" (type "copper") (thickness 0.035)) (layer "dielectric 1" '
          '(type "core") (thickness 0.2) (material "FR4") (epsilon_r 4.4) (loss_tangent 0.02)) '
          '(layer "B.Cu" (type "copper") (thickness 0.035)))')


@pytest.fixture(scope="module")
def neck(tmp_path_factory) -> str:
    """+5V in 3 mm of copper with a 4 mm long, 0.15 mm wide neck: +381 C at 3 A."""
    out = tmp_path_factory.mktemp("i845") / "neck.kicad_pcb"
    return _board(out, "+5V", _seg(5, 28, 3) + _seg(28, 32, 0.15) + _seg(32, 55, 3))


@pytest.fixture(scope="module")
def line(tmp_path_factory) -> str:
    out = tmp_path_factory.mktemp("i845l") / "line.kicad_pcb"
    return _board(out, "SIG", _seg(5, 55, 0.375), stackup=_STACK)


@pytest.fixture(scope="module")
def bare_line(tmp_path_factory) -> str:
    out = tmp_path_factory.mktemp("i845b") / "bare.kicad_pcb"
    return _board(out, "SIG", _seg(5, 55, 0.375))


@pytest.fixture
def buck(tmp_path) -> Path:
    return Path(shutil.copytree(BUCK, tmp_path / "buck"))


def _load(amps, **kw) -> dict:
    return {"net": "+5V", "source": {"ref": "J1", "pad": "1"},
            "sinks": [{"ref": "U1", "pad": "1", "current_a": amps}], "rail_voltage_v": 5.0, **kw}


def _short(amps) -> dict:
    return {k: _load(amps)[k] for k in ("source", "sinks")}


# --- the shared module ------------------------------------------------------------

def test_a_number_out_of_range_names_the_key_the_range_and_the_unit():
    with pytest.raises(shared.InputError, match=r"x = 0 .*above 0 A.*amps, not mA"):
        shared.number(0, "x", above=0, unit="A", why="amps, not mA")
    with pytest.raises(shared.InputError, match=r"x = 9 is outside 0 \.\. 5 mm"):
        shared.number(9, "x", 0, 5, unit="mm")
    for bad in (NAN, math.inf, "3", True, None):
        with pytest.raises(shared.InputError, match="x must be a finite number"):
            shared.number(bad, "x")
    assert shared.number(3, "x", 0, 5) == 3.0


def test_an_unknown_key_gets_the_nearest_known_one():
    with pytest.raises(shared.InputError, match=r"d: unknown key\(s\) power_mw; did you mean "
                                                r"'power_w'\? known: power_w, pad"):
        shared.refuse_unknown({"power_mw": 1}, ("power_w", "pad"), "d")
    with pytest.raises(shared.InputError, match=r"d: unknown key\(s\) zzz; known: power_w"):
        shared.refuse_unknown({"zzz": 1}, ("power_w",), "d")
    shared.refuse_unknown({"pad": 1}, ("power_w", "pad"), "d")


# --- AN-02: the load current ------------------------------------------------------

@pytest.mark.parametrize("amps", [-20.0, 0, NAN, None])
def test_a_current_no_load_draws_is_refused(neck, amps):
    said = ("sinks[0].current_a",)
    refused(call("analyze_pdn_tool", pcb_path=neck, load=_load(amps)), *said)
    refused(call("analyze_all_power_rails_tool", pcb_path=neck,
                 currents={"+5V": _load(amps)["sinks"]}), "+5V", *said)
    for tool in ("check_ampacity_tool", "check_via_ampacity_tool"):
        refused(call(tool, pcb_path=neck, loads={"+5V": _short(amps)}), "+5V", *said)
    refused(call("segment_currents_tool", pcb_path=neck, load=_load(amps)), *said)


def test_a_sink_without_a_current_is_refused(neck):
    sink = {"ref": "U1", "pad": "1"}
    refused(call("analyze_pdn_tool", pcb_path=neck, load={**_load(1), "sinks": [sink]}),
            "sinks[0].current_a")
    refused(call("analyze_pdn_tool", pcb_path=neck,
                 load={**_load(1), "sinks": [{**sink, "current": 3}]}),
            "sinks[0]", "current;", "did you mean 'current_a'")


@pytest.mark.parametrize("key, value", [("max_drop_pct", 0), ("max_drop_pct", NAN),
                                        ("max_drop_pct", 500), ("rail_voltage_v", 0),
                                        ("rail_voltage_v", NAN)])
def test_a_budget_that_is_none_is_refused(neck, key, value):
    refused(call("analyze_pdn_tool", pcb_path=neck, load=_load(3, **{key: value})), key)


def test_a_discovered_rail_is_held_to_the_same(neck):
    for bad in ({"total_current_a": -1}, {"total_current_a": 0}, {"per_load_current_a": NAN},
                {"current_hints": {"U1": -1}}):
        key = next(iter(bad))
        for tool in ("analyze_pdn_tool", "analyze_all_power_rails_tool"):
            refused(call(tool, pcb_path=neck, discover={"net_pattern": "+5V", **bad}), key)
    refused(call("analyze_pdn_tool", pcb_path=neck,
                 discover={"net_pattern": "+5V", "total_curent_a": 1}),
            "total_curent_a", "did you mean 'total_current_a'")


def test_no_sink_is_not_a_pass(neck, buck):
    got = call("analyze_pdn_tool", pcb_path=neck, load={**_load(1), "sinks": []})
    assert got["all_within_budget"] is None and got["worst"] is None
    assert got["not_checked"][0]["net"] == "+5V" and "no sink" in got["not_checked"][0]["why"]
    rails = call("analyze_all_power_rails_tool", pcb_path=str(buck / "buck_5v.kicad_pcb"),
                 currents={"VIN": []}, rail_voltages={"VIN": 12.0})
    assert rails["ok"] is True and rails["all_within_budget"] is None
    assert rails["not_checked"][0]["net"] == "VIN"


@pytest.mark.parametrize("amps", [NAN, math.inf, 0])
def test_a_net_current_that_is_none_is_refused(neck, amps):
    for tool in ("check_ampacity_tool", "check_via_ampacity_tool"):
        refused(call(tool, pcb_path=neck, net_currents={"+5V": amps}), "net_currents['+5V']")


def test_the_valid_currents_keep_their_figures(neck):
    drop = call("analyze_pdn_tool", pcb_path=neck, load=_load(3))
    assert drop["worst"]["voltage_drop_mv"] == pytest.approx(61.92, rel=1e-3)
    assert drop["all_within_budget"] is True and drop["not_checked"] == []
    assert drop["rail_voltage_source"] == "stated"
    amp = call("check_ampacity_tool", pcb_path=neck, net_currents={"+5V": 3})
    back = call("check_ampacity_tool", pcb_path=neck, net_currents={"+5V": -3})
    assert amp["worst"]["temp_rise_c"] == back["worst"]["temp_rise_c"] == 381.33
    assert amp["all_within_budget"] is False


@pytest.mark.parametrize("amps", [-20, 0, NAN, "no sinks"])
def test_the_review_does_not_pass_a_rail_without_a_load(review, amps):
    sinks = [] if amps == "no sinks" else [{"ref": "U1", "pad": "2", "current_a": amps}]
    given = {"currents": {"VIN": sinks}, "rail_voltages": {"VIN": 1.0}}
    row = review("pdn_drop", given)
    assert row["status"] in ("failed", "not_assessed"), row


_AC = {"rail": "VOUT", "v_ripple_v": 0.05, "i_transient_a": 1.0}


@pytest.mark.parametrize("bad, says", [
    ({"i_transient_a": 0}, "above 0 A"), ({"i_transient_a": -1}, "above 0 A"),
    ({"i_transient_a": NAN}, "finite"),
    ({"v_ripple_v": 0}, "above 0"), ({"v_ripple_v": 50}, "50 mV is 0.05"),
    ({"f_stop_hz": 10, "f_start_hz": 1}, "Hz"), ({"f_start_hz": 0}, "Hz"),
    ({"f_start_hz": 1e6, "f_stop_hz": 1e5}, "f_start_hz"),
    ({"points_per_decade": 0}, "points_per_decade"),
    ({"cap_models": {"C1": {"ESR": 0.01}}}, "did you mean 'esr'"),
    ({"cap_models": {"C1": {"esr": -0.01}}}, "cap_models['C1'].esr"),
    ({"vrm": {"r": -1, "l": 1e-9}}, "vrm.r"), ({"vrm": {"r": 1e-3}}, "vrm.l")])
def test_an_ac_target_that_is_none_is_refused(buck, bad, says):
    pcb = str(buck / "buck_5v.kicad_pcb")
    refused(call("analyze_ac_pdn_tool", pcb_path=pcb, **{**_AC, **bad}), next(iter(bad)), says)


def test_an_unusual_ac_target_is_graded_with_a_warning(buck):
    pcb = str(buck / "buck_5v.kicad_pcb")
    plain = call("analyze_ac_pdn_tool", pcb_path=pcb, **_AC)
    assert plain["within_target"] is False and plain["margin"] == pytest.approx(0.015, abs=1e-3)
    assert not any("v_ripple_v" in w or "f_stop_hz" in w for w in plain["warnings"])
    loud = call("analyze_ac_pdn_tool", pcb_path=pcb, **{**_AC, "v_ripple_v": 2.0})
    assert any("v_ripple_v" in w for w in loud["warnings"])
    slow = call("analyze_ac_pdn_tool", pcb_path=pcb, **{**_AC, "f_stop_hz": 1e5})
    assert any("f_stop_hz" in w for w in slow["warnings"])
    stray = call("analyze_ac_pdn_tool", pcb_path=pcb, **_AC, cap_models={"C99": {"esr": 10}})
    assert any("C99" in w for w in stray["warnings"])


# --- AN-03: the dissipation ---------------------------------------------------------

@pytest.mark.parametrize("entry, says", [
    ({"power_mw": 9000, "theta_jc_k_w": 10}, ("power_mw", "did you mean 'power_w'")),
    ({"power": 9, "theta_jc_k_w": 10}, ("unknown key(s) power;", "did you mean 'power_w'")),
    ({"power_w": 2.3, "theta_jc": 10}, ("theta_jc;", "did you mean 'theta_jc_k_w'")),
    ({"theta_jc_k_w": 10}, ("power_w", "watts")),
    ({"power_w": 3, "theta_jc_k_w": -30}, ("theta_jc_k_w = -30",)),
    ({"power_w": 0, "theta_jc_k_w": 10}, ("power_w = 0", "above 0 W")),
    ({"power_w": -3}, ("power_w = -3", "above 0 W")),
    ({"power_w": NAN}, ("power_w", "finite")),
    (NAN, ("power_w", "finite")), (-1, ("power_w = -1",)), (0, ("power_w = 0",))])
def test_a_dissipation_that_is_none_is_refused(buck, review, entry, says):
    given = {"dissipation": {"U1": entry}, "max_junction_c": 125}
    refused(call("analyze_thermal_tool", pcb_path=str(buck / "buck_5v.kicad_pcb"), **given),
            "dissipation['U1']", *says)
    row = review("thermal", given)
    assert row["status"] == "failed" and "dissipation['U1']" in row["error"]


def test_the_valid_dissipation_keeps_its_figure(buck):
    got = call("analyze_thermal_tool", pcb_path=str(buck / "buck_5v.kicad_pcb"),
               dissipation={"U1": {"power_w": 2.3, "theta_jc_k_w": 10}}, max_junction_c=125)
    assert got["parts"][0]["t_junction_c"] == 146.95 and got["all_within_budget"] is False


# --- AN-05: the copper --------------------------------------------------------------

@pytest.mark.parametrize("metres", [0.035, 35, 0, -35e-6, NAN])
def test_a_copper_thickness_in_another_unit_is_refused(neck, review, metres):
    calls = {
        "check_ampacity_tool": {"net_currents": {"+5V": 3}},
        "check_via_ampacity_tool": {"net_currents": {"+5V": 3}},
        "analyze_pdn_tool": {"load": _load(3)},
        "segment_currents_tool": {"load": _load(3)},
        "analyze_all_power_rails_tool": {"currents": {"+5V": _load(3)["sinks"]}}}
    for tool, args in calls.items():
        got = call(tool, pcb_path=neck, copper_thickness_m=metres, **args)
        refused(got, "copper_thickness_m", "finite" if math.isnan(metres) else "metres")
    refused(call("check_ampacity_tool", pcb_path=neck, net_currents={"+5V": 3},
                 inner_copper_thickness_m=metres), "inner_copper_thickness_m")
    given = {"currents": {"VIN": [{"ref": "U1", "pad": "2", "current_a": 5}]},
             "rail_voltages": {"VIN": 1.0}, "copper_thickness_m": metres}
    row = review("pdn_drop", given)
    assert row["status"] == "failed" and "copper_thickness_m" in row["error"]


def test_the_micrometre_arguments_are_held_to_the_same_range(neck, buck):
    pcb = str(buck / "buck_5v.kicad_pcb")
    for key in ("outer_cu_um", "inner_cu_um"):
        for bad in (0.035, 0, -35, 35000, NAN):
            refused(call("analyze_thermal_tool", pcb_path=pcb, dissipation={"U1": 1.0},
                         **{key: bad}), key)
    for tool in ("check_ampacity_tool", "check_via_ampacity_tool"):
        for bad in (0.025, 0, -25, 25000, NAN):
            refused(call(tool, pcb_path=neck, net_currents={"+5V": 3}, via_plating_um=bad),
                    "via_plating_um")


def test_no_copper_is_not_cool():
    from silkrein.analysis.analysis.pdn_ampacity import (
        _ipc2152_temp_rise,
        _ipc2221_temp_rise,
        _via_barrel_temp_rise,
        trace_temp_rise_c,
    )
    for fit in (_ipc2221_temp_rise, _ipc2152_temp_rise):
        assert fit(3.0, 0.15, 0.0, external=True) == math.inf
        assert fit(3.0, 0.15, -35e-6, external=True) == math.inf
        assert fit(0.0, 0.15, 35e-6, external=True) == 0.0
    for model in ("ipc2221", "ipc2152"):
        assert _via_barrel_temp_rise(3.0, 0.0, model=model) == math.inf
        assert trace_temp_rise_c(3.0, 0.0, ampacity_model=model) == math.inf


def test_one_and_two_ounces_are_still_taken(neck):
    got = {t: call("check_ampacity_tool", pcb_path=neck, net_currents={"+5V": 3},
                   copper_thickness_m=t)["worst"]["temp_rise_c"] for t in (35e-6, 70e-6)}
    assert got[35e-6] == 381.33 and 0 < got[70e-6] < got[35e-6]


# --- AN-13: the rail's voltage ------------------------------------------------------

def _vin(buck: Path, **kw) -> dict:
    return call("analyze_all_power_rails_tool", pcb_path=str(buck / "buck_5v.kicad_pcb"),
                currents={"VIN": [{"ref": "U1", "pad": "2", "current_a": 5}]}, **kw)


def test_a_rail_of_unknown_voltage_has_no_verdict(buck):
    stated = _vin(buck, rail_voltages={"VIN": 1.0})
    assert stated["all_within_budget"] is False and stated["not_checked"] == []
    assert stated["rails"][0]["rail_voltage_source"] == "stated"
    for kw in ({}, {"rail_voltages": {"VINN": 1.0}}):
        got = _vin(buck, **kw)
        rail = got["rails"][0]
        assert got["all_within_budget"] is None and rail["all_within_budget"] is None
        assert rail["rail_voltage_source"] == "unknown"
        assert rail["rail_voltage_v"] is None and rail["budget_drop_mv"] is None
        assert rail["worst"]["voltage_drop_mv"] == pytest.approx(75.45, abs=0.01)
        assert rail["worst"]["within_budget"] is None
        assert any("rail_voltages={'VIN':" in n["why"] for n in got["not_checked"])
        assert any("VIN" in w and "voltage" in w for w in rail["warnings"])
    assert any("VINN" in n["why"] and "'VIN'" in n["why"] for n in got["not_checked"])


def test_a_voltage_in_the_name_is_read(neck):
    load = {k: v for k, v in _load(3).items() if k != "rail_voltage_v"}
    got = call("analyze_pdn_tool", pcb_path=neck, load=load)
    assert (got["rail_voltage_v"], got["rail_voltage_source"]) == (5.0, "name")
    assert got["all_within_budget"] is True


@pytest.mark.parametrize("volts", [0, NAN, "1.0"])
def test_a_rail_voltage_that_is_none_is_refused(buck, volts):
    refused(_vin(buck, rail_voltages={"VIN": volts}), "rail_voltages['VIN']")


def test_the_review_takes_the_tools_word_for_the_voltage(review):
    given = {"currents": {"VIN": [{"ref": "U1", "pad": "2", "current_a": 5}]}}
    row = review("pdn_drop", given)
    assert row["status"] == "not_assessed"
    assert any("voltage" in r["reason"] and "VIN" in r["of"] for r in row["unassessed_reasons"])
    from silkrein.server import design_review_rows
    assert not hasattr(design_review_rows, "_voltage_is_a_guess")


def test_a_return_does_not_give_a_verdict_the_rail_did_not_have(tmp_path):
    """A named return is judged on the loop (#860), but a rail of unknown voltage (#845)
    or a load that is its own source (#851) still has nothing to be judged by."""
    def track(net, y):
        return (f'(segment (start 5 {y}) (end 55 {y}) (width 1) (layer "F.Cu") (net {net}))\n')

    def part(ref, x):
        pads = "".join(f'(pad "{n}" smd rect (at 0 {dy}) (size 2 2) (layers "F.Cu") '
                       f'(net {n} "{net}"))' for n, dy, net in ((1, 0, "RAIL"), (2, 5, "GND")))
        return (f'(footprint "t:{ref}" (layer "F.Cu") (at {x} 20) (property "Reference" "{ref}" '
                f'(at 0 -2 0) (layer "F.SilkS")) (attr smd) {pads})')
    pcb = _board(tmp_path / "loop.kicad_pcb", "RAIL", "")
    text = Path(pcb).read_text()
    Path(pcb).write_text(text[:text.index("(footprint")] + part("J1", 5) + part("U1", 55)
                         + track(1, 20) + track(2, 25) + text[text.index("(gr_rect"):])
    load = {"net": "RAIL", "source": {"ref": "J1", "pad": "1"}, "return_net": "GND",
            "sinks": [{"ref": "U1", "pad": "1", "current_a": 1}]}
    known = call("analyze_pdn_tool", pcb_path=pcb, load={**load, "rail_voltage_v": 5})
    assert known["all_within_budget"] is True and known["worst"]["return_drop_mv"] > 0
    got = call("analyze_pdn_tool", pcb_path=pcb, load=load)
    assert got["ok"] is True and got["all_within_budget"] is None
    assert got["worst"]["loop_drop_mv"] == known["worst"]["loop_drop_mv"]
    assert [n["net"] for n in got["not_checked"]] == ["RAIL"]
    assert not any("rail 'GND'" in w for w in got["warnings"])
    own = call("analyze_pdn_tool", pcb_path=pcb, load={
        **load, "rail_voltage_v": 5, "sinks": [{"ref": "J1", "pad": "1", "current_a": 1}]})
    assert own["all_within_budget"] is None and own["worst"] is None
    refused(call("analyze_all_power_rails_tool", pcb_path=pcb, discover={
        "net_pattern": "RAIL", "total_current_a": 1, "return_net": "GND"}), "return_net")


# --- AN-17: a geometry the board already declares -----------------------------------

@pytest.mark.parametrize("kw, says", [
    ({"dielectric_height_mm": 1.5, "dielectric_eps_r": 4.4}, ("dielectric_height_mm", "0.2 mm")),
    ({"dielectric_height_mm": 1.5}, ("dielectric_height_mm", "0.2 mm")),
    ({"dielectric_eps_r": 3.0}, ("dielectric_eps_r", "4.4")),
    ({"copper_thickness_mm": 0.07}, ("copper_thickness_mm", "0.035 mm")),
    ({"dielectric_height_mm": -1.5, "dielectric_eps_r": 4.4}, ("dielectric_height_mm = -1.5",)),
    ({"dielectric_height_mm": 200, "dielectric_eps_r": 4.4}, ("dielectric_height_mm = 200",)),
    ({"dielectric_eps_r": 0.5}, ("dielectric_eps_r = 0.5",)),
    ({"copper_thickness_mm": 35}, ("copper_thickness_mm = 35", "mm"))])
def test_a_what_if_the_board_overrules_is_refused(line, kw, says):
    refused(call("analyze_impedance_tool", pcb_path=line, targets={"SIG": 50}, **kw), *says)
    refused(call("analyze_length_match_tool", pcb_path=line, groups={"g": ["SIG"]}, **kw), *says)


def test_half_a_geometry_is_refused_on_a_board_without_one(bare_line):
    for kw in ({"dielectric_height_mm": 0.2}, {"dielectric_eps_r": 4.4}):
        refused(call("analyze_impedance_tool", pcb_path=bare_line, targets={"SIG": 50}, **kw),
                "dielectric_height_mm", "dielectric_eps_r", "both")


@pytest.mark.parametrize("kw", [{"targets": {"SIG": -50}}, {"targets": {"SIG": 0}},
                                {"targets": {"SIG": NAN}}, {"default_target_ohm": -50},
                                {"tolerance_pct": -10}, {"tolerance_pct": NAN},
                                {"diff_spacing_mm": -0.2}, {"coplanar_gaps": {"SIG": -0.2}}])
def test_an_impedance_target_that_is_none_is_refused(line, kw):
    refused(call("analyze_impedance_tool", pcb_path=line, **kw), next(iter(kw)))


def test_the_valid_geometry_is_still_solved(line, bare_line):
    own = call("analyze_impedance_tool", pcb_path=line, targets={"SIG": 50})
    same = call("analyze_impedance_tool", pcb_path=line, targets={"SIG": 50},
                dielectric_height_mm=0.2, dielectric_eps_r=4.4, copper_thickness_mm=0.035)
    assert own["nets"] == same["nets"]
    assert own["nets"][0]["z0_ohm"] == pytest.approx(48.3, abs=0.2)
    what_if = call("analyze_impedance_tool", pcb_path=bare_line, targets={"SIG": 50},
                   dielectric_height_mm=1.5, dielectric_eps_r=4.4)
    assert what_if["stackup_source"] == "argument"
    assert what_if["nets"][0]["z0_ohm"] == pytest.approx(117, abs=2)


# --- AN-18: the sample step ---------------------------------------------------------

@pytest.mark.parametrize("step", [0, -1, NAN])
def test_a_sample_step_that_never_ends_is_refused_at_once(line, step):
    began = time.monotonic()
    refused(call("analyze_reference_plane_continuity_tool", pcb_path=line, signal_nets=["SIG"],
                 sample_step_mm=step), "sample_step_mm")
    refused(call("check_rf_structure_layout_tool", pcb_path=line, f_max_hz=2.4e9, nets=["SIG"],
                 sample_step_mm=step), "sample_step_mm")
    refused(call("check_rf_structure_layout_tool", pcb_path=line, f_max_hz=2.4e9, nets=["SIG"],
                 perimeter_step_mm=step), "perimeter_step_mm")
    assert time.monotonic() - began < 1.0


def test_the_default_step_still_samples(line):
    got = call("analyze_reference_plane_continuity_tool", pcb_path=line, signal_nets=["SIG"])
    assert got["nets"][0]["sampled"] == 101


# --- AN-19: the probe ----------------------------------------------------------------

@pytest.fixture
def divider(tmp_path) -> str:
    if not shutil.which("ngspice"):
        pytest.skip("needs ngspice")
    out = tmp_path / "div.cir"
    out.write_text("* d\nV1 IN 0 DC 5\nR1 IN OUT 10k\nR2 OUT 0 10k\n.end\n")
    return str(out)


_KINDS = {"op": {"kind": "op"}, "ac": {"kind": "ac", "start_hz": 1, "stop_hz": 1e3},
          "tran": {"kind": "tran", "step_s": 1e-4, "stop_s": 1e-2},
          "dc": {"kind": "dc", "source_ref": "V1", "start_v": 0, "stop_v": 5, "step_v": 1}}


@pytest.mark.parametrize("kind", _KINDS)
def test_a_probe_that_is_no_node_is_refused_by_name(divider, kind):
    got = call("spice_simulate", source=divider, analysis=_KINDS[kind], probes=["OUTT"])
    assert got["ok"] is False
    said = " ".join(got["errors"])
    assert "probe 'OUTT'" in said and "OUT" in said and "IN" in said
    assert "did you mean 'OUT'" in said


@pytest.mark.parametrize("probe", ["OUT", "out", "Out", "/OUT"])
@pytest.mark.parametrize("kind", ["op", "tran"])
def test_a_probe_is_found_in_any_case(divider, kind, probe):
    got = call("spice_simulate", source=divider, analysis=_KINDS[kind], probes=[probe])
    assert got["ok"] is True, got


def test_a_node_only_the_directives_make_can_be_probed(divider):
    got = call("spice_simulate", source=divider, analysis={"kind": "op"}, probes=["xmid"],
               directives=["R8 OUT xmid 1k", "R9 xmid 0 1k"])
    assert got["ok"] is True and "xmid" in got["data"]


def test_a_limit_in_capitals_is_judged_like_one_in_lower_case(review, divider):
    rows = []
    for probe in ("OUT", "out"):
        limit = {"probe": probe, "at_most": 2.0}
        row = review("spice", {"benches": [
            {"source": divider, "analysis": {"kind": "op"}, "limits": [limit]}]})
        assert row["status"] == "findings" and row["worst"][0]["value"] == 2.5
        row["worst"][0].pop("probe")
        rows.append(row)
    assert rows[0] == rows[1]


# --- BF-08: the enclosure -------------------------------------------------------------

@pytest.fixture(scope="module")
def small_board(tmp_path_factory) -> str:
    out = tmp_path_factory.mktemp("i845e") / "board.kicad_pcb"
    build_pcb({"parts": [{"ref": "U1", "value": "R", "footprint": "0603", "at_mm": [100, 50]}],
               "nets": [{"name": "A", "nodes": [["U1", "1"]]}],
               "board": {"size_mm": [30, 20], "origin_mm": [95, 45]}}, out)
    return str(out)


_ENC = {"internal_size_mm": [40, 30, 10], "standoff_height_mm": 3.0, "top_clearance_mm": 0.5}


@pytest.mark.parametrize("over, says", [
    ({"standoff_height_mm": -10}, ("standoff_height_mm = -10", "mm")),
    ({"standoff_height_mm": NAN}, ("standoff_height_mm", "finite")),
    ({"internal_size_mm": [40, 30, NAN]}, ("internal_size_mm", "finite")),
    ({"internal_size_mm": [40, 30, 0]}, ("internal_size_mm",)),
    ({"top_clearance": 5}, ("unknown key(s) top_clearance;", "did you mean 'top_clearance_mm'")),
    ({"bottom_clearance_mm": -1}, ("bottom_clearance_mm = -1",)),
    ({"board_offset_mm": [NAN, 0]}, ("board_offset_mm", "finite")),
    ({"zones": [{"rect_mm": [0, 0, 1, 1], "max_height_mm": 1, "sides": "top"}]},
     ("zones[0]", "did you mean 'side'")),
    ({"zones": [{"rect_mm": [0, 0, 1, 1], "max_height_mm": NAN}]}, ("zones[0].max_height_mm",)),
    ({"zones": [{"rect_mm": [0, 0, NAN, 1], "max_height_mm": 1}]}, ("zones[0].rect_mm",)),
    ({"keepouts": [{"rect_mm": [0, 0, 1, 1], "z_mm": [0, 1], "nmae": "x"}]},
     ("keepouts[0]", "did you mean 'name'")),
    ({"port_windows": [{"ref": "U1", "wall": "east", "center_mm": 1, "width_mm": 1,
                        "max_setback": 9}]}, ("port_windows[0]", "did you mean 'max_setback_mm'")),
    ({"boss_positions": [{"at_mm": [1, 1], "hole_mm": 3}]}, ("boss_positions[0]", "hole_mm"))])
def test_an_enclosure_that_is_none_is_refused(small_board, over, says):
    refused(call("check_enclosure_fit", pcb=small_board, enclosure={**_ENC, **over}),
            "enclosure", *says)


@pytest.mark.parametrize("heights, says", [({"U7": 9}, ("U7", "not on the board")),
                                           ({"U1": -1}, ("height_overrides['U1'] = -1",)),
                                           ({"U1": NAN}, ("height_overrides['U1']",))])
def test_a_height_for_no_part_is_refused(small_board, heights, says):
    refused(call("check_enclosure_fit", pcb=small_board, enclosure=_ENC,
                 height_overrides=heights), *says)


def test_the_valid_enclosure_is_still_checked(small_board, tmp_path):
    got = call("check_enclosure_fit", pcb=small_board, enclosure=_ENC,
               height_overrides={"U1": 1.0})
    assert got["fits"] is True and got["all_verified"] is True
    empty = _board(tmp_path / "empty.kicad_pcb", "A", "")
    text = Path(empty).read_text()
    Path(empty).write_text(text[:text.index("(footprint")] + text[text.index("(gr_rect"):])
    none = call("check_enclosure_fit", pcb=empty,
                enclosure={**_ENC, "internal_size_mm": [80, 60, 10]})
    assert none["part_count"] == 0 and none["fits"] is True and none["all_verified"] is False
    assert any("no part" in w for w in none["warnings"])


# --- BF-11: the panel -------------------------------------------------------------------

@pytest.mark.parametrize("panel, says", [
    ({"rows": 1, "cols": 2, "rail_width_mm": 8}, ("rail_width_mm", "did you mean 'rail_mm'")),
    ({"rows": 1, "cols": 2, "breaks": "v_score"}, ("unknown key(s) breaks", "break_method")),
    ({"rows": 1.9, "cols": 2.9}, ("panel.rows = 1.9", "whole number")),
    ({"rows": 1, "cols": 2.9}, ("panel.cols = 2.9", "whole number")),
    ({"rows": 1, "cols": 2, "tabs_per_edge": 2.5}, ("panel.tabs_per_edge = 2.5",)),
    ({"rows": 1, "cols": 2, "rail_mm": NAN}, ("panel.rail_mm", "finite")),
    ({"rows": 1, "cols": 2, "gap_mm": -1}, ("panel.gap_mm", ">= 0"))])
def test_a_panel_that_is_none_is_refused(small_board, tmp_path, panel, says):
    out = tmp_path / "panel.kicad_pcb"
    refused(call("panelize_board", pcb=small_board, out_pcb=str(out), panel=panel), *says)
    assert not out.exists()


def test_a_whole_number_may_be_written_as_a_float(small_board, tmp_path):
    got = call("panelize_board", pcb=small_board, out_pcb=str(tmp_path / "p.kicad_pcb"),
               panel={"rows": 1.0, "cols": 2})
    assert got["ok"] is True and got["board_count"] == 2


# --- SCH-15: the pin overrides ------------------------------------------------------------

def _pins(buck: Path, overrides: dict) -> dict:
    return call("check_pin_voltage_tolerance_tool", project_path=str(buck / "buck_5v.kicad_sch"),
                rail_voltages={"VIN": 12.0}, overrides=overrides)


def test_an_override_of_no_pin_is_listed(buck):
    got = _pins(buck, {"U99,1": {"v_max": 2}, "U1,2": {"v_max": 2}, "U1,99": {"v_max": 2}})
    assert got["violation_count"] == 1
    assert got["overrides"] == {"applied": ["U1,2"], "unmatched": ["U1,99", "U99,1"]}


def test_both_spellings_of_a_pin_are_read(buck):
    dot, comma = (_pins(buck, {key: {"v_max": 2}}) for key in ("U1.2", "U1,2"))
    assert dot["violation_count"] == comma["violation_count"] == 1
    refused(_pins(buck, {"U1": {"v_max": 2}}), "overrides['U1']", "U1,16")


@pytest.mark.parametrize("spec, says", [
    ({"vmax": 2}, ("overrides['U1,2']", "vmax;", "did you mean 'v_max'")),
    ({"v_max": NAN}, ("overrides['U1,2'].v_max", "finite")),
    ({"kind": "power"}, ("overrides['U1,2'].kind", "power_in")),
    (2, ("overrides['U1,2']",))])
def test_an_override_that_says_nothing_is_refused(buck, review, spec, says):
    refused(_pins(buck, {"U1,2": spec}), *says)
    row = review("pin_voltage", {"overrides": {"U1,2": spec}})
    assert row["status"] == "failed" and says[0] in row["error"]


def test_the_review_counts_an_override_of_no_pin(review):
    row = review("pin_voltage", {"overrides": {"U99,1": {"v_max": 2}, "U1.2": {"v_max": 20}}},
                 rail_voltages={"VIN": 12.0})
    assert "U99,1" in str(row["unassessed_reasons"])
