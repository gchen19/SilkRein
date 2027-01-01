"""The spec-check rules about power: a supply pin nobody wired, a rail nothing feeds (#854).

The sheet writer marks every pin the spec leaves out as a deliberate no-connect and puts a
PWR_FLAG on every net with a ``power_in`` pin and no ``power_out`` pin. Both keep ERC quiet
on a correct sheet, and both hide the two faults from it, so they are looked for here:

* ``structure.supply_pin_unwired`` — a pin the symbol types ``power_in`` is in no net.
* ``structure.supply_pin_doubtful`` — the same where the spec may be right: a connector that
  offers more supplies than the board takes, a thermal pad beside a wired ground, or a pin
  with a supply's name and another type.
* ``structure.pin_not_in_spec`` — a pin left out of a part with very few pins.
* ``netplan.rail_without_source`` — a net with a ``power_in`` pin that nothing on it can feed.
* ``netplan.rail_source_unknown`` — the same where the spec may be right: a part of a design,
  with no supply or ground on any connector, or a pin whose chip has another supply that is fed (the
  capacitor pin of a regulator inside the chip is typed ``power_in`` in many libraries).

* ``parts.power_role_ignored`` — ``power_role`` on a part that is no connector (#1298).

What a pin is comes from the symbol's pin type and the part, never from the name of its
net. Each function returns rows of ``{rule, message, refs, nets}``; :mod:`.spec_check`
turns them into findings.
"""
from __future__ import annotations

import re

from silkrein.core.authoring.sch.supply_pins import (
    DOUBTFUL,
    NEEDED,
    is_connector_part,
    is_ground_pin,
    judge_open_pin,
)
from silkrein.core.component_values import parse_value
from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkrein.parts.authoring.pcb.stacked_pins import pin_stacks
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

#: A part with this many pins or fewer has none to spare.
FEW_PINS = 2
FEW_CONNECTOR_PINS = 4
#: A resistor below this can sit in series with a supply (a shunt, a jumper, an RC filter);
#: at or above it is a pull-up, a divider or a load.
_SERIES_OHMS = 1000.0
#: Pin types that take power or only listen.
_SINKS = frozenset({"power_in", "input", "no_connect", "free"})
#: Pin types that can feed another part (a port that switches a sensor on), but not the part
#: they are on: a strap pin on its own chip's supply.
_PORTS = frozenset({"bidirectional", "tri_state"})


class SymbolPins:
    """The pins of each part's symbol, and which of them the spec wires."""

    def __init__(self, circuit, lib_symbols: dict | None = None,
                 stock_library_root=None) -> None:
        self.catalog = SymbolCatalog(stock_library_root, lib_symbols or {})
        self.parts: dict = {}
        self.pins: dict[str, dict[str, tuple[str, str]]] = {}     # ref -> pin -> (type, name)
        self.failed: dict[str, tuple[str, Exception]] = {}        # ref -> (symbol, why)
        self.left_open: dict[str, set[str]] = {}                  # ref -> declared no_connect
        self.net_of = {(ref, str(pin)): net.name for net in circuit.nets
                       for ref, pin in net.nodes}
        self.wired_refs = {ref for ref, _pin in self.net_of}
        for part in circuit.parts:
            self.left_open.setdefault(part.ref, set()).update(part.no_connect)
            if part.ref in self.parts:
                continue
            self.parts[part.ref] = part
            lib_id = self.symbol(part)
            if part.symbol is None and lib_id.rpartition(":")[2] != re.match(
                    r"[A-Za-z]*", part.ref).group():
                continue                    # the default (a resistor) says nothing of a J1
            try:
                self.pins[part.ref] = {
                    num: (self.catalog.pin_type(lib_id, num), self.catalog.pin_name(lib_id, num))
                    for num in self.catalog.pin_numbers(lib_id)}
            except (LookupError, ValueError, TypeError, OSError) as exc:
                self.failed[part.ref] = (lib_id, exc)

    @staticmethod
    def symbol(part) -> str:
        return part.symbol or default_symbol_for(part.ref, part.footprint)

    def type_of(self, ref: str, pin: str) -> str | None:
        return self.pins.get(ref, {}).get(str(pin), (None, ""))[0]

    def name_of(self, ref: str, pin: str) -> str:
        return self.pins.get(ref, {}).get(str(pin), ("", ""))[1]

    def is_ground(self, ref: str, pin: str) -> bool:
        return is_ground_pin(self.name_of(ref, pin))

    def label(self, ref: str, pin: str) -> str:
        """``U1.8 (VDD)``."""
        name = self.name_of(ref, pin)
        return f"{ref}.{pin}" + (f" ({name})" if name not in ("", "~", str(pin)) else "")

    def not_in_spec(self, ref: str) -> list[str]:
        """The pins of ``ref`` that get a no-connect mark and no word in the spec: in no net,
        not stacked on a wired pin, not declared, and not ``no_connect`` by type."""
        part = self.parts[ref]
        to_pad = part.pin_map or {}
        wired = {n for n in self.pins[ref] if (ref, n) in self.net_of
                 or (ref, str(to_pad.get(n))) in self.net_of}
        stacks = [set(s) for s in pin_stacks(self.catalog.block(self.symbol(part)))]
        told = wired | self.left_open[ref]
        for stack in stacks:
            if stack & told or any((ref, n) in self.net_of for n in stack):
                told |= stack
        return [n for n, (kind, _name) in self.pins[ref].items()
                if n not in told and kind != "no_connect"]


def pins_not_in_spec(sym: SymbolPins) -> dict[str, list[str]]:
    """``{ref: [pin, …]}`` of every part with a net: the pins the sheet marks no-connect
    although nobody said so."""
    out = {ref: sym.not_in_spec(ref) for ref in sym.pins if ref in sym.wired_refs}
    return {ref: pins for ref, pins in out.items() if pins}


def _declare(pin: str) -> str:
    return (f"or, if the datasheet lets it float, list it in the part's \"no_connect\": "
            f"{{\"{pin}\": \"<why>\"}}")


def _supply_pins(sym: SymbolPins, ref: str, pins: list[str]) -> tuple[list[str], list[str]]:
    """``(certain, doubtful)``: the pins of ``pins`` that need a rail, and that may."""
    grounded = any(sym.is_ground(ref, p) and (ref, p) in sym.net_of for p in sym.pins[ref])
    said = {p: judge_open_pin(sym.name_of(ref, p), sym.type_of(ref, p), grounded=grounded,
                              connector=is_connector(sym, ref)) for p in pins}
    return [p for p in pins if said[p] == NEEDED], [p for p in pins if said[p] == DOUBTFUL]


def needed_pins(sym: SymbolPins, left_out: dict[str, list[str]]) -> dict[str, list[str]]:
    """``{ref: [pin, …]}``: the open pins that ``structure.supply_pin_unwired`` names."""
    found = {ref: _supply_pins(sym, ref, pins)[0] for ref, pins in sorted(left_out.items())}
    return {ref: pins for ref, pins in found.items() if pins}


def unwired_pins(sym: SymbolPins, left_out: dict[str, list[str]]) -> list[dict]:
    rows = []
    for ref, pins in sorted(left_out.items()):
        value = sym.parts[ref].value
        power, named = _supply_pins(sym, ref, pins)
        few = FEW_CONNECTOR_PINS if is_connector(sym, ref) else FEW_PINS
        rows.extend({
            "rule": "structure.supply_pin_unwired", "refs": [ref], "nets": [],
            "message": f"{ref} ({value}): supply pin {sym.label(ref, p)} is in no net, so it "
                       f"has no power or no return. Add [\"{ref}\", \"{p}\"] to its rail, "
                       f"{_declare(p)}."} for p in power)
        rows.extend({
            "rule": "structure.supply_pin_doubtful", "refs": [ref], "nets": [],
            "message": f"{ref} ({value}): pin {sym.label(ref, p)} looks like a supply or "
                       f"ground and is in no net. Add [\"{ref}\", \"{p}\"] to its rail, "
                       f"{_declare(p)}."} for p in named)
        if len(sym.pins[ref]) <= few and not power and not named:
            rows.append({
                "rule": "structure.pin_not_in_spec", "refs": [ref], "nets": [],
                "message": f"{ref} ({value}) has {len(sym.pins[ref])} pins and "
                           f"{', '.join(sym.label(ref, p) for p in pins)} is in no net; the "
                           f"sheet marks it no-connect. Wire it, {_declare(pins[0])}."})
    return rows


# --- rails ---------------------------------------------------------------------------

def _kind(sym: SymbolPins, ref: str) -> str:
    """``C``, ``R``, ``connector`` or ``other``: what the part is, by its symbol, else by its
    reference."""
    part = sym.parts[ref]
    lib, _, name = sym.symbol(part).rpartition(":")
    if is_connector_part(ref, sym.symbol(part), part.footprint, part.role):
        return "connector"
    if lib in ("Device", ""):
        if re.match(r"C(?:_|$)", name) or (not name and re.match(r"C\d", ref)):
            return "C"
        if re.match(r"R(?:_|$)", name) or (not name and re.match(r"R\d", ref)):
            return "R"
    return "other"


def is_connector(sym: SymbolPins, ref: str) -> bool:
    """A connector, battery or test point: power may come in there."""
    return _kind(sym, ref) == "connector"


def brings_power(sym: SymbolPins, ref: str) -> bool:
    """A connector that the spec does not call a load (#1298)."""
    return is_connector(sym, ref) and sym.parts[ref].power_role != "load"


def _feeds(sym: SymbolPins, ref: str, pin: str, fed: set[str], ground: bool) -> bool:
    """Could this node be where the net's power comes from? ``fed`` are the parts with a
    ``power_in`` pin on the net. Whatever cannot be judged could. A ``ground`` also returns
    over a connector that is a load."""
    kind = _kind(sym, ref)
    if kind == "connector":
        return ground or brings_power(sym, ref)
    if kind == "C":
        return False
    if kind == "R":
        ohms = parse_value(sym.parts[ref].value)
        return ohms is None or ohms < _SERIES_OHMS
    typed = sym.type_of(ref, pin)
    if typed in _SINKS:
        return False
    return not (typed in _PORTS and ref in fed)


def is_return(sym: SymbolPins, nodes: list[tuple[str, str]]) -> bool:
    """A net whose power inputs are all ground pins. It also returns over a load (#1298)."""
    takes = [n for n in nodes if sym.type_of(*n) == "power_in"]
    return bool(takes) and all(sym.is_ground(*n) for n in takes)


def _is_dead(sym: SymbolPins, nodes: list[tuple[str, str]]) -> bool:
    fed = {r for r, p in nodes if sym.type_of(r, p) == "power_in"}
    ground = is_return(sym, nodes)
    return bool(fed) and not any(_feeds(sym, r, p, fed, ground) for r, p in nodes)


def rails_without_source(circuit, sym: SymbolPins) -> list[dict]:
    """A net with a ``power_in`` pin and nothing that could feed it. A net marked
    ``driven_external`` / ``pwr_flag`` has its source off the board."""
    nodes_of = {net.name: list(dict.fromkeys((r, str(p)) for r, p in net.nodes))
                for net in circuit.nets}
    dead = [net for net in circuit.nets if not net.pwr_flag
            and _is_dead(sym, nodes_of[net.name])]
    dead_names = {net.name for net in dead}
    # Parts with another supply that is fed; the ground of a part does not feed it.
    alive = {r for net in circuit.nets if net.name not in dead_names
             for r, p in nodes_of[net.name]
             if sym.type_of(r, p) == "power_in" and not sym.is_ground(r, p)}
    has_entry = any(any(sym.type_of(*n) == "power_in" for n in nodes)
                    and any(brings_power(sym, r) for r, _p in nodes)
                    for nodes in nodes_of.values())
    rows = []
    for net in dead:
        nodes = nodes_of[net.name]
        sinks = [n for n in nodes if sym.type_of(*n) == "power_in"]
        others = [n for n in nodes if n not in sinks]
        ground = all(sym.is_ground(*n) for n in sinks)
        sure = has_entry and (ground or not {r for r, _p in sinks} <= alive)
        what, lack = (("returns", "leads off the board or to a source") if ground
                      else ("feeds", "is a source"))
        rows.append({
            "rule": f"netplan.rail_{'without_source' if sure else 'source_unknown'}",
            "refs": sorted({r for r, _p in sinks}),
            "nets": [net.name],
            "message": f"net {net.name!r} {what} {_some(sym, sinks)} but nothing on it {lack}"
                       + (f" (its other pins: {_some(sym, others)})" if others else "")
                       + ". Connect it to the connector, battery or regulator it belongs to"
                       + _same_voltage(net.name, circuit)
                       + ", or set \"driven_external\": true if that is off the board."})
    return rows


def _some(sym: SymbolPins, nodes: list[tuple[str, str]], most: int = 6) -> str:
    said = ", ".join(sym.label(*n) for n in nodes[:most])
    return said + (f" and {len(nodes) - most} more" if len(nodes) > most else "")


# --- one rail, two spellings ---------------------------------------------------------

_VOLTAGE = re.compile(r"\+?(\d+)(?:[.VP](\d+))?V?([AD]?)", re.IGNORECASE)


def _voltage_key(name: str) -> tuple | None:
    """What a name that is a voltage and nothing more stands for: ``+3V3`` = ``+3.3V`` =
    ``3V3``; ``+3V3A`` is another rail, ``3V3_EN`` none."""
    text = name.strip()
    m = _VOLTAGE.fullmatch(text)
    if m is None or not re.search(r"[vV]|^\+", text):
        return None
    whole, frac, domain = m.groups()
    return float(f"{whole}.{frac or 0}"), domain.upper()


def _same_voltage(name: str, circuit) -> str:
    key = _voltage_key(name)
    twins = sorted(n.name for n in circuit.nets if n.name != name
                   and key is not None and _voltage_key(n.name) == key)
    return f" (did you mean {twins[0]!r}, which has the same voltage?)" if twins else ""


def rows_about_names(circuit) -> list[dict]:
    """Two nets that are probably one: names equal but for case or outer blanks, or two
    spellings of one voltage. KiCad keeps them apart."""
    by_case: dict[str, list[str]] = {}
    by_volts: dict[tuple, list[str]] = {}
    for net in circuit.nets:
        by_case.setdefault(net.name.strip().casefold(), []).append(net.name)
        if (key := _voltage_key(net.name)) is not None:
            by_volts.setdefault(key, []).append(net.name)
    rows = [{"rule": "netplan.names_differ_by_case", "refs": [], "nets": names,
             "message": f"nets {', '.join(map(repr, names))} differ only by case or blanks and "
                        "are not connected. Use one name if they are one net."}
            for names in by_case.values() if len(names) > 1]
    rows += [{"rule": "netplan.rail_spelled_twice", "refs": [], "nets": names,
              "message": f"nets {', '.join(map(repr, names))} are one voltage under several "
                         "spellings and are not connected. Use one name if they are one rail."}
             for names in by_volts.values()
             if len({n.strip().casefold() for n in names}) > 1]
    return rows


def roles_ignored(sym: SymbolPins) -> list[dict]:
    """``power_role`` on a part that is no connector says nothing to anybody (#1298)."""
    return [{"rule": "parts.power_role_ignored", "refs": [ref], "nets": [],
             "message": f"{ref} ({part.value}): \"power_role\" marks a connector, a battery or a "
                        "test point, and by its symbol, footprint and reference this is none. "
                        "Remove it, or give the part \"role\": \"connector\"."}
            for ref, part in sorted(sym.parts.items())
            if part.power_role and not is_connector(sym, ref)]


def supply_rows(circuit, sym: SymbolPins) -> tuple[list[dict], dict[str, list[str]]]:
    """``(rows, pins_not_in_spec)`` of every rule here."""
    left_out = pins_not_in_spec(sym)
    return ([*unwired_pins(sym, left_out), *rails_without_source(circuit, sym),
             *rows_about_names(circuit), *roles_ignored(sym)], left_out)
