"""The nets, the regulators and the loads of :mod:`.rail_budget`.

A **rail** here is every net that one supply reaches without a regulator between:
nets joined by an inductor, a ferrite bead, a fuse or a resistor of at most
:data:`SHUNT_MAX_OHM` (a current shunt, a 0 ohm link) are one rail. That also puts a
buck's switching node on its output rail and a boost's on its input rail, which is
where their currents belong.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from silkrein.analysis.analysis.connector_protection import (
    _is_connector,
    _is_dnp,
    _is_test_point,
    _ohms,
    _passive_kind,
    _protection,
)
from silkrein.analysis.analysis.declared_nets import CALLER, SPEC
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.power_tree import identify_regulators
from silkrein.analysis.analysis.regulator_lib import in_regulator_library
from silkrein.analysis.analysis.regulator_outputs import own_inductor_pads

#: A series resistor up to this is a shunt or a link, and the rail goes on behind it.
SHUNT_MAX_OHM = 1.0

LINEAR, SWITCHER, LOAD_SWITCH, UNKNOWN = "linear", "switcher", "load_switch", "unknown"
TOPOLOGIES = (LINEAR, SWITCHER, LOAD_SWITCH)

_SWITCH_PIN_RE = re.compile(r"^(SW|LX|PH|VSW|LBUCK|LBOOST)(_?\d+)?$", re.IGNORECASE)
#: Supplies that a converter makes for itself: gate drive, control, bootstrap
_INTERNAL_RE = re.compile(
    r"^(P?VCC|VDD|INT_?V(CC|DD)|DRV_?VCC|VDRV|VREG\d?|REGN|BP\d?|VL|V?BST|BOOT|CB)$",
    re.IGNORECASE)
_KIND_TOPOLOGY = {"ldo": LINEAR, "buck": SWITCHER, "boost": SWITCHER,
                  "load_switch": LOAD_SWITCH}
_LIBRARY_TOPOLOGY = {"Regulator_Linear": LINEAR, "Regulator_Switching": SWITCHER}
#: Pin functions that take no supply current worth a budget line
_CONTROL = frozenset({"enable", "reset", "power_good", "clock_in", "clock_out", "nc"})


@dataclass
class Rail:
    """One rail: its nets, the name shown for it and its nominal voltage."""

    name: str
    nets: set[str]
    volts: float | None
    source: str | None = None   # of volts: rail name | spec | stated | divider


@dataclass
class Reg:
    """A regulator placed between rails."""

    ref: str
    value: str
    topology: str
    topology_basis: str
    inputs: list[str]
    outputs: list[str]
    input: str | None = None
    internal: list[str] = field(default_factory=list)   # rails it makes for itself alone
    charger: bool = False       # its battery current is no load on any rail here


@dataclass
class Load:
    """A current of at least ``amps``. ``missing`` names each part whose current nobody
    stated: with any, ``amps`` is a lower bound and not the load. ``bounded`` is what a
    resistor to a signal can take at most, which may also be nothing."""

    amps: float = 0.0
    bounded: dict[str, float] = field(default_factory=dict)
    parts: dict[str, float] = field(default_factory=dict)
    missing: dict[str, str] = field(default_factory=dict)
    not_counted: dict[str, str] = field(default_factory=dict)
    assumed: list[str] = field(default_factory=list)

    def add(self, ref: str, amps: float) -> None:
        self.parts[ref] = self.parts.get(ref, 0.0) + amps
        self.amps += amps

    @property
    def most(self) -> float | None:
        """The most the load can be, or ``None`` while a current is missing."""
        return None if self.missing else self.amps + sum(self.bounded.values())


class Rails:
    """The rails of an annotated graph and the regulators between them."""

    def __init__(self, graph: NetGraph, volts: dict[str, float], settings: dict[str, dict]):
        self.graph = graph
        self.pins: dict[str, list[tuple[str, str]]] = {}
        for (ref, pin), net in graph.pin_to_net.items():
            self.pins.setdefault(ref, []).append((pin, net))
        self._node = {(n["ref"], str(n["pin"])): n for ns in graph.nets.values() for n in ns}
        self.rail_of: dict[str, str] = {}
        self.rails: dict[str, Rail] = {}
        self._group(volts)
        self.skipped: list[str] = []
        self.regs: dict[str, Reg] = {}
        for found in identify_regulators(graph):
            reg = self._reg(found, settings.get(found.ref, {}))
            if reg is None:
                self.skipped.append(found.ref)
            else:
                self.regs[reg.ref] = reg

    # -- rails ---------------------------------------------------------------
    def series(self, ref: str) -> bool:
        """Does the rail go on behind this two-pin part?"""
        comp = self.graph.components.get(ref, {})
        if len(self.pins.get(ref, ())) != 2 or _is_dnp(comp):
            return False
        kind = _passive_kind(comp)
        if kind == "R":
            ohm = _ohms(comp.get("value"))
            return ohm is not None and ohm <= SHUNT_MAX_OHM
        return kind in ("L", "FB", "F")

    def _group(self, volts: dict[str, float]) -> None:
        parent = {n: n for n in self.graph.nets}

        def find(n: str) -> str:
            while parent[n] != n:
                parent[n] = parent[parent[n]]
                n = parent[n]
            return n

        for ref in sorted(self.pins):
            if not self.series(ref):
                continue
            a, b = (n for _p, n in self.pins[ref])
            if "ground" not in (self.graph.net_kind(a), self.graph.net_kind(b)):
                parent[find(a)] = find(b)
        groups: dict[str, set[str]] = {}
        for net in self.graph.nets:
            groups.setdefault(find(net), set()).add(net)
        for nets in groups.values():
            rail = self._rail(nets, volts)
            self.rails[rail.name] = rail
            self.rail_of.update(dict.fromkeys(nets, rail.name))

    def _rail(self, nets: set[str], volts: dict[str, float]) -> Rail:
        def nominal(net: str) -> float | None:
            tags = self.graph.net_tags.get(net)
            return tags.voltage_nominal_v if tags else None

        def rank(net: str) -> tuple:
            return (net not in volts, self.graph.net_kind(net) != "power",
                    nominal(net) is None, net)

        said = {volts[n] for n in nets if n in volts} or {
            v for n in nets if (v := nominal(n)) is not None}
        if len(said) != 1:
            return Rail(min(nets, key=rank), nets, None)
        return Rail(min(nets, key=rank), nets, said.pop(), self._source(nets, volts))

    def _source(self, nets: set[str], volts: dict[str, float]) -> str:
        """Who says the voltage of these nets."""
        if any(n in volts for n in nets):
            return "stated"
        said = {self.graph.net_tags[n].sources.get("voltage_nominal_v")
                for n in nets if self.graph.net_tags.get(n)}
        return "stated" if CALLER in said else "spec" if SPEC in said else "rail name"

    def is_power(self, rail: str) -> bool:
        return any(self.graph.net_kind(n) == "power" for n in self.rails[rail].nets)

    # -- regulators ----------------------------------------------------------
    def switch_nets(self, ref: str) -> set[str]:
        return {net for pin, net in self.pins.get(ref, ())
                if _SWITCH_PIN_RE.match(self.pin_name(ref, pin))}

    def pin_name(self, ref: str, pin: str) -> str:
        name = self._node[ref, pin].get("pinfunction") or ""
        return name.removesuffix(f"_{pin}")

    def _has_own_inductor(self, ref: str) -> bool:
        return any(_passive_kind(self.graph.components.get(n["ref"], {})) == "L"
                   for net in self.switch_nets(ref) for n in self.graph.nodes_on(net))

    def _topology(self, found, stated: str | None) -> tuple[str, str]:
        if stated:
            return stated, "stated"
        # an inductor on the part's own switching pin outranks a guess from its number
        if self._has_own_inductor(found.ref):
            return SWITCHER, "inductor on its switching pin"
        lib = str(self.graph.components[found.ref].get("lib_id") or "").partition(":")[0]
        if lib in _LIBRARY_TOPOLOGY:
            return _LIBRARY_TOPOLOGY[lib], "symbol library"
        kind = _KIND_TOPOLOGY.get(found.kind_guess)
        return (kind, "part number") if kind else (UNKNOWN, "not recognised")

    def _reg(self, found, setting: dict) -> Reg | None:
        """``found`` between its rails, or ``None`` when it makes none: an op-amp whose
        number looks like a regulator's (LM358) drives a signal, not a rail."""
        switching = self.switch_nets(found.ref)
        out = {self.rail_of[p["net_name"]] for p in found.power_out_pins
               if p["net_name"] not in switching}
        into = {self.rail_of[p["net_name"]] for p in found.power_in_pins
                if p["net_name"] not in switching
                and self.graph.net_kind(p["net_name"]) != "ground"}
        internal: set[str] = set()
        if found.kind_guess != "boost" and (
                made := {self.rail_of[net] for _l, _p, net in own_inductor_pads(
                    self.graph, found.ref)}):
            into -= made    # a converter may take its own supply from the rail it makes
            internal = {r for r in out - made if self._is_internal(found.ref, r)}
            out = (out | made) - internal
        if not out:     # a buck without an output pin: its rail is behind the inductor
            out = {self.rail_of[n] for n in switching} - into
        known = in_regulator_library(self.graph.components[found.ref])
        out = {r for r in out - into if known or self.is_power(r)}
        if not out:
            return None
        topology, basis = self._topology(found, setting.get("topology"))
        reg = Reg(found.ref, found.value, topology, basis, sorted(into), sorted(out),
                  internal=sorted(internal), charger=found.kind_guess == "charger")
        stated = setting.get("input_rail")
        if stated is not None:
            reg.input = self.rail_of[stated]
        elif len(into) == 1:
            reg.input = reg.inputs[0]
        return reg

    def _is_internal(self, ref: str, rail: str) -> bool:
        """Is this a supply that ``ref`` makes for itself: such a pin's name, and nothing
        on the net that could take a load current?"""
        nodes = [n for net in self.rails[rail].nets for n in self.graph.nodes_on(net)]
        own = [n for n in nodes if n["ref"] == ref]
        others = {n["ref"] for n in nodes} - {ref}
        return any(_INTERNAL_RE.match(self.pin_name(ref, str(n["pin"]))) for n in own) and all(
            _is_dnp(comp) or _is_test_point(comp) or _passive_kind(comp) in ("C", "R")
            for comp in (self.graph.components.get(r, {}) for r in others))

    def feeding(self, rail: str) -> list[Reg]:
        return [r for r in self.regs.values() if rail in r.outputs]

    # -- parts ---------------------------------------------------------------
    def parts_on(self, rail: str) -> Iterator[tuple[str, list[str]]]:
        """Each part with a pin on ``rail``, with those pins."""
        found: dict[str, list[str]] = {}
        for net in self.rails[rail].nets:
            for node in self.graph.nodes_on(net):
                found.setdefault(node["ref"], []).append(str(node["pin"]))
        yield from sorted(found.items())

    def no_load(self, ref: str, pins: list[str]) -> str | None:
        """Why this part draws nothing worth a budget line from the rail, or ``None``."""
        comp = self.graph.components.get(ref, {})
        kind, why = _passive_kind(comp), None
        if _is_dnp(comp):
            why = "not populated"
        elif _is_test_point(comp):
            why = "test point"
        elif kind == "C":
            why = "capacitor"
        elif self.series(ref):
            why = "in series with the rail"
        elif not _is_connector(comp) and _protection(comp, len(self.pins.get(ref, ()))):
            why = "protection part (leakage only)"
        elif kind is None and all(self._is_control(ref, p) for p in pins):
            why = "only control inputs on this rail"
        return why

    def _is_control(self, ref: str, pin: str) -> bool:
        fn = self.graph.pin_function(ref, pin)
        if fn in ("power_in", "power_out"):
            return False
        return fn in _CONTROL or (self._node[ref, pin].get("pintype") or "") == "input"

    def is_resistor(self, ref: str) -> bool:
        return _passive_kind(self.graph.components.get(ref, {})) == "R"

    def resistor(self, ref: str, volts: float | None) -> tuple[float | None, bool]:
        """``(V / R, grounded)``: what a resistor takes from the rail with its far end at
        ground, and whether it is there. ``None`` when V or R cannot be read."""
        ohm = _ohms(self.graph.components[ref].get("value"))
        grounded = any(self.graph.net_kind(n) == "ground" for _p, n in self.pins[ref])
        return (volts / ohm if volts is not None and ohm else None), grounded


__all__ = ["LINEAR", "LOAD_SWITCH", "SHUNT_MAX_OHM", "SWITCHER", "TOPOLOGIES", "UNKNOWN",
           "Load", "Rail", "Rails", "Reg"]
