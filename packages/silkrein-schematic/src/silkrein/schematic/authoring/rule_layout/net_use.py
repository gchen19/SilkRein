"""What a net is for, where its name does not say it or says it wrongly.

A name somebody chose is believed: ``GND`` is a ground and ``+5V`` a supply. Two kinds of net
need the roles of the pins as well. A net nobody named has KiCad's own name (``Net-(U2-GND)``),
which says nothing: it is ground when ground pins are on it, and it never appears on a supply
symbol under that name. And a name may say something else than the pins on its net: ``VSSA`` on a
reference pin with a capacitor to ``GND`` is no ground, ``V+`` at the input of an amplifier no
supply, and ``GND_HOST_SIDE`` on a ground pin is a ground whatever else it says.

:func:`net_uses` gives such a net its class (``G`` a ground, ``P`` a supply, ``S`` a signal) and
the name it is drawn under; every other net is read by its name as before. A net without a name
is a wire wherever a wire will do, because a wire is what its author drew.

The other nets are asked twice, and the answers may differ. What is read before the model is
built (symbols, boxes, what a capacitor serves) asks ``is_ground`` and ``is_supply`` of the
drawing or of the reading: the stated class, else the name alone
(:func:`.rail_names.is_supply_name`). The model weighs the pins and the parts on the net as well.
Its class, and its ``is_supply``, decide how the net is drawn.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from ..part_identity.rails import is_below_ground, is_ground_name
from .common_net import CommonNet
from .rail_names import (
    Said,
    is_rail_word,
    is_supply_name,
    negative_name,
    only_a_signal,
    plain,
    said_by,
    supply_name,
    volts_of,
)
from .values import CHIPS, REGULATORS

_AUTO = re.compile(r"Net-\(.+\)|unconnected-\(.+\)")
_KEY = "_class"  # on a net of the spec the layout works on
_WIRED = frozenset({"switch", "bootstrap"})  # a node of a converter, whatever feeds it
_LOWEST = frozenset({"ground", "negative_supply"})
_REFERENCE = re.compile(r"[AD]?V?REF\w*[+-]?")
_GIVEN = frozenset({"supply", "output", "switch", "bootstrap"})  # comes out of a pin or feeds one
_EITHER = re.compile(r"VS?[+-]")  # a supply of an amplifier, or the two inputs of one
_GROUND_WORD = re.compile(r"(?<![A-Z0-9])[A-Z]?GND[A-Z]?\d*(?![A-Z0-9])")  # in GND_HOST_SIDE
_POWER_PINS = frozenset({"power_in", "power_out"})
#: Types of pins that KiCad lets nobody join to a ``power_out``, which a PWR_FLAG has.
FLAG_CLASH = frozenset({"output", "tri_state", "open_collector", "open_emitter"})
_DRIVES = FLAG_CLASH | {"bidirectional"}
_IN_LINE = frozenset({"switch", "fuse", "diode", "ferrite_bead"})  # a supply comes through it


def is_auto_name(net) -> bool:
    """Is this a name KiCad gives a net that nobody named?"""
    return bool(_AUTO.fullmatch(net or ""))


def left_open(net) -> bool:
    """Is this KiCad's name for the pins that a sheet leaves open?"""
    return net.startswith("unconnected-(") and is_auto_name(net)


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
        made = any(is_ground_name(n) and self._made(n) for n in self.names)
        self.grounds = {n for n in self.names if out.get(n, NetUse("G", n)).cls == "G"
                        and is_ground_name(n)}
        busiest = sorted(self.names, key=lambda n: (-len(self.nodes[n]), n))
        autos = [n for n in busiest if is_auto_name(n)]
        for n in busiest:
            if n not in out and n not in autos and (cls := self._besides(n)):
                out[n] = NetUse(cls, n)
                self.grounds |= {n} if cls == "G" else set()
        taken = {n.upper() for n in self.names}
        for n in autos:
            if self._is_return(n):
                self.grounds.add(n)
                out[n] = NetUse("G", self._free("GND", self._owner(n, _LOWEST), taken))
        if not (self.grounds or made):  # one that an output makes is the common net already
            for n in self._common():
                self.grounds.add(n)
                out[n] = NetUse("G", self._free("GND", "", taken) if is_auto_name(n) else n)
        for n in autos:
            if n not in out:
                name = self._supply_name(n)
                out[n] = NetUse("P", self._free(*name, taken)) if name else NetUse("S", n)
        return out

    def _common(self):
        """The ground of a circuit in which no net has the name of one and no unnamed net has a
        ground pin: ``[net]`` or nothing."""
        driven = {n for n in self.names if self._types(n) & FLAG_CLASH}
        look = CommonNet(self.parts, self.nodes, self.does, driven)
        made = {n for n in self.names
                if any(self.parts[r].kind in REGULATORS for r in self.does[n].get("output", ()))}
        highs = {n for n in self.names if (n in made or "supply" in self.does[n])
                 and "negative_supply" not in self.does[n]}
        lows = sorted((n for n in self.names if "negative_supply" in self.does[n]
                       and not self.does[n].keys() & _GIVEN),
                      key=lambda n: (-len(self.nodes[n]), n))
        for low in lows:
            if between := look.between(low, highs):
                return [between]
        for low in lows:
            if is_auto_name(low) and not self._between_grounds(low):
                return [low]
        return self._only_return() or [n for n in [look.returned()] if n]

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
        if _REFERENCE.fullmatch(name := plain(pin.name).upper()):
            return "reference"
        if pin.role == "output" and name.startswith("-"):
            return "return"  # the low side of a supply without a ground of its own
        if "net's name" in pin.evidence or pin.role in ("unknown", "nc", "signal", "passive"):
            return "supply" if is_rail_word(name) else None
        if pin.role == "input" and name.startswith("-V") and self.parts[ref].kind in REGULATORS:
            return "return"
        return pin.type if pin.role == "supply" and only_a_signal(pin) else pin.role

    def _roles(self, net):
        """``{role: [refs]}`` of the pins of the devices on a net, by their own names."""
        out = {}
        for ref, pad in self.nodes[net]:
            if self._device(ref) and (role := self._own(ref, pad)):
                out.setdefault(role, []).append(ref)
        return out

    def _types(self, net):
        """The electrical types of the pins on a net."""
        return {self.parts[r].pins[p].type for r, p in self.nodes[net]
                if r in self.parts and p in self.parts[r].pins}

    def _owner(self, net, roles):
        """The part whose pin says what the net is."""
        return min((r for role in roles for r in self.does[net].get(role, ())), default="")

    # --- names that the pins contradict
    def _gainsaid(self, net):
        """The class of a net that is called a ground and is none: it only reaches supply and
        reference pins of chips, a header, and capacitors to the ground of the sheet."""
        if not is_ground_name(net) or self._made(net):
            return "S" if is_ground_name(net) else None
        chip = []
        for ref, pad in self.nodes[net]:
            part = self.parts.get(ref)
            if part is None:
                return None
            if part.kind in CHIPS:
                chip.append(self._own(ref, pad))
            elif part.kind in ("capacitor", "polarized_capacitor"):
                if not any(q.net != net and is_ground_name(q.net) for q in part.pins.values()):
                    return None
            elif part.kind != "connector" or self._own(ref, pad):
                return None
        if not chip or not set(chip) <= {"supply", "bias", "reference"}:
            return None
        real = any(is_ground_name(n) and self.does[n].get("ground") for n in self.names if n != net)
        return ("P" if set(chip) == {"supply"} else "S") if real else None

    def _made(self, net):
        """Is this a ground that an output gives, as a splitter or a follower makes one half way
        between the supplies? Whatever it is called, and be it the only ground of the circuit: its
        symbol would need a flag, and KiCad calls a flag on an output an error, so it is a wire
        with its name. A ground that a chip also has a ground or supply pin on is the ground of
        the board, and the output is strapped to it, unless the output is that of a follower."""
        if self._followed(net):
            return True
        types = self._types(net)
        if not types & FLAG_CLASH or types & _POWER_PINS:
            return False
        return not any(self.parts[r].kind in CHIPS
                       for role in (*_LOWEST, "supply") for r in self.does[net].get(role, ()))

    def _followed(self, net):
        """Is an output on the net tied to the minus input of its own chip, whose lower supply is
        another net? The loop is a wire (O5), and between two ground symbols there is none."""
        on = defaultdict(set)  # part -> what its pins on the net do, one without a name too
        for ref, pad in self.nodes[net]:
            if ref in self.parts and pad in self.parts[ref].pins:
                on[ref].add(self.parts[ref].pins[pad].role)
        return any({"output", "inverting"} <= does and not does & _LOWEST for does in on.values())

    def _besides(self, net):
        """The class of a net whose name says less than its pins, or ``None``: ``V+`` where no pin
        takes or gives a supply is the input or a node of an amplifier, and a net on ground pins
        that is called neither a ground nor a supply is a ground all the same."""
        if _EITHER.fullmatch(net.upper()):
            return None if self._powers(net) else "S"
        if self.does[net].keys() & _GIVEN \
                or is_ground_name(net) or is_supply_name(net) or is_below_ground(net):
            return None
        word = _GROUND_WORD.search(net.upper())
        if self._driven(net):
            return "S" if word or "ground" in self.does[net] else None
        if "ground" not in self.does[net]:  # a power pin that does not say which it is
            return "G" if word and self._powers(net) else None
        return "G" if word or self._is_return(net) else "S"

    def _driven(self, net):
        """Is there a pin on the net that can pull it up and down, as the GPIO that switches the
        ground of a sensor?"""
        return any(self.parts[r].pins[p].type in _DRIVES and self._own(r, p) != "ground"
                   for r, p in self.nodes[net] if r in self.parts and p in self.parts[r].pins)

    def _powers(self, net):
        """Does a chip take its supply from the net, or a regulator or a battery feed it?"""
        if self.does[net].keys() & {"supply", "negative_supply"}:
            return True
        parts = [(self.parts[r], p) for r, p in self.nodes[net] if r in self.parts]
        return any(part.kind == "battery" or part.kind in REGULATORS
                   or (p in part.pins and part.pins[p].type in _POWER_PINS) for part, p in parts)

    def _only_return(self):
        """In a circuit without any ground: the one net that the ground pins of two chips or
        more are on, whatever it is called."""
        hit = [n for n in self.names if len(set(self.does[n].get("ground", ()))) > 1
               and not is_below_ground(n) and not {"supply", "output"} & set(self.does[n])]
        return hit if len(hit) == 1 else []

    # --- nets that nobody named
    def _is_return(self, net):
        """Ground pins are on it and nothing that gives a supply or a signal."""
        does = self.does[net].keys()
        return "ground" in does and not does & _GIVEN and not self._between_grounds(net)

    def _between_grounds(self, net):
        """A ground that one part passes on to the next is the wire between them, and one that a
        part lifts off the ground of the sheet is the wire to that part."""
        nodes = self.nodes[net]
        passed = self.grounds and len(nodes) == 2 and all(self._device(r) for r, _p in nodes)
        return passed or any(self._lifted(r, net) for r, _p in nodes)

    def _lifted(self, ref, net):
        """Does this part lie between the net and a ground, and is it no capacitor?"""
        part = self.parts.get(ref)
        return part is not None and not self._device(ref) and "capacitor" not in part.kind \
            and any(q.net in self.grounds and q.net != net for q in part.pins.values())

    def _supply_name(self, net):
        """``(name, ref of the pin that has it)`` for a net that is drawn as a rail: three pins
        or two devices are on it, not all of one part, and one of its pins says it is a supply. A
        supply that one part passes on to the next one like it is the wire between them."""
        nodes, does = self.nodes[net], self.does[net].keys()
        pins = [(r, p) for r, p in nodes if self._device(r)]
        few = max(len({r for r, _p in pins}), len(nodes) - 1) < 2
        if few or len({r for r, _p in nodes}) < 2 or does & (_WIRED | {"ground"}) \
                or self._followed(net):
            return None
        types = {q.type for r, p in nodes if r in self.parts and (q := self.parts[r].pins.get(p))}
        if FLAG_CLASH & types and "power_in" not in types:
            return None  # the flag of a supply symbol would be an error beside this pin
        crowd = len(nodes) > 2 and not any(self.parts[r].kind == "inductor"
                                           for r, _p in nodes if r in self.parts)
        said = [s for r, p in pins if (s := said_by(self.parts[r], self.parts[r].pins[p],
                                                    self._own(r, p), crowd))]
        if len(nodes) == 2 and len(said) == 2 and said[0].name == said[1].name:
            return None
        up = [s for s in said if not is_below_ground(s.name)]
        if "negative_supply" in does or (said and not up):
            return negative_name(said)
        return supply_name(up, self._feeders(net)) if up or "supply" in does else None

    def _feeders(self, net):
        """What the batteries and regulators that feed a net state as their voltage, also through
        a switch, a fuse or a diode; ``None`` for one that states none. A pin that gives the
        supply and names its voltage speaks for itself."""
        through = {r for r, _p in self.nodes[net]
                   if r in self.parts and self.parts[r].kind in _IN_LINE}
        near = {net} | {n for n, pins in self.nodes.items() if through & {r for r, _p in pins}
                        and not is_ground_name(n) and n not in self.grounds}
        return [volts_of(self.parts[r]) for n in sorted(near) for r, p in self.nodes[n]
                if r in self.parts and (self.parts[r].kind == "battery" or self._makes(r, p))]

    def _makes(self, ref, pad):
        """Is this the output of a regulator, with no voltage in its name?"""
        return self.parts[ref].kind in REGULATORS and self._own(ref, pad) == "output" \
            and Said(plain(self.parts[ref].pins[pad].name), ref).volts is None

    @staticmethod
    def _free(name, ref, taken):
        """The name, with the reference of its part when another net has it already."""
        own = f"{name}_{plain(ref)}"
        tries = [name, own, *(f"{own}_{i}" for i in range(2, 99))]
        got = next(t for t in tries if t.upper() not in taken)
        taken.add(got.upper())
        return got
