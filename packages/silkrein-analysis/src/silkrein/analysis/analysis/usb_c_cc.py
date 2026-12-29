"""USB-C: does each CC pin of the connector have the resistor its role needs (#876)?

A source sees that something is plugged in by the pull-down Rd on a CC pin, and only then
turns VBUS on. With the wrong resistor, or none, a board gets no power from a USB-C
charger, while a USB-A to C cable, which does not wait for it, still works on the bench.

The figures are those of the USB Type-C specification as ST's application note AN5225
rev 7 quotes them, tables 5 and 6 (the specification itself could not be fetched when this
was written)::

    device (sink), pull-down Rd     5.1 k +-10 %   can tell what current is offered
                                    5.1 k +-20 %   allowed, but cannot tell
    host (source), pull-up Rp       to 4.75-5.5 V  56 k +-20 %, 22 k +-5 %, 10 k +-5 %
                                    to 3.3 V +-5 % 36 k +-20 %, 12 k +-5 %, 4.7 k +-5 %

The same note asks for Rd on both CC1 and CC2, so one resistor for the two joined pins is a
finding too: an e-marked cable puts its own Ra on the second pin, across that resistor.

A CC pin is known by its name or by its pad (A5, B5), never by its net. The return is ground
when the net is one, or when the connector's own ground pins are on it; likewise VBUS.

Not judged: a pin with another part on it that may set the termination (a USB-PD controller,
an MCU pin, a transistor). Whether the board means to be a host or a device is not on a
schematic, so a correct Rp passes on a board that should have been a device.
"""
from __future__ import annotations

import re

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
    _ohms,
    _passive_kind,
    _prefix,
    _protection,
)
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.i2c_pullups import _far_net, _rail_voltage
from silkrein.analysis.analysis.rail_voltages import match_rail_voltages

RD_OHM, RD_TOLERANCE, RD_LOOSE = 5100.0, 0.10, 0.20
#: ``(lowest V, highest V, ((ohm, tolerance, what it offers), ...))`` of the pull-up rail
RP = ((4.75, 5.5, ((56e3, 0.20, "default USB"), (22e3, 0.05, "1.5 A"), (10e3, 0.05, "3 A"))),
      (3.135, 3.465, ((36e3, 0.20, "default USB"), (12e3, 0.05, "1.5 A"),
                      (4.7e3, 0.05, "3 A"))))
_EPS = 1e-9

_CC = re.compile(r"CC[12]?")
_USB_C = re.compile(r"USB[-_ ]?(?:3\.\d[-_ ])?(?:TYPE[-_ ]?)?C(?![A-Z0-9])|TYPE[-_ ]?C(?![A-Z0-9])",
                    re.IGNORECASE)
_PLUG = re.compile(r"plug", re.IGNORECASE)
#: Pads of the 24-pin connector, for a graph whose pins have no names.
_PADS = {"A5": "CC1", "B5": "CC2"}
_GROUND_PADS, _VBUS_PADS = {"A1", "A12", "B1", "B12"}, {"A4", "A9", "B4", "B9"}


def _names(graph: NetGraph) -> dict[str, dict[str, str]]:
    """``{ref: {pad: bare pin name}}``."""
    out: dict[str, dict[str, str]] = {}
    for nodes in graph.nets.values():
        for n in nodes:
            out.setdefault(n["ref"], {})[str(n["pin"])] = bare_pin_name(n)
    return out


def _cc_pins(comp: dict, pins: dict[str, str]) -> dict[str, str] | None:
    """``{pad: CC1 | CC2 | CC}`` of a USB-C connector, ``None`` for any other part."""
    if _prefix(comp.get("ref", "")) in ("U", "IC"):
        return None
    text = f"{comp.get('lib_id')} {comp.get('footprint')} {comp.get('value')}"
    named = {pad: name for pad, name in pins.items() if _CC.fullmatch(name)}
    if named and (_is_connector(comp) or _USB_C.search(text) or set(named) == set(_PADS)):
        return named
    if not _USB_C.search(text) or not (_is_connector(comp) or set(_PADS) & set(pins)):
        return None
    if any(pins.values()):
        return {}
    return {pad: name for pad, name in _PADS.items() if pad in pins}


class _Port:
    """One USB-C connector and what is on each of its CC pins."""

    def __init__(self, graph: NetGraph, ref: str, names: dict, rails: dict[str, float]):
        self.graph, self.ref, self.names, self.rails = graph, ref, names, rails

    def _own(self, net: str, word: str, pads: set[str]) -> bool:
        """Whether the connector's own pins of this name (or pad, if unnamed) are on ``net``."""
        pins = self.names[self.ref]
        unnamed = not any(pins.values())
        return any(n["ref"] == self.ref and (
            pins[str(n["pin"])].startswith(word) or (unnamed and str(n["pin"]) in pads))
            for n in self.graph.nodes_on(net))

    def _far(self, net: str) -> tuple[str, float | None]:
        """``("ground" | "rail" | "other", volts)`` of a resistor's far net."""
        if net_role(self.graph, net) == "ground" or self._own(net, "GND", _GROUND_PADS):
            return "ground", None
        if self._own(net, "VBUS", _VBUS_PADS):
            return "rail", self.rails.get(net, 5.0)
        if net_role(self.graph, net) == "power":
            return "rail", _rail_voltage(self.graph, net, self.rails)
        return "other", None

    def _others(self, net: str) -> tuple[list[tuple[str, str]], list[str], list[str]]:
        """``(resistors with their far net, parts that may set the level, not fitted)``."""
        resistors, active, absent = [], [], []
        for ref in sorted({n["ref"] for n in self.graph.nodes_on(net)} - {self.ref}):
            comp = self.graph.components.get(ref, {"ref": ref})
            mine = [self.names[ref][str(n["pin"])] for n in self.graph.nodes_on(net)
                    if n["ref"] == ref]
            kind = _passive_kind(comp)
            if _is_dnp(comp):
                absent.append(ref)
            elif _is_test_point(comp) or kind == "C":
                continue
            elif kind == "R" and (far := _far_net(self.graph, ref, net)):
                resistors.append((ref, far))
            elif any("CC" in m for m in mine) or not _protection(comp, len(self.names[ref])):
                active.append(ref)
        return resistors, active, absent

    def judge(self, net: str) -> dict:
        resistors, active, absent = self._others(net)
        fitted = {"resistors": [r for r, _far in resistors]}
        if active:
            return unknown(
                f"{', '.join(active)} is on this pin too and may set its termination",
                f"the CC termination {active[0]} has, from its datasheet", **fitted)
        if not resistors:
            why = f" ({', '.join(absent)} is marked as not fitted)" if absent else ""
            return finding(
                f"no resistor on this CC pin{why}. A USB-C source then never turns VBUS on "
                "for this board. A device needs 5.1 k to ground on each of CC1 and CC2",
                **fitted)
        bad = [f"{r} ({self.graph.components[r].get('value')})" for r, _far in resistors
               if not _ohms(self.graph.components[r].get("value"))]
        if bad:
            return unknown(f"the value of {', '.join(bad)} could not be read",
                           f"a value in ohms for {bad[0].split()[0]}", **fitted)
        ends = {self._far(far) for _r, far in resistors}
        ohms = 1 / sum(1 / _ohms(self.graph.components[r].get("value"))
                       for r, _far in resistors)
        fitted["ohms"] = round(ohms, 1)
        if len(ends) > 1:
            return unknown("its resistors go to more than one place, so its role is not known",
                           "one pull-up or one pull-down", **fitted)
        end, volts = ends.pop()
        return self._pull(end, volts, ohms, resistors, fitted)

    def _pull(self, end: str, volts: float | None, ohms: float, resistors: list,
              fitted: dict) -> dict:
        names, far = ", ".join(r for r, _f in resistors), resistors[0][1]
        if end == "other":
            return unknown(f"{names} goes to {far}, which is no known ground or supply",
                           f"what drives {far}", **fitted)
        if end == "ground":
            return _pull_down(names, ohms, fitted)
        if volts is None:
            return unknown(f"the voltage of {far}, the rail of pull-up {names}, is not known",
                           f"rail_voltages.{far}", role="source", **fitted)
        return _pull_up(names, far, volts, ohms, fitted)


def _off(ohms: float, nominal: float) -> float:
    return abs(ohms / nominal - 1) - _EPS


def _pull_down(names: str, ohms: float, fitted: dict) -> dict:
    row = {"role": "sink", **fitted}
    if _off(ohms, RD_OHM) <= RD_TOLERANCE:
        return fine(**row)
    if _off(ohms, RD_OHM) <= RD_LOOSE:
        return fine(note="more than 10 % from 5.1 k: allowed only for a device that does not "
                         "measure how much current the source offers", **row)
    swap = next((f" {ohms / 1e3:g} k is a pull-up of a source, not a pull-down."
                 for _lo, _hi, table in RP for r, tol, _w in table
                 if _off(ohms, r) <= tol and r > RD_OHM), "")
    return finding(f"{names} pulls this CC pin down with {ohms / 1e3:.4g} k; a device needs "
                   f"5.1 k +-10 %.{swap} A source may not see the board and leave VBUS off",
                   **row)


def _pull_up(names: str, rail: str, volts: float, ohms: float, fitted: dict) -> dict:
    row = {"role": "source", "rail": rail, "rail_v": volts, **fitted}
    table = next((t for lo, hi, t in RP if lo - _EPS <= volts <= hi + _EPS), None)
    if table is None:
        return finding(f"{names} pulls this CC pin up to {rail} ({volts:g} V); the "
                       "specification gives a pull-up only to 5 V or 3.3 V", **row)
    offer = next((what for r, tol, what in table if _off(ohms, r) <= tol), None)
    if offer:
        return fine(offers=offer, **row)
    allowed = ", ".join(f"{r / 1e3:g} k" for r, _t, _w in table)
    return finding(f"{names} pulls this CC pin up to {rail} ({volts:g} V) with "
                   f"{ohms / 1e3:.4g} k; a source uses one of {allowed} there, and a device "
                   "5.1 k to ground instead", **row)


def _connector(graph: NetGraph, names: dict, ref: str, rails: dict) -> list[dict]:
    pins = names[ref]
    cc = _cc_pins(graph.components[ref], pins)
    if cc is None:
        return []
    text = f"{graph.components[ref].get('lib_id')} {graph.components[ref].get('footprint')}"
    plug = "VCONN" in pins.values() or bool(_PLUG.search(text))
    if not cc:
        return [{"ref": ref, **unknown("a USB-C connector whose CC pins are not in the netlist",
                                       "pins named CC1 and CC2")}]
    port = _Port(graph, ref, names, rails)
    nets = {pad: graph.net_of(ref, pad) for pad in sorted(cc)}
    if len(cc) > 1 and len(set(nets.values())) == 1 and not plug:
        return [{"ref": ref, "pin": "/".join(nets), "net": next(iter(nets.values())), **finding(
            f"{' and '.join(cc[p] for p in nets)} are joined. Each needs a resistor of its own: "
            "an e-marked cable puts its own load on the second pin, and the source then does "
            "not see a device")}]
    rows = [{"ref": ref, "pin": pad, "name": cc[pad], "net": net, **port.judge(net)}
            for pad, net in nets.items()]
    if plug and len(rows) > 1:      # a plug wires one CC; the other contact is VCONN's
        rows = [r for r in rows if r.get("resistors") or r["status"] != "findings"] or rows[:1]
    if {r.get("role") for r in rows} >= {"sink", "source"}:
        rows.append({"ref": ref, **finding(
            "one CC pin is pulled up and the other down: the port is a host one way round "
            "and a device the other")})
    return rows


def check_usb_c_cc(graph: NetGraph, *, rail_voltages: dict[str, float] | None = None) -> dict:
    """Judge the resistor on each CC pin of every USB-C connector of an annotated ``graph``.

    ``{status, pins, findings, not_assessed}``: one row per CC pin; a ``not_assessed`` row
    has a ``reason`` and what it ``needs``. ``rail_voltages`` is for a pull-up rail whose
    name does not say its voltage. Figures and sources are in the module's docstring."""
    applied, _unmatched = match_rail_voltages(graph.nets, rail_voltages)
    names = _names(graph)
    rows = [row for ref in sorted(names)
            if ref in graph.components and not _is_dnp(graph.components[ref])
            for row in _connector(graph, names, ref, applied)]
    return report("pins", rows, "no USB-C connector recognised (by a pin named CC1 / CC2, or by "
                                "its symbol or footprint)")


__all__ = ["RD_OHM", "RP", "check_usb_c_cc"]
