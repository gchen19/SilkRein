"""Two parts at one I2C address on one bus (#876).

The address of a part comes from the caller or from the built-in table of
:mod:`silkrein.firmware.firmware.i2c_known` and its strap pins, which names the datasheets it
was taken from. A part not in the table is ``not_assessed``, never taken as free of conflict.

A device is a part with a data pin and a clock pin, by their NAMES (SDA / SDI, SCL / SCK);
what the nets are called does not matter, nor does it for the straps: a ground or a supply is
one by the pins on it (``check_rows.net_role``). Two devices share a bus when they share both lines,
a series resistor of at most 1 kohm included. Parts behind a multiplexer sit on its own
channels, so they are on other nets and never meet here.

SDI and SCK are SPI names too. A part with a chip select is on I2C only if that pin is held at
a supply; with the pin anywhere else it is left out and named, so two sensors on one SPI bus
are no conflict.

Not seen: a part on the far side of a level shifter or a bus buffer that does not separate
the segments, and what plugs into a connector (``connectors`` names those on the bus).
"""
from __future__ import annotations

import re
from itertools import combinations

from silkrein.analysis.analysis.check_rows import (
    bare_pin_name,
    finding,
    fine,
    net_role,
    report,
    unknown,
)
from silkrein.analysis.analysis.connector_protection import (
    _is_connector,
    _is_dnp,
    _is_test_point,
    _passive_kind,
)
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.i2c_pullups import _series_nets
from silkrein.firmware.firmware.i2c_eeprom import _SPAN, eeprom_entry
from silkrein.firmware.firmware.i2c_known import i2c_address

_DATA, _CLOCK = {"SDA", "SDI"}, {"SCL", "SCK", "SCLK"}
_SELECT = {"CS", "CSB", "NCS", "CSN", "SS", "NSS", "SSN"}
#: Libraries of parts that lead a bus; one that answers on it has a ``i2c_addresses`` entry.
_CONTROLLER = re.compile(r"(?:MCU|RF_Module|CPU|FPGA|SoC)", re.IGNORECASE)


def _pins(graph: NetGraph) -> dict[str, list[dict]]:
    """``{ref: [{num, name, net}]}``."""
    out: dict[str, list[dict]] = {}
    for net, nodes in graph.nets.items():
        for n in nodes:
            out.setdefault(n["ref"], []).append(
                {"num": str(n["pin"]), "name": bare_pin_name(n), "net": net})
    return out


def _with(pins: list[dict], words: set[str]) -> dict | None:
    """The pin with one of ``words`` as a whole part of its name (``SDA/SDI``)."""
    return next((p for p in pins if words & set(re.split(r"[^A-Z0-9]+", p["name"]))), None)


def _spread(value: str, addresses: list[int]) -> frozenset[int]:
    """Every address the part answers at: larger 24-series EEPROMs take several."""
    rom = eeprom_entry((value or "").upper())
    if rom is None:
        return frozenset(addresses)
    model = rom["compatible"].removeprefix("atmel,24c")
    if not rom["straps"]:
        steps = range(8)
    elif model == "1025":
        steps = (0, 4)
    else:
        steps = range(_SPAN.get(model, 1))
    return frozenset(a + s for a in addresses for s in steps)


def _device(graph: NetGraph, ref: str, pins: list[dict], given: dict[str, int]) -> dict | None:
    """``{ref, value, bus, addresses, basis}``: ``addresses`` is a set that is exact when
    ``sure``, ``None`` when nothing is known; ``bus`` is ``None`` when it may be SPI."""
    comp = graph.components.get(ref, {})
    if (_is_dnp(comp) or _is_test_point(comp) or _is_connector(comp) or _passive_kind(comp)
            or (ref not in given and _CONTROLLER.match(comp.get("lib_id") or ""))):
        return None
    data, clock = _with(pins, _DATA), _with(pins, _CLOCK)
    if not data or not clock or data["net"] == clock["net"]:
        return None
    value = str(comp.get("value") or "")
    # unordered: a part with its two lines exchanged is still on this bus
    bus = tuple(sorted(_series_nets(graph, p["net"])[0] for p in (data, clock)))
    out = {"ref": ref, "value": value, "bus": bus, "sure": False, "addresses": None}
    if ref in given:
        return {**out, "addresses": frozenset({given[ref]}), "sure": True, "basis": "stated"}
    select = _with(pins, _SELECT)
    if select and net_role(graph, select["net"]) != "power":
        return {**out, "bus": None, "line": bus, "basis": f"its {select['name']} pin is on "
                f"{select['net']}, not held at a supply: it may be on SPI"}
    # the table reads a strap by the rail's name; here the pins have said what the net is
    rails = {"ground": "GND", "power": "VDD"}
    net_of = {p["num"]: rails.get(net_role(graph, p["net"]), p["net"]) for p in pins}
    found = i2c_address(value, pins, net_of, data["net"], clock["net"],
                        power=frozenset(rails.values()))
    if found is None:
        return {**out, "basis": f"{value or 'this part'} is not in the built-in address table"}
    sure = found["address"] is not None
    return {**out, "sure": sure, "basis": found["basis"],
            "addresses": _spread(value, [found["address"]] if sure else found["candidates"])}


def _pair(a: dict, b: dict) -> dict | None:
    """The row for two devices on one bus that meet or may meet; ``None`` when they cannot."""
    refs = {"refs": [a["ref"], b["ref"]]}
    vague = [d for d in (a, b) if not d["sure"]]
    if not vague:
        both = a["addresses"] & b["addresses"]
        return {**refs, **finding(
            f"{a['ref']} ({a['value']}) and {b['ref']} ({b['value']}) both answer at "
            f"0x{min(both):02X} on one I2C bus. Change an address strap, or put one of them on "
            "another bus or behind a multiplexer")} if both else None
    if all(d["addresses"] for d in (a, b)) and not a["addresses"] & b["addresses"]:
        return None
    return {**refs, **unknown("; ".join(f"{d['ref']}: {d['basis']}" for d in vague),
                              *(f"i2c_addresses.{d['ref']}" for d in vague))}


def _checked_addresses(graph: NetGraph, given: dict[str, int] | None) -> dict[str, int]:
    for ref, address in (given or {}).items():
        if ref not in graph.components:
            msg = f"i2c_addresses names no part: {ref}"
            raise ValueError(msg)
        if isinstance(address, bool) or not isinstance(address, int) \
                or not 0x08 <= address <= 0x77:
            msg = (f"i2c_addresses[{ref!r}] must be a 7-bit address from 8 to 119 "
                   f"(0x08 to 0x77), without the read/write bit, not {address!r}")
            raise ValueError(msg)
    return dict(given or {})


def _bus_row(graph: NetGraph, bus: tuple[str, str], on_it: list[dict]) -> dict:
    line = _series_nets(graph, bus[0])
    connectors = sorted({n["ref"] for net in line for n in graph.nodes_on(net)
                         if _is_connector(graph.components.get(n["ref"], {}))})
    return {"nets": list(bus), "connectors": connectors, "devices": [
        {"ref": d["ref"], "value": d["value"], "basis": d["basis"],
         "addresses": [f"0x{x:02X}" for x in sorted(d["addresses"] or ())]} for d in on_it]}


def check_i2c_addresses(graph: NetGraph, *,
                        i2c_addresses: dict[str, int] | None = None) -> dict:
    """Which devices on one I2C bus of an annotated ``graph`` answer at the same address.

    ``i2c_addresses`` is ``{"U3": 0x76}``, 7-bit, and wins over the built-in table.
    ``{status, pairs, findings, not_assessed, buses}``: a row per pair of devices that meets,
    or that may, with what would settle it. ``buses`` lists every device and its address.
    Raises ``ValueError`` on a part that is not there or an address that is none."""
    given = _checked_addresses(graph, i2c_addresses)
    devices = [d for ref, pins in sorted(_pins(graph).items())
               if (d := _device(graph, ref, pins, given))]
    by_bus: dict[tuple, list[dict]] = {}
    for d in devices:
        if d["bus"]:
            by_bus.setdefault(d["bus"], []).append(d)
    rows, buses = [], []
    for bus, on_it in sorted(by_bus.items()):
        pairs = list(combinations(on_it, 2))
        met = [{"net": bus[0], **row} for a, b in pairs if (row := _pair(a, b))]
        rows += met
        if len(pairs) > len(met):
            rows.append({"net": bus[0], "refs": [d["ref"] for d in on_it],
                         **fine(pairs_apart=len(pairs) - len(met))})
        buses.append(_bus_row(graph, bus, on_it))
    for d in devices:       # beside another device, one that may be SPI is an open question
        if not d["bus"] and any(o is not d and d["line"] in (o["bus"], o.get("line"))
                                and o["bus"] for o in devices):
            rows.append({"net": d["line"][0], "refs": [d["ref"]],
                         **unknown(f"{d['ref']}: {d['basis']}", f"i2c_addresses.{d['ref']}")})
    out = report("pairs", rows, "no two parts with a data and a clock pin (SDA / SDI, "
                                "SCL / SCK) on one I2C bus")
    return {**out, "buses": buses}


__all__ = ["check_i2c_addresses"]
