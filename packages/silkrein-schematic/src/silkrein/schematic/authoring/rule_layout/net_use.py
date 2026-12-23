"""What a net is for, where its name does not say it or says it wrongly.

A name somebody chose is believed: ``GND`` is a ground and ``+5V`` a supply. Two kinds of net
need the roles of the pins as well. A net nobody named has KiCad's own name (``Net-(U2-GND)``),
which says nothing: it is ground when ground pins are on it, and it never appears on a supply
symbol under that name. And a name may contradict every pin on its net: ``VSSA`` on a reference
pin with a capacitor to ``GND`` is no ground.

:func:`net_uses` gives such a net its class (``G`` a ground, ``P`` a supply, ``S`` a signal) and
the name it is drawn under; every other net is read by its name as before. A net without a name
is a wire wherever a wire will do, because a wire is what its author drew.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net

from ..part_identity.rails import is_below_ground, is_positive_supply
from .values import CHIPS, REGULATORS

_AUTO = re.compile(r"Net-\(.+\)|unconnected-\(.+\)")
_KEY = "_class"  # on a net of the spec the layout works on
_WIRED = frozenset({"switch", "bootstrap"})  # a node of a converter, whatever feeds it
_LOWEST = frozenset({"ground", "negative_supply"})
_REFERENCE = re.compile(r"[AD]?V?REF\w*[+-]?")
_NAMED_OUT = re.compile(r"[+-]?V_?OUT\d*[+-]?")  # says nothing without the chip that makes it


def is_auto_name(net) -> bool:
    """Is this a name KiCad gives a net that nobody named?"""
    return bool(_AUTO.fullmatch(net or ""))


def stated_class(net):
    """``{name: class}`` of one net of a spec that :func:`with_uses` returned, else nothing."""
    return {net["name"]: net[_KEY]} if _KEY in net else {}


@dataclass(frozen=True)
class NetUse:
    """The class of a net and the name it is drawn under."""

    cls: str
    name: str


def with_uses(spec, uses):
    """A copy of ``spec`` in which these nets carry their class and the name they are drawn
    under."""
    nets = [{**n, "name": uses[n["name"]].name, _KEY: uses[n["name"]].cls}
            if n["name"] in uses else n for n in spec["nets"]]
    return {**spec, "nets": nets}


def net_uses(spec, parts) -> dict[str, NetUse]:
    """``{net: NetUse}`` for the nets whose name does not decide. ``parts``: what each part is."""
    return _Uses(spec, parts).found()


class _Uses:
    """The nets of one spec with the pins on them."""

    def __init__(self, spec, parts):
        self.parts = parts
        self.nodes = {n["name"]: [(str(r), str(p)) for r, p in n["nodes"]] for n in spec["nets"]}
        self.names = [n["name"] for n in spec["nets"]]
        self.does = {n: self._roles(n) for n in self.names}

    def found(self):
        """Every use, the ground of the most pins first: it is the one called ``GND``."""
        out = {n: NetUse(c, n) for n in self.names if (c := self._gainsaid(n))}
        self.grounds = {n for n in self.names if out.get(n, NetUse("G", n)).cls == "G"
                        and is_ground_net(n)}
        autos = sorted((n for n in self.names if is_auto_name(n)),
                       key=lambda n: (-len(self.nodes[n]), n))
        taken = {n.upper() for n in self.names}
        for n in autos:
            if self._is_return(n):
                self.grounds.add(n)
                out[n] = NetUse("G", self._free("GND", self._owner(n, _LOWEST), taken))
        if not self.grounds:
            out |= {n: NetUse("G", n) for n in self._only_return()}
        for n in autos:
            if n not in out:
                name = self._supply_name(n)
                out[n] = NetUse("P", self._free(*name, taken)) if name else NetUse("S", n)
        return out

    # --- the pins
    def _device(self, ref):
        """Not a two-pin part that lies or hangs in a line."""
        part = self.parts.get(ref)
        return part is not None and (len(part.pins) > 2 or part.kind in ("connector", "battery"))

    def _own(self, ref, pad):
        """What a pin does by its own name; the name of its net does not count."""
        pin = self.parts[ref].pins.get(pad) if ref in self.parts else None
        if pin is None or not pin.name:
            return None
        if _REFERENCE.fullmatch(name := _plain(pin.name).upper()):
            return "reference"
        if pin.role == "output" and name.startswith("-"):
            return "return"  # the low side of a supply without a ground of its own
        if "net's name" in pin.evidence or pin.role in ("unknown", "nc", "signal", "passive"):
            return "supply" if _names_a_rail(name) else None
        return pin.role

    def _roles(self, net):
        """``{role: [refs]}`` of the pins of the devices on a net, by their own names."""
        out = {}
        for ref, pad in self.nodes[net]:
            if self._device(ref) and (role := self._own(ref, pad)):
                out.setdefault(role, []).append(ref)
        return out

    def _owner(self, net, roles):
        """The part whose pin says what the net is."""
        return min((r for role in roles for r in self.does[net].get(role, ())), default="")

    # --- names that the pins contradict
    def _gainsaid(self, net):
        """The class of a net that is called a ground and is none: it only reaches supply and
        reference pins of chips, a header, and capacitors to the ground of the sheet."""
        if not is_ground_net(net):
            return None
        chip = []
        for ref, pad in self.nodes[net]:
            part = self.parts.get(ref)
            if part is None:
                return None
            if part.kind in CHIPS:
                chip.append(self._own(ref, pad))
            elif part.kind in ("capacitor", "polarized_capacitor"):
                if not any(q.net != net and is_ground_net(q.net) for q in part.pins.values()):
                    return None
            elif part.kind != "connector" or self._own(ref, pad):
                return None
        if not chip or not set(chip) <= {"supply", "bias", "reference"}:
            return None
        real = any(is_ground_net(n) and self.does[n].get("ground") for n in self.names if n != net)
        return ("P" if set(chip) == {"supply"} else "S") if real else None

    def _only_return(self):
        """In a circuit without any ground: the one net that the ground pins of two chips or
        more are on, whatever it is called."""
        hit = [n for n in self.names if len(set(self.does[n].get("ground", ()))) > 1
               and not is_below_ground(n) and not {"supply", "output"} & set(self.does[n])]
        return hit if len(hit) == 1 else []

    # --- nets that nobody named
    def _is_return(self, net):
        """Ground pins are on it and nothing that gives a supply or a signal."""
        does = set(self.does[net])
        low = "ground" in does or ("negative_supply" in does and not self.grounds)
        if not low or does & {"supply", "output", "switch", "bootstrap"}:
            return False
        nodes = self.nodes[net]
        # a ground that one part passes on to the next is the wire between them, and one that a
        # part lifts off the ground of the sheet is the wire to that part
        passed = self.grounds and len(nodes) == 2 and all(self._device(r) for r, _p in nodes)
        return not passed and not any(self._lifted(r, net) for r, _p in nodes)

    def _lifted(self, ref, net):
        """Does this part lie between the net and a ground, and is it no capacitor?"""
        part = self.parts.get(ref)
        return part is not None and not self._device(ref) and "capacitor" not in part.kind \
            and any(q.net in self.grounds and q.net != net for q in part.pins.values())

    def _supply_name(self, net):
        """``(name, ref of the pin that has it)`` for a net that is drawn as a rail: three pins
        or two devices are on it, not all of one part, and one of its pins has the name of a
        supply. A supply that one part passes on to the next one like it is the wire between
        them."""
        nodes, does = self.nodes[net], set(self.does[net])
        devices = {r for r, _p in nodes if self._device(r)}
        few = max(len(devices), len(nodes) - 1) < 2 or len({r for r, _p in nodes}) < 2
        if few or does & (_WIRED | {"ground"}):
            return None
        said = [(name, ref) for ref, pad in nodes if self._device(ref)
                and self._own(ref, pad) in ("supply", "negative_supply", "input", "output")
                and _names_a_rail(name := _plain(self.parts[ref].pins[pad].name),
                                  self.parts[ref].kind in REGULATORS)]
        if not said or (len(nodes) == 2 and len(said) == 2 and said[0][0] == said[1][0]):
            return None
        count = Counter(name.upper() for name, _r in said)
        return min(said, key=lambda t: (not re.search(r"\d", t[0]), -count[t[0].upper()], t))

    @staticmethod
    def _free(name, ref, taken):
        """The name, with the reference of its part when another net has it already."""
        own = f"{name}_{_plain(ref)}"
        tries = [name, own, *(f"{own}_{i}" for i in range(2, 99))]
        got = next(t for t in tries if t.upper() not in taken)
        taken.add(got.upper())
        return got


def _plain(text):
    """A pin name or a reference as a net can have it."""
    return re.sub(r"[^A-Za-z0-9_.+-]", "", text)


def _names_a_rail(name, regulator=False):
    """Would a reader take this pin name for a supply? ``VOUT`` is one at a regulator alone, and
    the ``+`` of a battery is no name."""
    if _NAMED_OUT.fullmatch(name.upper()):
        return regulator
    rail = is_power_net(name) or is_positive_supply(name) or is_below_ground(name)
    return rail and bool(re.search(r"\w", name))
