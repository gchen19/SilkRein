"""SR-2597 — what is on the far side of a series part.

A UART net very often does not reach the other device directly: it ends on
one pin of a 22 Ω damping resistor (or a 0 Ω link, or a ferrite bead) and
continues on the part's other pin. SR-2585 read the pin names on the MCU's own
net only, so such a net had "no pin at the other end named TX/RX".

:func:`series_parts` records, for each two-pin series part that sits on an
MCU net, what is on the net of its OTHER pin. Exactly one hop, and only
through a part that is recognisably a resistor or a ferrite bead — a
capacitor, a diode or a transistor is not a wire, and a second hop would
start reading nets that have nothing to do with the pin.

Nothing here decides anything. The reader of the result
(:func:`uart_direction.read_direction`) still needs a pin at the far end whose
NAME says TX or RX; a header pin called ``Pin_5`` gives no direction, walked
or not.
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware.pin_map import transceiver_mark
from silkrein.firmware.firmware.uart_direction import is_connector

__all__ = ["series_kind", "series_parts"]

_NO_LIB = {"lib": None, "part": None}
_REF_PREFIX = re.compile(r"[A-Za-z]+")


def series_kind(ref: str, comp: dict, pins: list[dict]) -> str | None:
    """``'resistor'`` | ``'ferrite'`` for a two-pin part a signal passes
    straight through, else ``None``. The reference prefix is the evidence
    (``R``, ``FB``), or a symbol that calls itself a ferrite bead."""
    if len(pins) != 2:
        return None
    m = _REF_PREFIX.match(ref)
    prefix = m.group(0).upper() if m else ""
    part = (comp.get("part") or "").lower()
    if prefix == "FB" or "ferrite" in part:
        return "ferrite"
    if prefix == "R":
        return "resistor"
    return None


def series_parts(netlist: dict, refs: list[str]) -> dict:
    """``{ref: {value, lib_id, kind, through: {pin: {other, net, pins}}}}``
    for the series parts among ``refs``.

    ``through[pin]`` reads: entering the part at ``pin`` you come out at
    ``other``, on net ``net``, which also holds ``pins`` —
    ``[{"pin": "U5.3", "name": "RXD"}, ...]``, the part itself left out.
    ``connectors`` and ``transceivers`` (``{ref: {bus, settled}}``, #1367) say what some of
    those parts are; each is there only when it names one.
    """
    comps, libparts, nets = netlist["components"], netlist["libparts"], netlist["nets"]
    wanted = {}
    for ref in refs:
        comp = comps.get(ref)
        if comp is None:
            continue
        pins = libparts.get((comp["lib"], comp["part"]), [])
        kind = series_kind(ref, comp, pins)
        if kind is not None:
            wanted[ref] = (comp, pins, kind)
    if not wanted:
        return {}
    net_of: dict[tuple[str, str], str] = {}
    for name, nodes in nets.items():
        for node in nodes:
            if node["ref"] in wanted:
                net_of[(node["ref"], node["pin"])] = name

    def mark(ref: str) -> dict | None:
        comp = comps.get(ref)
        return comp and transceiver_mark(ref, comp, libparts.get((comp["lib"], comp["part"]), []))

    def pin_name(ref: str, num: str) -> str:
        comp = comps.get(ref) or {}
        for p in libparts.get((comp.get("lib"), comp.get("part")), []):
            if p["num"] == num:
                return p["name"]
        return ""

    out = {}
    for ref, (comp, pins, kind) in wanted.items():
        a, b = pins[0]["num"], pins[1]["num"]
        through, connectors, far = {}, set(), set()
        for here, other in ((a, b), (b, a)):
            net = net_of.get((ref, other))
            if net is None or net == net_of.get((ref, here)):
                continue                 # other end open, or the part is shorted
            through[here] = {"other": other, "net": net, "pins": [
                {"pin": f"{n['ref']}.{n['pin']}", "name": pin_name(n["ref"], n["pin"])}
                for n in nets[net] if n["ref"] != ref]}
            far |= {n["ref"] for n in nets[net] if n["ref"] != ref}
            connectors |= {n["ref"] for n in nets[net] if is_connector(
                n["ref"], "{lib}:{part}".format(**(comps.get(n["ref"]) or _NO_LIB)))}
        transceivers = {r: m for r in sorted(far) if (m := mark(r))}
        out[ref] = {"value": comp["value"], "lib_id": f"{comp['lib']}:{comp['part']}",
                    "kind": kind, "through": through,
                    **({"connectors": sorted(connectors)} if connectors else {}),
                    **({"transceivers": transceivers} if transceivers else {})}
    return out
