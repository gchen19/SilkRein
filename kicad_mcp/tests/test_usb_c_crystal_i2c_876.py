"""USB-C CC resistors, crystal load capacitors and two parts at one I2C address (#876).

The clean board is the one of the adversarial review that found no check looked at these; each
planted fault is one change to it. ``neutral`` renames every net to N1, N2, ...: the answer
must not come from a name.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from silkrein.analysis.analysis import NetGraph, annotate
from silkrein.analysis.analysis.crystal_load import check_crystal_load
from silkrein.analysis.analysis.usb_c_cc import check_usb_c_cc
from silkrein.authoring.authoring.i2c_addresses import check_i2c_addresses
from silkrein.server.verify_summary import bring_up

import kicad_mcp  # noqa: F401

SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_sch"

PARTS = {
    "J1": ("USB_C_Receptacle_USB2.0_16P", "Connector:USB_C_Receptacle_USB2.0_16P"),
    "R1": ("5.1k", "Device:R"), "R2": ("5.1k", "Device:R"),
    "U1": ("STM32F030F4P6", "MCU_ST_STM32F0:STM32F030F4Px"),
    "U2": ("AP2112K-3.3", "Regulator_Linear:AP2112K-3.3"),
    "Y1": ("8MHz", "Device:Crystal"), "C6": ("20pF", "Device:C"), "C7": ("20pF", "Device:C"),
    "C1": ("1uF", "Device:C"), "C2": ("1uF", "Device:C"),
    "U3": ("BME280", "Sensor:BME280"), "U5": ("BME280", "Sensor:BME280"),
}
NETS = {
    "VBUS": "J1.A4.VBUS.passive J1.B4.VBUS.passive U2.1.VIN.power_in U2.3.EN.input "
            "C1.1.~.passive",
    "GND": "J1.A1.GND.passive J1.B12.GND.passive R1.2.~.passive R2.2.~.passive "
           "U2.2.GND.power_in U1.15.VSS.power_in C6.2.~.passive C7.2.~.passive "
           "U3.1.GND.power_in U3.5.SDO.bidirectional U5.1.GND.power_in C1.2.~.passive "
           "C2.2.~.passive",
    "+3V3": "U2.5.VOUT.power_out U1.16.VDD.power_in U3.8.VDD.power_in U3.2.CSB.input "
            "U5.8.VDD.power_in U5.2.CSB.input U5.5.SDO.bidirectional C2.1.~.passive",
    "CC1": "J1.A5.CC1.bidirectional R1.1.~.passive",
    "CC2": "J1.B5.CC2.bidirectional R2.1.~.passive",
    "OSC_IN": "U1.2.PF0.bidirectional Y1.1.1.passive C6.1.~.passive",
    "OSC_OUT": "U1.3.PF1.bidirectional Y1.2.2.passive C7.1.~.passive",
    "I2C1_SDA": "U1.18.PA10.bidirectional U3.3.SDI.bidirectional U5.3.SDI.bidirectional",
    "I2C1_SCL": "U1.17.PA9.bidirectional U3.4.SCK.input U5.4.SCK.input",
}


def _board(*, move: dict | None = None, drop: tuple = (), add: dict | None = None,
           neutral: bool = False, props: dict | None = None, **values: str | tuple) -> dict:
    """``describe_project``'s form. ``move``: pin -> net; ``add``: net -> more pins;
    ``values``: ref -> value, or (value, symbol); ``props``: ref -> its symbol fields."""
    parts = {**PARTS, **{r: v if isinstance(v, tuple) else (v, PARTS.get(r, ("", "Device:R"))[1])
                         for r, v in values.items()}}
    pins = [(net, p) for net, text in NETS.items() for p in text.split()]
    pins += [(net, p) for net, text in (add or {}).items() for p in text.split()]
    nets: dict[str, list] = {}
    for net, text in pins:
        ref, pin, name, kind = text.split(".")
        if ref not in drop:
            to = (move or {}).get(f"{ref}.{pin}", net)
            nets.setdefault(to, []).append(
                {"ref": ref, "pin": pin, "pinfunction": name, "pintype": kind})
    refs = {n["ref"] for nodes in nets.values() for n in nodes}
    rows = [{"name": f"N{i}" if neutral else name, "code": i, "nodes": nodes}
            for i, (name, nodes) in enumerate(nets.items(), 1)]
    return {"nets": rows, "components": [
        {"ref": r, "value": parts.get(r, ("",))[0],
         "lib_id": parts[r][1] if r in parts else "Device:R",
         "properties": (props or {}).get(r, {})} for r in sorted(refs)]}


def _graph(**kw) -> NetGraph:
    g = NetGraph.from_describe(_board(**kw))
    annotate(g)
    return g


def _cc(**kw) -> dict:
    volts = kw.pop("rail_voltages", None)
    return check_usb_c_cc(_graph(**kw), rail_voltages=volts)


def _said(rep: dict) -> str:
    return " | ".join(f["message"] for f in rep["findings"])


BOTH = pytest.mark.parametrize("neutral", [False, True], ids=["named", "neutral"])


# --- USB-C CC ------------------------------------------------------------------------

@BOTH
def test_a_correct_device_port_is_clean(neutral):
    rep = _cc(neutral=neutral)
    assert rep["status"] == "no_findings"
    assert [(p["ref"], p["pin"], p["role"], p["ohms"]) for p in rep["pins"]] == [
        ("J1", "A5", "sink", 5100.0), ("J1", "B5", "sink", 5100.0)]


@BOTH
@pytest.mark.parametrize(("kw", "words", "count"), [
    ({"R1": "56k", "R2": "56k"}, "56 k; a device needs 5.1 k", 2),
    ({"R2": "510"}, "0.51 k; a device needs", 1),
    ({"drop": ("R2",)}, "no resistor on this CC pin", 1),
    ({"R1": "DNP"}, "R1 is marked as not fitted", 1),
    ({"move": {"J1.B5": "CC1"}}, "A5/B5", 1),
    ({"move": {"R1.2": "VBUS", "R2.2": "VBUS"}}, "5.1 k; a source uses one of 56 k", 2),
    ({"move": {"R1.2": "VBUS"}, "R1": "56k"}, "a host one way round", 1),
], ids=["56k", "510", "missing", "dnp", "joined", "5k1_up", "one_each"])
def test_a_wrong_cc_pin_is_a_finding(kw, words, count, neutral):
    rep = _cc(neutral=neutral, **kw)
    assert rep["status"] == "findings" and len(rep["findings"]) == count
    assert words in _said(rep) + "/".join(str(f.get("pin")) for f in rep["findings"])


@BOTH
@pytest.mark.parametrize(("ohms", "offers"), [
    ("56k", "default USB"), ("22k", "1.5 A"), ("10k", "3 A")])
def test_a_host_port_is_clean(ohms, offers, neutral):
    rep = _cc(neutral=neutral, move={"R1.2": "VBUS", "R2.2": "VBUS"}, R1=ohms, R2=ohms)
    assert rep["status"] == "no_findings" and {p["offers"] for p in rep["pins"]} == {offers}


def test_the_pull_up_values_go_with_the_rail():
    to_3v3 = {"move": {"R1.2": "+3V3", "R2.2": "+3V3"}}
    assert _cc(**to_3v3, R1="12k", R2="12k")["status"] == "no_findings"
    assert "36 k, 12 k, 4.7 k" in _said(_cc(**to_3v3, R1="22k", R2="22k"))
    vio = {"move": {"R1.2": "VIO", "R2.2": "VIO"}, "R1": "12k", "R2": "12k",
           "add": {"VIO": "U3.6.VDDIO.power_in U5.6.VDDIO.power_in"}}
    rep = _cc(**vio)
    assert rep["status"] == "not_assessed"
    assert rep["not_assessed"][0]["needs"] == ["rail_voltages.VIO"]
    assert _cc(**vio, rail_voltages={"VIO": 3.3})["status"] == "no_findings"
    assert "only to 5 V or 3.3 V" in _said(_cc(**vio, rail_voltages={"VIO": 1.8}))


def test_the_tolerance_of_rd():
    assert "note" not in _cc(R1="5.6k")["pins"][0]             # +9.8 %
    loose = _cc(R1="6.04k")                                    # +18 %: allowed, with a limit
    assert loose["status"] == "no_findings" and "10 %" in loose["pins"][0]["note"]
    assert _cc(R1="6.2k")["status"] == "findings"              # +22 %


@pytest.mark.parametrize("kw", [
    {"add": {"CC1": "U9.1.CC1.bidirectional"}},                # a USB-PD controller
    {"add": {"CC1": "U1.7.PA1.bidirectional"}},                # an MCU pin
    {"R1": "Rd"},                                              # an unreadable value
    {"move": {"R1.2": "RD_EN"}, "add": {"RD_EN": "U1.7.PA1.output"}},
], ids=["controller", "mcu", "value", "switched"])
def test_what_cannot_be_told_is_said(kw):
    rep = _cc(**kw)
    assert rep["status"] == "partly_assessed" and rep["findings"] == []
    (row,) = rep["not_assessed"]
    assert row["pin"] == "A5" and row["reason"] and row["needs"]


def test_a_board_with_no_usb_c_is_not_a_pass():
    rep = _cc(drop=("J1",))
    assert rep["status"] == "not_assessed" and "no USB-C connector" in rep["reason"]
    # a controller's own CC pins make it no connector
    ctl = _cc(drop=("J1", "R1", "R2"), add={"CC1": "U9.1.CC1.bidirectional"})
    assert ctl["pins"] == []


def test_kicad_markup_in_a_pin_name():
    got = _cc(drop=("J1",), add={"CC1": "J2.A5.CC_{1}.passive", "CC2": "J2.B5.CC_{2}.passive"})
    assert [p["name"] for p in got["pins"]] == ["CC1", "CC2"]


# --- crystal -------------------------------------------------------------------------

def _xtal(crystals=None, **kw) -> dict:
    return check_crystal_load(_graph(**kw), crystals=crystals)


@BOTH
@pytest.mark.parametrize(("kw", "words"), [
    ({"C6": "220pF", "C7": "220pF"}, "C6 (220pF)"), ({"C6": "20uF", "C7": "20uF"}, "C6 (20uF)"),
    ({"drop": ("C6", "C7")}, "no load capacitor on either side"),
    ({"drop": ("C7",)}, "only one side"), ({"C7": "DNP"}, "only one side"),
], ids=["220pF", "20uF", "missing", "one", "dnp"])
def test_impossible_load_capacitors_are_a_finding_without_cl(kw, words, neutral):
    rep = _xtal(neutral=neutral, **kw)
    assert rep["status"] == "findings" and words in _said(rep)


@BOTH
def test_without_cl_the_right_capacitors_are_not_a_pass(neutral):
    rep = _xtal(neutral=neutral)
    assert rep["status"] == "not_assessed" and rep["findings"] == []
    assert rep["not_assessed"][0]["needs"] == ["crystals.Y1.load_pf"]
    assert "10 to 20 pF" in rep["not_assessed"][0]["reason"]


def test_against_cl():
    # AN2867's own example: CL 15 pF, stray 5 pF, two capacitors of 20 pF
    exact = _xtal({"Y1": {"load_pf": 15, "stray_pf": 5}})
    assert exact["status"] == "no_findings" and exact["crystals"][0]["load_seen_pf"] == 15.0
    assert _xtal({"Y1": {"load_pf": 15}})["crystals"][0]["right_at_stray_pf"] == 5.0
    assert "10 pF before any stray" in _said(_xtal({"Y1": {"load_pf": 7}}))
    assert "at most 20.5 pF" in _said(_xtal({"Y1": {"load_pf": 32}}))
    assert _xtal({"Y1": {"load_pf": 9, "stray_pf": 5}})["status"] == "findings"
    # too little is no finding beside a chip that may have the rest inside
    chip = ("STM32WB55CGU6", "MCU_ST_STM32WB:STM32WB55CGUx")
    assert _xtal({"Y1": {"load_pf": 32}}, U1=chip)["status"] == "not_assessed"
    assert "inside" in _xtal(drop=("C6", "C7"), U1=chip)["not_assessed"][0]["reason"]


@pytest.mark.parametrize("field", [{"CL": "7pF"}, {"Load Capacitance": "7"}])
def test_cl_from_a_field_of_the_symbol(field):
    assert _xtal(props={"Y1": field})["status"] == "findings"


def test_capacitors_behind_a_series_resistor_count():
    rep = _xtal(move={"C7.1": "XOUT", "U1.3": "XOUT"}, R9="330",
                add={"OSC_OUT": "R9.1.~.passive", "XOUT": "R9.2.~.passive"})
    assert rep["crystals"][0]["capacitors"] == [["C6"], ["C7"]]


@pytest.mark.parametrize("bad", [
    {"Y9": {"load_pf": 8}}, {"Y1": {"cl": 8}}, {"Y1": {"load_pf": 0}}, {"Y1": 8},
    {"Y1": {"load_pf": "8"}}])
def test_a_crystal_input_that_cannot_be_used_is_refused(bad):
    with pytest.raises(ValueError, match="crystals"):
        _xtal(bad)


def test_a_resonator_is_left_out_and_an_unknown_part_is_named():
    assert _xtal(Y1="8MHz resonator")["crystals"] == []
    unknown = _xtal(Y1=("8MHz", "mylib:ABM8"))
    assert "whether this is a crystal" in unknown["not_assessed"][0]["reason"]


# --- I2C addresses -------------------------------------------------------------------

def _i2c(i2c_addresses=None, **kw) -> dict:
    return check_i2c_addresses(_graph(**kw), i2c_addresses=i2c_addresses)


SAME = {"move": {"U5.5": "GND"}}


@BOTH
def test_two_sensors_at_one_address(neutral):
    rep = _i2c(neutral=neutral, **SAME)
    assert rep["status"] == "findings" and rep["findings"][0]["refs"] == ["U3", "U5"]
    assert "0x76" in _said(rep)
    apart = _i2c(neutral=neutral)
    assert apart["status"] == "no_findings"
    assert [d["addresses"] for d in apart["buses"][0]["devices"]] == [["0x76"], ["0x77"]]


def test_the_same_address_on_another_bus_is_fine():
    rep = _i2c(move={"U5.5": "GND", "U5.3": "SDA2", "U5.4": "SCL2"})
    assert rep["findings"] == [] and len(rep["buses"]) == 2


def test_two_sensors_on_one_spi_bus_are_no_conflict():
    rep = _i2c(move={"U3.2": "CS1", "U5.2": "CS2", "U5.5": "GND"},
               add={"CS1": "U1.7.PA1.output", "CS2": "U1.8.PA2.output"})
    assert rep["status"] == "not_assessed" and rep["findings"] == [] == rep["buses"]


def test_one_sensor_that_may_be_on_spi_is_named_beside_another_device():
    rep = _i2c(move={"U5.2": "CS2", "U5.5": "GND"}, add={"CS2": "U1.8.PA2.output"})
    assert "may be on SPI" in rep["not_assessed"][0]["reason"]


def test_an_unknown_part_and_an_open_strap_are_not_a_pass():
    unknown = _i2c(U5="XYZ123")
    assert unknown["status"] == "not_assessed"
    assert unknown["not_assessed"][0]["needs"] == ["i2c_addresses.U5"]
    assert _i2c({"U5": 0x76}, U5="XYZ123")["status"] == "findings"
    assert _i2c({"U5": 0x29}, U5="XYZ123")["status"] == "no_findings"
    strap = _i2c(move={"U5.5": "SDO"}, add={"SDO": "U1.7.PA1.output"})
    assert strap["status"] == "not_assessed" and "strap" in strap["not_assessed"][0]["reason"]


def test_an_eeprom_that_takes_every_address_of_its_range():
    fits = {"U5": "24LC16B"}
    assert _i2c({"U3": 0x53}, **fits)["status"] == "findings"
    assert _i2c({"U3": 0x58}, **fits)["status"] == "no_findings"


@pytest.mark.parametrize("bad", [{"U77": 0x20}, {"U5": 0xEC}, {"U5": "0x76"}, {"U5": True}])
def test_an_address_that_cannot_be_used_is_refused(bad):
    with pytest.raises(ValueError, match="i2c_addresses"):
        _i2c(bad)


# --- the tools ------------------------------------------------------------------------

def test_the_rows_of_verify():
    def rows(**kw):
        got = bring_up(Path("b.kicad_sch"), lambda _p: _board(**kw))["checks"]
        return {k: got[k] for k in ("usb_c_cc", "crystal_load", "i2c_addresses")}
    clean = rows()
    assert {k: r["status"] for k, r in clean.items()} == {
        "usb_c_cc": "no_findings", "crystal_load": "partly_assessed",
        "i2c_addresses": "no_findings"}
    wrong = rows(R1="56k", C6="220pF", **SAME)
    assert {k: r["findings"] for k, r in wrong.items()} == {
        "usb_c_cc": 1, "crystal_load": 1, "i2c_addresses": 1}
    assert all(r["worst"][0]["message"] for r in wrong.values())
    part = rows(R1="Rd")["usb_c_cc"]
    assert part["status"] == "partly_assessed" and "R1" in part["reason"]


def test_a_part_that_is_there_and_cannot_be_judged_is_a_gap_not_a_clean_verify():
    """A crystal with no CL stated: found, not judged. ``verify`` must not end CLEAN with
    "nothing to judge" (the words for a board that has no crystal at all)."""
    from silkrein.server.command import verdict
    from silkrein.server.verify_summary import _wiring_row

    block = bring_up(Path("b.kicad_sch"), lambda _p: _board())
    row = block["checks"]["crystal_load"]
    assert (row["status"], row["looked_at"], row["undecided"]) == ("partly_assessed", 1, 1)
    assert row["reason"]
    assert "crystal_load" not in block["not_assessed"]
    word, why, code = verdict.judge("verify", {"ok": True, "bring_up": block})
    assert code == verdict.GAP and word == "INCOMPLETE", (word, why)
    assert "crystal_load" in why

    # no such part on the board: nothing to judge, and said so
    none = _wiring_row({"status": "not_assessed", "crystals": [], "findings": [],
                        "not_assessed": [], "reason": "no crystal", "none_found": True},
                       "crystals")
    assert none == {"status": "not_assessed", "reason": "no crystal"}


def test_the_counts_do_not_call_an_undecided_row_judged():
    """One crystal, CL not stated: nothing of it was judged, in either tool's count."""
    from silkrein.server import assessment

    block = bring_up(Path("b.kicad_sch"), lambda _p: _board())
    assert "crystal_load" in block["partly_assessed"]
    said = assessment.assess("verify", {"ok": True, "bring_up": block})
    assert said["not_judged"] >= 1 and said["verdict"] == "incomplete", said

    crystal = _xtal()
    assert len(crystal["crystals"]) == len(crystal["not_assessed"]) == 1
    said = assessment.assess("enhanced_erc_report", {"crystal_load": crystal})
    assert (said["judged"], said["not_judged"]) == (0, 1), said


def test_a_supply_check_that_looked_at_no_pin_says_so():
    from silkrein.analysis.analysis import check_open_supply_pins
    from silkrein.analysis.analysis.graph import NetGraph
    from silkrein.server.command import verdict

    got = check_open_supply_pins(NetGraph(components={}, nets={}))
    assert got["none_found"] is True and got["reason"]
    # in a whole report: the block with nothing in it is named, not passed over
    from kicad_mcp.server import mcp
    out = asyncio.run(mcp.call_tool("enhanced_erc_report", {"project_path": str(SOLAR)}))
    whole = json.loads((out[0] if isinstance(out, tuple) else out)[0].text)
    assert "open_supply_pins" not in verdict.judge("enhanced_erc_report", whole)[1]
    _word, why, _code = verdict.judge("enhanced_erc_report", {**whole, "open_supply_pins": got})
    assert "nothing to judge" in why and "open_supply_pins" in why


def test_solar_charger_through_the_tool():
    from kicad_mcp.server import mcp
    out = asyncio.run(mcp.call_tool("enhanced_erc_report", {"project_path": str(SOLAR)}))
    got = json.loads((out[0] if isinstance(out, tuple) else out)[0].text)
    # J1's two CC pins go to the TPS25810 / BQ chips; there is no crystal
    assert not any(got[k]["findings"] for k in ("usb_c_cc", "crystal_load", "i2c_addresses"))
    assert got["usb_c_cc"]["pins"] and got["crystal_load"]["reason"]
