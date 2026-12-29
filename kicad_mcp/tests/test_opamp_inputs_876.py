"""Op-amp inputs exchanged (#876): the feedback has to go to IN-.

Each circuit is judged as drawn and with IN+ and IN- exchanged, under its own net names and
under N1, N2, ...: the answer must not come from a name.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.analysis.analysis import NetGraph, annotate
from silkrein.analysis.analysis.opamp_inputs import check_opamp_inputs
from silkrein.core.schematic import describe_project, parse_kicad_netlist_xml

import kicad_mcp  # noqa: F401

DRAWN = Path(__file__).parent / "datasets" / "hand_authored_references"
BOTH = pytest.mark.parametrize("neutral", [False, True], ids=["named", "neutral"])
OPAMP = ("MCP6001", "Amplifier_Operational:MCP6001-OT")
#: The amplifier itself, with a regulator so that the supplies are known by their pins.
FRAME = ("VCC: U1.5.V+.power_in U9.5.VOUT.power_out; "
         "GND: U1.2.V-.power_in U9.2.GND.power_in U8.1.GND.power_in J1.9; ")
#: ``P`` / ``M`` are IN+ / IN-, ``O`` the output. A part's other fields come from its prefix.
CIRCUITS = {
    "follower": "IN: J1.1 P; OUT: O M J1.2",
    "inverting": "IN: J1.1 R1.1; X: R1.2 R2.1 M; OUT: R2.2 O J1.2; GND: P",
    "non-inverting": "IN: J1.1 P; X: M R1.1 R2.1; GND: R1.2; OUT: R2.2 O J1.2",
    "integrator": "IN: J1.1 R1.1; X: R1.2 C1.1 M; OUT: C1.2 O J1.2; GND: P",
    "difference": "A: J1.1 R1.1; B: J1.3 R3.1; X: R1.2 R2.1 M; Y: R3.2 R4.1 P; GND: R4.2; "
                  "OUT: R2.2 O J1.2",
    # IN+ and the gain resistor share a bias: the second path runs by way of IN-
    "bias": "BIAS: P R1.1 R3.1 C1.1; GND: C1.2; VCC: R3.2; X: R1.2 R2.1 M R5.1; IN: R5.2 J1.1; "
            "OUT: R2.2 O J1.2",
    "potentiometer": "IN: J1.1 P; OUT: O RV1.1 J1.2; X: M RV1.2; GND: RV1.3",
}
VALUES = {"R": ("10k", "Device:R"), "C": ("100nF", "Device:C"), "D": ("1N4148", "Device:D"),
          "J": ("IO", "Connector_Generic:Conn_01x09"), "Q": ("2N7002", "Transistor_FET:2N7002"),
          "RV": ("10k", "Device:R_Potentiometer")}


def _described(text: str, *, swap: bool = False, neutral: bool = False, parts: dict | None = None,
               ) -> dict:
    """``describe_project``'s form of ``text``: "NET: pin pin; NET: ...", pins as in FRAME."""
    amp = {"P": "U1.3.+_3.input", "M": "U1.4.-_4.input", "O": "U1.1..output"}
    if swap:
        amp |= {"P": "U1.4.-_4.input", "M": "U1.3.+_3.input"}
    nets: dict[str, list] = {}
    for row in filter(str.strip, (FRAME + text).split(";")):
        name, pins = row.split(":", 1)
        for pin in pins.split():
            ref, pad, *more = amp.get(pin, pin).split(".")
            fn, kind = more or ("", "passive")
            nets.setdefault(name.strip(), []).append(
                {"ref": ref, "pin": pad, "pinfunction": fn or None, "pintype": kind})
    known = {"U1": OPAMP, "U9": ("AP2112K-3.3", "Regulator_Linear:AP2112K-3.3"),
             "U8": ("BME280", "Sensor:BME280"), **(parts or {})}
    rows = []
    for ref in sorted({n["ref"] for nodes in nets.values() for n in nodes}):
        value, lib, *more = known.get(ref) or VALUES[ref.rstrip("0123456789")]
        rows.append({"ref": ref, "value": value, "lib_id": lib, **(more[0] if more else {})})
    return {"components": rows, "nets": [
        {"name": f"N{i}" if neutral else n, "code": i, "nodes": p}
        for i, (n, p) in enumerate(nets.items(), 1)]}


def _check(described: dict) -> dict:
    graph = NetGraph.from_describe(described)
    annotate(graph)
    return check_opamp_inputs(graph)


def _one(text: str, **kw) -> dict:
    (row,) = _check(_described(text, **kw))["amplifiers"]
    return row


@BOTH
@pytest.mark.parametrize("name", CIRCUITS)
def test_a_stage_is_clean_and_a_finding_with_its_inputs_exchanged(name, neutral):
    clean = _check(_described(CIRCUITS[name], neutral=neutral))
    assert clean["status"] == "no_findings" and len(clean["amplifiers"]) == 1
    wrong = _check(_described(CIRCUITS[name], neutral=neutral, swap=True))
    assert wrong["status"] == "findings"
    assert wrong["findings"][0]["ref"] == "U1" and "exchanged" in wrong["findings"][0]["message"]


@BOTH
def test_a_capacitor_to_the_other_input_does_not_hide_the_direct_path(neutral):
    """Unity-gain Sallen-Key: C1 also leads from the output to IN+."""
    text = "IN: J1.1 R1.1; A: R1.2 R2.1 C1.1; B: R2.2 C2.1 P; GND: C2.2; OUT: C1.2 O M J1.2"
    assert _one(text, neutral=neutral)["status"] == "no_findings"
    assert _one(text, neutral=neutral, swap=True)["status"] == "findings"


@BOTH
@pytest.mark.parametrize(("text", "words"), [
    ("X: M R1.1 R2.1; IN: R1.2 J1.1; Y: P R3.1 R4.1; GND: R3.2; OUT: O R2.2 R4.2",
     "fed back to both inputs"),
    ("IN: J1.1 P; G: O Q1.1.G.input; X: M Q1.2.S.passive R1.1; GND: R1.2; D: Q1.3 J1.2",
     "goes through Q1"),
    ("IN: J1.1 P; OUT: O D1.1; X: D1.2 M R1.1; GND: R1.2", "goes through D1"),
    ("IN: J1.1 P; REF: J1.2 M; OUT: O J1.3", "no path from the output"),
    ("IN: J1.1 P M; OUT: O J1.3", "on one net"),
    ("IN: J1.1 P; REF: J1.2 M; unconnected-(U1-Pad1): O", "output is on no net"),
], ids=["both", "transistor", "diode", "open_loop", "one_net", "no_output"])
def test_what_the_wiring_does_not_say_is_not_assessed(text, words, neutral):
    if neutral and "unconnected" in text:
        pytest.skip("KiCad writes that name itself")
    for swap in (False, True):
        row = _one(text, neutral=neutral, swap=swap)
        assert row["status"] == "not_assessed" and words in row["reason"] and row["needs"]


def test_positive_feedback_beside_a_loop_through_a_transistor_is_no_finding():
    """Hysteresis to IN+ and the real loop through Q1 to IN-."""
    text = ("IN: J1.1 R3.1; P1: R3.2 R4.1 P; G: O R4.2 Q1.1.G.input; X: M Q1.2.S.passive R1.1; "
            "GND: R1.2; LOAD: Q1.3.D.passive J1.2")
    assert "goes through Q1" in _one(text)["reason"]


def test_feedback_through_a_resistor_network_beside_hysteresis_is_no_finding():
    """Which pins of RN1 belong together is not known, so the loop to IN- may be there."""
    text = ("IN: J1.1 R3.1; Y: R3.2 P R4.1; X: M RN1.1 R1.1; GND: R1.2; "
            "OUT: O RN1.8 R4.2 J1.2; Z: RN1.2 RN1.7")
    row = _one(text, parts={"RN1": ("10k", "Device:R_Pack04")})
    assert row["status"] == "not_assessed" and "goes through RN1" in row["reason"]


@BOTH
def test_a_path_by_way_of_a_supply_rail_is_no_feedback(neutral):
    """An open-loop stage: its load and its reference both hang on VCC."""
    text = "IN: J1.1 M; REF: P R1.1 R2.1; VCC: R1.2 R3.1; GND: R2.2; OUT: O R3.2 J1.2"
    for swap in (False, True):
        row = _one(text, neutral=neutral, swap=swap)
        assert row["status"] == "not_assessed" and "no path" in row["reason"]


def test_a_part_not_fitted_carries_no_feedback():
    row = _one(CIRCUITS["non-inverting"], parts={"R2": ("DNP", "Device:R")})
    assert row["status"] == "not_assessed" and "no path" in row["reason"]


SCHMITT = "IN: J1.1 M; Y: P R1.1 R2.1; GND: R1.2; OUT: O R2.2 J1.2"


def test_a_schmitt_trigger_on_a_comparator_is_left_out_by_name():
    rep = _check(_described(SCHMITT, parts={"U1": ("LMV7271", "Comparator:LMV7271")}))
    assert rep["findings"] == rep["amplifiers"] == [] and rep["none_found"] is True
    assert [s["ref"] for s in rep["skipped"]] == ["U1"]
    # KiCad keeps the TS881 among the op-amps; a word on use does not make one a comparator
    for about, status in (("Rail-to-rail 0.9V nanopower comparator", []),
                          ("Op amp for filters and as a comparator", ["findings"])):
        rep = _check(_described(SCHMITT, parts={"U1": (
            "TS881", "Amplifier_Operational:TS881xLx", {"description": about})}))
        assert [r["status"] for r in rep["amplifiers"]] == status
    # on an op-amp the netlist is that of an amplifier with its inputs exchanged
    assert "Schmitt" in _one(SCHMITT)["message"]


@pytest.mark.parametrize(("description", "status"), [
    ("Rail-to-rail operational amplifier", "findings"),
    ("Low-power comparator", None),
    ("Current-sense amplifier", None),
    ("Operational amplifier and comparator", "not_assessed"),
    ("", "not_assessed"),
])
def test_a_part_of_a_private_library_goes_by_its_description(description, status):
    rep = _check(_described(SCHMITT, parts={
        "U1": ("X123", "mylib:X123", {"description": description})}))
    assert [r["status"] for r in rep["amplifiers"]] == ([status] if status else [])
    assert bool(rep["skipped"]) == (status is None)


def test_usb_data_pins_are_no_inputs():
    text = "DP: U2.1.D+.input J1.1; DM: U2.2.D-.input J1.2; Q: U2.3.OUT.output J1.3"
    rep = _check(_described(text, parts={
        "U1": ("BUF", "mylib:BUF"), "U2": ("HUB", "mylib:HUB")}))
    assert rep["amplifiers"] == [] == rep["skipped"]


# --- several amplifiers in a package ----------------------------------------------------

DUAL = {"A": ("1", "2", "3"), "B": ("7", "6", "5")}


def _dual(name, *, wrong_b: bool, units: bool = True) -> dict:
    """Two followers in one package; ``name(unit, "out" | "-" | "+", pad)`` names a pin."""
    nets = []
    for unit, (out, *inputs) in DUAL.items():
        minus, plus = inputs[::-1] if wrong_b and unit == "B" else inputs
        sign = dict.fromkeys(DUAL[unit][1:2], "-") | dict.fromkeys(DUAL[unit][2:], "+")

        def node(pad, kind, unit=unit, sign=sign):
            return {"ref": "U1", "pin": pad, "pintype": kind,
                    "pinfunction": name(unit, sign.get(pad, "out"), pad)}
        nets += [{"name": f"OUT{unit}", "code": 0, "nodes": [
                     node(out, "output"), node(minus, "input")]},
                 {"name": f"IN{unit}", "code": 0, "nodes": [node(plus, "input")]}]
    part = {"ref": "U1", "value": "LM358", "lib_id": "Amplifier_Operational:LM358"}
    if units:
        part["units"] = {**{u: list(p) for u, p in DUAL.items()}, "C": ["4", "8"]}
    return {"components": [part], "nets": nets}


def _stock(_unit, role, pad):
    return None if role == "out" else f"{role}_{pad}"


def test_each_unit_of_a_dual_op_amp_is_judged():
    assert _check(_dual(_stock, wrong_b=False))["status"] == "no_findings"
    rep = _check(_dual(_stock, wrong_b=True))
    assert [(r["unit"], r["status"]) for r in rep["amplifiers"]] == [
        ("A", "no_findings"), ("B", "findings")]
    assert rep["findings"][0]["message"].startswith("unit B: ")


@pytest.mark.parametrize("name", [
    lambda u, role, _pad: f"OUT{u}" if role == "out" else f"IN{u}{role}",
    lambda u, role, _pad: f"{'AB'.index(u) + 1}{'OUT' if role == 'out' else 'IN' + role}",
    lambda u, role, _pad: f"OUT_{u}" if role == "out" else f"{role}IN_{u}",
], ids=["INA+", "1IN+", "+IN_A"])
def test_the_channel_in_a_pin_name_stands_in_for_the_unit(name):
    rep = _check(_dual(name, wrong_b=True, units=False))
    assert [r["status"] for r in rep["amplifiers"]] == ["no_findings", "findings"]


def test_a_dual_op_amp_with_neither_is_not_guessed():
    (row,) = _check(_dual(_stock, wrong_b=True, units=False))["amplifiers"]
    assert row["status"] == "not_assessed" and "which output" in row["reason"]


def test_a_fully_differential_amplifier_is_not_read_as_an_op_amp():
    d = _described("IN: J1.1 P; X: M J1.3; OUT: O J1.2")
    d["nets"].append({"name": "OUTN", "code": 9, "nodes": [
        {"ref": "U1", "pin": "6", "pinfunction": "-_6", "pintype": "output"}]})
    (row,) = _check(d)["amplifiers"]
    assert row["status"] == "not_assessed" and "do not read" in row["reason"]


def test_the_netlist_gives_the_units(tmp_path):
    xml = tmp_path / "n.xml"
    unit = '<unit name="{}"><pins>{}</pins></unit>'.format
    comp = ('<comp ref="{}"><value>x</value><libsource lib="L" part="P"/><units>{}</units>'
            "</comp>").format
    pins = ['<pin num="1"/><pin num="2"/>', '<pin num="7"/>']
    xml.write_text("<export><components>" + comp("U1", unit("A", pins[0]) + unit("B", pins[1]))
                   + comp("R1", unit("A", pins[0])) + "</components></export>")
    dual, single = parse_kicad_netlist_xml(xml)["components"]
    assert dual["units"] == {"A": ["1", "2"], "B": ["7"]} and "units" not in single


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
@pytest.mark.parametrize("name", [
    "opamp_buffer", "opamp_difference", "opamp_integrator", "opamp_inverting",
    "opamp_noninverting", "opamp_sallen_key", "opamp_summing"])
def test_drawn_stages_through_kicads_own_netlist(name):
    """The hand-drawn op-amp stages: clean, and a finding once IN+ and IN- change places."""
    described = describe_project(DRAWN / name / "good_placement.kicad_sch")
    clean = _check(described)
    good = {r.get("unit") for r in clean["amplifiers"] if r["status"] == "no_findings"}
    assert good and clean["findings"] == []
    for net in described["nets"]:
        for n in net["nodes"]:
            if n["ref"] == "U1" and n["pintype"] == "input":
                n["pinfunction"] = n["pinfunction"].translate(str.maketrans("+-", "-+"))
    assert {r.get("unit") for r in _check(described)["amplifiers"]
            if r["status"] == "findings"} == good
