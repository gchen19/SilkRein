"""Are the BOOT, COMP and SS pins wired as such pins must be (#743)?

They are ``passive`` in the symbol, so ERC says nothing about them. Per role:

* **bootstrap** has a capacitor to a switch node of the same part, directly or through a
  series resistor. On a part with several channels, to the node of its own channel.
* **compensation** has a resistor or capacitor on it, is not on ground, and no other
  part's output drives it.
* **soft start** has a capacitor to ground, is not on ground, and no output drives it. Left
  open and said to be, it is ``suppressed``: a no-connect flag on the sheet, or a net of
  its own in the spec. Whether the part allows that is for its datasheet. The build flags
  every pin a spec leaves out, so only the build can tell an omission from a decision.
* a pin of **unknown** purpose is always named, as nothing here can judge it.

A COMP or SS pin on a supply rail is ``suppressed``: several parts select their internal
network or default that way. Two pins of the same role on one net are paralleled phases.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from silkrein.analysis.analysis.checks import _strap_part_class, _strip_pad_suffix
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.core.authoring.sch import support_pins as sp

_GROUND = re.compile(r"/?(?:[ADPS]?GND\w*|GND[ADPS]?|VSS\w*|0V|EARTH)", re.IGNORECASE)
_RAIL = re.compile(r"/?(?:VCC|VDD|VIN|VBUS|VBAT|VREG|VREF|[+]?\d+V\d*)\w*", re.IGNORECASE)
_DRIVES = ("output", "power_out")
#: Parts in series between a bootstrap pin and its switch node.
_MAX_SERIES = 3

_FIX = {
    sp.BOOTSTRAP: "Fit the bootstrap capacitor the datasheet gives between this pin and the "
                  "switch pin.",
    sp.COMPENSATION: "Fit the compensation network the datasheet gives and nothing else.",
    sp.SOFT_START: "Fit the soft-start capacitor to ground. If the datasheet lets the pin "
                   "float, say so: a net of its own in the spec, a no-connect flag on a sheet.",
    sp.UNKNOWN: "Look the pin up in the datasheet, then correct its function in the symbol.",
}


@dataclass(frozen=True)
class SymbolPin:
    """What a symbol says of one pin, for a graph built from a spec."""
    name: str
    type: str


@dataclass(frozen=True)
class _Pin:
    ref: str
    pad: str
    name: str
    type: str
    net: str | None
    on_purpose: bool        # left open, and said so


def _pins(graph: NetGraph, symbols: Mapping[str, Mapping[str, SymbolPin]] | None
          ) -> dict[str, dict[str, _Pin]]:
    out: dict[str, dict[str, _Pin]] = {}
    for net, nodes in graph.nets.items():
        for n in nodes:
            ref, pad = n["ref"], str(n["pin"])
            drawn = ((symbols or {}).get(ref) or {}).get(pad)
            name = drawn.name if drawn else _strip_pad_suffix(n.get("pinfunction") or "", pad)
            kind = drawn.type if drawn else (n.get("pintype") or "")
            alone = len(nodes) == 1
            out.setdefault(ref, {})[pad] = _Pin(
                ref, pad, name.replace("~{", "").replace("}", ""), kind.partition("+")[0],
                net, alone and (symbols is not None or "no_connect" in kind))
    for ref, pins in (symbols or {}).items():
        for pad, p in pins.items():
            out.setdefault(ref, {}).setdefault(pad, _Pin(ref, pad, p.name, p.type, None, False))
    return out


class _Wiring:
    """Which parts join which nets."""

    def __init__(self, graph: NetGraph, pins: dict[str, dict[str, _Pin]]):
        self.graph, self.pins = graph, pins

    def on(self, net: str | None) -> list[_Pin]:
        return [self.pins[n["ref"]][str(n["pin"])] for n in self.graph.nodes_on(net or "")]

    def kind(self, ref: str) -> str:
        """``R``, ``C``, ``L`` … of a two-pin part; anything else is ``IC`` or ``OTHER``."""
        nodes = self.pins.get(ref, {})
        found = _strap_part_class(self.graph.components.get(ref, {}), len(nodes))
        if found == "OTHER" and len(nodes) == 2:
            m = re.match(r"(R|C|L|FB)\d", ref)
            return m.group(1) if m else found
        return found

    def two_pin(self, net: str | None, kinds: tuple[str, ...]) -> list[tuple[str, str]]:
        """``(kind, far net)`` of every two-pin part of ``kinds`` on ``net``."""
        out = []
        for p in self.on(net):
            both = self.pins[p.ref]
            if len(both) != 2 or (kind := self.kind(p.ref)) not in kinds:
                continue
            far = next(q.net for q in both.values() if q.pad != p.pad)
            if far and far != net:
                out.append((kind, far))
        return out

    def is_ground(self, net: str | None, ref: str) -> bool:
        return bool(net) and (_GROUND.fullmatch(net) is not None or any(
            p.net == net and _GROUND.fullmatch(p.name) for p in self.pins[ref].values()))

    def capacitor_to(self, start: str | None, targets: set[str], ref: str) -> bool:
        """A path over resistors and capacitors, one capacitor at least, that does not
        run along a supply or ground."""
        todo, seen = [(start, False, 0)], set()
        while todo:
            net, has_cap, steps = todo.pop()
            if net in targets and has_cap:
                return True
            if (net, has_cap) in seen or steps == _MAX_SERIES or (
                    steps and (self.is_ground(net, ref) or _RAIL.fullmatch(net or ""))):
                continue
            seen.add((net, has_cap))
            todo += [(far, has_cap or kind == "C", steps + 1)
                     for kind, far in self.two_pin(net, ("R", "C"))]
        return False


def _driver(w: _Wiring, pin: _Pin, roles: Mapping[str, Mapping[str, str]], role: str
            ) -> _Pin | None:
    return next((p for p in w.on(pin.net) if p.ref != pin.ref and p.type in _DRIVES
                 and roles.get(p.ref, {}).get(p.pad) != role), None)


def _bootstrap(w: _Wiring, pin: _Pin) -> tuple[str, str] | None:
    switch = [p for p in w.pins[pin.ref].values() if sp.is_switch_node(p.name) and p.net]
    channel = sp.channel_of(pin.name)
    own = [p for p in switch if channel and sp.channel_of(p.name) == channel] or switch
    if w.capacitor_to(pin.net, {p.net for p in own}, pin.ref):
        return None
    to = "/".join(sorted({p.name for p in own})) or "the switch pin"
    return "bootstrap_no_capacitor", f"no capacitor to {to}"


def _compensation(w: _Wiring, pin: _Pin) -> tuple[str, str] | None:
    if w.two_pin(pin.net, ("R", "C")):
        return None
    return "compensation_no_network", "no compensation network on it"


def _soft_start(w: _Wiring, pin: _Pin) -> tuple[str, str] | None:
    if any(w.is_ground(far, pin.ref) for _, far in w.two_pin(pin.net, ("C",))):
        return None
    return "soft_start_no_capacitor", "no capacitor to ground"


_NEEDS = {sp.BOOTSTRAP: _bootstrap, sp.COMPENSATION: _compensation, sp.SOFT_START: _soft_start}


def _excused(w: _Wiring, pin: _Pin, role: str) -> str | None:
    """Why wiring that looks wrong may be meant."""
    if role == sp.SOFT_START and pin.on_purpose:
        return "flagged as not connected; check that the datasheet allows it"
    if role in (sp.COMPENSATION, sp.SOFT_START) and _RAIL.fullmatch(pin.net or "") \
            and not w.is_ground(pin.net, pin.ref):
        return "tied to a supply, which selects an internal setting on some parts"
    return None


def _fault(w: _Wiring, pin: _Pin, role: str, roles) -> tuple[str, str] | None:
    """``(kind, words)`` of what is wrong."""
    if role == sp.UNKNOWN:
        return "unknown_purpose", "purpose not known, wiring not checked"
    if len(w.on(pin.net)) < 2:
        return f"{role}_open", "not connected"
    if role != sp.BOOTSTRAP and w.is_ground(pin.net, pin.ref):
        return f"{role}_on_ground", "tied to ground"
    if other := _driver(w, pin, roles, role):
        return f"{role}_driven", f"driven by {other.ref} pin {other.pad} ({other.name})"
    return _NEEDS[role](w, pin)


def check_support_pins(graph: NetGraph, *,
                       symbols: Mapping[str, Mapping[str, SymbolPin]] | None = None,
                       recorded: Mapping[str, Mapping[str, str]] | None = None) -> dict:
    """Every bootstrap, compensation, soft-start and unknown pin of ``graph``, judged.

    ``recorded`` is ``{ref: {pad: role}}`` from the symbols' own field; it wins over the
    pin names. ``None`` reads it off the components of a described project. ``symbols``
    gives names and types when the graph was built from a spec, which has neither, and
    the pins the spec does not mention."""
    pins = _pins(graph, symbols)
    if recorded is None:
        recorded = {ref: c.get("pin_roles") or {} for ref, c in graph.components.items()}
    roles = {ref: {**sp.roles_by_name({pad: p.name for pad, p in of.items()}),
                   **{pad: r for pad, r in (recorded.get(ref) or {}).items() if pad in of}}
             for ref, of in pins.items()}
    w = _Wiring(graph, pins)
    violations, suppressed, judged = [], [], []
    for ref in sorted(roles):
        for pad, role in roles[ref].items():
            pin = pins[ref][pad]
            row = {"ref": ref, "pin": pad, "name": pin.name, "role": role, "net": pin.net}
            judged.append(row)
            if why := _excused(w, pin, role):
                suppressed.append({**row, "suppressed_by": why})
            elif got := _fault(w, pin, role, roles):
                violations.append({**row, "severity": "warning", "kind": got[0],
                                   "reason": got[1], "suggested_fix": _FIX[role]})
    return {"violation_count": len(violations), "suppressed_count": len(suppressed),
            "violations": violations, "suppressed": suppressed, "support_pins": judged}


__all__ = ["SymbolPin", "check_support_pins"]
