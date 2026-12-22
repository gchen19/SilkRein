"""#496 — the generic op-amp stand-in: what it assumes, a zero-offset ideal
model, caller overrides that take effect, and non-physical solutions refused.

The defects, as reproduced on ngspice 42 with KiCad 10's ``Simulation_SPICE.sp``:

* ``kicad_builtin_opamp`` carries ``VOFF=10m``: a gain-101 non-inverting stage
  read 1 mV in as -4.7 mV out, and nothing in the result said so;
* a ``directives`` redefinition of that subckt was ignored (ngspice keeps the
  first definition; its warning goes to stderr only);
* its clamp diodes (``N=0.01``) overflow from about 29 C: at ``.temp 70`` the
  clamp carried 9.9e236 A, the output read 2.4998 V, and ``ok`` was true.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest
from silkroute.analysis import spice_error_terms as et
from silkroute.analysis import spice_opamp_standin as so

from kicad_mcp import spice_tolerance as st
from kicad_mcp.simulation import (
    AVAILABLE_MODELS,
    SpiceBackend,
    find_kicad_spice_library,
    simulate,
)

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")
requires_kicad_sp = pytest.mark.skipif(
    find_kicad_spice_library() is None,
    reason="KiCad's bundled Simulation_SPICE.sp not found")

# --- stated tolerances ---------------------------------------------------------
GAIN_101 = 1 + 100e3 / 1e3
VIN = 1e-3
# The ideal stand-in has open-loop gain A = 1e6, so the closed loop falls short
# of the ideal 101 by 101/A = 1.01e-4 relative. 2e-4 of 101 mV covers that and
# ngspice's 7 printed digits; the closed form with A is held to 1e-5.
IDEAL_REL = 2e-4
CLOSED_FORM_REL = 1e-5
CLOSED_FORM = VIN * GAIN_101 / (1 + GAIN_101 / 1e6)


def _stage(tmp_path: Path, subckt: str = "kicad_builtin_opamp") -> Path:
    """A gain-101 non-inverting stage on KiCad's generic op-amp, 0 / 5 V rails."""
    sp = find_kicad_spice_library()
    cir = tmp_path / "g101.cir"
    cir.write_text(
        "* gain-101 non-inverting\n"
        f'.include "{sp}"\n'
        f"XU1 VIN FB VCC VEE VOUT {subckt}\n"
        "R1 VOUT FB 100k\nR2 FB 0 1k\nVCC VCC 0 5\nVEE VEE 0 0\n.end\n")
    return cir


def _op(cir: Path, tmp_path: Path, *, vin: float = VIN, temp: float | None = None,
        models=(), directives=(), label="run") -> dict:
    d = list(directives) + ([f".temp {temp}"] if temp is not None else [])
    return simulate(cir, {"kind": "op"}, out_dir=tmp_path / label,
                    sources=[{"ref": "VIN", "net_pos": "VIN", "dc_v": vin}],
                    models=list(models), directives=d)


# --- 1. the stand-in is named, with what it assumes --------------------------------


@requires_ngspice
@requires_kicad_sp
def test_kicad_stand_in_is_reported_with_its_offset(tmp_path):
    res = _op(_stage(tmp_path), tmp_path)
    assert res["ok"], res
    # The reproduction: 101 x (1 mV - 10 mV) at 20 k open-loop gain.
    assert res["data"]["vout"] == pytest.approx(-4.735e-3, rel=1e-3)
    [s] = res["model_fidelity"]["stand_ins"]
    assert s["ref"] == "U1" and s["subckt"] == "kicad_builtin_opamp"
    assert s["assumes"]["vos_v"] == pytest.approx(10e-3)
    assert s["assumes"]["open_loop_gain"] == pytest.approx(20e3)
    assert s["assumes"]["gbw_hz"] == pytest.approx(400e3)
    [w] = [w for w in res["warnings"] if "generic op-amp" in w]
    assert "U1" in w and "10 mV" in w and "opamp_ideal" in w


def test_stand_in_reads_instance_parameters():
    body = ("* t\nXU1 a b c d e kicad_builtin_opamp VOFF=0 GAIN=100k\n"
            ".subckt inner a b\nXU9 a b c d e kicad_builtin_opamp\n.ends\n"
            "XU2 a b c d e silkroute_ideal_opamp\nR1 a 0 1k\n")
    found = {s["ref"]: s for s in so.stand_ins(body)}
    assert set(found) == {"U1", "U2"}          # XU9 is inside a subckt
    assert found["U1"]["assumes"]["vos_v"] == 0.0
    assert found["U1"]["assumes"]["open_loop_gain"] == pytest.approx(1e5)
    assert found["U2"]["assumes"]["vos_v"] == 0.0
    assert found["U2"]["assumes"]["open_loop_gain"] == pytest.approx(1e6)


# --- 2. the zero-offset ideal model ------------------------------------------------


@requires_ngspice
@requires_kicad_sp
@pytest.mark.parametrize("temp", [None, -20, 70, 125])
def test_ideal_stand_in_gain_101(tmp_path, temp):
    """1 mV in → 101 mV out, within IDEAL_REL, at every temperature."""
    res = _op(_stage(tmp_path), tmp_path, temp=temp, models=["opamp_ideal"])
    assert res["ok"], res
    vout = res["data"]["vout"]
    assert vout == pytest.approx(VIN * GAIN_101, rel=IDEAL_REL)
    assert vout == pytest.approx(CLOSED_FORM, rel=CLOSED_FORM_REL)
    fid = res["model_fidelity"]
    assert fid["rebound_to_ideal"] == {"kicad_builtin_opamp": ["U1"]}
    [s] = fid["stand_ins"]
    assert s["subckt"] == "silkroute_ideal_opamp" and s["assumes"]["vos_v"] == 0.0


@requires_ngspice
@requires_kicad_sp
def test_ideal_stand_in_clamps_to_rails(tmp_path):
    res = _op(_stage(tmp_path), tmp_path, vin=0.1, temp=70, models=["opamp_ideal"])
    assert res["ok"], res
    assert 4.95 < res["data"]["vout"] < 5.05


@requires_ngspice
@requires_kicad_sp
def test_ideal_dual_keeps_kicad_pin_order(tmp_path):
    sp = find_kicad_spice_library()
    cir = tmp_path / "dual.cir"
    cir.write_text(
        f'* dual\n.include "{sp}"\n'
        "XU1 OA FA VIN VEE VIN FB OB VCC kicad_builtin_opamp_dual\n"
        "R1 OA FA 100k\nR2 FA 0 1k\nR3 OB FB 100k\nR4 FB 0 1k\n"
        "VCC VCC 0 5\nVEE VEE 0 0\n.end\n")
    res = _op(cir, tmp_path, models=["opamp_ideal"])
    assert res["ok"], res
    for net in ("oa", "ob"):
        assert res["data"][net] == pytest.approx(CLOSED_FORM, rel=CLOSED_FORM_REL)
    assert res["model_fidelity"]["stand_ins"][0]["subckt"] == "silkroute_ideal_opamp_dual"


@requires_ngspice
@requires_kicad_sp
def test_ideal_quad_keeps_kicad_pin_order(tmp_path):
    sp = find_kicad_spice_library()
    fb = "".join(f"R{n}a O{n} F{n} 100k\nR{n}b F{n} 0 1k\n" for n in "1234")
    cir = tmp_path / "quad.cir"
    cir.write_text(
        f'* quad\n.include "{sp}"\n'
        "XU1 O1 F1 VIN VCC VIN F2 O2 O3 F3 VIN VEE VIN F4 O4 kicad_builtin_opamp_quad\n"
        f"{fb}VCC VCC 0 5\nVEE VEE 0 0\n.end\n")
    res = _op(cir, tmp_path, models=["opamp_ideal"])
    assert res["ok"], res
    for n in "1234":
        assert res["data"][f"o{n}"] == pytest.approx(CLOSED_FORM, rel=CLOSED_FORM_REL)


def test_opamp_ideal_is_listed():
    assert "opamp_ideal" in AVAILABLE_MODELS
    assert ".subckt silkroute_ideal_opamp " in so.library_text()


@requires_ngspice
@requires_kicad_sp
def test_ideal_with_declared_offset_counts_it_once(tmp_path):
    """error_terms' vos is the only offset: the bound is Vin·G ± Vos·G."""
    vin = 10e-3
    res = st.worst_case(
        _stage(tmp_path), analysis={"kind": "op"}, measure={"probe": "VOUT"},
        sources=[{"ref": "VIN", "net_pos": "VIN", "dc_v": vin}],
        models=["opamp_ideal"], components=[], out_dir=tmp_path / "wc",
        error_terms={"U1": {"kind": "opamp", "noninverting": "VIN",
                            "inverting": "FB", "vos_v": 1e-3}})
    assert res["ok"], res
    nominal = vin * GAIN_101 / (1 + GAIN_101 / 1e6)
    assert res["nominal"] == pytest.approx(nominal, rel=CLOSED_FORM_REL)
    swing = 1e-3 * GAIN_101
    assert res["max"]["value"] == pytest.approx(nominal + swing, rel=1e-3)
    assert res["min"]["value"] == pytest.approx(nominal - swing, rel=1e-3)


# --- 3. a non-physical solution is a failed run ----------------------------------


def test_finish_refuses_non_finite_and_huge_values():
    for value in (math.nan, math.inf, 9.865e236, -2e6):
        res = so.finish({"ok": True, "kind": "op", "model_fidelity": {},
                         "data": {"vout": 2.4998, "e.x#branch": value}})
        assert res["ok"] is False and "data" not in res
        assert "e.x#branch" in res["nonphysical"]
        assert "non-physical" in res["errors"][0]
    res = so.finish({"ok": True, "kind": "tran", "model_fidelity": {},
                     "data": {"VOUT": [0.0, 1.0, math.nan]}})
    assert res["ok"] is False
    ok = so.finish({"ok": True, "kind": "op", "model_fidelity": {},
                    "data": {"vout": 999e3, "v1#branch": -1e-3}})
    assert ok["ok"] is True and ok["data"]["vout"] == 999e3


@requires_ngspice
@requires_kicad_sp
@pytest.mark.parametrize("temp", [29, 70])
def test_kicad_stand_in_at_elevated_temperature_fails(tmp_path, temp):
    """The issue's 70 C case, and 29 C where the clamp already leaks 0.16 A
    but no value is astronomically large."""
    res = _op(_stage(tmp_path), tmp_path, vin=11e-3, temp=temp)
    assert res["ok"] is False, res
    assert "data" not in res and res["nonphysical"]
    assert any("non-physical" in e for e in res["errors"])
    assert any("opamp_ideal" in e for e in res["errors"])
    room = _op(_stage(tmp_path), tmp_path, vin=11e-3, temp=25, label="room")
    assert room["ok"], room


@requires_ngspice
@requires_kicad_sp
def test_worst_case_over_temperature_reports_the_70c_run_failed(tmp_path):
    kw = {"temperatures_c": [-20, 70], "analysis": {"kind": "op"},
          "measure": {"probe": "VOUT"}, "default_tolerance_pct": {"R": 1}}
    src = [{"ref": "VIN", "net_pos": "VIN", "dc_v": 11e-3}]
    res = et.over_temperature(st.worst_case, _stage(tmp_path), sources=src,
                              out_dir=tmp_path / "k", **kw)
    assert res["ok"] is False and "envelope" not in res
    cold, hot = (r["result"] for r in res["by_temperature"])
    assert cold["ok"] and not hot["ok"]
    assert "non-physical" in hot["errors"][0]
    ideal = et.over_temperature(st.worst_case, _stage(tmp_path), sources=src,
                                models=["opamp_ideal"], out_dir=tmp_path / "i", **kw)
    assert ideal["ok"], ideal
    for row in ideal["by_temperature"]:
        assert row["result"]["nominal"] == pytest.approx(
            11e-3 * GAIN_101 / (1 + GAIN_101 / 1e6), rel=CLOSED_FORM_REL)


# --- 4. a caller's override takes effect ----------------------------------------


_E_OPAMP = (".subckt kicad_builtin_opamp in+ in- vcc vee out\n"
            "E1 out 0 in+ in- 1e6\n.ends kicad_builtin_opamp")


@requires_ngspice
@requires_kicad_sp
def test_directive_redefinition_of_a_library_subckt_takes_effect(tmp_path):
    res = _op(_stage(tmp_path), tmp_path, directives=[_E_OPAMP])
    assert res["ok"], res
    assert res["data"]["vout"] == pytest.approx(CLOSED_FORM, rel=CLOSED_FORM_REL)
    [o] = res["model_fidelity"]["overrides"]
    assert o == {"subckt": "kicad_builtin_opamp",
                 "defined_as": "kicad_builtin_opamp__override", "instances": ["U1"]}
    assert "stand_ins" not in res["model_fidelity"]
    deck = Path(res["artifacts"]["cir"]).read_text()
    assert "kicad_builtin_opamp__override" in deck


@requires_ngspice
@requires_kicad_sp
def test_override_nothing_uses_is_warned(tmp_path):
    res = _op(_stage(tmp_path), tmp_path,
              directives=[_E_OPAMP.replace("kicad_builtin_opamp", "kicad_builtin_opamp_dual")
                          .replace("in+ in- vcc vee out", "a b c d e f g h")
                          .replace("E1 out 0 in+ in- 1e6", "R1 a 0 1k")])
    assert res["ok"], res
    assert res["model_fidelity"]["overrides"][0]["instances"] == []
    assert any("no top-level instance uses it" in w for w in res["warnings"])


def test_new_subckt_in_directives_is_not_renamed(tmp_path):
    s = so.StandIns([], [".subckt mine a b\nR1 a b 1k\n.ends"], tmp_path)
    assert s.resolve_overrides("XU1 a b mine\n", []) == [".subckt mine a b\nR1 a b 1k\n.ends"]
    assert s.renames == {}


# --- 5. the schematic route (kicad-cli's netlist of a built project) ------------------


@requires_ngspice
@requires_kicad_sp
def test_schematic_stand_in_reported_and_replaced(tmp_path):
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [
            {"ref": "U1", "value": "OPA333", "symbol": "Connector_Generic:Conn_01x08",
             "footprint": "SOIC-8", "at_mm": [110, 90],
             "spice": {"device": "SUBCKT", "name": "kicad_builtin_opamp",
                       "library": "kicad_builtin",
                       "pins": "3=in+ 2=in- 8=vcc 4=vee 1=out"}},
            {"ref": "R1", "value": "100k", "footprint": "0402",
             "symbol": "Device:R", "at_mm": [110, 78]},
            {"ref": "R2", "value": "1k", "footprint": "0402",
             "symbol": "Device:R", "at_mm": [95, 87]},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "3"]]},
            {"name": "FB", "nodes": [["U1", "2"], ["R1", "1"], ["R2", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["R1", "2"]]},
            {"name": "VCC", "nodes": [["U1", "8"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["R2", "2"]]},
        ],
    }
    sch = build_project(spec, tmp_path, project_name="g101",
                        sch_gd_levers={"wire_net_names": True})["files"]["sch"]
    src = [{"ref": "Vin", "net_pos": "VIN", "dc_v": VIN},
           {"ref": "Vcc", "net_pos": "VCC", "dc_v": 5.0}]
    generic = simulate(sch, {"kind": "op"}, sources=src, out_dir=tmp_path / "g")
    assert generic["ok"], generic
    assert [s["ref"] for s in generic["model_fidelity"]["stand_ins"]] == ["U1"]
    assert any("U1 is simulated with the generic op-amp" in w
               for w in generic["warnings"])
    ideal = simulate(sch, {"kind": "op"}, sources=src, models=["opamp_ideal"],
                     out_dir=tmp_path / "i")
    assert ideal["ok"], ideal
    assert ideal["data"]["out"] == pytest.approx(CLOSED_FORM, rel=CLOSED_FORM_REL)
