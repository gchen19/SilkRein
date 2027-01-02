"""The same circuit gives the same answer however its nets are spelt (#853, SCH-05 / SCH-06).

The two circuits of the adversarial review, cut down to the parts the checks read: a buck
whose enable is open or held off, and a 5 V UART wired into a 3.3 V MCU.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.analysis.analysis import (
    NetGraph,
    annotate,
    build_enable_tree,
    build_power_tree,
    check_floating_control_pins,
    check_voltage_mismatch,
)
from silkrein.analysis.analysis.annotate import classify_net, infer_rail_voltage
from silkrein.analysis.analysis.net_kinds import net_kind
from silkrein.server.verify_summary import bring_up

import kicad_mcp  # noqa: F401

REPO = Path(__file__).resolve().parents[2]

#: ref -> (value, lib_id)
PARTS = {
    "U1": ("STM32F030F4P6", "MCU_ST_STM32F0:STM32F030F4Px"),
    "U2": ("AP2112K-3.3", "Regulator_Linear:AP2112K-3.3"),
    "U3": ("BME280", "Sensor:BME280"), "U4": ("CH340C", "Interface_USB:CH340C"),
    "U5": ("TPS562200", "Regulator_Switching:TPS562200"),
    "U6": ("24AA02", "Memory_EEPROM:24AA02"), "R3": ("10k", "Device:R"),
    "TP1": ("TP", "Connector:TestPoint"),
}
NODE = {
    "+3V3": "U1.16.VDD.power_in U3.8.VDD.power_in U2.5.VOUT.power_out",
    "VBUS": "U2.1.VIN.power_in U2.3.EN.input U4.16.VCC.power_in U6.8.VCC.power_in",
    "GND": "U1.15.VSS.power_in U3.1.GND.power_in U2.2.GND.power_in U4.1.GND.power_in",
    "USART1_RX": "U1.9.PA3.bidirectional U4.2.TXD.output",
    "USART1_TX": "U1.8.PA2.bidirectional U4.3.RXD.input",
}
SUPPLY = {
    "+12V": "U5.3.VIN.power_in", "GND": "U5.1.GND.power_in U3.1.GND.power_in",
    "+3V3": "U3.8.VDD.power_in U5.4.VFB.input", "BUCK_EN": "U5.5.EN.input TP1.1.1.passive",
}
HELD_OFF = {**SUPPLY, "BUCK_EN": "U5.5.EN.input R3.1.~.passive",
            "GND": SUPPLY["GND"] + " R3.2.~.passive"}


def _described(nets: dict[str, str], **rename: str) -> dict:
    rows = []
    for code, (name, pins) in enumerate(nets.items(), 1):
        nodes = [dict(zip(("ref", "pin", "pinfunction", "pintype"), p.split("."), strict=True))
                 for p in pins.split()]
        rows.append({"name": rename.get(name, name), "code": code, "nodes": nodes})
    refs = {n["ref"] for r in rows for n in r["nodes"]}
    return {"nets": rows, "components": [
        {"ref": r, "value": PARTS[r][0], "lib_id": PARTS[r][1]} for r in sorted(refs)]}


def _renamed(nets: dict, renames: dict[str, str]) -> dict:
    return _described(nets, **renames)


def _graph(described: dict, volts: dict | None = None) -> NetGraph:
    g = NetGraph.from_describe(described)
    annotate(g, volts)
    return g


def _row(described: dict, check: str) -> dict:
    got = bring_up(Path("p.kicad_sch"), lambda _sch: described)
    return got["checks"][check]


# --- SCH-05: what kind of net ---------------------------------------------------

@pytest.mark.parametrize("net", ["BUCK_EN", "3V3_EN", "5V_EN", "VOUT_EN", "VCORE_EN", "VDD_EN",
                                 "+3V3_EN_N", "EN", "N7"])
def test_an_open_enable_is_found_under_every_name(net):
    d = _renamed(SUPPLY, {"BUCK_EN": net})
    rep = check_floating_control_pins(_graph(d))
    assert [(v["ref"], v["net"]) for v in rep["violations"]] == [("U5", net)]
    assert _row(d, "floating_control_pins")["status"] == "findings"


@pytest.mark.parametrize("ground", ["GND", "VSS", "VSSA", "0V", "GND1", "GNDPWR", "N2"])
def test_an_enable_held_off_by_ground_is_found_under_every_name(ground):
    d = _renamed(HELD_OFF, {"GND": ground})
    assert _graph(d).net_kind(ground) == "ground"
    rep = check_floating_control_pins(_graph(d))
    assert [(v["ref"], v["kind"]) for v in rep["violations"]] == [("U5", "held_inactive")]
    assert _row(d, "floating_control_pins")["status"] == "findings"


def test_an_enable_pulled_to_its_input_stays_clean():
    """The good circuit: the same buck with R3 to +12V."""
    nets = {**SUPPLY, "BUCK_EN": "U5.5.EN.input R3.1.~.passive",
            "+12V": SUPPLY["+12V"] + " R3.2.~.passive"}
    for name in ("BUCK_EN", "3V3_EN"):
        d = _renamed(nets, {"BUCK_EN": name})
        assert check_floating_control_pins(_graph(d))["violation_count"] == 0
        assert _row(d, "floating_control_pins")["status"] == "no_findings"


def test_an_enable_named_after_its_rail_is_no_external_supply():
    """An MCU pin drives ``3V3_EN``: it is an enable edge, not a source of the board."""
    nets = {**SUPPLY, "BUCK_EN": "U5.5.EN.input U1.10.PA4.output"}
    g = _graph(_renamed(nets, {"BUCK_EN": "3V3_EN"}))
    power = build_power_tree(g)
    assert "3V3_EN" not in power["sources"]
    edges = build_enable_tree(g, causality=power["causality"])["active_edges"]
    assert [(e["driver"], e["target"]) for e in edges] == [("U1", "U5")]


@pytest.mark.parametrize(("name", "kind"), [
    *((n, "signal") for n in (
        "3V3_EN", "5V_EN", "VDD_EN", "VCP_TX", "VCP_RX", "V24_RX", "VSYNC", "VALVE_CTRL",
        "VBUS_DET", "+5V_PG", "VBAT_SENSE", "VBAT_ADC", "VOUT_FB", "VDD_PG_N", "GND_SENSE",
        "/pwr/3V3_EN", "BUCK_EN", "Net-(U1-VDD)")),
    *((n, "ground") for n in ("GND", "VSS", "VSSA", "0V", "GND1", "GNDPWR", "PGND2", "GND_ISO",
                              "/a/VSS", "0V0")),
    *((n, "power") for n in (
        "+3V3", "VDD33", "VCC3V3", "P3V3", "P12V", "+3.3VA", "+3V3A", "VDD", "VBUS", "VMOTOR",
        "VIN_RAW", "VREF_ADC", "+3V0_Display", "0V9", "3V3_SW", "VDD_INT", "3V3_ALWAYS_ON",
        # the supply of the block it names, not a signal of it
        "VDD_TX", "AVDD_CLK"))])
def test_what_a_name_says(name, kind):
    assert classify_net(name) == kind


@pytest.mark.parametrize("name", [
    "PWR_GND", "SENSOR_GND", "USB_GND", "ANALOG_GND", "PSADC_AGND", "SELV_GND", "power_GND",
    "/io/USB_GND", "MOTOR_PGND2", "PWR_GND_1", "ADC_GND", "USB_SHIELD_GND",
    # read as supplies before: a rail's word in front of its return
    "VBUS_GND", "VIN_GND", "+12V_GND", "5V_GND"])
def test_a_ground_named_behind_its_block_is_a_ground(name):
    """#1353: no Ground class and no pour otherwise."""
    assert classify_net(name) == "ground"


@pytest.mark.parametrize("name", [
    # the return of a measurement, taken to one point and never poured
    "SENSE_GND", "ISENSE_GND", "ISNS1_GND", "I_SENSE_GND", "VFB_GND", "KELVIN_GND", "CS_GND",
    # a signal about a ground
    "GND_SENSE", "EN_GND", "GND_DET", "USB_GND_DET", "PWR_GND_FAULT_N",
    # what a midpoint or a statement about a net says
    "VIRTUAL_GND", "VIRT_GND", "V_GND", "REF_GND", "SHORT_TO_GND", "NO_GND",
    # KiCad's own names: the pin is called GND, the net is not the board's ground
    "Net-(U1-GND)", "Net-(U1-PWR_GND)", "unconnected-(BUS1-GND-Pad10)", "unconnected-(U1-A_GND)",
    "BACKGND", "USB_GNDX", "GND/USB_DP"])
def test_a_name_that_only_contains_a_ground_is_none(name):
    assert classify_net(name) != "ground"


@pytest.mark.parametrize(("name", "volts"), [
    ("+3.3VA", 3.3), ("+3V3A", 3.3), ("VDD33", 3.3), ("VCC3V3", 3.3), ("P3V3", 3.3),
    ("VCC_3V3", 3.3), ("VDD18", 1.8), ("VDDIO1V8", 1.8), ("+5VUSB", 5.0), ("VDDA_3.3V", 3.3),
    # 1.2 V or 12 V; the fifth supply or 5 V; no voltage at all; no rail
    ("VDD12", None), ("VDD5", None), ("VDD", None), ("N3", None), ("3V3_EN", None),
    ("GPIO5V_TOL", None), ("VIN33", None)])
def test_the_voltage_a_name_states(name, volts):
    assert infer_rail_voltage(name) == volts


def _kind(name: str, pins: str) -> tuple[str, str]:
    return net_kind(NetGraph.from_describe(_described({name: pins})), name)


def test_the_pins_decide_where_the_name_does_not():
    assert _kind("N3", "U1.16.VDD.power_in U3.8.VDD.power_in") == ("power", "pins")
    assert _kind("N3", "U1.16.VDD.power_in U2.5.VOUT.power_out") == ("power", "pins")
    assert _kind("N2", "U1.15.VSS.power_in U3.1.GND.power_in") == ("ground", "pins")
    # one supply pin behind a GPIO is a switched load, one ground pin may sit on a shunt
    assert _kind("SENSOR_PWR", "U1.9.PA3.output U3.8.VDD.power_in") == ("signal", "rule")
    assert _kind("LOW_SIDE", "U3.1.GND.power_in R3.1.~.passive") == ("signal", "rule")
    # "starts with V" and driven by a pin; the same name on supply pins, or on none
    assert _kind("VALVE_A", "U1.9.PA3.output TP1.1.1.passive") == ("signal", "rule")
    assert _kind("VIDLE", "U1.9.PA3.output TP1.1.1.passive") == ("signal", "pins")
    assert _kind("VMOTOR", "U3.8.VDD.power_in TP1.1.1.passive") == ("power", "rule")
    # a real supply or signal name is not overruled
    assert _kind("VDD", "U1.9.PA3.output") == ("power", "rule")
    assert _kind("3V3_EN", "U1.16.VDD.power_in U3.8.VDD.power_in") == ("signal", "rule")


def test_a_voltage_given_by_the_caller_wins_over_pins_and_name():
    d = _renamed(NODE, {"GND": "N2"})
    assert _graph(d).net_kind("N2") == "ground"
    assert _graph(d, {"N2": -5}).net_tags["N2"].voltage_nominal_v == -5
    with pytest.raises(ValueError, match="ground net"):
        _graph(_renamed(NODE, {"GND": "VSS"}), {"VSS": 3.3})


# --- SCH-06: a rail with no readable voltage --------------------------------------

@pytest.mark.parametrize(("rx", "tx"), [("USART1_RX", "USART1_TX"), ("VCP_RX", "VCP_TX"),
                                        ("V24_RX", "V24_TX"), ("N1", "N2")])
def test_a_crossing_is_found_under_every_signal_name(rx, tx):
    d = _renamed(NODE, {"USART1_RX": rx, "USART1_TX": tx})
    assert {v["net"] for v in check_voltage_mismatch(_graph(d))["violations"]} == {rx, tx}
    assert _row(d, "voltage_mismatches")["status"] == "findings"


@pytest.mark.parametrize("rail", ["+3V3", "VCC_3V3", "+3.3VA", "+3V3A", "VDD33", "VCC3V3", "P3V3"])
def test_a_crossing_is_found_under_every_rail_name_that_states_a_voltage(rail):
    rep = check_voltage_mismatch(_graph(_renamed(NODE, {"+3V3": rail})))
    assert rep["violation_count"] == 2 and rep["not_assessed"] == []


@pytest.mark.parametrize("rail", ["VDD", "N3", "VDD12"])
def test_a_rail_with_no_voltage_is_named_and_not_passed(rail):
    d = _renamed(NODE, {"+3V3": rail})
    rep = check_voltage_mismatch(_graph(d))
    assert rep["violation_count"] == 0
    assert rep["not_assessed"] == [{
        "ref": "U1", "rail": rail, "nets": ["USART1_RX", "USART1_TX"],
        "needs": [f"rail_voltages.{rail}"]}]
    row = _row(d, "voltage_mismatches")
    assert row["status"] == "partly_assessed"
    assert row["reason"].startswith(
        f"2 signal net(s) not compared: the voltage of rail '{rail}' (U1) is not known.")
    # what it asks for settles it
    assert check_voltage_mismatch(_graph(d, {rail: 3.3}))["violation_count"] == 2
    assert check_voltage_mismatch(_graph(d, {rail: 5.0}))["violation_count"] == 0


def test_a_part_with_nothing_to_compare_is_not_listed():
    """U3 is on the unknown rail and shares no signal with another powered part."""
    rep = check_voltage_mismatch(_graph(_renamed(NODE, {"+3V3": "VDD"})))
    assert "U3" not in {r["ref"] for r in rep["not_assessed"]}


def test_a_board_whose_rails_are_all_known_stays_clean():
    nets = {**NODE, "VBUS": "U2.1.VIN.power_in",
            "+3V3": NODE["+3V3"] + " U4.16.VCC.power_in U6.8.VCC.power_in"}
    d = _described(nets)
    assert check_voltage_mismatch(_graph(d))["not_assessed"] == []
    assert _row(d, "voltage_mismatches")["status"] == "no_findings"


def _two_supplies(unknown_pin: str) -> dict:
    """The MCU on VBUS, like the UART chip, and with a second supply on a rail ``VDD``."""
    nets = {**NODE, "+3V3": "U3.8.VDD.power_in U2.5.VOUT.power_out",
            "VBUS": NODE["VBUS"] + " U1.5.VBAT.power_in",
            "VDD": f"U1.16.{unknown_pin}.power_in"}
    return _described(nets)


@pytest.mark.parametrize("pin", ["VDDIO", "IOVDD", "VCCIO", "VDDIO2", "VDRIVE"])
def test_an_unknown_io_supply_is_listed_though_another_supply_is_known(pin):
    """The owner's decision of 2027-01-01: 5 V against the MCU's 5 V supply said nothing about
    its I/O pins, and read as no finding."""
    d = _two_supplies(pin)
    rep = check_voltage_mismatch(_graph(d))
    assert rep["violation_count"] == 0
    assert rep["not_assessed"] == [{
        "ref": "U1", "rail": "VDD", "nets": ["USART1_RX", "USART1_TX"],
        "needs": ["rail_voltages.VDD"], "io_supply_pins": ["16"],
        "compared_by": {"VBUS": 5.0}}]
    row = _row(d, "voltage_mismatches")
    assert row["status"] == "partly_assessed" and row["not_compared_parts"] == ["U1"]
    assert "I/O supply 'VDD' (U1)" in row["reason"]
    assert 'rail_voltages={"VDD": <volts>}' in row["reason"]
    # what it asks for settles it
    assert check_voltage_mismatch(_graph(d, {"VDD": 3.3}))["violation_count"] == 2
    settled = check_voltage_mismatch(_graph(d, {"VDD": 5.0}))
    assert settled["violation_count"] == 0 and settled["not_assessed"] == []


@pytest.mark.parametrize("pin", ["VDDA", "VDD", "VCAP", "VSSIO"])
def test_an_unknown_supply_of_another_name_is_not_listed(pin):
    d = _two_supplies(pin)
    assert check_voltage_mismatch(_graph(d))["not_assessed"] == []
    assert _row(d, "voltage_mismatches")["status"] == "no_findings"


def test_a_finding_by_the_known_supply_is_kept_beside_the_open_question():
    """The known supply is a 1.1 V core: what it finds stands, and the I/O supply is asked for."""
    nets = {**NODE, "+1V1": "U1.5.DVDD.power_in", "VDD": "U1.16.IOVDD.power_in",
            "+3V3": "U3.8.VDD.power_in U2.5.VOUT.power_out"}
    rep = check_voltage_mismatch(_graph(_described(nets)))
    assert rep["violation_count"] == 2
    assert [r["compared_by"] for r in rep["not_assessed"]] == [{"+1V1": 1.1}]


def _mcu_supplies(**pins: str) -> dict:
    """NODE with the MCU's supply pins on the nets given, ``{net: pin}``."""
    nets = {**NODE, "+3V3": "U3.8.VDD.power_in U2.5.VOUT.power_out"}
    for net, pin in pins.items():
        nets[net] = f"U1.{pin}.power_in {nets.get(net, '')}".strip()
    return _described(nets)


@pytest.mark.parametrize("ground", ["GND", "VSS", "GND_ISO"])
@pytest.mark.parametrize("pin", ["VDDIO2", "VIO"])
def test_an_io_supply_tied_to_ground_is_no_rail_of_unknown_voltage(pin, ground):
    """#1354: an unused I/O bank. ``rail_voltages`` refuses a ground net, so the row asked for
    what nobody can give. The clean circuit has the MCU on VBUS, as the UART chip is."""
    nets = {**NODE, "+3V3": "U3.8.VDD.power_in U2.5.VOUT.power_out",
            "VBUS": NODE["VBUS"] + " U1.16.VDD.power_in",
            "GND": NODE["GND"] + f" U1.5.{pin}.power_in"}
    d = _renamed(nets, {"GND": ground})
    assert _graph(d).net_kind(ground) == "ground"
    rep = check_voltage_mismatch(_graph(d))
    assert rep["violation_count"] == 0 and rep["not_assessed"] == []
    assert _row(d, "voltage_mismatches")["status"] == "no_findings"


def test_a_grounded_supply_is_not_asked_for_beside_an_unknown_one():
    d = _mcu_supplies(GND="5.VDDIO", VDD="16.VDD")
    [row] = check_voltage_mismatch(_graph(d))["not_assessed"]
    assert (row["rail"], row["needs"]) == ("VDD", ["rail_voltages.VDD"])
    assert _row(d, "voltage_mismatches")["reason"].endswith('rail_voltages={"VDD": <volts>}')


def test_a_part_with_every_supply_on_ground_is_named_without_asking_for_a_voltage():
    """Not compared, so not passed; but no voltage of GND would settle it."""
    d = _mcu_supplies(GND="16.VDD")
    [row] = check_voltage_mismatch(_graph(d))["not_assessed"]
    assert (row["ref"], row["rail"], row["needs"]) == ("U1", "GND", [])
    said = _row(d, "voltage_mismatches")
    assert said["status"] == "partly_assessed" and said["not_compared_parts"] == ["U1"]
    assert "every supply pin of the part is tied to ground, net 'GND' (U1)" in said["reason"]
    assert "rail_voltages" not in said["reason"]


# --- the reference board ------------------------------------------------------------

def test_solar_charger_net_kinds_are_what_they_were():
    """Recorded on main before #853 from the same netlist."""
    from silkrein.core.schematic import describe_project
    was = json.loads((Path(__file__).parent / "fixtures" / "net_kinds_853"
                      / "solar_charger.json").read_text())
    try:
        described = describe_project(REPO / "solar_charger" / "solar_charger.kicad_sch")
    except (FileNotFoundError, RuntimeError) as exc:
        pytest.skip(f"kicad-cli is needed to read the netlist: {exc}")
    g = _graph(described)
    now = {n: t.kind for n, t in g.net_tags.items() if t.kind != "signal"}
    assert now == was["not_signal"]
    assert len(g.net_tags) == was["nets"]
