"""Op-amp inputs exchanged: does the feedback go to the inverting input (#876)?

An op-amp holds its inputs together only with negative feedback, a path from its output to
IN-. With the two inputs exchanged the same path goes to IN+ and the output sits at a supply
rail. ERC sees two inputs that are each wired to something.

The path is followed through two-pin resistors, capacitors, inductors, ferrites and fuses and
through potentiometers. It ends at a ground, at a supply rail and at a net another output drives:
what those carry does not come from this output. First only what carries direct current counts:

* the output wired to IN- (a follower) is right, and wired to IN+ is a finding;
* a path to one input only decides it. A capacitor from the output to IN+ (Sallen-Key, Wien
  bridge) does not count against a direct path to IN-;
* a path that reaches IN+ only by way of IN- counts for IN-: a divider passes on less than it
  gets, so the feedback to IN- is the stronger one (and the same the other way round);
* with no direct path at all, a capacitor decides (an integrator).

Not judged, with the reason: separate paths to both inputs (Howland pump, a difference between
two dividers), a loop through a diode, a transistor, a resistor network or another chip, which
depends on that part, no loop at all, and a part whose pins do not say which input belongs to which output.

Two circuits cannot be told from a mistake. **A Schmitt trigger built from an op-amp is the same
netlist as an amplifier with its inputs exchanged** and is a finding. A comparator is left out by
its library or description. A loop that closes off the board, behind a connector, is not seen.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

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
    _library,
    _passive_kind,
    _symbol,
    _text,
)
from silkrein.analysis.analysis.graph import NetGraph

_CH = r"[1-4A-D]"
_INPUT = re.compile(
    rf"(?P<a>{_CH})?(?:V?IN(?P<b>{_CH})?(?P<s1>[+-])|(?P<s2>[+-])(?:V?IN)?|"
    rf"V?IN(?P<c>{_CH})?(?P<s3>[PN]))(?P<d>{_CH})?")
_OUTPUT = re.compile(rf"(?P<a>{_CH})?V?O(?:UT(?:PUT)?)?(?P<d>{_CH})?")

_OPAMP = re.compile(r"\bop[- ]?amps?\b|operational[- ]amplifier", re.IGNORECASE)
_OPAMP_LIBRARY = re.compile(r"amplifier_operational", re.IGNORECASE)
_COMPARATOR_LIBRARY = re.compile(r"comparator", re.IGNORECASE)
_UNREADABLE = "its pins do not read as IN+, IN- and one output"
#: Parts with + and - inputs that need no feedback to IN-, or have their own inside.
_OTHER = (
    (re.compile(r"comparator|\bLM[23]?(?:311|319|339|393|2901|2903)|\bLMV(?:331|393|339)",
                re.IGNORECASE), "a comparator needs no negative feedback"),
    (re.compile(r"transconductance|\bOTA\b|CA3080|LM13[67]00|AS13704", re.IGNORECASE),
     "a transconductance amplifier is used without feedback too"),
    (re.compile(r"instrumentation|difference amp|differential amp|current[- ]sens|audio|"
                r"Amplifier_(?:Audio|Current|Difference|Instrumentation|Buffer|Video)|isolat",
                re.IGNORECASE), "not a plain op-amp: its feedback is inside the part"),
)
_DRIVES = frozenset({"output", "open_collector", "open_emitter", "tri_state"})
_DIRECT = frozenset({"R", "L", "FB", "F"})


@dataclass
class _Unit:
    """One amplifier: its nets."""

    ref: str
    plus: str
    minus: str
    outs: set[str]
    pads: set[str]
    name: str = ""


@dataclass
class _Pins:
    """The pins of one unit or channel, by what they are."""

    plus: set[str] = field(default_factory=set)
    minus: set[str] = field(default_factory=set)
    outs: set[str] = field(default_factory=set)
    pads: set[str] = field(default_factory=set)
    odd: bool = False


def _kind(comp: dict, nodes: list[dict]) -> tuple[str | None, str]:
    """``("opamp" | "other" | "unknown" | None, why)``."""
    text, library = _text(comp), _library(comp)
    whole = {"+", "-", "out"} <= {_read(n)[0] for n in nodes}
    transconductance = _OTHER[1]
    if _OPAMP_LIBRARY.fullmatch(library):
        # its descriptions name every use of an op-amp, a comparator too
        if transconductance[0].search(text):
            return "other", transconductance[1]
        # but the library also holds plain comparators: TS881
        about = str(comp.get("description") or "")
        if _OTHER[0][0].search(about) and not re.search("amp", about, re.IGNORECASE):
            return "other", _OTHER[0][1]
        return ("opamp", "") if whole else ("unknown", _UNREADABLE)
    if not whole:
        return None, ""
    if why := next((why for words, why in _OTHER if words.search(text)), None):
        if _OPAMP.search(text) and not _COMPARATOR_LIBRARY.search(library):
            return "unknown", ("its description names an op-amp and another kind of amplifier or "
                               "a comparator")
        return "other", why
    return ("opamp", "") if _OPAMP.search(text) else (
        "unknown", "its library and description do not say whether it is an op-amp")


def _read(node: dict) -> tuple[str, str]:
    """``("+" | "-" | "out" | "", channel)`` of a pin."""
    kind = (node.get("pintype") or "").partition("+")[0]
    name = re.sub(r"[ _./()]", "", bare_pin_name(node))
    if (m := _INPUT.fullmatch(name)) and not re.fullmatch(r"[A-D][+-]", name):   # USB's D+
        sign = m["s1"] or m["s2"] or {"P": "+", "N": "-"}[m["s3"]]
        if kind in ("output", "power_in", "power_out"):
            return ("odd" if kind == "output" else ""), ""
        return sign, m["a"] or m["b"] or m["c"] or m["d"] or ""
    if (m := _OUTPUT.fullmatch(name)) or (name in ("", "FB") and kind in _DRIVES):
        return "out", (m["a"] or m["d"] or "") if m else ""
    return "", ""


class _Circuit:
    """The graph with what the walks ask for again and again."""

    def __init__(self, graph: NetGraph):
        self.graph = graph
        self.nodes: dict[str, list[tuple[dict, str]]] = {}
        for net, nodes in graph.nets.items():
            for n in nodes:
                self.nodes.setdefault(n["ref"], []).append((n, net))
        self.units: dict[str, list[_Unit]] = {}
        self.unread: dict[str, str] = {}
        self.other: dict[str, str] = {}
        for ref in sorted(self.nodes):
            self._add(ref)

    def _add(self, ref: str) -> None:
        comp = self.graph.components.get(ref, {"ref": ref})
        if _is_dnp(comp) or _is_connector(comp) or _passive_kind(comp):
            return
        kind, why = _kind(comp, [n for n, _net in self.nodes[ref]])
        if kind == "other":
            self.other[ref] = why
        if kind == "unknown":
            self.unread[ref] = why
        if kind != "opamp":
            return
        units, left = self._units(ref, comp)
        self.units[ref] = units
        if left:
            self.unread[ref] = left

    def _units(self, ref: str, comp: dict) -> tuple[list[_Unit], str]:
        """The amplifiers in ``ref`` and why some of it could not be read."""
        of_unit = {str(pad): name for name, pads in (comp.get("units") or {}).items()
                   for pad in pads}
        groups: dict[str, _Pins] = {}
        for node, net in self.nodes[ref]:
            role, channel = _read(node)
            if not role:
                continue
            group = groups.setdefault(of_unit.get(str(node["pin"]), channel), _Pins())
            group.pads.add(str(node["pin"]))
            group.odd |= role == "odd"
            {"+": group.plus, "-": group.minus, "out": group.outs, "odd": set()}[role].add(net)
        units, bad = [], []
        for name, g in sorted(groups.items()):
            if len(g.plus) == len(g.minus) == 1 and g.outs and not g.odd and (
                    len(g.outs) == 1 or of_unit or self._one_amp(ref)):
                units.append(_Unit(ref, *g.plus, *g.minus, g.outs, g.pads,
                                   name if len(groups) > 1 else ""))
            else:
                bad.append(name)
        if not bad or any(groups[name].odd for name in bad):    # odd: two outputs, + and -
            return units, "" if units and not bad else _UNREADABLE
        return units, ("the pins " + (f"of unit {', '.join(bad)} " if all(bad) else "")
                       + "do not say which input belongs to which output")

    def _one_amp(self, ref: str) -> bool:
        return sum(_read(n)[0] == "+" for n, _net in self.nodes[ref]) == 1

    # --- walking ---------------------------------------------------------------------

    def _stiff(self, net: str, unit: _Unit) -> bool:
        """A net whose voltage is not this output's doing."""
        return net_role(self.graph, net) in ("ground", "power") or any(
            (n.get("pintype") or "").partition("+")[0] in ("output", "power_out")
            and not (n["ref"] == unit.ref and str(n["pin"]) in unit.pads)
            for n in self.graph.nodes_on(net))

    def _supply(self, net: str) -> bool:
        """A ground, or a rail that pins and not only a name make one."""
        role = net_role(self.graph, net)
        return role == "ground" or (role == "power" and any(
            (n.get("pintype") or "").startswith("power_") for n in self.graph.nodes_on(net)))

    def _pack(self, ref: str) -> bool:
        """More pins than say which one leads to which: a resistor network."""
        pins = len(self.nodes[ref])
        return pins != 2 and not (pins == 3 and "potentiometer" in _symbol(
            self.graph.components.get(ref, {})).lower())

    def _across(self, ref: str, net: str, kinds: Iterable[str]) -> set[str]:
        """The far nets of a passive that lets the signal through."""
        comp = self.graph.components.get(ref, {})
        far = {n for _p, n in self.nodes[ref]} - {net}
        if _is_dnp(comp) or _passive_kind(comp) not in kinds or self._pack(ref):
            return set()
        return far

    def passive(self, unit: _Unit, target: str, avoid: str, *, caps: bool) -> bool:
        """Whether the output reaches ``target`` through passives, not by way of ``avoid``."""
        kinds = _DIRECT | {"C"} if caps else _DIRECT
        seen, todo = set(unit.outs), list(unit.outs)
        while todo:
            net = todo.pop()
            if net == target:
                return True
            for ref in {n["ref"] for n in self.graph.nodes_on(net)}:
                new = {f for f in self._across(ref, net, kinds)
                       if f not in seen and f != avoid and not self._stiff(f, unit)}
                seen |= new
                todo += new
        return False

    def _through(self, ref: str, net: str) -> Iterator[str]:
        """The nets a signal on ``net`` may come out on, on the other side of any part."""
        comp = self.graph.components.get(ref, {})
        if _is_dnp(comp) or _is_connector(comp) or _is_test_point(comp):
            return
        if ref in self.units and ref not in self.unread:
            for other in self.units[ref]:
                if net in (other.plus, other.minus):
                    yield from other.outs
            return
        yield from {n for _p, n in self.nodes[ref]} - {net}

    def active(self, unit: _Unit, target: str, avoid: str) -> list[str] | None:
        """The parts ``passive`` does not cross (no passives, or a network of them) on a loop
        to ``target``, or ``None``: the way with the fewest parts."""
        seen: set[str] = set(unit.outs)
        todo: list[tuple[str, tuple[str, ...]]] = [(n, ()) for n in sorted(unit.outs)]
        for net, via in todo:           # grows while it is read: breadth first
            if net == target:
                return [r for r in via if self._pack(r)
                        or not _passive_kind(self.graph.components.get(r, {}))]
            for ref in sorted({n["ref"] for n in self.graph.nodes_on(net)}):
                if ref == unit.ref and len(self.units[ref]) == 1:
                    continue
                for far in sorted(self._through(ref, net)):
                    if far not in seen and far != avoid and not self._supply(far):
                        seen.add(far)
                        todo.append((far, (*via, ref)))
        return None


def _wrong(how: str) -> dict:
    return finding(
        f"the output is fed back to IN+ {how} and not to IN-, so it goes to a supply rail and "
        "stays there: IN+ and IN- look exchanged. Only a Schmitt trigger is meant to be wired "
        "like this", feedback="positive")


def _by_wire(unit: _Unit) -> dict | None:
    """The verdict where the output and the inputs share nets, else ``None``."""
    if all(_is_open(net) for net in unit.outs):
        return unknown("its output is on no net", "what the output drives")
    if unit.plus == unit.minus:
        return unknown("IN+ and IN- are on one net", "what this amplifier is for")
    if unit.minus in unit.outs:
        return fine(feedback="negative")
    if unit.plus in unit.outs:
        return _wrong("by a wire")
    return None


def _judge(circuit: _Circuit, unit: _Unit) -> dict:
    if said := _by_wire(unit):
        return said

    def to(target: str, avoid: str) -> tuple[bool, bool]:
        return (circuit.passive(unit, target, avoid, caps=False),
                circuit.passive(unit, target, avoid, caps=True))

    minus, minus_ac = to(unit.minus, unit.plus)
    plus, plus_ac = to(unit.plus, unit.minus)
    if minus and not plus:
        return fine(feedback="negative")
    if (minus and plus) or (minus_ac and plus_ac) or (plus and minus_ac):
        return unknown("the output is fed back to both inputs, and which path is the stronger "
                       "decides", "the gain of both paths")
    loops = {pin: parts for pin, net, avoid in (
        ("IN-", unit.minus, unit.plus), ("IN+", unit.plus, unit.minus))
        if (parts := circuit.active(unit, net, avoid))}
    blocked = "IN-" in loops if plus else bool(loops)
    if blocked:
        pin, parts = next(iter(loops.items()))
        return unknown(f"the loop to {pin} goes through {', '.join(parts)}, and that part "
                       "decides whether it is negative",
                       f"what {parts[0]} does to the signal")
    if plus or plus_ac:
        return _wrong("through passive parts")
    return fine(feedback="negative") if minus_ac else unknown(
        "no path from the output back to an input was found",
        "whether it is meant to run without feedback")


def check_opamp_inputs(graph: NetGraph) -> dict:
    """Judge the feedback of every op-amp of an annotated ``graph``.

    ``{status, amplifiers, findings, not_assessed, skipped}``: one row per amplifier, so two
    for a dual op-amp, with the ``unit``. ``skipped`` names the comparators and other parts with
    + and - inputs that were left out, and why. What counts as feedback is in the module's
    docstring."""
    circuit = _Circuit(graph)
    rows: list[dict] = []
    for ref in sorted({*circuit.units, *circuit.unread}):
        for unit in circuit.units.get(ref, ()):
            row = {"ref": ref, "net": min(unit.outs), **_judge(circuit, unit)}
            if unit.name:
                row["unit"] = unit.name
                for key in {"message", "reason"} & row.keys():
                    row[key] = f"unit {unit.name}: {row[key]}"
            rows.append(row)
        if why := circuit.unread.get(ref):
            rows.append({"ref": ref, **unknown(why, "a symbol with pins IN+, IN- and OUT")})
    out = report("amplifiers", rows, "no op-amp recognised by its library or description")
    return {**out, "skipped": [{"ref": r, "reason": why} for r, why in circuit.other.items()]}


__all__ = ["check_opamp_inputs"]
