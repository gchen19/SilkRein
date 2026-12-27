"""The feedback divider of a regulator, for :mod:`.rail_budget` (#867): which voltage does
it set, and is that the rail's?

The pin (FB, VFB, ADJ, VSENSE, ...) draws no current, so the resistors around it are a
linear network with the output rail and ground as its terminals. With ``k`` the part of
the output that the pin sees::

    reference against ground            V_out = V_ref / k        = V_ref (1 + R_top / R_bottom)
    reference between output and pin    V_out = V_ref / (1 - k)  = V_ref (1 + R_bottom / R_top)

The second holds for a linear regulator without a ground pin, an LM317.

``V_ref`` is stated (``regulators.<ref>.v_ref``) or a ``feedback_voltage`` row of the
part's datasheet table, never assumed. Without it the voltage is ``not_assessed``; an
open pin, a divider without a leg and one on another rail are findings all the same. A
network with anything else on it (a DAC, an optocoupler, an LED) is ``not_assessed``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
from silkrein.analysis.analysis.connector_protection import (
    _is_dnp,
    _is_test_point,
    _ohms,
    _passive_kind,
)
from silkrein.authoring.authoring.rail_budget_limits import Span
from silkrein.authoring.authoring.rail_budget_loads import LINEAR, Rails, Reg

#: How far the divider's voltage may be from the rail's: the +-5 % that the budget gives
#: a regulated rail (``power_synth_stages._pre_window``)
ALLOWED = 0.05
#: A series resistor up to this between output and pin is a place to inject a loop
#: measurement (10 to 100 ohm in application notes), not the leg of a divider
LINK_MAX_OHM = 100.0

_NOT_ASSESSED, _FINDINGS, _OK, _NOT_APPLICABLE = (
    "not_assessed", "findings", "no_findings", "not_applicable")
_FB_NAME_RE = re.compile(r"^(V?FB|V?ADJ|FEEDBACK|VSENSE)\d?$", re.IGNORECASE)
#: Names of pins that set the output on some parts and do something else on others
_MAYBE_RE = re.compile(r"^(V?SENSE|V?SNS|V?SET|N?FB\w*|VO?SNS|VOSENSE)\d?$", re.IGNORECASE)


def _names(name: str) -> list[str]:
    """``V_{FB}`` is VFB, and ``ADJ/GND`` two names."""
    return [re.sub(r"[{}_~]", "", part) for part in name.split("/")]


@dataclass
class _Network:
    """What the resistors around a feedback pin lead to."""

    net: str
    edges: list[tuple[str, str, str, float | None]] = field(default_factory=list)
    kind: dict[str, str] = field(default_factory=dict)      # net -> output | ground | other | inner
    parts: list[str] = field(default_factory=list)          # not a resistor, on the pin's net

    def ends(self, kind: str) -> list[str]:
        return [n for n, k in self.kind.items() if k == kind]

    def resistors_to(self, *nets: str) -> str:
        return ", ".join(sorted({r for r, a, b, _o in self.edges if a in nets or b in nets}))

    def share(self) -> float:
        """The voltage of the pin with the output at 1 V and ground at 0 V."""
        inner = self.ends("inner")
        at = {n: i for i, n in enumerate(inner)}
        g, i = np.zeros((len(inner), len(inner))), np.zeros(len(inner))
        for _ref, a, b, ohm in self.edges:
            siemens = 1.0 / max(ohm or 0.0, 1e-3)
            for near, far in ((a, b), (b, a)):
                if near not in at:
                    continue
                g[at[near], at[near]] += siemens
                if far in at:
                    g[at[near], at[far]] -= siemens
                elif self.kind[far] == "output":
                    i[at[near]] += siemens
        return float(np.linalg.solve(g, i)[at[self.net]])


class Feedback:
    """The feedback network of ``reg`` seen from its output ``rail``."""

    def __init__(self, rails: Rails, reg: Reg, rail: str):
        self.rails, self.graph, self.reg, self.rail = rails, rails.graph, reg, rail
        self.switching = rails.switch_nets(reg.ref)
        named = {pin: rails.pin_name(reg.ref, pin) for pin, _n in rails.pins.get(reg.ref, ())}
        self.pins = {p: n for p, n in named.items() if any(map(_FB_NAME_RE.match, _names(n)))}
        self.maybe = sorted(n for p, n in named.items() if p not in self.pins
                            and any(map(_MAYBE_RE.match, _names(n))))
        self.nets = list(dict.fromkeys(self.graph.net_of(reg.ref, p) for p in self.pins))

    # -- the network ---------------------------------------------------------
    def _is_inert(self, ref: str) -> bool:
        comp = self.graph.components.get(ref, {})
        return _is_dnp(comp) or _is_test_point(comp) or _passive_kind(comp) == "C"

    def _is_resistor(self, ref: str) -> bool:
        return self.rails.is_resistor(ref) and len(self.rails.pins.get(ref, ())) == 2

    def _kind(self, net: str) -> str:
        if self.graph.net_kind(net) == "ground":
            return "ground"
        if net not in self.switching and self.rails.rail_of[net] == self.rail:
            return "output"
        plain = all(self._is_inert(n["ref"]) or self._is_resistor(n["ref"])
                    for n in self.graph.nodes_on(net))
        return "inner" if plain and self.graph.net_kind(net) != "power" else "other"

    def network(self, start: str) -> _Network:
        out, todo, seen = _Network(start, kind={start: "inner"}), [start], set()
        while todo:
            net = todo.pop()
            for node in self.graph.nodes_on(net):
                ref = node["ref"]
                if ref in seen or self._is_inert(ref) or (
                        ref == self.reg.ref and str(node["pin"]) in self.pins):
                    continue
                if not self._is_resistor(ref):
                    out.parts.append(ref)
                    continue
                seen.add(ref)
                a, b = (n for _p, n in self.rails.pins[ref])
                if a == b:
                    continue
                out.edges.append((ref, a, b, _ohms(self.graph.components[ref].get("value"))))
                far = b if a == net else a
                if far not in out.kind:
                    out.kind[far] = self._kind(far)
                    if out.kind[far] == "inner":
                        todo.append(far)
        return out

    def _pick(self) -> _Network | None:
        """The network that belongs to this rail: the one that reaches it, or the only one
        of a part with one output. ``None`` when that cannot be told."""
        found = [self.network(n) for n in self.nets]
        here = [n for n in found if self._kind(n.net) == "output" or n.ends("output")]
        if len(here) == 1:
            return here[0]
        return found[0] if len(found) == 1 and len(self.reg.outputs) == 1 else None

    # -- the verdict ---------------------------------------------------------
    def _who(self) -> str:
        return f"{self.reg.ref} ({self.reg.value})"

    def _error(self, text: str, **seen) -> dict:
        return {"status": _FINDINGS, "severity": "error", **seen,
                "message": f"{self._who()} feedback: {text}"}

    def _share(self, net: _Network) -> tuple[float | None, bool, dict | None]:
        """``(k, the network has no leg to ground, None)``, or ``(None, _, the verdict)``
        where the network alone decides or cannot be read."""
        pin = "/".join(dict.fromkeys(self.pins.values()))
        kind = self._kind(net.net)
        if kind == "output":
            return 1.0, False, None
        if kind == "ground":
            return (0.0, False, None) if self._floating() else (None, False, _unknown(
                f"{pin} is on ground, which on some parts selects a preset output",
                [f"the datasheet's word on {pin} at ground"]))
        if verdict := self._ends(net, pin):
            return None, False, verdict
        unread = sorted(r for r, _a, _b, ohm in net.edges if ohm is None)
        if unread:
            return None, False, _unknown(f"the value of {', '.join(unread)} cannot be read",
                                         [f"a resistance as the value of {r}" for r in unread])
        return net.share(), not net.ends("ground"), None

    def _open(self, pin: str) -> dict:
        if all(map(_FB_NAME_RE.match, _names(pin))):
            return self._error(f"{pin} is not connected to any resistor, so nothing sets the "
                               f"voltage of {self.rail}")
        return _unknown(f"{pin} is not connected, which its other function may allow",
                        [f"the datasheet's word on an open {pin}"])

    def _ends(self, net: _Network, pin: str) -> dict | None:
        """The verdict on where the network leads, or ``None`` for output and ground only."""
        if net.parts:
            return _unknown(
                f"{', '.join(sorted(set(net.parts)))} is on the net of {pin} as well, so the "
                "resistors alone do not set the output", ["a simulation of the loop"])
        if not net.edges:
            return self._open(pin)
        others = net.ends("other")
        if others and not net.ends("output") and all(map(self._is_wrong_rail, others)):
            return self._error(f"{net.resistors_to(*others)} leads from {pin} to "
                               f"{', '.join(others)}, not to {self.rail}, the rail it makes")
        if others:
            return _unknown(f"{net.resistors_to(*others)} ties {pin} to {', '.join(others)}, "
                            "whose voltage is not known here", ["a simulation of the loop"])
        if not net.ends("output"):
            return self._error(f"no resistor leads from {pin} to {self.rail}, so the output "
                               "is not regulated")
        return None

    def _is_wrong_rail(self, net: str) -> bool:
        return net in self.switching or (
            self.graph.net_kind(net) == "power" and not self._behind_a_pass_part(net))

    def _behind_a_pass_part(self, net: str) -> bool:
        """Is ``net`` the output rail behind a diode or a transistor? Sensing there is wanted."""
        return any(re.match(r"[DQ]\d", node["ref"]) and any(
            self.rails.rail_of[n] == self.rail for _p, n in self.rails.pins[node["ref"]])
            for node in self.graph.nodes_on(net))

    def _grounded(self) -> bool:
        return any(self.graph.net_kind(n) == "ground"
                   for p, n in self.rails.pins[self.reg.ref] if p not in self.pins)

    def _floating(self) -> bool:
        return self.reg.topology == LINEAR and not self._grounded()

    def set_voltage(self, v_ref: Span | None) -> Span | None:
        """The output voltage that the divider sets, where it can be worked out."""
        net = self._pick() if self.pins else None
        if net is None or v_ref is None or not (self._grounded() or self._floating()):
            return None
        k = self._share(net)[0]
        k = None if k is None else (1 - k if self._floating() else k)
        return None if not k else Span(v_ref.low / k, v_ref.high / k, "divider")

    def check(self, v_ref: Span | None, window: list[float] | None) -> dict:
        """The verdict. ``window`` is the rail's stated range."""
        if not self.pins:
            return self._without_a_pin(v_ref)
        if (net := self._pick()) is None:
            return _unknown("which feedback pin belongs to this output cannot be told",
                            ["a resistor from one feedback pin to this rail"])
        _k, no_bottom, verdict = self._share(net)
        seen = {"pins": sorted(self.pins), "divider": self._divider(net),
                "v_ref": v_ref.as_dict() if v_ref else None}
        if verdict:
            return {**verdict, **seen}
        if not (self._grounded() or self._floating()):
            return _unknown("what its reference is measured against is not known: it has no "
                            "ground pin", ["the datasheet's output voltage equation"], **seen)
        return self._judged(net, v_ref, window, seen, no_bottom=no_bottom)

    def _judged(self, net: _Network, v_ref: Span | None, window: list[float] | None,
                seen: dict, *, no_bottom: bool) -> dict:
        if no_bottom and (self._floating() or (v_ref is None and sum(
                e[3] for e in net.edges) > LINK_MAX_OHM)):
            return self._error("no resistor leads to ground, so the divider sets no voltage above "
                               "the reference", **seen)
        if v_ref is None:
            return _unknown("the reference voltage is not known, so nor is the voltage the "
                            "feedback sets", [f"regulators.{self.reg.ref}.v_ref"], **seen)
        gives = self.set_voltage(v_ref)
        if gives is None:       # the pin sits on the output (floating part) or on ground
            return self._error("the feedback pin is tied to the output or to ground, so the "
                               "reference has nothing to regulate against", **seen)
        return self._against_rail(gives, window, seen, no_bottom=no_bottom)

    def _against_rail(self, gives: Span, window: list[float] | None, seen: dict, *,
                      no_bottom: bool) -> dict:
        rail = self.rails.rails[self.rail]
        seen["output_v"] = round((gives.low + gives.high) / 2, 4)
        if rail.volts is None or rail.source == "divider":
            return _unknown("nothing says which voltage the rail should have",
                            [f"rail_voltages.{self.rail}"], **seen)
        if rail.volts <= 0:
            return _unknown("a negative output is not judged",
                            ["the datasheet's output voltage equation"], **seen)
        low, high = window or (rail.volts, rail.volts)
        low, high = low * (1 - ALLOWED), high * (1 + ALLOWED)
        if gives.high < low or gives.low > high:
            ref = seen["v_ref"]
            volts = (f"{ref['low']:g}" if ref["low"] == ref["high"]
                     else f"{ref['low']:g} to {ref['high']:g}")
            how = seen["divider"] or "the pin on the output itself"
            what = f"{how} with a {volts} V reference gives {seen['output_v']:.3g} V"
            why = " (no resistor leads to ground)" if no_bottom else ""
            said = {"rail name": "by its name", "spec": "by the spec"}.get(rail.source, "as stated")
            return self._error(f"{what}{why}, but {self.rail} is {rail.volts:g} V {said}", **seen)
        if low <= gives.low and gives.high <= high:
            return {"status": _OK, **seen}
        return _unknown("the reference's spread decides whether this is the rail's voltage",
                        [f"regulators.{self.reg.ref}.v_ref"], **seen)

    def _divider(self, net: _Network) -> str | None:
        """``33.2k / 10k``, or each resistor by name when there are more than two."""
        if not net.edges:
            return None
        value = {r: str(self.graph.components[r].get("value")) for r, *_x in net.edges}
        top = {r for r, a, b, _o in net.edges if "output" in (net.kind[a], net.kind[b])}
        if len(net.edges) == 2 and len(top) == 1:
            return " / ".join(value[r] for r in sorted(value, key=lambda r: r not in top))
        return ", ".join(f"{r} {v}" for r, v in sorted(value.items()))

    def _without_a_pin(self, v_ref: Span | None) -> dict:
        if self.maybe:
            return _unknown(f"its pin {', '.join(self.maybe)} may set the output and is not read",
                            ["the datasheet's output voltage equation"])
        if v_ref is not None and v_ref.source == "stated":
            return _unknown("v_ref is stated, but no feedback pin is recognised by name",
                            ["a pin named FB, VFB, ADJ or VSENSE in the symbol"])
        return {"status": _NOT_APPLICABLE,
                "reason": "no pin is named as a feedback pin, so there is no divider to judge"}


def _unknown(reason: str, needs: list[str], **seen) -> dict:
    return {"status": _NOT_ASSESSED, "reason": reason, "needs": needs, **seen}


def take_divider_voltages(rails: Rails, v_refs: dict[str, Span | None]) -> None:
    """Give a rail whose voltage nobody states and its name does not say the one that the
    divider of its only regulator sets."""
    for reg in rails.regs.values():
        for name in reg.outputs:
            rail = rails.rails[name]
            if rail.volts is not None or len(rails.feeding(name)) != 1:
                continue
            if gives := Feedback(rails, reg, name).set_voltage(v_refs[reg.ref]):
                rail.volts, rail.source = round((gives.low + gives.high) / 2, 4), "divider"


__all__ = ["ALLOWED", "Feedback", "take_divider_voltages"]
