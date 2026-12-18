"""Layer-2 motif audit (``sch_gd/motif_audit.py``): each finding class on the
netlist shape that produced it in #191 / #197 / #198, plus the controls that
must stay clean. No build: the audit reads a netlist, the symbol catalog and an
engagement list, so each case states the engagement it audits."""
from __future__ import annotations

import pytest
from silkroute.parts.authoring.pcb.spec_parse import parse_spec
from silkroute.schematic.authoring.sch_gd._util import _catalog_for
from silkroute.schematic.authoring.sch_gd.motif_audit import (
    audit_layer2,
    looks_like_opamp,
)

OPA = "Amplifier_Operational:OPA197xD"     # 2 = -IN, 3 = +IN, 6 = OUT, 7 = V+, 4 = V-


def _part(ref, value, symbol, **kw):
    fp = "SOIC-8" if ref.startswith("U") else "0603"
    return {"ref": ref, "value": value, "symbol": symbol, "footprint": fp, **kw}


def _r(ref, v="10k"):
    return _part(ref, v, "Device:R")


def _c(ref, v="1n"):
    return _part(ref, v, "Device:C")


def _audit(parts, nets, engaged):
    try:
        circuit = parse_spec({"parts": parts,
                              "nets": [{"name": n, "nodes": v} for n, v in nets.items()]})
        catalog = _catalog_for(circuit, {})
        catalog.ensure(OPA)
    except Exception as exc:  # pragma: no cover — no KiCad symbol library here
        pytest.skip(f"KiCad symbol library unavailable: {exc}")
    return audit_layer2(circuit, catalog, engaged)


def _kinds(audit):
    return sorted({f["kind"] for f in audit["findings"]})


def _eng(template, anchor, owns, nets=()):
    return {"template": template, "anchor_ref": anchor,
            "owns_refs": sorted(owns), "owns_nets": sorted(nets)}


# --- one SK low-pass stage (filter_synth_emit's wiring) ----------------------

def _sk_lp(symbol=OPA, out_pad="6", vp="7", vn="4", inm="2", inp="3", **u_kw):
    parts = [_part("U1", "OPAMP", symbol, **u_kw), _r("R1"), _r("R2"),
             _c("C1"), _c("C2")]
    nets = {"IN": [["R1", "1"]], "A1": [["R1", "2"], ["R2", "1"], ["C1", "1"]],
            "B1": [["R2", "2"], ["C2", "1"], ["U1", inp]],
            "OUT": [["C1", "2"], ["U1", inm], ["U1", out_pad]],
            "GND": [["C2", "2"]], "VCC": [["U1", vp]], "VEE": [["U1", vn]]}
    return parts, nets


def test_sallen_key_fully_owned_is_clean():
    parts, nets = _sk_lp()
    a = _audit(parts, nets, [_eng("opamp_sallen_key", "U1",
                                  ["U1", "R1", "R2", "C1", "C2"], ["A1", "B1", "OUT"])])
    assert a["ok"] and a["findings"] == []
    (stage,) = a["opamp_stages"]
    assert stage["members"] == ["C1", "C2", "R1", "R2"]
    assert stage["feedback"] == ["C1", "R2"]


def test_connector_opamp_is_opaque_and_rc_lowpass_on_it_is_foreign():
    """#191: the synthesizer's Conn_01x08 op-amp, read by rc_lowpass."""
    parts, nets = _sk_lp(symbol="Connector_Generic:Conn_01x08", out_pad="1",
                         vp="8", vn="4", inm="2", inp="3",
                         spice={"pins": "3=in+ 2=in- 8=vcc 4=vee 1=out"})
    a = _audit(parts, nets, [_eng("rc_lowpass", "U1", ["R2", "C2"], ["B1"])])
    assert not a["ok"]
    assert _kinds(a) == ["foreign_motif_on_opamp", "opamp_symbol_opaque"]


def test_stage_drawn_by_rc_lowpass_is_unposed():
    parts, nets = _sk_lp()
    a = _audit(parts, nets, [_eng("rc_lowpass", "R2", ["R2", "C2"], ["B1"])])
    assert "opamp_unposed" in _kinds(a)
    assert "foreign_motif_on_opamp" in _kinds(a)


def test_follower_output_load_is_not_a_stage_member():
    """A follower's -IN is its OUT net: the next stage's input R on it belongs
    to that stage, not this one."""
    parts, nets = _sk_lp()
    parts.append(_r("R9"))
    nets["OUT"].append(["R9", "1"])
    nets["NEXT"] = [["R9", "2"]]
    a = _audit(parts, nets, [_eng("opamp_sallen_key", "U1",
                                  ["U1", "R1", "R2", "C1", "C2"], ["A1", "B1", "OUT"])])
    assert a["ok"], a["findings"]


# --- MFB low-pass: the integrator subset-match (#198) ------------------------

def _mfb_lp():
    parts = [_part("U1", "OPAMP", OPA), _r("R1"), _r("R2"), _r("R3"), _c("C1"), _c("C2")]
    nets = {"IN": [["R1", "1"]],
            "A1": [["R1", "2"], ["R2", "1"], ["R3", "1"], ["C1", "1"]],
            "V1": [["R3", "2"], ["C2", "1"], ["U1", "2"]],
            "OUT": [["R2", "2"], ["C2", "2"], ["U1", "6"]],
            "GND": [["C1", "2"], ["U1", "3"]], "VCC": [["U1", "7"]], "VEE": [["U1", "4"]]}
    return parts, nets


def test_mfb_stage_network_does_not_close_through_ground():
    parts, nets = _mfb_lp()
    a = _audit(parts, nets, [_eng("opamp_mfb", "U1", ["U1", "R1", "R2", "R3", "C1", "C2"],
                                  ["A1", "V1", "OUT"])])
    assert a["ok"], a["findings"]
    (stage,) = a["opamp_stages"]
    assert stage["members"] == ["C1", "C2", "R1", "R2", "R3"]
    assert stage["feedback"] == ["C2", "R2", "R3"]


def test_integrator_on_an_mfb_stage_is_incomplete():
    parts, nets = _mfb_lp()
    a = _audit(parts, nets, [_eng("opamp_integrator", "U1", ["U1", "R3", "C2"], ["V1"])])
    (f,) = [f for f in a["findings"] if f["kind"] == "opamp_network_incomplete"]
    assert f["missing"] == ["C1", "R1", "R2"]
    assert not a["ok"]


def test_decoupler_taking_the_mfb_node_cap_is_an_error():
    parts, nets = _mfb_lp()
    a = _audit(parts, nets, [
        _eng("opamp_mfb", "U1", ["U1", "R1", "R2", "R3", "C2"], ["A1", "V1", "OUT"]),
        _eng("decoupler", "C1", ["C1"])])
    f = [f for f in a["findings"] if f["kind"] == "decoupler_on_signal_cap"]
    assert f and f[0]["severity"] == "error" and not f[0]["pin_local"]


# --- 555: the TIMING net left to labels (#197) -------------------------------

def _ne555():
    parts = [_part("U1", "NE555", "Timer:NE555P"), _r("R1"), _r("R2"), _c("C1"),
             _c("C2"), _c("C3", "100n")]
    nets = {"VCC": [["U1", "8"], ["U1", "4"], ["R1", "1"], ["C3", "1"]],
            "GND": [["U1", "1"], ["C1", "2"], ["C2", "2"], ["C3", "2"]],
            "DISCH": [["U1", "7"], ["R1", "2"], ["R2", "1"]],
            "TIMING": [["U1", "6"], ["U1", "2"], ["R2", "2"], ["C1", "1"]],
            "CV": [["U1", "5"], ["C2", "1"]], "OUT": [["U1", "3"]]}
    return parts, nets


def test_timer_555_leaving_timing_unwired_is_flagged():
    parts, nets = _ne555()
    a = _audit(parts, nets, [_eng("timer_555", "U1", ["R1", "R2", "C1"], ["DISCH"]),
                             _eng("decoupler", "C3", ["C3"])])
    (f,) = [f for f in a["findings"] if f["kind"] == "unclaimed_internal_net"]
    assert f["subject"] == "TIMING"
    fixed = _audit(parts, nets, [_eng("timer_555", "U1", ["R1", "R2", "C1"],
                                      ["DISCH", "TIMING"])])
    assert "unclaimed_internal_net" not in _kinds(fixed)


def test_decoupler_on_the_cv_cap_is_only_a_warning():
    parts, nets = _ne555()
    a = _audit(parts, nets, [_eng("decoupler", "C2", ["C2"]),
                             _eng("decoupler", "C3", ["C3"])])
    (f,) = [f for f in a["findings"] if f["kind"] == "decoupler_on_signal_cap"]
    assert f["subject"] == "C2" and f["severity"] == "warning" and f["pin_local"]
    assert a["ok"]


# --- engagement-report bookkeeping -------------------------------------------

def test_empty_engagement_and_contested_ref():
    parts, nets = _sk_lp()
    a = _audit(parts, nets, [
        _eng("opamp_sallen_key", "U1", ["U1", "R1", "R2", "C1", "C2"], ["A1", "B1", "OUT"]),
        _eng("rc_lowpass", "R1", []),
        _eng("user_pose", "U1", ["C2"])])
    kinds = _kinds(a)
    assert "empty_engagement" in kinds and "contested_ref" in kinds


@pytest.mark.parametrize("part, why", [
    ({"ref": "U1", "value": "OPAMP"}, "value"),
    ({"ref": "U1", "value": "TL072"}, "value"),
    ({"ref": "U1", "value": "X", "spice": {"pins": "3=in+ 2=in- 1=out"}}, "spice"),
    ({"ref": "U1", "value": "X", "purpose": "Op-amp buffer for the ADC"}, "purpose"),
])
def test_looks_like_opamp(part, why):
    class P:
        pass
    p = P()
    p.__dict__.update({"spice": None, "purpose": None, **part})
    assert why in looks_like_opamp(p)


def test_looks_like_opamp_ignores_other_ics():
    class P:
        value, spice, purpose = "NE555", None, "astable timer"
    assert looks_like_opamp(P()) is None


def test_a_motif_owning_the_opamp_poses_it_even_when_anchored_elsewhere():
    """instrumentation_amp is anchored on U1 and owns U2's stage too."""
    parts, nets = _sk_lp()
    a = _audit(parts, nets, [_eng("instrumentation_amp", "U9",
                                  ["U1", "R1", "R2", "C1", "C2"], ["A1", "B1", "OUT"])])
    assert "opamp_unposed" not in _kinds(a)


def test_recognizer_only_motif_is_not_an_empty_engagement():
    parts, nets = _sk_lp()
    a = _audit(parts, nets, [
        _eng("opamp_sallen_key", "U1", ["U1", "R1", "R2", "C1", "C2"], ["A1", "B1", "OUT"]),
        _eng("i2c_pullup_pair", "U1", [])])
    assert "empty_engagement" not in _kinds(a)


def test_supply_named_net_is_a_rail_without_an_opamp_pin_on_it():
    """A V+ bypass cap is a bypass cap even when the op-amp symbol is opaque."""
    parts, nets = _ne555()
    nets["V+"] = nets.pop("VCC")
    a = _audit(parts, nets, [_eng("decoupler", "C3", ["C3"])])
    assert "decoupler_on_signal_cap" not in _kinds(a)
