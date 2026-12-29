"""The circuit as the layout sees it: net classes, parts by kind, and branches. No coordinates."""

from __future__ import annotations

import copy
import re
from collections import defaultdict

from silkrein.core.authoring.sch.net_roles import rail_role

from ..part_identity.kinds import TRANSISTORS
from ..part_identity.rails import is_below_ground, is_ground_name
from .copies import blocks, chains
from .elements import GND_H, RAIL_H, TwoPin
from .equal_boxes import settle
from .flow import directions
from .graph import build_nodes
from .grid import G, text_width
from .net_use import FLAG_CLASH
from .notes import memos
from .oscillator import oscillators
from .oscillator_figure import drawable
from .own_taps import own_taps
from .pin_parts import between_pins
from .poses import turns
from .pulls import cut_off
from .rail_names import is_known_supply, is_supply_name
from .sheet import Drawing
from .sides import plan_sides
from .split_nets import halves, real
from .values import AMPLIFIERS, CHIPS, PASSIVE2, PLUGS, letter, value_num

FILTER_OHMS = 47.0  # a resistor in a supply line up to this value filters; above, it is a load
_SIGNAL_NAMES = {"switch", "boot", "feedback", "comp", "gate_hi", "gate_lo"}
_FED = ("supply", "drain", "source", "collector", "emitter")  # pins that may sit on a rail
_IDLE = {"passive", "power_in", "power_out", "unspecified", "free"}  # no pin type of a signal
_OUTPUT = re.compile(r"[+-]?V_?OUT(?:_?[A-Z]?\d?)?[+-]?")  # VOUT, V_OUT1, VOUT_A; not VOUT_5V


class Model:
    """Net classes, two-pin branches and the nodes of the layered graph. No coordinates."""

    def __init__(self, source, reading, kept=None):
        """``kept``: the nets that :func:`.pulls.cut_off` cuts in two."""
        self.source, self.reading = source, reading
        spec, self.boxes = reading.spec, reading.boxes
        self.whole = spec["nets"]
        self.taps = own_taps(spec["nets"], reading.role)
        spec = halves(spec, self.boxes, reading.kinds, self.taps)
        self.kept = kept or {}
        spec["nets"] = cut_off(cut_off(spec["nets"], self.kept), self._railed(spec["nets"]))
        self.spec = copy.deepcopy(spec)
        self.d = d = Drawing(copy.deepcopy(spec), kinds=reading.kinds)
        self.nodes_of = {n["name"]: [(r, str(p)) for r, p in n["nodes"]] for n in spec["nets"]}
        self.gnd_h = RAIL_H if d.named_grounds else GND_H  # a ground with its name is taller
        for r in d.parts:
            d.place(r, (0, 0))
        self.kind = {r: letter(reading.kind(r)) for r in d.parts}
        self.strip = [r for r in d.parts if r in self.boxes]
        self.two = [r for r in d.parts if r not in self.strip and self._is_two(r)]
        self.dev = [r for r in d.parts if r not in self.two]
        self.conn = [
            r
            for r in self.dev
            if r not in self.strip
            and self._one_sided(r)
            and (self.kind[r] in PLUGS or self._numbered(r))
        ]
        self.p2 = {r: TwoPin(d, r) for r in self.two}
        self._drawn, self.turn = {}, {}  # drawn pins by pose; rotation of a part that needs one
        self.upright = {
            r
            for r in self.dev
            if r not in self.strip and self.reading.stands(r) and len(self.dev_pins(r)[0]) in (3, 4)
        }
        self.turn = turns(self)
        self._drawn.clear()
        self.types = defaultdict(set)  # net -> electrical types of the pins on it
        for r in self.dev:
            if r not in self.strip:
                for q in d.pins(r):
                    self.types[q.net].add(q.type)
        self.sent = self._sent()
        self.cls = {n: self._class(n, nn) for n, nn in self.nodes_of.items()}
        shared = {n for n, on in self.nodes_of.items() if reading.bare & {*on}}
        self.cls |= dict.fromkeys([n for n in self.cls if n in shared | {*map(real, shared)}], "P")
        for n in [n for n, c in self.cls.items() if c == "P" and self._is_signal(n)]:
            self.cls[n] = "S"
        self.neg = {n for n, c in self.cls.items() if c == "P" and self.below(n)}
        self.osc = {r: o for r, o in oscillators(self).items() if drawable(self, o)}
        self.dev = [r for r in self.dev if r not in self.osc]
        self.flow = directions(self)
        self.strays = {}  # (chip, pad) -> why the pin is not on its usual side
        self.plan = {r: plan_sides(self, r) for r in self.strip}
        self.chains = chains(self)
        self.settled = settle(self)  # the boxes whose pin order is not the search's to change
        self.memo = memos(d, self.source)
        self._branches()
        build_nodes(self)
        self.block = blocks(self)
        self.between = between_pins(self)

    def _railed(self, nets):
        """``{supply: its pins}`` that a rail may join, of the supplies with pins it must not."""
        bare = self.reading.bare
        on = {n["name"]: [(r, str(p)) for r, p in n["nodes"]] for n in nets}
        return {n: [q for q in pins if q not in bare] for n, pins in on.items() if bare & {*pins}}

    def half_ground(self, n):
        """Half the width of the name at a ground symbol, with daylight to the wire beside it: 0
        where it shows none."""
        return text_width(n) / 2 + 0.1 if n in self.d.named_grounds else 0

    def _class(self, n, nn):
        """``G`` for a ground, ``P`` for a supply, ``S`` for a signal."""
        if n in self.d.classes:
            return self.d.classes[n]
        if self.d.is_ground(n):
            return "G"
        return "P" if self._is_supply(n, nn) else "S"

    @staticmethod
    def below(n):
        """Is this supply a rail under ground?"""
        return is_below_ground(n) and not is_ground_name(n)

    def is_supply(self, n):
        """Is this net a supply? Every one of class ``P``, which is drawn as a rail; and one that
        is wired like a signal because no rail is worth it: by its name, where no pin gives or
        reads a signal, or by what is on it."""
        if self.c(n) != "S" or n in self.d.classes:
            return self.c(n) == "P"
        if self.output_name(n) or n in self.sent or self._is_reference(n, self.nodes_of[n]):
            return False
        return (self.types[n] <= _IDLE and is_supply_name(n)) or self._feeds_a_chip(n)

    def _sent(self):
        """Nets that a pin of a module drives and no supply pin takes. A supply symbol there
        needs a flag, and KiCad calls a flag beside such a pin an error."""
        kinds = defaultdict(set)
        for r in self.dev:
            for q in self.d.pins(r):
                kinds[q.net].add(q.type)
        return {n for n in kinds if FLAG_CLASH & kinds[n] and "power_in" not in kinds[n]}

    def given(self, n):
        """Does an output pin give this net, so that a supply symbol on it would be an error?"""
        return n in self.sent or "output" in self.types[n]

    def _feeds_a_chip(self, n):
        """A supply pin of a chip, at most its enable pin as well, and a capacitor to ground."""
        nn = self.nodes_of[n]
        roles = {self.reading.role(r, p) for r, p in nn if r in self.dev and r not in self.conn}
        stores = any(self.kind[r] == "C" and self.c(self.other(r, n)) == "G"
                     for r, _p in nn if r in self.two)  # fmt: skip
        return (stores and "supply" in roles and roles <= {"supply", "enable"}
                and self.types[n] <= _IDLE | {"input"})  # fmt: skip

    def _is_reference(self, n, nn):
        return "REF" in n.upper() and not all(r in self.two for r, _ in nn)

    def _is_supply(self, n, nn):
        types, named = self.types[n], is_supply_name(n)
        if n in self.sent or rail_role(n)[0] in _SIGNAL_NAMES or (
            "output" in types and not (named and self._from_a_module(n))
        ):
            return False
        if self.output_name(n):  # O11: a rail only where a regulator makes it
            return self.made(n)
        # where KiCad has a symbol of this name, a reader looks for it (O18)
        if types & {"power_in", "power_out"} or (named and is_known_supply(n)):
            return named or not self._through_resistor(nn)
        if len(nn) == 1 and nn[0][0] in self.dev:
            return named and self.reading.role(*nn[0]) in _FED
        chips = all(r in self.two or (r not in self.strip and r not in self.conn) for r, _ in nn)
        stores = any(self.kind[r] in ("C", "L") for r, _ in nn if r in self.two)
        if types == {"input"} and chips and not stores:
            return False  # signal inputs are all that reads it, whatever its name
        return (named and not self._is_reference(n, nn)) or self._feeds(n, nn)

    def _from_a_module(self, n):
        """Does the plain output on this net belong to no chip, as that of a converter module, and
        does a supply pin read the net? What a chip gives by such a pin is a wire with its name."""
        gives = {r for r in self.dev for q in self.d.pins(r) if q.net == n and q.type == "output"}
        # PS: KiCad's letters for a power supply
        return "power_in" in self.types[n] and all(
            self.kind[r] not in CHIPS or r.rstrip("0123456789") == "PS"
            or self.d.parts[r].symbol.startswith("Converter_") for r in gives)  # fmt: skip

    def _through_resistor(self, nn):
        """One pin behind one resistor: the lamp of a display, no supply."""
        kinds = [self.kind[r] if r in self.two else "" for r, _p in nn]
        lead = next((r for r, _p in nn if r in self.two), None)
        return sorted(kinds) == ["", "R"] and not self._few_ohms(lead)

    @staticmethod
    def output_name(n):
        """``VOUT``, ``V_OUT1``: a name that says output and no voltage."""
        return bool(_OUTPUT.fullmatch(n.upper()))

    def made(self, n):
        """Does a regulator make this net: on its output pin, or behind the inductor or the
        rectifier of its switch pin?"""
        near = [n] + [
            self.other(r, n)
            for r, _p in self.nodes_of[n]
            if r in self.two and self.kind[r] in ("L", "D", "FB")
        ]
        return any(
            "power_out" in self.types[k]
            or any(self.reading.gives(r, p) for r, p in self.nodes_of.get(k, ()))
            for k in near
        )

    def filtered(self, n):
        """Is this supply behind a filter part: a bead, a coil or a resistor of a few ohms from
        another supply, with a capacitor to ground?"""
        if "output" in {self.reading.role(r, p) for r, p in self.nodes_of[n]}:
            return False
        parts = [r for r, _p in self.nodes_of[n] if r in self.two]
        through = any(
            self.c(self.other(r, n)) != "G"
            if self.kind[r] in ("L", "FB")
            else self.kind[r] == "R" and self._few_ohms(r) and self.c(self.other(r, n)) == "P"
            for r in parts
        )
        return through and any(
            self.kind[r] == "C" and self.c(self.other(r, n)) == "G" for r in parts
        )

    def _few_ohms(self, r):
        value = self.d.parts[r].value or ""
        return value.strip()[:1].isdigit() and value_num(value) <= FILTER_OHMS

    def _is_signal(self, n):
        """VIN at an amplifier or a transistor: the name says supply, but it only runs through a
        part into an input."""
        nn, stated = self.nodes_of[n], n in self.d.classes
        if stated or not re.match(r"V_?(IN|SIG|I)(?![A-Z0-9])", n.upper()) or any(
            r in self.dev and r not in self.conn for r, _p in nn
        ):
            return False
        parts = [r for r, _p in nn if r in self.two]
        for r in parts:
            far = self.other(r, n)
            if self.kind[r] not in "RC" or self.d.is_ground(far) or self.cls[far] != "S":
                return False
            hold = any(
                self.kind[q] == "R" and self.d.is_ground(self.other(q, far))
                for q, _p in self.nodes_of[far]
                if q in self.two
            )
            reads = {q for q, _p in self.nodes_of[far] if q in self.dev and q not in self.conn}
            if (self.kind[r] == "R" and hold) or not (
                reads or any(q in self.two and q != r for q, _p in self.nodes_of[far])
            ):
                return False
        amps = {
            r
            for r in self.dev
            if r not in self.strip and (self.kind[r] in AMPLIFIERS or r in self.upright)
        }
        return bool(parts) and bool(amps)

    def _feeds(self, n, nn):
        """VIN_5V, VDD_1V8: a supply by its name, by a capacitor to ground and by every chip pin
        on it."""
        if not re.match(r"V(DD|CC|IN|OUT|BUS|BAT|SYS)\w*_\w+$", n.upper()):
            return False
        roles = {self.reading.role(r, p) for r, p in nn if r not in self.two}
        return (
            bool(roles)
            and roles <= {"supply", "output"}
            and "supply"
            in roles
            | {
                "supply"
                for r, _p in nn
                if r in self.two
                and self.kind[r] == "C"
                and self.d.is_ground(self.other(r, n) or "")
            }
        )

    # --- parts
    def _is_two(self, r):
        if self.kind[r] not in PASSIVE2:
            return False
        q = self.d.pins(r)
        if (
            len(q) != 2 or None in (q[0].net, q[1].net) or q[0].net == q[1].net
        ):  # open or shorted: it lies in no path
            return False
        a, b = q
        if a.out != (-b.out[0], -b.out[1]):
            return False
        # pins that look away from each other and stand in one line: SW_Push_45deg has a step
        return abs((b.at[0] - a.at[0]) * a.out[1] - (b.at[1] - a.at[1]) * a.out[0]) < 0.01

    def _one_sided(self, r):
        return len({q.out for q in self.d.pins(r)}) == 1

    def _numbered(self, r):
        """Is this a header by its symbol, though nothing else says what it is: a row of pins
        that have only numbers?"""
        pins = self.d.pins(r)
        plain = all((q.name or "~") in ("~", q.num, f"Pin_{q.num}") for q in pins)
        return self.kind[r] == "unknown" and len(pins) > 2 and plain

    def other(self, ref, net):
        """The net at the other end of a two-pin part."""
        a, b = self.p2[ref].nets
        return b if a == net else a

    def pin_on(self, ref, net):
        """The pin of a two-pin part that is on ``net``."""
        p = self.p2[ref]
        return p.pins[p.nets.index(net)]

    # --- generated symbol sides

    def stand(self, ref, mirror):
        """``(rotation, mirror)`` for a mirror state: ``x``, ``y``, both (half a turn) or none."""
        rot = self.turn.get(ref, 0)
        return ((rot + 180) % 360, None) if mirror == "xy" else (rot, mirror)

    def dev_pins(self, ref, mirror=None, plan=None):
        """[(num, net, type, (x, y), out)] and the body box, grid units, for one mirror state."""
        if ref in self.strip:
            pins, body = (plan or self.plan[ref]).geometry()
            return [(p, n, "passive", at, o) for p, n, at, o in pins], body
        c = self._drawn
        if (ref, mirror) not in c:
            self.d.place(ref, (0, 0), *self.stand(ref, mirror))
            c[ref, mirror] = (
                [
                    (q.num, q.net, q.type, (round(q.at[0] / G, 3), round(q.at[1] / G, 3)), q.out)
                    for q in self.d.pins(ref)
                ],
                tuple(v / G for v in self.d.body(ref)),
            )
        return c[ref, mirror]

    def walled(self):
        """Nets on a pin that points at another unit of its own part (two gates of one package
        stand side by side): by name."""
        out = set()
        for r in self.dev:
            multi = r not in self.d.units and self.d.cat.is_multi_unit(self.d.parts[r].symbol)
            if r in self.strip or not multi:
                continue
            pins, box = self.dev_pins(r)[0], self.d.boxed_units(r)
            for _p, n, _t, (x, _y), o in pins:
                if (
                    n
                    and o[1] == 0
                    and self.c(n) == "S"
                    and any((k[4] == o or k[0] in box) and (k[3][0] - x) * o[0] > 3 for k in pins)
                ):
                    out.add(n)
        return out

    def is_q(self, ref):
        """Is this a part whose current runs down the page: a transistor or a shunt reference?"""
        return ref in self.upright

    def is_transistor(self, ref):
        """Is this a transistor, whichever way it is drawn?"""
        part = self.reading.parts[ref]
        return bool(TRANSISTORS & {part.kind, part.symbol_kind})

    def is_amp(self, ref):
        """Is this an amplifier, or a part with a negative supply?"""
        return self.kind[ref] in AMPLIFIERS or any(
            n in self.neg for _p, n, *_ in self.dev_pins(ref)[0]
        )

    # --- branches: maximal chains of two-pin parts through private nets
    def _branches(self):
        def private(n):
            nn = self.nodes_of.get(n, ())
            return (
                self.cls.get(n) == "S"
                and len(nn) == 2
                and all(r in self.two for r, _ in nn)
                and nn[0][0] != nn[1][0]
            )

        seen, out = {r for o in self.osc.values() for r in o.refs}, []
        for r in self.two:
            if r in seen:
                continue
            refs, nets = [r], list(self.p2[r].nets)
            seen.add(r)
            for _end in (0, 1):
                while private(nets[-1]):
                    nx = next(q for q, _ in self.nodes_of[nets[-1]] if q != refs[-1])
                    if nx in seen:
                        break
                    seen.add(nx)
                    refs.append(nx)
                    nets.append(self.other(nx, nets[-1]))
                refs.reverse()
                nets.reverse()
            out.append((refs, nets))
        self.branches = out

    def c(self, n):
        """The class of a net: ``G``, ``P`` or ``S``."""
        return self.cls.get(n, "S")
