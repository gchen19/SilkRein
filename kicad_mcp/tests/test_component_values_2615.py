"""SR-2615 — a value written ``1M`` is ONE megohm, on the drawing and in ngspice.

The schematic convention is authoritative (owner decision): ``M`` is mega,
``m`` is milli. ngspice is case-insensitive and reads a bare ``M`` as milli,
so the same token meant two things nine orders of magnitude apart.

What was measured on main before this change (ngspice 42, KiCad 10.0.0):

* ``spice_sweep_parameter`` with ``values=["1M"]`` on a 1M/10k divider returned
  0.9999999 V where the closed form is 0.0099 V; ``"4k7"`` was simulated as
  4 kΩ, ``"4R7"`` as 4 Ω;
* a ``.cir`` carrying ``R1 … 1M`` was simulated with 1 mΩ;
* a SCHEMATIC resistor ``1M`` was already right — kicad-cli's SPICE export
  writes ``1Meg`` — but a schematic capacitor ``1F`` was exported verbatim and
  simulated as one FEMTO-farad (0 dB at 1 Hz behind 1 kΩ; the closed form is
  -76 dB).

Every simulation below is compared with a closed form, not with a recorded
number.
"""
from __future__ import annotations

import asyncio
import math
import re
from pathlib import Path

import pytest

from kicad_mcp import component_values as cv
from kicad_mcp import simulation
from kicad_mcp import spice_tolerance as st
from kicad_mcp.analysis.ac_pdn import parse_capacitance
from kicad_mcp.analysis.derating import parse_component_value
from kicad_mcp.authoring import build_project
from kicad_mcp.simulation import SpiceBackend

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")

# ngspice's `print` carries 7 significant digits.
REL = 1e-5
V1 = [{"ref": "V1", "net_pos": "VIN", "net_neg": "0", "dc_v": 1.0}]

# (as drawn, SI value, SPICE spelling). The first two rows are the issue.
READ = [
    ("1M", 1e6, "1Meg"), ("1m", 1e-3, "1m"),
    ("1Meg", 1e6, "1Meg"), ("1meg", 1e6, "1Meg"), ("1MEG", 1e6, "1Meg"),
    ("10K", 1e4, "10k"), ("10k", 1e4, "10k"),
    ("4k7", 4700.0, "4.7k"), ("4R7", 4.7, "4.7"), ("0R", 0.0, "0"),
    ("2M2", 2.2e6, "2.2Meg"), ("0R1", 0.1, "0.1"), ("4n7", 4.7e-9, "4.7n"),
    ("100n", 100e-9, "100n"), ("1u", 1e-6, "1u"), ("1µ", 1e-6, "1u"),
    ("1μ", 1e-6, "1u"), ("2.2uF", 2.2e-6, "2.2u"), ("10 uH", 10e-6, "10u"),
    ("100N", 100e-9, "100n"), ("10U", 10e-6, "10u"),
    ("1MΩ", 1e6, "1Meg"), ("1mΩ", 1e-3, "1m"), ("10kOhm", 1e4, "10k"),
    ("1F", 1.0, "1"), ("1f", 1e-15, "1f"), ("1fF", 1e-15, "1f"),
    ("1mF", 1e-3, "1m"), ("1H", 1.0, "1"), ("100R", 100.0, "100"),
    ("470", 470.0, "470"), (".5", 0.5, ".5"), ("1e3", 1e3, "1e3"),
    ("2.2E-6", 2.2e-6, "2.2E-6"), ("1G", 1e9, "1G"), ("1T", 1e12, "1T"),
]
UNREAD = ["", "DNP", "LMR33630", "{rval}", "Dgen", "4.7u/16V", "100n 50V",
          "1MF", "1MFD", "2N7002", "1N4148", "+3V3", "3V3", "10k5x", "1 megs"]


# --- the parser ------------------------------------------------------------------

@pytest.mark.parametrize("text,value,spice", READ)
def test_a_value_is_read_by_the_schematic_convention(text, value, spice):
    got = cv.parse(text)
    assert got is not None, text
    assert got.value == pytest.approx(value, rel=1e-12, abs=0.0)
    assert got.spice == spice
    assert cv.parse_value(text) == got.value


def test_m_and_M_are_nine_orders_apart():
    """The whole issue in one line. Neither is a default for the other."""
    assert cv.parse_value("1M") / cv.parse_value("1m") == pytest.approx(1e9)


@pytest.mark.parametrize("text", UNREAD)
def test_what_cannot_be_read_is_none_never_a_guess(text):
    assert cv.parse(text) is None
    assert cv.parse_value(text) is None
    assert cv.spice_token(text) == (text, None)        # passed verbatim, flagged


def test_a_respelled_value_reads_back_as_itself():
    for text, value, spice in READ:
        again = cv.parse(spice)
        assert again is not None and again.spice == spice, text
        assert again.value == pytest.approx(value, rel=1e-12, abs=0.0)


def test_every_value_parser_in_the_repo_agrees_on_M_and_m():
    """derating and the PDN capacitance reader are the shared parser now."""
    assert parse_component_value("1M") == 1e6
    assert parse_component_value("1m") == 1e-3
    # main read "1meg" as 1e-3: the regex took "m" and called "eg" a unit
    assert parse_component_value("1meg") == 1e6
    assert parse_component_value("LMR33630") is None
    assert st.parse_value is cv.parse_value
    assert parse_capacitance("1mF") == pytest.approx(1e-3)
    assert parse_capacitance("4u7") == pytest.approx(4.7e-6)
    assert parse_capacitance("100nF") == pytest.approx(100e-9)
    # main lower-cased first and returned 1 mF / 2.2 mF for these
    assert parse_capacitance("1M") is None
    assert parse_capacitance("2M2") is None
    assert parse_capacitance("10k") is None


def test_a_sample_rate_is_not_upper_cased_into_mega():
    from kicad_mcp.footprints.triage_attributes import _parse_attribute
    assert _parse_attribute("1M", "sample_rate").value == 1e6
    assert _parse_attribute("200k", "sample_rate").value == 2e5
    assert _parse_attribute("2.4MSPS", "sample_rate").value == 2.4e6
    assert _parse_attribute("1m", "sample_rate") is None       # was 1e6 on main


# --- the netlist pass ------------------------------------------------------------

NETLIST = (
    "* t\n"
    "R1 VIN FB 1M\n"
    "  R2 FB 0 4k7 tc1=0.001\n"
    "C1 FB 0 1F\n"
    "C2 FB 0 4.7u/16V\n"
    "C3 FB 0 100nF\n"
    "R3 FB 0 {rpar}\n"
    "V9 a 0 DC 1M\n"
    "I1 a 0 1A\n"
    ".subckt blk p q\nR77 p q 1M\n.ends\n"
    ".control\nlet r = 1M\n.endc\n"
    ".end\n")


def test_top_level_values_are_respelled_and_everything_else_is_untouched():
    text, rep = cv.normalize_netlist_values(NETLIST)
    lines = text.splitlines()
    assert "R1 VIN FB 1Meg" in lines
    assert "  R2 FB 0 4.7k tc1=0.001" in lines              # indent + trailing kept
    assert "C1 FB 0 1" in lines                             # a farad, not a femto
    assert "C3 FB 0 100n" in lines
    assert "I1 a 0 1" in lines                              # "1A" is atto to ngspice
    # not values, or not ours to rewrite
    assert "C2 FB 0 4.7u/16V" in lines and "R3 FB 0 {rpar}" in lines
    assert "V9 a 0 DC 1M" in lines
    assert "R77 p q 1M" in lines and "let r = 1M" in lines
    assert text.endswith(".end\n") and len(lines) == len(NETLIST.splitlines())

    changed = {n["ref"]: n for n in rep["normalized"]}
    assert set(changed) == {"R1", "R2", "C1", "I1"}
    assert changed["R1"] == {"ref": "R1", "from": "1M", "to": "1Meg", "value": 1e6,
                             "ngspice_alone": 1e-3, "by": "kicad_mcp"}
    assert changed["R2"]["ngspice_alone"] == 4000.0 and changed["R2"]["value"] == 4700.0
    assert changed["C1"]["ngspice_alone"] == 1e-15 and changed["C1"]["value"] == 1.0
    assert rep["respelled"] == 1                            # 100nF → 100n, same circuit
    assert rep["unparsed"] == [{"ref": "C2", "value": "4.7u/16V"},
                               {"ref": "R3", "value": "{rpar}"}]
    assert rep["schematic_values_checked"] is False
    assert len(cv.report_warnings(rep)) == 4


def test_the_pass_is_idempotent():
    once, _ = cv.normalize_netlist_values(NETLIST)
    twice, rep = cv.normalize_netlist_values(once)
    assert twice == once and rep["normalized"] == [] and rep["respelled"] == 0


def test_the_drawing_is_named_even_where_kicad_cli_had_respelled_it():
    text, rep = cv.normalize_netlist_values(
        "R1 a b 1Meg\nR2 b 0 10k\nC1 b 0 1F\nR3 b 0 4.7k\nR4 b 0 22k\nC2 b 0 1Meg\n",
        schematic_values={"R1": "1M", "R2": "10k", "C1": "1F", "R3": "10k",
                          "R4": "LMR33630", "C2": "1MF"})
    by = {n["ref"]: (n["from"], n["to"], n["by"]) for n in rep["normalized"]}
    assert by == {"R1": ("1M", "1Meg", "kicad-cli"),         # KiCad wrote Meg
                  "C1": ("1F", "1", "kicad_mcp")}            # KiCad wrote "1F"
    assert "C1 b 0 1\n" in text
    # the netlist disagrees with the drawing: said, never papered over
    assert rep["mismatched"] == [{"ref": "R3", "schematic": "10k", "netlist": "4.7k"}]
    assert rep["unparsed"] == [{"ref": "R4", "value": "LMR33630", "netlist": "22k"},
                               {"ref": "C2", "value": "1MF", "netlist": "1Meg"}]
    assert rep["schematic_values_checked"] is True
    notes = cv.report_warnings(rep)
    assert len(notes) == 2 and "R3" in notes[1] and "C1" in notes[0]


# --- against the real simulator ---------------------------------------------------

def _ngspice_ohms(tmp_path: Path, token: str) -> float:
    """What ngspice itself makes of ``token`` as a resistance — a raw deck,
    past every layer of ours."""
    cir = tmp_path / "raw.cir"
    cir.write_text(f"* raw\nV1 a 0 1\nR1 a 0 {token}\n.control\nop\n"
                   "print 1/(-i(v1))\nquit\n.endc\n.end\n")
    out = SpiceBackend().run(cir)["stdout"]
    m = re.search(r"^1/\(-i\(v1\)\)\s*=\s*(\S+)", out, re.MULTILINE)
    assert m, out
    return float(m.group(1))


@requires_ngspice
@pytest.mark.parametrize("token", [
    "1M", "1m", "1Meg", "1MEG", "4k7", "4R7", "2M2", "1F", "1f", "10U",
    "10kOhm", "1µ", "1e3", "10mil", "1MF", "100R", "3A", "1Mohm", ".5"])
def test_ngspice_reading_is_what_ngspice_does(tmp_path, token):
    """``ngspice_reading`` decides which respellings a result reports as
    having changed the circuit. It is a claim about the simulator — hold it
    to the simulator."""
    assert cv.ngspice_reading(token) == pytest.approx(
        _ngspice_ohms(tmp_path, token), rel=REL)


@requires_ngspice
@pytest.mark.parametrize("text,value,spice", [r for r in READ if r[1] != 0.0])
def test_ngspice_reads_the_respelling_as_the_schematic_value(tmp_path, text, value, spice):
    assert _ngspice_ohms(tmp_path, spice) == pytest.approx(value, rel=REL)


@requires_ngspice
def test_a_cir_resistor_written_1M_is_a_megohm_and_the_result_says_so(tmp_path):
    cir = tmp_path / "div.cir"
    cir.write_text("* divider\nR1 VIN FB 1M\nR2 FB 0 10k\n.end\n")
    r = simulation.simulate(cir, {"kind": "op"}, sources=V1)
    assert r["ok"], r
    assert r["data"]["fb"] == pytest.approx(10e3 / (1e6 + 10e3), rel=REL)   # not 0.99999
    assert r["values"]["normalized"] == [
        {"ref": "R1", "from": "1M", "to": "1Meg", "value": 1e6,
         "ngspice_alone": 1e-3, "by": "kicad_mcp"}]
    assert len(r["warnings"]) == 1 and "'1M'" in r["warnings"][0]
    assert "R1 VIN FB 1Meg" in Path(r["artifacts"]["cir"]).read_text()


@requires_ngspice
def test_a_clean_netlist_carries_an_empty_report_and_no_warning(tmp_path):
    cir = tmp_path / "div.cir"
    cir.write_text("* divider\nR1 VIN FB 30k\nR2 FB 0 10k\n.end\n")
    r = simulation.simulate(cir, {"kind": "op"}, sources=V1)
    assert r["ok"] and r["data"]["fb"] == pytest.approx(0.25, rel=REL)
    assert r["values"]["normalized"] == [] and r["values"]["unparsed"] == []
    assert "warnings" not in r


@requires_ngspice
def test_a_failed_run_still_carries_the_value_report(tmp_path):
    cir = tmp_path / "bad.cir"
    cir.write_text("* bad\nR1 VIN FB 1M\nR2 FB 0 4.7u/16V\n.end\n")
    r = simulation.simulate(cir, {"kind": "op"}, sources=V1)
    assert r["ok"] is False
    assert r["values"]["unparsed"] == [{"ref": "R2", "value": "4.7u/16V"}]


@requires_ngspice
def test_swept_values_follow_the_same_rule(tmp_path):
    """Sweep values are tool arguments in the schematic convention. On main
    "1M" gave 0.9999999 V here, "4k7" was simulated as 4 k."""
    cir = tmp_path / "div.cir"
    cir.write_text("* divider\nR1 VIN FB 100k\nR2 FB 0 10k\n.end\n")
    values = ["1M", "1Meg", 1e6, "1000k", "4k7", "4R7", "1m"]
    ohms = [1e6, 1e6, 1e6, 1e6, 4700.0, 4.7, 1e-3]
    s = simulation.sweep_parameter(
        cir, analysis={"kind": "op"}, sources=V1,
        parameter={"kind": "component", "ref": "R1", "values": values})
    assert s["ok"], s["failures"]
    for point, r1 in zip(s["points"], ohms, strict=True):
        assert point["result"]["data"]["fb"] == pytest.approx(
            10e3 / (r1 + 10e3), rel=REL), point["value"]
    assert [p["netlist_value"] for p in s["points"]] == [
        "1Meg", "1Meg", "1000000.0", "1000k", "4.7k", "4.7", "1m"]
    said = {(n["from"], n["to"]) for n in s["values"]["normalized"] if n.get("sweep")}
    assert said == {("1M", "1Meg"), ("4k7", "4.7k"), ("4R7", "4.7")}
    assert len(s["warnings"]) == 3


@requires_ngspice
def test_an_unreadable_swept_value_is_reported_not_defaulted(tmp_path):
    cir = tmp_path / "div.cir"
    cir.write_text("* divider\nR1 VIN FB 100k\nR2 FB 0 10k\n.end\n")
    s = simulation.sweep_parameter(
        cir, analysis={"kind": "op"}, sources=V1,
        parameter={"kind": "component", "ref": "R1", "values": ["10k", "ten-k"]})
    assert s["values"]["unparsed"] == [{"ref": "R1", "value": "ten-k", "sweep": True}]
    assert [p["value"] for p in s["points"]] == ["10k"]
    assert s["ok"] is False and s["failures"][0]["value"] == "ten-k"


def test_the_sweep_mutator_writes_unambiguous_spice():
    base = "* t\nR1 a b 1k\nV1 a 0 5\n"
    assert (simulation._rewrite_component_value(base, "R1", "1M")
            == "* t\nR1 a b 1Meg\nV1 a 0 5\n")
    assert simulation._rewrite_component_value(base, "r1", "2M2").startswith("* t\nR1 a b 2.2Meg")
    assert simulation._rewrite_component_value(base, "R1", 1e6).startswith("* t\nR1 a b 1000000.0")
    assert simulation._rewrite_component_value(base, "R1", "{rx}").startswith("* t\nR1 a b {rx}")


@requires_ngspice
def test_tolerance_analysis_is_centred_on_the_megohm(tmp_path):
    """SR-2587's tools were 'guarded': their parser read 1M as milli, like
    ngspice, so the guard passed — on the wrong circuit. They now load
    through the same materialisation and read 1e6."""
    cir = tmp_path / "div.cir"
    cir.write_text("* divider\nR1 VIN FB 1M\nR2 FB 0 10k\n.end\n")
    w = st.worst_case(cir, analysis={"kind": "op"}, measure={"probe": "FB"},
                      sources=V1, tolerances={"R1": 1.0, "R2": 1.0})
    assert w["ok"], w
    assert w["tolerances"]["R1"]["nominal"] == 1e6
    assert w["nominal"] == pytest.approx(10e3 / (1e6 + 10e3), rel=REL)
    assert w["max"]["value"] == pytest.approx(10.1e3 / (0.99e6 + 10.1e3), rel=REL)
    assert w["min"]["value"] == pytest.approx(9.9e3 / (1.01e6 + 9.9e3), rel=REL)
    assert [(n["from"], n["to"]) for n in w["values"]["normalized"]] == [("1M", "1Meg")]
    assert any("'1M'" in line for line in w["warnings"])


# --- the acceptance fixture: a drawn 1M, through build_project ----------------------

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """R1 1M over R2 10k (the issue's divider), and a 1 F capacitor behind
    1 kΩ — the value kicad-cli's export leaves as a femtofarad."""
    spec = {
        "parts": [
            {"ref": "R1", "value": "1M", "footprint": "0402", "at_mm": [100, 50]},
            {"ref": "R2", "value": "10k", "footprint": "0402", "at_mm": [100, 58]},
            {"ref": "R3", "value": "1k", "footprint": "0402", "at_mm": [110, 50]},
            {"ref": "C1", "value": "1F", "footprint": "0402", "at_mm": [110, 58]},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"], ["R3", "1"]]},
            {"name": "FB", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "LP", "nodes": [["R3", "2"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["R2", "2"], ["C1", "2"]]},
        ],
    }
    out = build_project(spec, tmp_path_factory.mktemp("div2615"),
                        project_name="div2615",
                        sch_gd_levers={"wire_net_names": True})
    return Path(out["files"]["sch"])


@requires_ngspice
def test_a_drawn_1M_divider_matches_the_closed_form(built, tmp_path):
    r = simulation.simulate(
        built, {"kind": "op"}, probes=["FB"], out_dir=tmp_path,
        sources=[{"ref": "V1", "net_pos": "VIN", "dc_v": 1.0}])
    assert r["ok"], r
    assert r["data"]["fb"] == pytest.approx(10e3 / (1e6 + 10e3), rel=REL)
    rep = r["values"]
    assert rep["schematic_values_checked"] is True
    said = {n["ref"]: n for n in rep["normalized"]}
    assert (said["R1"]["from"], said["R1"]["to"], said["R1"]["value"]) == ("1M", "1Meg", 1e6)
    assert said["R1"]["ngspice_alone"] == 1e-3
    assert rep["mismatched"] == [] and rep["unparsed"] == []
    cir = Path(r["artifacts"]["cir"]).read_text()
    assert re.search(r"^R1 \S+ \S+ 1Meg$", cir, re.MULTILINE), cir


@requires_ngspice
def test_a_drawn_1F_capacitor_is_a_farad_not_a_femtofarad(built, tmp_path):
    """1 kΩ into 1 F: fc = 0.16 mHz, so 1 Hz is 76 dB down. As a femtofarad
    (main) the same point reads 0.0 dB."""
    r = simulation.simulate(
        built, {"kind": "ac", "start_hz": 1, "stop_hz": 10, "points_per_decade": 1},
        probes=["LP"], out_dir=tmp_path,
        sources=[{"ref": "V1", "net_pos": "VIN", "ac_mag_v": 1.0}])
    assert r["ok"], r
    want = -10 * math.log10(1 + (2 * math.pi * 1.0 * 1e3 * 1.0) ** 2)
    assert r["data"]["LP"]["magnitude_db"][0] == pytest.approx(want, abs=1e-3)
    c1 = next(n for n in r["values"]["normalized"] if n["ref"] == "C1")
    assert (c1["from"], c1["to"], c1["ngspice_alone"]) == ("1F", "1", 1e-15)


@requires_ngspice
def test_a_drawn_1M_sweeps_and_tolerances_through_the_same_door(built, tmp_path):
    src = [{"ref": "V1", "net_pos": "VIN", "dc_v": 1.0}]
    s = simulation.sweep_parameter(
        built, analysis={"kind": "op"}, sources=src, probes=["FB"],
        out_dir=tmp_path / "sweep",
        parameter={"kind": "component", "ref": "R2", "values": ["10k", "1M"]})
    assert s["ok"], s["failures"]
    assert [p["result"]["data"]["fb"] for p in s["points"]] == [
        pytest.approx(10e3 / (1e6 + 10e3), rel=REL), pytest.approx(0.5, rel=REL)]
    assert {n["ref"] for n in s["values"]["normalized"]} == {"R1", "R2", "C1"}
    w = st.worst_case(built, analysis={"kind": "op"}, measure={"probe": "FB"},
                      sources=src, components=["R1", "R2"],
                      out_dir=tmp_path / "wc")
    assert w["ok"], w
    assert w["tolerances"]["R1"]["nominal"] == 1e6
    assert w["nominal"] == pytest.approx(10e3 / (1e6 + 10e3), rel=REL)


# --- the MCP seam -----------------------------------------------------------------

@requires_ngspice
def test_the_registered_tools_report_the_normalisation(tmp_path):
    import kicad_mcp.server as server

    def call(name, args):
        out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
        return out[1] if isinstance(out, tuple) else out

    cir = tmp_path / "div.cir"
    cir.write_text("* divider\nR1 VIN FB 1M\nR2 FB 0 10k\n.end\n")
    r = call("spice_simulate", {"source": str(cir), "analysis": {"kind": "op"},
                                "sources": V1})
    assert r["ok"] and r["data"]["fb"] == pytest.approx(10e3 / (1e6 + 10e3), rel=REL)
    assert r["values"]["normalized"][0]["to"] == "1Meg"
    s = call("spice_sweep_parameter", {
        "source": str(cir), "analysis": {"kind": "op"}, "sources": V1,
        "parameter": {"kind": "component", "ref": "R2", "values": ["1M"]}})
    assert s["ok"] and s["points"][0]["netlist_value"] == "1Meg"
    assert s["points"][0]["result"]["data"]["fb"] == pytest.approx(0.5, rel=REL)
    for tool in ("spice_simulate", "spice_sweep_parameter"):
        doc = server.mcp._tool_manager.get_tool(tool).description
        assert "M is mega" in doc and "values" in doc, tool


@pytest.mark.parametrize(("text", "value"), [
    ("100uF 35V", 100e-6), ("4.7u/16V", 4.7e-6), ("100 nF 50V", 100e-9), ("10 u, X7R", 10e-6),
    ("10uF", 10e-6), ("100 50V", None), ("R010", None), ("DNP", None), ("", None), (None, None)])
def test_a_field_with_a_rating_says_its_value_first(text, value):
    got = cv.parse_field(text)
    assert got is None if value is None else got == pytest.approx(value)


@pytest.mark.parametrize(("text", "ohm"), [
    ("R010", 0.01), ("R005", 0.005), ("R47", 0.47), ("r0005 1%", 0.0005), ("0.01 1%", 0.01),
    ("4k7 1%", 4700.0), ("R0402_2R2_1%", None), ("R", None), ("R10k", None)])
def test_a_resistor_below_an_ohm_is_read_by_its_marking(text, ohm):
    got = cv.parse_field(text, resistor=True)
    assert got is None if ohm is None else got == pytest.approx(ohm)
