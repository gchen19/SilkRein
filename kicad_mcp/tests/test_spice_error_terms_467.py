"""#467 — op-amp offset / bias and reference tolerance / tempco in the SPICE
tolerance tools, checked against closed forms on a real ngspice.

The issue's acceptance list, one group per bullet:

* an inverting amplifier: the offset contribution is ``Vos × noise gain``
  (``1 + Rf/Rin``), the bias contribution ``Ib × Rf`` — within ``OPAMP_REL``;
* a divider fed from a reference: the tempco contribution is
  ``Vout × tempco × |T - 25 °C|`` — within ``OP_REL``;
* the limitation text is updated (asserted against ``LIMITATIONS.md``).

Plus the structure that makes the numbers usable: terms are injected as
sources (the vendor subcircuit is untouched), every term is a named variable
in the contributor budget, drift terms are zero and ``held`` at the nominal
temperature, and Monte Carlo stays inside the worst-case bounds with them.
"""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import pytest
from silkroute.analysis import spice_error_terms as et

from kicad_mcp import spice_tolerance as st
from kicad_mcp.simulation import SpiceBackend

REPO = Path(__file__).resolve().parents[2]

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")

# --- stated tolerances ---------------------------------------------------------
# ngspice prints an op point to 7 significant digits: 1e-5 relative is a digit
# of headroom on a passive-only circuit.
OP_REL = 1e-5
# The op-amp is an E source with open-loop gain A = 1e6, so the closed loop
# falls short of the ideal noise gain by NG/A = 11e-6 relative (measured
# 1.0e-5); 5e-5 covers that and nothing else.
OPAMP_REL = 5e-5
# A contributor is a DIFFERENCE of two printed node voltages: 7 significant
# digits on the ~1 V output is a 1e-6 V count, and the half swing of two
# readings is off by up to one count (measured 5e-7 on a 1 mV term).
OP_ABS = 1e-6

RIN, RF, VIN = 1e3, 10e3, 0.1
NOISE_GAIN = 1 + RF / RIN                                    # 11
VOS, VOS_DRIFT, IB, IOS = 1e-3, 5e-6, 100e-9, 20e-9
INV = f"""* inverting amplifier, op-amp as a vendor-style subcircuit
V1 VIN 0 {VIN}
R1 VIN INM 1k
R2 INM VOUT 10k
XU1 0 INM VOUT opamp
.subckt opamp inp inm out
E1 out 0 inp inm 1e6
.ends
.end
"""
U1 = {"kind": "opamp", "noninverting": "0", "inverting": "INM",
      "vos_v": VOS, "vos_drift_v_per_c": VOS_DRIFT, "ib_a": IB, "ios_a": IOS}

VREF_V, R_TOP, R_BOT = 2.5, 30e3, 10e3
REF_TOL_PCT, REF_TC_PPM, R_TC_PPM = 0.1, 50.0, 100.0
DIV = VREF_V * R_BOT / (R_TOP + R_BOT)                        # 0.625 V
REF = f"""* reference plus divider
VREF REF 0 DC {VREF_V}
R1 REF OUT 30k
R2 OUT 0 10k
.end
"""
REF_TERMS = {"VREF": {"kind": "reference", "tolerance_pct": REF_TOL_PCT,
                      "tempco_ppm_per_c": REF_TC_PPM},
             "R1": {"kind": "passive", "tempco_ppm_per_c": R_TC_PPM}}
HOLD_R = {"R1": 0, "R2": 0}          # isolate the error terms from R tolerance


@pytest.fixture()
def inv(tmp_path) -> Path:
    p = tmp_path / "inv.cir"
    p.write_text(INV)
    return p


@pytest.fixture()
def ref(tmp_path) -> Path:
    p = tmp_path / "ref.cir"
    p.write_text(REF)
    return p


def _contrib(result: dict) -> dict:
    return {c["ref"]: c["half_swing"] for c in result["budget"]["contributors"]}


def _inv_wc(inv, **kw):
    return st.worst_case(inv, analysis={"kind": "op"}, measure={"probe": "VOUT"},
                         tolerances=HOLD_R, error_terms={"U1": U1}, **kw)


# --- no simulator needed: declaration, injection, arithmetic -------------------

def test_offset_and_bias_are_injected_as_sources_and_the_model_is_untouched():
    out = et.apply_error_terms(INV, {"U1": U1})
    text = out["netlist"]
    assert "XU1 vos_u1_p INM VOUT opamp" in text
    for line in ("VOS_U1 vos_u1_p 0 0", "IBP_U1 vos_u1_p 0 0", "IBN_U1 INM 0 0"):
        assert line in text
    assert ".subckt opamp inp inm out\nE1 out 0 inp inm 1e6\n.ends" in text
    assert text.rstrip().endswith(".end")
    assert sorted(out["variables"]) == ["U1.ib", "U1.ios", "U1.vos"]
    assert out["held"] == {"U1.vos_drift": "zero at the nominal temperature"}


def test_a_controlled_source_op_amp_is_found_by_instance():
    net = "* t\nEOA OUT 0 INP INM 1e5\nR1 INM OUT 1k\n.end\n"
    out = et.apply_error_terms(net, {"U9": {"kind": "opamp", "instance": "EOA",
                                            "noninverting": "INP",
                                            "inverting": "INM", "vos_v": 1e-3}})
    assert "EOA OUT 0 vos_u9_p INM 1e5" in out["netlist"]
    assert "VOS_U9 vos_u9_p INP 0" in out["netlist"]


def test_drift_ranges_scale_with_distance_from_the_nominal_temperature():
    for t, dt in ((85, 60), (-40, 65), (25, 0)):
        out = et.apply_error_terms(REF, REF_TERMS, temperature_c=t)
        assert out["delta_t_c"] == dt
        if dt:
            assert out["variables"]["VREF.tempco"]["range"] == pytest.approx(
                REF_TC_PPM * 1e-6 * dt)
            assert out["variables"]["R1.tempco"]["range"] == pytest.approx(
                R_TC_PPM * 1e-6 * dt)
        else:
            assert set(out["held"]) == {"VREF.tempco", "R1.tempco"}
    # "DC 2.5" is rewritten to the plain value the mutator can vary
    assert "VREF REF 0 2.5" in et.apply_error_terms(REF, REF_TERMS)["netlist"]


def test_device_values_combine_scale_and_offset_effects():
    variables = {"a": {"effects": [("R1", "scale", 0.01)]},
                 "b": {"effects": [("R1", "scale", 0.02)]},
                 "c": {"effects": [("V1", "offset", 1e-3), ("V2", "offset", -1e-3)]}}
    vals = et.device_values({"R1": 1000.0, "V1": 0.0, "V2": 0.0}, variables,
                            {"a": 1, "b": -1, "c": 0.5})
    assert vals == {"R1": pytest.approx(1000 * 1.01 * 0.98),
                    "V1": pytest.approx(5e-4), "V2": pytest.approx(-5e-4)}


def test_budget_is_rss_and_linear_sum_of_the_probe_swings():
    b = et.budget([{"ref": "x", "half_swing": 3.0}, {"ref": "y", "half_swing": 4.0}])
    assert b["rss"] == pytest.approx(5.0) and b["worst_case_sum"] == pytest.approx(7.0)
    assert [c["share_rss"] for c in b["contributors"]] == pytest.approx([0.36, 0.64])


def test_a_json_sidecar_is_read(tmp_path):
    side = tmp_path / "terms.json"
    side.write_text(json.dumps({"u1": U1}))
    assert et.load_error_terms(side) == {"U1": U1}


@pytest.mark.parametrize("terms,match", [
    ({"U1": {"kind": "amp"}}, "kind must be one of"),
    ({"U1": {**U1, "gain": 1}}, "unknown keys"),
    ({"U1": {**U1, "vos_v": -1e-3}}, "non-negative"),
    ({"U1": {**U1, "inverting": "NOPE"}}, "exactly once"),
    ({"U1": {k: v for k, v in U1.items() if k != "inverting"}}, "needs 'inverting'"),
    ({"U7": U1}, "no top-level device line"),
    ({"U1": {"kind": "opamp", "noninverting": "0", "inverting": "INM"}},
     "no non-zero term"),
    ({"R1": {"kind": "reference", "tolerance_pct": 1}}, "not a voltage source"),
    ({"V1": {"kind": "passive", "tempco_ppm_per_c": 1}}, "R / L / C"),
])
def test_bad_declarations_are_refused(terms, match):
    with pytest.raises(et.ErrorTermError, match=match):
        et.apply_error_terms(INV, terms)


def test_an_injected_name_that_already_exists_is_refused():
    net = INV.replace(".end\n", "VOS_U1 X 0 0\n.end\n")
    with pytest.raises(et.ErrorTermError, match="already has that ref"):
        et.apply_error_terms(net, {"U1": U1})


def test_a_source_with_more_than_a_dc_value_is_not_scaled():
    net = "* t\nVREF REF 0 DC 2.5 AC 1\nR1 REF 0 1k\n.end\n"
    with pytest.raises(et.ErrorTermError, match="plain non-zero number"):
        et.apply_error_terms(net, {"VREF": {"kind": "reference", "tolerance_pct": 1}})


# --- closed forms on ngspice ---------------------------------------------------

@requires_ngspice
def test_inverting_amp_offset_is_vos_times_noise_gain(inv):
    r = _inv_wc(inv)
    assert r["ok"], r.get("errors")
    assert r["nominal"] == pytest.approx(-VIN * RF / RIN, rel=OPAMP_REL, abs=OP_ABS)
    c = _contrib(r)
    assert c["U1.vos"] == pytest.approx(VOS * NOISE_GAIN, rel=OPAMP_REL, abs=OP_ABS)
    # bias current into the inverting input flows through Rf; the + input is
    # grounded, so its own bias current does nothing
    assert c["U1.ib"] == pytest.approx(IB * RF, rel=OPAMP_REL, abs=OP_ABS)
    assert c["U1.ios"] == pytest.approx(IOS / 2 * RF, rel=OPAMP_REL, abs=OP_ABS)
    assert "U1.vos_drift" in r["error_terms_held"]
    span = VOS * NOISE_GAIN + IB * RF + IOS / 2 * RF
    # a corner minus the nominal: two readings of the ~1 V output, so two counts
    assert r["max"]["value"] - r["nominal"] == pytest.approx(span, abs=2 * OP_ABS)
    assert r["nominal"] - r["min"]["value"] == pytest.approx(span, abs=2 * OP_ABS)
    # three half swings, each up to half a count off
    assert r["budget"]["worst_case_sum"] == pytest.approx(span, abs=2 * OP_ABS)
    assert r["budget"]["rss"] == pytest.approx(
        math.hypot(VOS * NOISE_GAIN, IB * RF, IOS / 2 * RF), rel=OPAMP_REL, abs=OP_ABS)
    assert r["budget"]["contributors"][0]["ref"] == "U1.vos"
    # the injected sources are named in the result and the max corner
    assert {i["ref"] for i in r["injected"]} == {"VOS_U1", "IBP_U1", "IBN_U1"}
    assert r["max"]["values"]["VOS_U1"] == pytest.approx(VOS)


@requires_ngspice
def test_offset_drift_is_drift_times_delta_t_times_noise_gain(inv):
    r = _inv_wc(inv, temperature_c=85.0)
    assert r["ok"], r.get("errors")
    assert r["temperature"] == {"temperature_c": 85.0, "t_nominal_c": 25.0,
                                "delta_t_c": 60.0}
    assert _contrib(r)["U1.vos_drift"] == pytest.approx(
        VOS_DRIFT * 60 * NOISE_GAIN, rel=OPAMP_REL, abs=OP_ABS)


@requires_ngspice
def test_divider_reference_tempco_matches_the_closed_form(ref):
    sweep = et.over_temperature(
        st.worst_case, ref, temperatures_c=[-40, 25, 85],
        analysis={"kind": "op"}, measure={"probe": "OUT"},
        tolerances=HOLD_R, error_terms=REF_TERMS)
    assert sweep["ok"]
    by_t = {row["temperature_c"]: row["result"] for row in sweep["by_temperature"]}
    for t, dt in ((-40.0, 65), (85.0, 60)):
        c = _contrib(by_t[t])
        assert c["VREF.tempco"] == pytest.approx(DIV * REF_TC_PPM * 1e-6 * dt,
                                                 rel=OP_REL, abs=OP_ABS)
        assert c["VREF.tolerance"] == pytest.approx(DIV * REF_TOL_PCT / 100, rel=OP_REL, abs=OP_ABS)
        a = R_TC_PPM * 1e-6 * dt                     # R1 (top) tempco, ± a
        r1_half = VREF_V * R_BOT * (1 / (R_TOP * (1 - a) + R_BOT)
                                    - 1 / (R_TOP * (1 + a) + R_BOT)) / 2
        assert c["R1.tempco"] == pytest.approx(r1_half, rel=OP_REL, abs=OP_ABS)
    at_25 = by_t[25.0]
    assert set(_contrib(at_25)) == {"VREF.tolerance"}
    assert set(at_25["error_terms_held"]) == {"VREF.tempco", "R1.tempco"}
    # the nominal does not move (no systematic drift), the envelope widens
    for r in by_t.values():
        assert r["nominal"] == pytest.approx(DIV, rel=OP_REL)
    assert sweep["envelope"]["max"]["temperature_c"] == -40.0
    assert sweep["pass"] is None


@requires_ngspice
def test_a_reference_ic_error_is_a_series_source_on_its_output(tmp_path):
    p = tmp_path / "refic.cir"
    p.write_text("* reference IC\nVSUP VIN 0 5\nXU2 VIN REF 0 refic\n"
                 "R1 REF OUT 30k\nR2 OUT 0 10k\n"
                 ".subckt refic vin out gnd\nE1 out gnd vin gnd 0.5\n.ends\n.end\n")
    r = st.worst_case(p, analysis={"kind": "op"}, measure={"probe": "OUT"},
                      tolerances=HOLD_R, temperature_c=125,
                      error_terms={"U2": {"kind": "reference", "output": "REF",
                                          "nominal_v": 2.5, "tolerance_pct": 0.2,
                                          "tempco_ppm_per_c": 20}})
    assert r["ok"], r.get("errors")
    c = _contrib(r)
    assert c["U2.tolerance"] == pytest.approx(DIV * 0.002, rel=OP_REL, abs=OP_ABS)
    assert c["U2.tempco"] == pytest.approx(DIV * 20e-6 * 100, rel=OP_REL, abs=OP_ABS)


@requires_ngspice
def test_monte_carlo_varies_the_terms_and_stays_inside_the_worst_case(inv):
    wc = _inv_wc(inv, temperature_c=85.0)
    kw = {"analysis": {"kind": "op"}, "measure": {"probe": "VOUT"},
          "tolerances": HOLD_R, "error_terms": {"U1": U1}, "temperature_c": 85.0}
    mc = st.monte_carlo(inv, runs=80, seed=3, **kw)
    assert mc["ok"], mc.get("errors")
    assert wc["min"]["value"] <= min(mc["samples"])
    assert max(mc["samples"]) <= wc["max"]["value"]
    sens = {s["ref"]: s for s in mc["sensitivity"]}
    assert mc["sensitivity"][0]["ref"] == "U1.vos"
    # the least-squares slope of an offset term is in output volts per input
    # volt — the noise gain (other terms are independent noise around it)
    assert sens["U1.vos"]["slope_per_unit"] == pytest.approx(NOISE_GAIN, rel=0.05)
    assert mc["sensitivity_r_squared_sum"] > 0.9       # linear, additive
    assert st.monte_carlo(inv, runs=80, seed=3, **kw)["samples"] == mc["samples"]


@requires_ngspice
def test_passive_only_calls_are_unchanged_by_the_refactor(tmp_path):
    p = tmp_path / "div.cir"
    p.write_text("* divider\nR1 VIN VOUT 30k\nR2 VOUT 0 10k\n.end\n")
    r = st.worst_case(p, analysis={"kind": "op"}, measure={"probe": "VOUT"},
                      sources=[{"ref": "V1", "net_pos": "VIN", "net_neg": "0",
                                "dc_v": 1.0}],
                      tolerances={"R1": 1.0, "R2": 5.0})
    assert r["ok"] and r["error_terms"] == {} and r["injected"] == []
    hi = R_BOT * 1.05 / (R_BOT * 1.05 + R_TOP * 0.99)
    assert r["max"]["value"] == pytest.approx(hi, rel=OP_REL, abs=OP_ABS)
    assert r["max"]["values"] == {"R1": pytest.approx(R_TOP * 0.99),
                                  "R2": pytest.approx(R_BOT * 1.05)}


@requires_ngspice
def test_the_registered_tools_take_error_terms_and_a_temperature_list(inv, tmp_path):
    import kicad_mcp.server as server
    side = tmp_path / "terms.json"
    side.write_text(json.dumps({"U1": U1}))
    args = {"source": str(inv), "analysis": {"kind": "op"},
            "measure": {"probe": "VOUT"}, "tolerances": HOLD_R,
            "error_terms": str(side), "temperatures_c": [25, 85]}

    def call(name, a):
        return asyncio.run(server.mcp._tool_manager.call_tool(name, a))

    w = call("spice_worst_case", args)
    assert w["ok"] and [r["temperature_c"] for r in w["by_temperature"]] == [25.0, 85.0]
    hot = w["by_temperature"][1]["result"]
    assert _contrib(hot)["U1.vos_drift"] == pytest.approx(
        VOS_DRIFT * 60 * NOISE_GAIN, rel=OPAMP_REL, abs=OP_ABS)
    m = call("spice_monte_carlo", {**args, "runs": 20, "temperatures_c": [85]})
    assert m["ok"] and m["envelope"]["max"]["value"] <= hot["max"]["value"]
    json.dumps(w), json.dumps(m)


def test_the_limitation_text_names_what_is_still_not_varied():
    text = (REPO / "LIMITATIONS.md").read_text()
    start = text.index("**Tolerance analysis (`spice_monte_carlo`")
    entry = text[start:text.index("\n- **", start)]
    assert "#467" in entry
    for word in ("ageing", "bias-current drift", "CMRR"):
        assert word in entry, word
    assert "op-amp offsets, temperature and ageing do not" not in entry
