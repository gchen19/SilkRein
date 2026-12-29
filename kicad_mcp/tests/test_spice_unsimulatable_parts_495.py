"""#495 — a part with no SPICE model either leaves the deck by itself, or the
failed run names it.

KiCad writes a symbol with no SPICE model as ``<REF> __<REF>``; ngspice stops
on that line and reports it on stderr only. Before this, ``spice_simulate``
returned ``returncode 1`` with an empty ``errors`` on any board with a pin
header, and ``spice_worst_case`` said only "nominal run failed".
"""
from __future__ import annotations

import shutil

import pytest
from silkrein.analysis import spice_netlist_parts as snp

from kicad_mcp import simulation
from kicad_mcp import spice_tolerance as st
from kicad_mcp.authoring import build_project

requires_ngspice = pytest.mark.skipif(
    not simulation.SpiceBackend().available()["available"],
    reason="ngspice not on PATH")
requires_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

R = "Resistor_SMD:R_0603_1608Metric"
HDR2 = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"


# --- the netlist pass, no simulator -------------------------------------------

DECK = """.title KiCad schematic
J1 __J1
R1 VIN VOUT 10k
TP1 __TP1
U1 __U1
H1 __H1
R2 VOUT GND 10k
.end
"""


def test_roles_from_library_and_reference():
    assert snp.sim_role("J1", "Connector_Generic", "Conn_01x03") == "connector"
    assert snp.sim_role("TP1", "Connector", "TestPoint") == "test_point"
    assert snp.sim_role("H1", "Mechanical", "MountingHole_Pad") == "mounting_hole"
    assert snp.sim_role("FID1", "Mechanical", "Fiducial") == "fiducial"
    assert snp.sim_role("J3", "myproj", "USB_C_Receptacle") == "connector"
    assert snp.sim_role("J1", "Device", "Q_NJFET_DGS") is None   # a JFET
    assert snp.sim_role("U1", "Amplifier_Operational", "LM358") is None
    assert snp.sim_role("U1") is None
    assert snp.sim_role("P2") == "connector"


def test_excludes_only_no_role_placeholders():
    libs = {"J1": ("Connector", "Conn_01x02_Pin"), "TP1": ("Connector", "TestPoint"),
            "U1": ("Amplifier_Operational", "LM358")}
    text, excluded = snp.exclude_unsimulatable(DECK, libs)
    assert [(e["ref"], e["role"]) for e in excluded] == [
        ("H1", "mounting_hole"), ("J1", "connector"), ("TP1", "test_point")]
    assert excluded[1]["lib_id"] == "Connector:Conn_01x02_Pin"
    assert excluded[0]["lib_id"] is None            # decided by the reference
    assert "U1 __U1" in text.splitlines()           # an IC stays, and fails loud
    assert snp.placeholder_refs(text) == ["U1"]
    assert "R1 VIN VOUT 10k" in text and "R2 VOUT GND 10k" in text


@pytest.mark.parametrize("order", [("J1", "J2", "J10"), ("J2", "J1", "J10"), ("J10", "J2", "J1")])
def test_the_list_does_not_follow_the_order_of_the_deck(order):
    """#977 — kicad-cli lists the parts by where they are on the sheet, so the same
    two connectors came out as J2, J1 once the sheet was drawn differently."""
    deck = ".title t\n" + "".join(f"{r} __{r}\n" for r in order) + "R1 a 0 1k\n.end\n"
    text, excluded = snp.exclude_unsimulatable(deck)
    assert [e["ref"] for e in excluded] == ["J1", "J2", "J10"]
    assert [e["line"] for e in excluded] == ["J1 __J1", "J2 __J2", "J10 __J10"]
    assert snp.placeholder_refs(text) == [] and "R1 a 0 1k" in text


def test_a_failure_is_never_an_empty_error_list():
    errs = snp.diagnose_failure("R1 a 0 1k\n", "", "something odd\n", 1,
                                simulation._scan_log_errors)
    assert len(errs) == 1 and "code 1" in errs[0] and "something odd" in errs[0]


def test_a_refused_line_is_named_by_its_part():
    deck = ".title t\nU1 __U1\nR1 a 0 1k\n.end\n"
    stderr = ("Error on line 2 or its substitute:\n  u1 __u1\n"
              "Unable to find definition of model \n")
    errs = snp.diagnose_failure(deck, "", stderr, 1, simulation._scan_log_errors)
    assert errs[0].startswith("U1: no SPICE model")
    assert "Sim.Enable" in errs[0]
    assert "U1: ngspice refused deck line 2 'U1 __U1': Unable to find definition" in errs[1]


# --- a built project, through kicad-cli and ngspice ---------------------------

def _part(ref, symbol, value, footprint, y):
    return {"ref": ref, "symbol": symbol, "value": value,
            "footprint": footprint, "at_mm": [100, y]}


@pytest.fixture(scope="module")
def divider_with_headers(tmp_path_factory):
    spec = {"parts": [
        _part("R1", "Device:R", "10k", R, 50),
        _part("R2", "Device:R", "10k", R, 60),
        _part("J1", "Connector:Conn_01x02_Pin", "IN", HDR2, 70),
        _part("J2", "Connector:Conn_01x02_Pin", "OUT", HDR2, 80)],
        "nets": [{"name": "VIN", "nodes": [["R1", "1"], ["J1", "1"]]},
                 {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"], ["J2", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"], ["J1", "2"], ["J2", "2"]]}]}
    out = tmp_path_factory.mktemp("div495")
    return build_project(spec, out, project_name="div495")["files"]["sch"]


VIN = [{"ref": "V1", "net_pos": "VIN", "dc_v": 10.0}]


@requires_kicad
@requires_ngspice
def test_connectors_simulate_without_sim_enable(divider_with_headers, tmp_path):
    r = simulation.simulate(divider_with_headers, {"kind": "op"}, sources=VIN,
                            probes=["VOUT"], out_dir=tmp_path)
    assert r["ok"], r
    assert r["data"]["vout"] == pytest.approx(5.0, rel=1e-5)
    assert [(e["ref"], e["role"], e["lib_id"]) for e in r["excluded_from_sim"]] == [
        ("J1", "connector", "Connector:Conn_01x02_Pin"),
        ("J2", "connector", "Connector:Conn_01x02_Pin")]
    assert "excluded_from_sim" not in r["values"]


@requires_kicad
@requires_ngspice
def test_worst_case_runs_its_nominal_and_lists_the_exclusions(divider_with_headers, tmp_path):
    w = st.worst_case(divider_with_headers, analysis={"kind": "op"},
                      measure={"probe": "VOUT"}, sources=VIN,
                      tolerances={"R1": 1, "R2": 1}, out_dir=tmp_path)
    assert w["ok"], w
    assert w["nominal"] == pytest.approx(5.0, rel=1e-5)
    assert {e["ref"] for e in w["excluded_from_sim"]} == {"J1", "J2"}


@requires_kicad
@requires_ngspice
def test_an_ic_with_no_model_is_named(tmp_path):
    spec = {"parts": [
        _part("R1", "Device:R", "10k", R, 50),
        _part("U1", "Amplifier_Operational:LM358", "LM358",
              "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", 70)],
        "nets": [{"name": "VIN", "nodes": [["R1", "1"], ["U1", "3"]]},
                 {"name": "VOUT", "nodes": [["R1", "2"], ["U1", "1"], ["U1", "2"]]},
                 {"name": "VCC", "nodes": [["U1", "8"]]},
                 {"name": "GND", "nodes": [["U1", "4"]]}]}
    sch = build_project(spec, tmp_path / "p", project_name="ic495",
                        strict_net_merge=False)["files"]["sch"]
    r = simulation.simulate(sch, {"kind": "op"}, sources=VIN, probes=["VOUT"],
                            out_dir=tmp_path / "sim")
    assert not r["ok"]
    assert r["errors"], r
    assert r["errors"][0].startswith("U1: no SPICE model"), r["errors"]
    assert any("Unable to find definition of model" in ln for ln in r["log_tail"])
    assert r["excluded_from_sim"] == []
