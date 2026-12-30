"""Decoupling: is there a capacitor to ground on every supply net of an IC (#701)?

**Presence per net, before a layout exists.** It does not count one capacitor per pin, look at
its value beyond the limit below, or know where it will stand: whether each pin has one close
by is ``design_review``'s ``decoupling`` row, which needs the board. A net with one capacitor
for five chips passes here.

A net is judged when a pin typed ``power_in`` of a chip is on it and it is no ground. The pin
decides, not the name of the net. A capacitor counts when it is fitted, is not below
``SMALLEST_F`` (this check's own limit: a smaller one is an RF bypass or a filter) and its other
side is a ground, or the opposite supply of a part on the net (V+ to V- of an op-amp). One
between two positive supplies does not. A network or feedthrough part does not say which pins
belong together: ``not_assessed``, like a series resistor whose value cannot be read.
One behind a series ferrite bead or a resistor of at most ``SERIES_MAX_OHM`` (also this check's
own) counts too, and ``via`` names what is between: a filter with no capacitor on the chip's side
of the ferrite is weaker than none, but which is which is a question for its datasheet.

Left out: connectors, protection parts, switch-node and bootstrap pins, and pins on no net
(``open_supply_pins``). A module often has its capacitors inside, so without one on the board it
is ``not_assessed``; so is a chip that has a supply by name but no pin typed as one, unless a
capacitor is there.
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
    _is_open,
    _is_test_point,
    _ohms,
    _passive_kind,
    _prefix,
    _protection,
)
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.i2c_pullups import _far_net, _farads

SMALLEST_F = 1e-9
SERIES_MAX_OHM = 10.0

_GROUND_PIN = re.compile(r"[ADPES]?GND\w*|VSS\w*|EP(?:AD)?|PAD|V-|VEE|0V")
#: The negative supply of a part, by the names in KiCad's libraries.
_NEGATIVE_PIN = re.compile(r"-V?\w*|V\w*-|-\d+V|VEE\w*|VNEG|SUPPLY-")
#: pin types that are a signal whatever the pin is called
_SIGNAL_PIN_TYPES = frozenset({"input", "output", "bidirectional", "tri_state"})
_SUPPLY_PIN = re.compile(r"[ADP]?V(?:CC|DD|IN|S|M|BAT)(?:IO|A|\d*)|V\+|[+]V[S]?")
#: Not supplies in the sense of this check, whatever type their symbol gives them.
_NOT_A_SUPPLY = re.compile(r"(?:P?SW|LX|PH(?:ASE)?|BOOT|BST|C?B(?:OO)?ST|HB|VB|CB)\d*")
_MODULE = re.compile(r"module|converter_(?:ac|dc)dc", re.IGNORECASE)


class _Supplies:
    """The supply nets of a schematic and the capacitors on them."""

    def __init__(self, graph: NetGraph):
        self.graph = graph
        self.chips = {ref for ref, comp in graph.components.items() if self._is_chip(ref, comp)}
        #: net -> the pins that take their supply from it
        self.nets: dict[str, list[dict]] = {}
        #: chip -> a pin that has a supply's name and another type
        self.untyped: dict[str, dict] = {}
        for net, nodes in graph.nets.items():
            if _is_open(net) or self.is_ground(net):
                continue
            for n in nodes:
                if n["ref"] in self.chips:
                    self._take(net, n)
        fed = {n["ref"] for nodes in self.nets.values() for n in nodes}
        self.untyped = {r: n for r, n in self.untyped.items() if r not in fed}

    def _is_chip(self, ref: str, comp: dict) -> bool:
        return not (_is_dnp(comp) or _is_connector(comp) or _is_test_point(comp)
                    or _passive_kind(comp) or _prefix(ref) in ("BT", "FL", "K", "Q", "SW", "JP")
                    or _protection(comp, 2))

    def _take(self, net: str, node: dict) -> None:
        name = bare_pin_name(node)
        if _GROUND_PIN.fullmatch(name) and name not in ("V-", "VEE"):
            return
        if (node.get("pintype") or "").partition("+")[0] == "power_in":
            if not _NOT_A_SUPPLY.fullmatch(name):
                self.nets.setdefault(net, []).append(node)
        elif _SUPPLY_PIN.fullmatch(name) and _prefix(node["ref"]) in ("U", "IC"):
            self.untyped.setdefault(node["ref"], {**node, "net": net, "name": name})

    def is_ground(self, net: str) -> bool:
        """By the net's role, or by one ground pin: a small sheet has no second one."""
        role = net_role(self.graph, net)
        return role == "ground" or (role != "power" and any(
            _GROUND_PIN.fullmatch(name := bare_pin_name(n)) and name not in ("V-", "VEE", "PAD")
            for n in self.graph.nodes_on(net)))

    def _returns(self, net: str, far: str) -> bool:
        """Whether ``far`` is where a decoupling capacitor on ``net`` may go."""
        if self.is_ground(far):
            return True
        #: chip -> whether it has a negative supply or ground pin on ``net``
        below: dict[str, bool] = {}
        for n in self.graph.nodes_on(net):
            if n["ref"] in self.chips:
                below[n["ref"]] = below.get(n["ref"], False) or self._is_low(n)
        return any(n["ref"] in below and (self._is_low(n) or (
            below[n["ref"]] and (n.get("pintype") or "").startswith("power_in")))
            for n in self.graph.nodes_on(far))

    @staticmethod
    def _is_low(node: dict) -> bool:
        name = bare_pin_name(node)
        if _GROUND_PIN.fullmatch(name):
            return True
        # ``-``, ``-IN`` and ``VIN-`` are signal inputs with a negative supply's spelling
        return bool(_NEGATIVE_PIN.fullmatch(name)) and (
            node.get("pintype") or "") not in _SIGNAL_PIN_TYPES

    def capacitors(self, net: str) -> tuple[list[str], list[str], list[str]]:
        """``(those that count, not fitted, with a far side that is not known)``."""
        good, absent, lost = [], [], []
        for ref in sorted({n["ref"] for n in self.graph.nodes_on(net)}):
            comp = self.graph.components.get(ref, {})
            if _passive_kind(comp) != "C":
                continue
            far, farads = _far_net(self.graph, ref, net), _farads(comp.get("value"))
            if farads is not None and farads < SMALLEST_F:
                continue
            if far is None:
                if len(self.graph.pins_of(ref)) > 2 and not _is_dnp(comp):
                    lost.append(ref)
            elif not self._returns(net, far):
                if net_role(self.graph, far) != "power":
                    lost.append(ref)
            else:
                (absent if _is_dnp(comp) else good).append(ref)
        return good, absent, lost

    def series(self, net: str) -> list[tuple[str, str, bool]]:
        """``[(part, far net, sure)]`` behind a ferrite bead or a small resistor; not sure
        where the value of the resistor cannot be read (``10mR``)."""
        out = []
        for ref in sorted({n["ref"] for n in self.graph.nodes_on(net)}):
            comp = self.graph.components.get(ref, {})
            kind, far = _passive_kind(comp), _far_net(self.graph, ref, net)
            ohm = _ohms(comp.get("value")) if kind == "R" else None
            small = kind == "FB" or (kind == "R" and (ohm is None or ohm <= SERIES_MAX_OHM))
            if small and far and not _is_dnp(comp) and not self.is_ground(far):
                out.append((ref, far, kind == "FB" or ohm is not None))
        return sorted(out, key=lambda row: not row[2])

    def judge(self, net: str) -> dict:
        good, absent, lost = self.capacitors(net)
        if good:
            return fine(capacitors=good)
        for part, far, sure in self.series(net):
            if behind := self.capacitors(far)[0]:
                return fine(capacitors=behind, via=part) if sure else unknown(
                    f"{', '.join(behind)} is behind {part}, whose value cannot be read",
                    f"the resistance of {part}")
        refs = sorted({n["ref"] for n in self.nets[net]})
        if lost:
            return unknown(f"{', '.join(lost)} is on this net, and its other side is not known "
                           "to be a ground", f"what the far side of {lost[0]} is")
        bare = [r for r in refs if not self._is_module(r)]
        if not bare:
            return unknown(f"no capacitor to ground on this net; {', '.join(refs)} is a module "
                           "and may have its own inside",
                           f"the supply capacitors the datasheet of {refs[0]} asks for")
        why = f" ({', '.join(absent)} is marked as not fitted)" if absent else ""
        return finding(f"no capacitor to ground on this supply of {', '.join(bare)}{why}",
                       severity="warning")

    def _is_module(self, ref: str) -> bool:
        comp = self.graph.components[ref]
        return bool(_MODULE.search(f"{comp.get('lib_id')} {comp.get('footprint')}"))


def check_decoupling_presence(graph: NetGraph) -> dict:
    """Look for a capacitor to ground on every supply net of an annotated ``graph``.

    ``{status, supplies, findings, not_assessed}``: one row per net, with the chips in ``refs``,
    their ``pins`` and the ``capacitors`` found. Presence per net only: not per pin, not how
    close. What counts is in the module's docstring."""
    found = _Supplies(graph)
    rows = [{"net": net, "refs": sorted({n["ref"] for n in nodes}),
             "pins": [f"{n['ref']}.{n['pin']}" for n in nodes], **found.judge(net)}
            for net, nodes in sorted(found.nets.items())]
    for ref, n in sorted(found.untyped.items()):
        good = found.capacitors(n["net"])[0]
        rows.append({"net": n["net"], "refs": [ref], "pins": [f"{ref}.{n['pin']}"], **(
            fine(capacitors=good) if good else unknown(
                f"{ref} has a pin called {n['name']} and no pin typed as a power input",
                f"a symbol of {ref} whose supply pins are typed power_in"))})
    return report("supplies", rows, "no chip with a pin typed as a power input on a supply net")


__all__ = ["SERIES_MAX_OHM", "SMALLEST_F", "check_decoupling_presence"]
