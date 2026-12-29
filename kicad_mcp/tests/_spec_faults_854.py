"""The sensor board of #854 and one way to break it per rule. Shared by the rule tests and
by ``test_spec_check_366``, whose table wants a seeded defect for every rule."""
from __future__ import annotations

import copy
from collections.abc import Callable

C0603, R0603 = "Capacitor_SMD:C_0603_1608Metric", "Resistor_SMD:R_0603_1608Metric"
HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x{:02d}_P2.54mm_Vertical"


def _board() -> dict:
    return {
        "parts": [
            {"ref": "J1", "symbol": "Connector_Generic:Conn_01x04", "value": "IO",
             "footprint": HEADER.format(4)},
            {"ref": "U1", "symbol": "Sensor:BME280", "value": "BME280", "footprint":
             "Package_LGA:Bosch_LGA-8_2.5x2.5mm_P0.65mm_ClockwisePinNumbering"},
            {"ref": "C1", "symbol": "Device:C", "value": "100nF", "footprint": C0603},
            {"ref": "R1", "symbol": "Device:R", "value": "4.7k", "footprint": R0603},
            {"ref": "R2", "symbol": "Device:R", "value": "4.7k", "footprint": R0603}],
        "nets": [
            {"name": "+3V3", "nodes": [["J1", "1"], ["U1", "8"], ["U1", "6"], ["U1", "2"],
                                       ["C1", "1"], ["R1", "1"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U1", "1"], ["U1", "7"], ["U1", "5"],
                                      ["C1", "2"]]},
            {"name": "SDA", "nodes": [["J1", "3"], ["U1", "3"], ["R1", "2"]]},
            {"name": "SCL", "nodes": [["J1", "4"], ["U1", "4"], ["R2", "2"]]}]}


def part(spec: dict, ref: str) -> dict:
    return next(p for p in spec["parts"] if p["ref"] == ref)


def net(spec: dict, name: str) -> dict:
    return next(n for n in spec["nets"] if n["name"] == name)


def sensor(*edits: Callable[[dict], object]) -> dict:
    """The sensor board, which has no fault, after ``edits``."""
    spec = copy.deepcopy(_board())
    for edit in edits:
        edit(spec)
    return spec


def cut(ref: str, *pins: str) -> Callable[[dict], None]:
    """Take the pins off their nets."""
    def edit(spec):
        for n in spec["nets"]:
            n["nodes"] = [x for x in n["nodes"] if not (x[0] == ref and x[1] in pins)]
    return edit


def join(name: str, *nodes: tuple[str, str]) -> Callable[[dict], None]:
    """Put the nodes on net ``name``, off the net they were on."""
    def edit(spec):
        for ref, pin in nodes:
            cut(ref, pin)(spec)
        if name not in {n["name"] for n in spec["nets"]}:
            spec["nets"].append({"name": name, "nodes": []})
        net(spec, name)["nodes"] += [list(n) for n in nodes]
    return edit


def put(ref: str, **keys) -> Callable[[dict], None]:
    return lambda spec: part(spec, ref).update(keys)


#: rule -> (the board with the fault, the words its message must have)
FAULTS: dict[str, tuple[dict, tuple[str, ...]]] = {
    "structure.supply_pin_unwired": (sensor(cut("U1", "8")), ("U1.8 (VDD)", '["U1", "8"]')),
    "structure.supply_pin_doubtful": (
        sensor(put("U1", symbol="Power_Protection:USBLC6-2SC6", value="USBLC6",
                   footprint="Package_TO_SOT_SMD:SOT-23-6"), cut("U1", "7", "8", "5")),
        ("U1.5 (VBUS)",)),
    "structure.pin_not_in_spec": (
        sensor(lambda s: s["parts"].append(
            {"ref": "J2", "symbol": "Connector_Generic:Conn_01x02", "value": "OUT",
             "footprint": HEADER.format(2)}), join("+3V3", ("J2", "1"))),
        ("J2.2", "no-connect")),
    "structure.node_without_pad": (sensor(join("SDA", ("R1", "7"))), ("R1", "7 (SDA)")),
    "structure.part_shorted": (sensor(join("+3V3", ("R1", "2"))), ("R1", "'+3V3'")),
    "netplan.rail_without_source": (
        sensor(join("+3.3V", ("U1", "8"), ("U1", "6"), ("C1", "1"))),
        ("'+3.3V'", "U1.8 (VDD)", "C1.1", "'+3V3'", "driven_external")),
    "netplan.rail_source_unknown": (sensor(cut("J1", "1", "2")), ("'+3V3'",)),
    "netplan.rail_spelled_twice": (
        sensor(join("3.3V", ("R1", "1"), ("R2", "1"))), ("'+3V3'", "'3.3V'")),
    "netplan.names_differ_by_case": (
        sensor(join("Sda", ("R1", "2"), ("J1", "3"))), ("'SDA'", "'Sda'")),
    "parts.symbol_not_found": (
        sensor(put("U1", symbol="Sensor:BME999")), ("Sensor:BME999", "BME280")),
    "parts.value_unreadable": (sensor(put("R1", value="banana")), ("R1", "banana")),
    "parts.value_wrong_unit": (sensor(put("R1", value="10uF")), ("R1", "farad")),
}
