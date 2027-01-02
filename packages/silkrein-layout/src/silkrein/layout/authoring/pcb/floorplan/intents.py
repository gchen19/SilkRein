"""What the netlist asks of a placement, as named, weighted links between pads.

A link says "these two pads belong together, this strongly, within this many millimetres, for
this reason". The reasons are the ordinary PDN and SI rules:

* ``decoupling``  a capacitor's supply pad to one supply pin (never ground, #1011), and the
                  return leg to the nearest ground pin, more weakly: the plane carries it
* ``bulk``        a large capacitor to a regulator's input, to where its rail is made, to where
                  the power comes in, or to a chip that draws from it
* ``local``       a capacitor with a chip pin to itself (bootstrap, charge pump, reference, reset)
* ``setting``     a resistor from a chip pin of its own to ground or a rail
* ``protection``  a clamp or ESD array to the connector it protects
* ``interface``   the chip that serves a connector, to it
* ``crystal``     crystal to its oscillator pins, load capacitors to the crystal
* ``switching``   inductor and catch diode to the switch pin; the input capacitor first of all
* ``feedback``    the divider to the pin that reads it
* ``terminator``  a series resistor between two signals, to the chip pin on its two-pad net

Which net matters how much is :func:`net_weights`: pairs, clocks and switch nodes are kept short
that way. The rules were checked against 12 routed open-source boards
(``experiments/floorplan_162``): a net name alone does not make a switch node or a crystal.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from itertools import pairwise

from silkrein.analysis.analysis.rail_names import infer_rail_voltage
from silkrein.core.component_values import parse_field

from .problem import Problem, _natural, dist, is_ground, rail_name

_FEEDBACK = re.compile(r"(?i)(?:^|[/_])(?:fb|vfb|vsense|comp|vfbk?)\d*$")
_FEEDBACK_PIN = re.compile(r"(?i)^(?:v?fb\d?|adj|v?sense|fb/.*)$")
_SWITCH = re.compile(r"(?i)(?:^|[/_])(?:sw|lx|ph|phase)\d*$")
_XTAL = re.compile(r"(?i)(?:x(?:tal)?_?(?:in|out|[12io])|osc_?\w*|xtal\w*|hse\w*|lse\w*|xi|xo)$")
_CRYSTAL_BODY = re.compile(r"(?i)crystal|xtal|resonator|oscillator")
_CLOCK = re.compile(r"(?i)(?:clk|sck|sclk|mclk|bclk|clock)")
_CONTROL = re.compile(r"(?i)(?:^|[/_~{])(?:n?rst|n?reset|en|run|shdn|boot\d?|enable|chip_?pu)")
_GATE = re.compile(r"(?i)^(?:g|b|gate|base)_?\d?$")
#: A net that is called an input, where the pins on it have no name to go by.
_INPUT_NET = re.compile(r"(?i)(?:^|[\W_\d])[apv]*in(?:$|[\W_\d])|[v+]bat|vbus|vsys")
_BATTERY_NET = re.compile(r"(?i)v?bat")
_NO_NAME = re.compile(r"(?i)^(?:~|pin_\w+)?$")
_MEASURES = re.compile(r"(?i)^(?:vos|v?out|v?fb|v?sense|v?sns)\w*$")
#: Grounds of one supply that are kept apart as nets and joined at one point or inside a chip.
_SAME_GROUND = re.compile(r"(?i)^/?(?:[adps]_?gnd|gnd_?[adps]|gnd)$")
#: The ground pins of an isolated part: one that says so, or a second one on a net of its own.
_ISO_GROUND = re.compile(r"(?i)^(?:gnd|vss|com)_?iso|^iso_?(?:gnd|vss|com)")
_NEAR_GROUND = re.compile(r"(?i)^(?:gnd|vss)_?[1ai]?$")
_FAR_GROUND = re.compile(r"(?i)^(?:gnd|vss)_?[2b]$")
#: Where a converter may take its own supply from the output it makes.
_FROM_OUTPUT = re.compile(r"(?i)^(?:v?bias|ext_?vcc|vcc_?ext)$")
_SENSOR = re.compile(r"(?i)^sensor(?!_current|_optical)|bosch_lga|sensirion")
_BUS = re.compile(r"(?i)(?:can\w*_?[hl]|(?:rs-?(?:485|422)|bus|485)\w*[_-]?[ab])$")
BULK_FARADS = 2.2e-6
#: What a linear regulator's data sheet asks for at its input, and a logic chip's does not.
INPUT_FARADS = 1e-6
BLEEDER_OHMS = 1e5
#: What isolates by its symbol, and by the number of a common optocoupler where that says nothing.
_ISOLATOR = re.compile(r"(?i)isol|opto(?!_)|relay_solidstate")
_COUPLER = re.compile(
    r"(?i)^(?:PC[89]\d\d|LTV-?8\d|EL8\d\d|TLP\d{3}|6N13[5-9]|4N(?:2[5-8]|3[5-8])|MOC30\d\d"
    r"|H11[A-Z]|[AH]CPL|FOD\d|CNY17|SFH6\d)"
)
_ISOLATES = ("U", "IC", "PS", "OK", "T", "ISO")
_TRANSFORMERS = ("T", "TR")
RELAYS = ("K", "RL", "RLY")
#: What else is called T1: a transistor, a common-mode choke, a balun of a radio.
_NO_TRANSFORMER = re.compile(r"(?i)transistor|choke|common.?mode|l_coupled|balun|mini-circuits")
_TRANSFORMER = re.compile(r"(?i)transformer|trafo|xfmr|flyback")
ACTIVE = ("U", "IC", "Q")
CONNECTORS = ("J", "P", "CN", "CON", "BT")
#: Parts this small follow the part they serve; bigger ones have a place of their own.
SMALL_PINS = 3
#: A supply with this many parts is worth a plane where there is a layer for one.
PLANE_PARTS = 10


@dataclass(frozen=True)
class Link:
    a: tuple[str, int]  # (ref, pad index), the part that moves
    b: tuple[str, int]
    weight: float
    kind: str
    limit_mm: float | None = None


def pair_mate(net: str) -> str | None:
    """The other half's name of a differential pair, by the usual spellings."""
    if _BUS.search(net):  # a two-wire bus, where the last letter says which wire
        other = {"H": "L", "L": "H", "A": "B", "B": "A"}
        return net[:-1] + (
            other[net[-1].upper()] if net[-1].isupper() else other[net[-1].upper()].lower()
        )
    for a, b in (("_P", "_N"), ("_DP", "_DM"), ("DP", "DM"), ("D+", "D-"), ("+", "-"), ("P", "N")):
        for x, y in ((a, b), (b, a)):
            if net.endswith(x):
                return net[: -len(x)] + y
    return None


class Netlist:
    """The problem's nets by role. ``supply`` nets go to planes, pours or wide tracks."""

    def __init__(self, problem: Problem):
        self.problem, self.nets = problem, {}
        for net, nodes in problem.nets().items():
            # a pin with several lands (a tab and its lead) is one pin
            pins = {(at[0], self.pad(at).num): at for at in reversed(nodes)}
            self.nets[net] = [at for at in nodes if pins[at[0], self.pad(at).num] == at]
        self.ground = {n for n in self.nets if is_ground(n)}
        self.feedback = {n for n in self.nets if self._feeds_back(n)}
        #: ``3V3_FB`` and ``5V_SW`` are named after a rail and are none
        no_rail = self.feedback | {n for n in self.nets if self.is_switched(n)} | self.ground
        self.supply = {
            n for n in self.nets if n not in no_rail and (rail_name(n) or self._driven_as_power(n))
        }
        self.pairs = {
            n: m
            for n in self.nets
            if (m := pair_mate(n)) in self.nets and n not in self.supply and m not in self.supply
        }

    def _feeds_back(self, net: str) -> bool:
        """A net that only a divider and its capacitor drive, into a pin or by a name that says
        so. A fixed regulator's FB pin on its own output is not one: a rail has other parts."""
        if net in self.ground:
            return False
        pins = [at for at in self.nets[net] if self.part(at).prefix not in ("R", "C")]
        named = _FEEDBACK.search(net) or any(
            _FEEDBACK_PIN.search(self.pad(at).name or "") for at in pins
        )
        kinds = {self.part(at).prefix for at in self.nets[net]}
        return bool(named) and len(pins) == 1 and "R" in kinds and len(self.nets[net]) <= 6

    def is_switched(self, net: str) -> bool:
        """An inductor at a pin called SW, LX or PH, or on a net called so."""
        nodes = self.nets[net]
        if net in self.ground or not any(self.part(at).prefix == "L" for at in nodes):
            return False
        chips = [at for at in nodes if is_chip(self.part(at)) or self.part(at).prefix in ACTIVE]
        return any(_SWITCH.search(self.pad(at).name or "") for at in chips) or (
            bool(chips) and bool(_SWITCH.search(net)) and not rail_name(net)
        )

    def _driven_as_power(self, net: str) -> bool:
        kinds = [self.pad(at).kind for at in self.nets[net]]
        return "power_in" in kinds and len(kinds) > 2

    def pad(self, at):
        return self.problem.by_ref[at[0]].pads[at[1]]

    def part(self, at):
        return self.problem.by_ref[at[0]]


def is_chip(part) -> bool:
    return len({p.num for p in part.pads}) > SMALL_PINS and part.prefix not in (
        "J",
        "P",
        "CN",
        "CON",
        "SW",
        "Y",
        "X",
        "H",
        "MH",
        "TP",
        "K",
        "BT",
        "RN",
        "FB",
        "L",
        "T",
    )


def is_crystal(part) -> bool:
    """``Y1``, or an ``X1`` whose footprint says so: ``X`` is also a connector's prefix."""
    return part.prefix == "Y" or (
        part.prefix in ("X", "XTAL") and bool(_CRYSTAL_BODY.search(part.footprint))
    )


def switch_nodes(nl: Netlist) -> list[str]:
    """Nets joining an inductor to a transistor or chip, or to a diode: the ripple runs there."""
    out = []
    for net, nodes in nl.nets.items():
        kinds = {nl.part(at).prefix for at in nodes}
        if (
            net not in nl.ground
            and net not in nl.supply
            and "L" in kinds
            and kinds & {"U", "IC", "Q", "D"}
            and (len(nodes) <= 12 or nl.is_switched(net))
        ):
            out.append(net)
    return out


def _two_ended(part) -> tuple[int, int] | None:
    """The pad indices of a two-terminal part, ``None`` for anything else."""
    first: dict[str, int] = {}
    for i, p in enumerate(part.pads):
        if p.net:
            first.setdefault(p.num, i)
    ends = list(first.values())
    return (
        (ends[0], ends[1])
        if len(ends) == 2 and part.pads[ends[0]].net != part.pads[ends[1]].net
        else None
    )


def _nearest(part, pad, among) -> int | None:
    """Of the pad indices ``among``, the one closest to ``pad`` inside the footprint."""
    return min(
        among,
        key=lambda i: (round(dist((part.pads[i].x, part.pads[i].y), (pad.x, pad.y)), 3), i),
        default=None,
    )


def farads(part) -> float | None:
    return _value(part)


def _value(part) -> float | None:
    return parse_field(part.value, resistor=part.prefix == "R")


def _regulators(nl: Netlist) -> set[str]:
    """Chips that make a rail: a switch node, or a pin typed as a power output. Their input
    capacitor carries the ripple, so it belongs at the chip and not where the power comes in."""
    out = {at[0] for n in switch_nodes(nl) for at in nl.nets[n] if nl.part(at).prefix in ACTIVE}
    return out | {
        p.ref
        for p in nl.problem.parts
        if p.prefix in (*ACTIVE, "PS", "VR")
        and any(q.kind == "power_out" and q.net and q.net not in nl.ground for q in p.pads)
    }


def _has_return(nl: Netlist, part, rail: str) -> bool:
    """Whether the chip's supply current has a way back through it: a ground, or a second supply
    pin. An optocoupler's collector on a rail has none, and nothing there to bypass."""
    nets = {p.net for p in part.pads} - {rail}
    return bool(nets & nl.ground) or any(
        p.kind == "power_in" and p.net in nl.supply and p.net != rail for p in part.pads
    )


def _feeds(nl: Netlist, at, rail: str) -> bool:
    """Whether a two-ended part hands ``rail`` on from another net: a rectifier or series diode by
    its cathode, a fuse or a ferrite bead from a supply."""
    part = nl.part(at)
    ends = _two_ended(part) if part.prefix in ("D", "F", "FB", "L") else None
    if not ends:
        return False
    far = next(part.pads[i].net for i in ends if part.pads[i].net != rail)
    if far in nl.ground:
        return False
    if part.prefix == "D":
        pad = nl.pad(at)
        cathode = pad.name.upper() in ("K", "C", "CATHODE") if pad.name else pad.num == "1"
        return cathode and (far in nl.supply or far in switch_nodes(nl))
    return far in nl.supply


def half_bridges(nl: Netlist) -> list[tuple[tuple[str, int], str]]:
    """``[(the upper transistor's pad on the rail, the net between the two)]``. The current is
    switched from the rail to ground through both, so the rail's capacitor belongs there."""
    return [(at, net) for at, net, _ in _bridges(nl)]


def _bridges(nl: Netlist) -> list[tuple[tuple[str, int], str, list[str]]]:
    """:func:`half_bridges` with the lower transistors of each. The current goes through both, so a
    transistor that drives the other's gate (a load switch) is none."""
    out = []
    ends = [{q.net for q in r.pads if q.net} for r in _shunts(nl)]
    low = nl.ground.union(*(nets for nets in ends if nets & nl.ground))
    through = {p.ref: _carries(p) for p in nl.problem.parts if p.prefix in ("Q", "M", "T")}
    for net in nl.nets:
        if net in nl.ground or net in nl.supply:
            continue
        pair = sorted(r for r, pads in through.items() if net in pads.values())
        for upper in pair:
            rails = [(upper, i) for i, n in through[upper].items() if n in nl.supply]
            lower = [r for r in pair if r != upper and low & set(through[r].values())]
            if rails and lower:
                out.append((rails[0], net, lower))
    return out


def _carries(part) -> dict[int, str]:
    """``{pad index: net}`` of the pins of a transistor that its load current goes through: all but
    the gate or base, which is pin 1 of three when the pins have no names."""
    if len(part.numbers) < 3:
        return {}
    return {
        i: q.net
        for i, q in enumerate(part.pads)
        if q.net
        and not (_GATE.match(q.name) if q.name else len(part.numbers) == 3 and q.num == "1")
    }


def bridge_links(nl: Netlist) -> list[Link]:
    """The loop of each half-bridge: its two transistors side by side, their driver not in between,
    and the end of the loop, the ground of the shunt or of the lower one, at the capacitor's."""
    out, parts = [], nl.problem.by_ref
    shunts = {q.net: p for p in _shunts(nl) for q in p.pads if q.net and q.net not in nl.ground}
    for (upper, rail_pad), net, below in _bridges(nl):
        top = next(i for i, n in _carries(parts[upper]).items() if n == net)
        for lower in below:
            carries = _carries(parts[lower])
            drain = next(i for i, n in carries.items() if n == net)
            out.append(Link((upper, top), (lower, drain), 3.0, "half-bridge", 8.0))
            ends = sorted(set(carries.values()))
            end = next((shunts[n] for n in ends if n in shunts), parts[lower])
            low = next((i for i, q in enumerate(end.pads) if q.net in nl.ground), None)
            if low is not None:
                out.append(Link((end.ref, low), (upper, rail_pad), 1.0, "half-bridge return"))
    return out


def catch_diodes(nl: Netlist) -> list[tuple[tuple[str, int], tuple[str, int]]]:
    """``[(a diode's pad on a rail, the pad there of the chip that switches it)]``: with the switch
    to ground, the diode of a step-down converter ends on the input, not on a rail it makes."""
    out = []
    for net in switch_nodes(nl):
        chips = {at[0] for at in nl.nets[net] if is_chip(nl.part(at))}
        for d in sorted(r for r, _ in nl.nets[net] if nl.problem.by_ref[r].prefix == "D"):
            for i, q in enumerate(nl.problem.by_ref[d].pads):
                fed = [
                    at
                    for at in (nl.nets[q.net] if q.net in nl.supply else ())
                    if at[0] in chips and _is_supplied(nl, at)
                ]
                if fed:
                    out.append(((d, i), fed[0]))
    return out


def loop_links(nl: Netlist) -> list[Link]:
    """What closes a loop beside the capacitors: a catch diode at its chip's supply pin, and a
    current-sense resistor at the chip that measures across it."""
    out = [Link(at, pin, 1.5, "switching return", 8.0) for at, pin in catch_diodes(nl)]
    for part in _shunts(nl):
        ends = _two_ended(part) or ()
        nets = [part.pads[i].net for i in ends]
        for chip in nl.problem.parts:
            pins = {q.net: k for k, q in reversed(list(enumerate(chip.pads))) if q.net}
            if not is_chip(chip) or not nets or not set(nets) <= set(pins):
                continue
            for i, net in zip(ends, nets, strict=True):
                if net not in nl.ground:
                    weight = 1.0 if net in nl.supply else 3.0
                    out.append(Link((part.ref, i), (chip.ref, pins[net]), weight, "sense", 6.0))
    return out


def _shunts(nl: Netlist) -> list:
    return [p for p in nl.problem.parts if p.prefix == "R" and 0 < (_value(p) or 1.0) < 1.0]


def _from_its_output(nl: Netlist, at) -> bool:
    """A bias pin on the output of a chip that is fed elsewhere: it saves loss, no more."""
    pad = nl.pad(at)
    return bool(_FROM_OUTPUT.match(pad.name)) and any(
        q.kind == "power_in" and q.net != pad.net and q.net not in nl.ground
        for q in nl.part(at).pads
    )


def _is_supplied(nl: Netlist, at) -> bool:
    """Whether a chip takes its supply by this pin of a rail. One that measures its own output
    does not."""
    pad = nl.pad(at)
    if pad.kind == "power_in":
        return not _from_its_output(nl, at)
    return pad.kind not in ("power_out", "input", "output") and not _MEASURES.match(pad.name)


def _makes_a_rail(nl: Netlist, rail: str) -> set[str]:
    """The inductors whose current ends in ``rail``. A boost converter's starts there: its chip
    is supplied from the same net."""
    out = set()
    for n in switch_nodes(nl):
        chips = {at[0] for at in nl.nets[n] if nl.part(at).prefix in ACTIVE}
        if not any(
            at[0] in chips and _is_supplied(nl, at) and not _senses_its_output(nl, at)
            for at in nl.nets[rail]
        ):
            out |= {at[0] for at in nl.nets[n] if nl.part(at).prefix == "L"}
    return out


def _senses_its_output(nl: Netlist, at) -> bool:
    """Whether a converter's pin with no name is the one that measures what it makes: its own coil
    ends there and nothing else makes the rail. By its wiring alone a buck converter is a boost
    converter the other way round, so another supply of the chip has to be called an input."""
    pad, rail = nl.pad(at), nl.pad(at).net
    if not _NO_NAME.match(pad.name or "") or pad.kind in ("power_in", "power_out"):
        return False
    pads = nl.part(at).pads
    others = {q.net for q in pads if q.net in nl.supply} - nl.ground - {rail}
    # what its feedback divider hangs on is its output, VBUS and VBAT included
    fed_back = {q for p in pads if p.net in nl.feedback for q in nl.nets[p.net]}
    others -= {p.net for q in fed_back if nl.part(q).prefix == "R" for p in nl.part(q).pads}
    if _INPUT_NET.search(rail) or not any(_INPUT_NET.search(n) for n in others):
        return False
    coils = {q[0] for q in nl.nets[rail] if nl.part(q).prefix == "L"}
    ends = [{q[0] for q in nl.nets[n]} for n in switch_nodes(nl)]
    makers = [refs for refs in ends if refs & coils]
    alone = all(at[0] in refs for refs in makers)
    return alone and all(nl.pad(q).kind != "power_out" for q in nl.nets[rail])


def _supply_pins(nl: Netlist, rail: str) -> tuple[list, list, list]:
    """``(loads, sources, entries)`` of a rail as ``(ref, pad index)``: one per chip pin."""
    makes, passes = [], []
    bridges = [at for at, _ in half_bridges(nl) if nl.pad(at).net == rail]
    loads, sources, entries = [], [], []
    ripple, back = _makes_a_rail(nl, rail), {at for at, _ in catch_diodes(nl)}
    for at in nl.nets[rail]:
        part, pad = nl.part(at), nl.pad(at)
        if part.prefix in CONNECTORS:
            entries.append(at)
        elif pad.kind == "power_out" or (part.prefix == "L" and part.ref in ripple):
            sources.append(at)
        elif at in back:
            continue
        elif _feeds(nl, at, rail):
            (makes if part.prefix == "D" else passes).append(at)
        elif (
            (is_chip(part) or part.prefix in ("U", "IC", "Q"))
            and not _CONTROL.search(pad.name or "")
            and (pad.kind == "power_in" or _has_return(nl, part, rail))
        ):
            loads.append(at)
    # of equal pins drawn on top of one another the library types only the first as a supply
    named = {(at[0], nl.pad(at).name) for at in loads if nl.pad(at).kind == "power_in"}
    typed = [at for at in loads if (at[0], nl.pad(at).name) in named]
    # a bead joins two rails and feeds only the one that nothing else does
    sources = sources or makes or ([] if entries else passes)
    loads = [at for at in typed or loads if at not in bridges]
    return loads + bridges, sources, entries


def _regulates(nl: Netlist, at, switchers: set[str]) -> bool:
    """Whether the part at this pin makes the voltage of its rail, and so needs a capacitor there
    to be stable: a converter's coil or rectifier, or a regulator. A load switch, an eFuse or a
    charger only passes a rail on; where the names do not tell, a chip is taken for one of them."""
    part, rail = nl.part(at), nl.pad(at).net
    if part.prefix == "L":
        # one beside the plug is an input filter, whatever clamp or transistor is there too
        ends = {q[0] for p in part.pads if p.net != rail for q in nl.nets.get(p.net, ())}
        plug = any(nl.problem.by_ref[r].prefix in CONNECTORS for r in ends)
        return part.ref in _makes_a_rail(nl, rail) and not plug
    if part.prefix == "D":
        return any(p.net in switch_nodes(nl) for p in part.pads)
    if part.prefix not in (*ACTIVE, "PS", "VR"):
        return False
    if part.ref in switchers or part.symbol.startswith("Regulator_"):
        return True
    fed = {p.net for p in part.pads if p.kind == "power_in" and p.net} - nl.ground - {rail}
    volts = [None if _BATTERY_NET.search(n) else infer_rail_voltage(n) for n in (rail, *fed)]
    return bool(fed) and None not in volts and volts[0] not in volts[1:]


def _supplies_others(nl: Netlist, ref: str, rail: str) -> bool:
    """Whether a chip on ``rail`` makes another rail for the rest of the board. A transceiver's
    charge pump and a processor's core regulator make one for themselves."""
    return any(
        p.kind == "power_out"
        and p.net in nl.supply - nl.ground - {rail}
        and any(q[0] != ref and nl.part(q).prefix not in ("C", "R", "TP") for q in nl.nets[p.net])
        for p in nl.problem.by_ref[ref].pads
    )


def _users_and_makers(nl: Netlist, rail: str) -> tuple[list, list, list]:
    """``_supply_pins`` without the pins that take nothing from the rail or give it nothing."""
    loads, sources, entries = _supply_pins(nl, rail)
    # a chip that takes the rail in as well makes it only where nothing else does
    fed = {at[0] for at in loads if nl.pad(at).kind == "power_in"}
    sources = [at for at in sources if at[0] not in fed] or sources
    if fed or not sources:
        return loads, sources, entries
    # with no pin typed as a supply, one that measures the output or is a second land of it is
    # taken for one: it has no name, or it is on the chip that makes the rail
    coils = _makes_a_rail(nl, rail) & {at[0] for at in nl.nets[rail]}
    makers = {at[0] for at in sources}
    for n in switch_nodes(nl):
        refs = {at[0] for at in nl.nets[n]}
        makers |= refs if refs & coils else set()
    return [at for at in loads if at[0] not in makers], sources, entries


def _seats(nl: Netlist, rail, caps, size, declared, regulators) -> dict[str, tuple]:
    """``{capacitor: the pin it serves}`` for one rail, ``caps`` smallest first. ``declared`` is
    the largest capacitance that the spec has put at each pin.

    Bulk goes where the current is chopped before it goes anywhere else: one to each switching
    regulator's input and each half-bridge, then to what makes the rail, to each linear regulator,
    to each other chip. A switch that only passes the rail on comes after the regulators. The
    largest is for the connector the power comes in by, when there are enough for the regulators
    without it. Small ones go to a supply pin each, first to those that have no bulk."""
    loads, sources, entries = _users_and_makers(nl, rail)
    unserved = [at for at in sources if declared.get(at, 0.0) < BULK_FARADS]
    pins = _in_turn(loads)
    free = [at for at in pins if at not in declared]
    bulk = [c[0].ref for c in caps if size[c[0].ref] >= BULK_FARADS]
    small = [c[0].ref for c in caps if size[c[0].ref] < BULK_FARADS]
    one_each = list({at[0]: at for at in reversed(free)}.values())[::-1]
    out: dict[str, tuple] = {}
    switchers = {at[0] for n in switch_nodes(nl) for at in nl.nets[n]}
    switchers |= {at[0] for at, _ in half_bridges(nl)}
    chopped = [at for at in one_each if at[0] in switchers and not _from_its_output(nl, at)]
    hungry = [at for at in one_each if at[0] in regulators - switchers]
    others = [at for at in one_each if at not in chopped and at not in hungry]
    # a coil that only filters the rail makes nothing: its capacitor is for the chip behind it
    made = sources and nl.part(sources[0]).prefix in (*ACTIVE, "PS", "VR", "L")
    made = made and not _filters(nl, sources[0]) and sources[0] not in declared
    if made and not bulk and len(small) > len(hungry) + len(chopped):
        # a small regulator's output capacitor is the largest there is, whatever its size
        out[small.pop()] = sources[0]
    # a linear regulator is content with a small one, if one is left over from the other chips
    needed = len(chopped) + (0 if len(small) >= len(others) + len(hungry) else len(hungry))
    if entries and not sources and len(bulk) > max(needed, 1 if hungry else 0):
        out[bulk.pop()] = entries[0]
    out.update(zip(bulk[: len(chopped)], chopped, strict=False))
    bulk = bulk[len(chopped) :]
    # a hub chip that makes its own supply has one pin for it and others that use it
    own = bool(sources) and sources[0][0] in {at[0] for at in hungry}
    regulated = own or (bool(sources) and _regulates(nl, sources[0], switchers))
    if regulated and unserved and bulk:
        # its output capacitor comes before the input of a second regulator behind it
        out[bulk.pop()] = unserved.pop(0)
    for at in hungry:
        if bulk:
            out[bulk.pop(0)] = at
    for at in unserved:
        if bulk:
            out[bulk.pop()] = at
    if others and (not sources or nl.part(sources[0]).prefix in ACTIVE):
        # the largest, handed out in the order of their names: equal ones go to equal chips. A
        # switching converter keeps the largest itself: they are its output filter
        k = len(others)
        paired = regulated and sources[0][0] in switchers
        most = sorted(bulk[:k] if paired else bulk[-k:], key=_natural)
        bulk = bulk[k:] if paired else bulk[:-k]
        out.update(zip(most, others, strict=False))
    rest = sources or entries or pins
    for n, ref in enumerate(bulk):
        if rest:
            out[ref] = rest[n % len(rest)]
    linear = [at for at in hungry if _supplies_others(nl, at[0], rail)]
    return out | _small_seats(small, size, pins, free, (chopped, linear), out, sources or entries)


def _small_seats(small, size, pins, free, converters, out, elsewhere) -> dict[str, tuple]:
    """One to each chip before any gets a second, first to those without bulk. A converter without
    bulk has the largest at its input, a switching one before a linear one. Where there are too few
    for all, a linear regulator has one that is made for it or is the last."""
    small, got = list(small), {}
    chopped, linear = converters
    waiting = {at[0] for at in free} - {at[0] for at in out.values() if at in free}
    short = len(small) < len(waiting)
    for at in [*chopped, *linear]:
        if at[0] not in waiting or not small:
            continue
        if size[small[-1]] >= INPUT_FARADS if short else size[small[-1]] > size[small[0]]:
            got[small.pop()] = at
    first = set(got.values())
    makers = {at[0] for at in out.values() if at not in pins}
    order = sorted(
        free,
        key=lambda at: (
            at in first,
            sum(p[0] == at[0] for p in pins[: pins.index(at)]),
            at in out.values() or at[0] in makers,
            short and at in linear,
        ),
    )
    among = order or pins or elsewhere
    return got | {ref: among[n % len(among)] for n, ref in enumerate(small) if among}


def _drawn_at(nl: Netlist, cap: str, rail: str) -> tuple | None:
    """The pin on ``rail`` that the schematic draws this capacitor at (#1305), or ``None``."""
    name, _, num = nl.problem.drawn.get(cap, "").partition(".")
    on = nl.nets.get(rail, ())
    return next((at for at in on if at[0] == name and nl.pad(at).num == num), None)


def _as_drawn(nl: Netlist, rail: str, caps: list[str], seats: dict, taken) -> dict[str, tuple]:
    """``seats`` with each capacitor at the chip the schematic draws it at. The sheet says which
    chip; which of its supply pins is settled here, one that no other capacitor has if there is."""
    drawn = {c: at for c in caps if (at := _drawn_at(nl, c, rail))}
    kept = {c: at for c, at in seats.items() if c not in drawn or drawn[c][0] == at[0]}
    loads = _supply_pins(nl, rail)[0]
    for c, at in drawn.items():
        if c not in kept:
            held = {*taken, *kept.values()}
            pins = [at, *(p for p in loads if p[0] == at[0])]
            kept[c] = next((p for p in pins if p not in held), at)
    return kept


def capacitor_links(nl: Netlist, declared: dict[str, str]) -> list[Link]:
    """Which pin each bypass capacitor serves, and the two legs of its loop."""
    prob, out = nl.problem, declared_links(nl, declared)
    regulators, held = _regulators(nl), {}
    for ln in out:
        if nl.part(ln.a).prefix == "C":  # a bead or a resistor can be declared too
            held[ln.b] = max(held.get(ln.b, 0.0), farads(nl.part(ln.a)) or 0.0)
    on_rail: dict[str, list] = {}
    for part in prob.parts:
        ends = _two_ended(part) if part.prefix == "C" else None
        if not ends or part.ref in declared:
            continue
        nets = [part.pads[i].net for i in ends]
        hot = [i for i, n in zip(ends, nets, strict=True) if n not in nl.ground]
        if len(hot) == 1 and nets != hot and (
            part.pads[hot[0]].net in nl.supply or _drawn_at(nl, part.ref, part.pads[hot[0]].net)
        ):
            on_rail.setdefault(part.pads[hot[0]].net, []).append((part, hot[0], sum(ends) - hot[0]))
    for rail, found in on_rail.items():
        size = {c[0].ref: farads(c[0]) or 0.0 for c in found}
        caps = sorted(found, key=lambda c: (size[c[0].ref], _natural(c[0].ref)))
        seats = _seats(nl, rail, caps, size, held, regulators) if rail in nl.supply else {}
        seats = _as_drawn(nl, rail, [c[0].ref for c in caps], seats, held)
        for part, hot, cold in caps:
            at = seats.get(part.ref)
            if at is None:
                continue
            big = size[part.ref] >= BULK_FARADS
            kind, weight, limit = ("bulk", 3.0, 6.0) if big else ("decoupling", 3.0, 3.0)
            if big and nl.part(at).prefix in CONNECTORS:
                weight, limit = 1.5, 10.0
            out += [Link((part.ref, hot), at, weight, kind, limit)]
            out += _return_leg(nl, (part.ref, cold), at, weight, kind)
    return out


def _filters(nl: Netlist, at) -> bool:
    """Whether this pad of a bead or coil is the quiet side of a supply that chips use unfiltered
    as well. With none on the other side it is a plug's bead or a converter's coil instead."""
    part = nl.part(at)
    ends = _two_ended(part) if part.prefix in ("FB", "L") else None
    if not ends or at[1] not in ends:
        return False
    far = part.pads[sum(ends) - at[1]].net
    return far in nl.supply and any(
        is_chip(nl.part(q)) and _is_supplied(nl, q) and not _only_guards(nl, nl.part(q))
        for q in _supply_pins(nl, far)[0]
    )


def _only_guards(nl: Netlist, part) -> bool:
    """A clamp, or an ESD array: every signal it has is a connector's, and it uses no supply."""
    if part.prefix in ("D", "TVS", "Z"):
        return True
    mine = {p.net for p in part.pads if p.net} - nl.ground - nl.supply
    plugs = [{q.net for q in p.pads} for p in nl.problem.parts if p.prefix in CONNECTORS]
    return bool(mine) and len(part.numbers) <= 8 and any(mine <= nets for nets in plugs)


def filter_links(nl: Netlist, declared: dict[str, str]) -> list[Link]:
    """The bead or coil a chip's own supply comes through, to the pin it serves. It is the only way
    into that rail and one chip is behind it: one that feeds several belongs to none of them."""
    found: dict[str, list] = {}
    for rail in sorted(nl.supply - nl.ground):
        loads, sources, entries = _supply_pins(nl, rail)
        if entries or len(sources) != 1 or len({at[0] for at in loads}) != 1:
            continue
        at = sources[0]
        if at[0] not in declared and _filters(nl, at) and at[0] not in _makes_a_rail(nl, rail):
            found.setdefault(at[0], []).append((len(nl.nets[rail]), at, loads[0]))
    out = []
    for ways in found.values():
        # where nothing says which of a chip's two rails is the filtered one, the smaller is;
        # between two chips there is no telling
        size, at, pin = min(ways)
        if [w[0] for w in ways].count(size) == 1 and len({w[2][0] for w in ways}) == 1:
            out.append(Link(at, pin, 1.5, "filter", 6.0))
    return out


def _return_leg(nl: Netlist, cold, at, weight, kind) -> list[Link]:
    """The capacitor's ground pad to the ground pin nearest the supply pin it serves."""
    chip = nl.part(at)
    grounds = [i for i, p in enumerate(chip.pads) if p.net in nl.ground]
    back = _nearest(chip, nl.pad(at), grounds)
    return [] if back is None else [Link(cold, (at[0], back), weight / 5, kind + " return")]


def declared_links(nl: Netlist, declared: dict[str, str]) -> list[Link]:
    """What the spec says outright: this part belongs at that pin, whatever part or net it is.
    A target without a pin is the chip's first pad on a net the two share, ground apart."""
    out, by_ref = [], nl.problem.by_ref
    for ref, want in sorted(declared.items()):
        name, _, num = want.partition(".")
        part, chip = by_ref.get(ref), by_ref.get(name)
        if part is None or chip is None or not part.pads:
            continue
        mine = {p.net for p in part.pads if p.net and (num or p.net not in nl.ground)}
        pads = [i for i, p in enumerate(chip.pads) if p.num == num or (not num and p.net in mine)]
        if not pads:
            continue
        at = min(pads, key=lambda i: chip.pads[i].net not in mine)
        hot = next((i for i, p in enumerate(part.pads) if p.net == chip.pads[at].net), 0)
        out.append(Link((ref, hot), (name, at), 3.0, "decoupling", 3.0))
        cold = next((i for i, p in enumerate(part.pads) if p.net in nl.ground and i != hot), None)
        if cold is not None:
            out += _return_leg(nl, (ref, cold), (name, at), 3.0, "decoupling")
    return out


def _in_turn(pins: list) -> list:
    """Each chip's pins, taken one chip at a time, so no chip waits for another's last pin."""
    per: dict[str, list] = {}
    for at in pins:
        per.setdefault(at[0], []).append(at)
    depth = max((len(v) for v in per.values()), default=0)
    return [v[k] for k in range(depth) for v in per.values() if k < len(v)]


def signal_links(nl: Netlist) -> list[Link]:
    """Crystal, switching, feedback and series-resistor links."""
    out: list[Link] = []
    switching = set(switch_nodes(nl))
    for net, nodes in nl.nets.items():
        if net in nl.ground or net in nl.supply or len(nodes) < 2:
            continue
        chips = [
            at for at in nodes if is_chip(nl.part(at)) or nl.part(at).prefix in ("U", "IC", "Q")
        ]
        small = [
            at
            for at in nodes
            if at not in chips and nl.part(at).prefix in ("R", "C", "L", "D", "FB", "Y", "X")
        ]
        out += _across_a_chip(nl, small, chips)
        xtal = [at for at in small if is_crystal(nl.part(at))]
        if not chips and not xtal:
            continue
        if xtal:
            out += [Link(xtal[0], at, 3.0, "crystal", 10.0) for at in chips]
            out += [Link(at, xtal[0], 3.0, "crystal", 4.0) for at in small if at not in xtal]
        elif net in switching:
            out += [Link(at, chips[0], 3.0, "switching", 5.0) for at in small]
        elif net in nl.feedback or _FEEDBACK.search(net) or _sums(nl, chips):
            out += [Link(at, chips[0], 2.0, "feedback", 5.0) for at in small]
        elif (
            len(small) == 1
            and len(chips) == 1
            and (link := _own_part(nl, small[0], chips[0], len(nodes)))
        ):
            out.append(link)
        elif filters := [at for at in small if _to_ground(nl, at)]:
            pin = max(chips, key=lambda at: (len(nl.part(at).numbers), at))
            out += [Link(at, pin, 1.0, "local", 8.0) for at in filters]
        elif len(nodes) == 2 and len(small) == 1 and nl.part(small[0]).prefix == "R":
            ends = _two_ended(nl.part(small[0]))
            far = {nl.part(small[0]).pads[i].net for i in ends or ()} - {net}
            if far and not far & (nl.ground | nl.supply):
                out.append(Link(small[0], chips[0], 0.5, "terminator"))
    return out


def _across_a_chip(nl: Netlist, small, chips) -> list[Link]:
    """A capacitor with both ends on one chip where others are too (a gate driver's bootstrap), and
    the bead or coil a chip drives its output through."""
    out = []
    for at in small:
        part = nl.part(at)
        nets = {p.net for p in part.pads if p.net}
        for pin in chips:
            if part.prefix == "C" and nets <= {p.net for p in nl.part(pin).pads}:
                if not nets & (nl.ground | nl.supply) and len(nl.nets[nl.pad(at).net]) > 2:
                    out.append(Link(at, pin, 2.0, "local", 3.0))
            elif part.prefix in ("FB", "L") and nl.pad(pin).net not in switch_nodes(nl):
                out.append(Link(at, pin, 1.5, "filter", 6.0))
    return out


def _to_ground(nl: Netlist, at) -> bool:
    """A capacitor from this net to ground: a filter, a reset delay."""
    part = nl.part(at)
    return part.prefix == "C" and any(part.pads[i].net in nl.ground for i in _two_ended(part) or ())


def _sums(nl: Netlist, chips) -> bool:
    """An amplifier's inverting input: the node every stray capacitance and noise adds to."""
    return any(nl.pad(at).name.strip() in ("-", "IN-", "-IN") for at in chips)


def _own_part(nl: Netlist, at, pin, nodes: int) -> Link | None:
    """A capacitor or setting resistor on a chip pin that nothing else of its kind is on."""
    part = nl.part(at)
    ends = _two_ended(part)
    if not ends:
        return None
    far = next(part.pads[i].net for i in ends if part.pads[i].net != nl.pad(at).net)
    if part.prefix == "C":
        if nodes == 2:
            return Link(at, pin, 3.0, "local", 3.0)
        return Link(at, pin, 1.0, "local", 8.0) if far in nl.ground else None
    if part.prefix == "R" and nodes == 2 and far in nl.ground:
        return Link(at, pin, 1.0, "setting", 5.0)
    return None


def connector_links(nl: Netlist) -> list[Link]:
    """What belongs at a connector: the parts that protect it, and the chip that serves it.

    A clamp stands between a net of the connector and ground, or shares every signal it has with
    the connector (an ESD array). The chip that serves a connector is a small one with a good part
    of its signals there: a transceiver, a driver, a relay; a processor with a header is not."""
    out: list[Link] = []
    signal = {n for n in nl.nets if n not in nl.ground and n not in nl.supply}
    plugs = [p for p in nl.problem.parts if p.prefix in CONNECTORS]
    for part in nl.problem.parts:
        if part.prefix in CONNECTORS or len(part.numbers) < 2:
            continue
        if part.prefix == "R":
            out += _on_a_plug_pin(nl, part)
            continue
        if part.prefix == "F":
            out += _fuse_at_the_plug(nl, part)
            continue
        nets = {p.net for p in part.pads if p.net}
        clamp = part.prefix in ("D", "TVS", "Z") and bool(nets & nl.ground)
        # with no pin on a supply it is an indicator, a catch diode or a clamp to a rail not known
        dual = clamp and len(part.numbers) == SMALL_PINS and nets & nl.supply
        own = {n for n in nets & signal if _others(nl, n, part)} if dual else set()
        if own and not any(own & {q.net for q in p.pads} for p in plugs):
            out += _clamp_on_its_signal(nl, part, own)
            continue
        if clamp and (at_fuse := _clamp_past_the_fuse(nl, part)):
            out += at_fuse
            continue
        best: list[tuple] = []
        for plug in plugs:
            theirs = {q.net for q in plug.pads if q.net}
            met = sorted((own or nets - nl.ground) & theirs if clamp else nets & theirs & signal)
            if not met:
                continue
            mine = nets & signal
            array = part.prefix in ("U", "D", "IC") and len(part.numbers) <= 8 and mine <= theirs
            serves = (
                (is_chip(part) or part.prefix == "K")
                and len(part.numbers) <= 16
                and len(met) >= 2
                and 3 * len(met) >= len(mine)
            )
            if clamp or array or serves:
                shared = len((nets - nl.ground) & theirs) if clamp else len(met)
                best.append(
                    (-shared, plug.ref, met, "protection" if clamp or array else "interface")
                )
        if clamp and not best:
            out += _clamp_at_the_source(nl, part)
        for _, ref, met, kind in sorted(best)[: 1 if clamp else 2]:
            weight, limit = (2.0, 8.0) if kind == "protection" else (1.0, 15.0)
            plug = nl.problem.by_ref[ref]
            for net in met[:4]:
                a = next(i for i, p in enumerate(part.pads) if p.net == net)
                b = next(i for i, p in enumerate(plug.pads) if p.net == net)
                share = weight / min(len(met), 4)
                out.append(Link((part.ref, a), (ref, b), share, kind, limit))
    return list(dict.fromkeys(out))  # two clamps on one signal name the same resistor


def _fuse_at_the_plug(nl: Netlist, part) -> list[Link]:
    """What comes before the fuse is not protected by it. Of two plugs, the one that has the
    smaller net: a port's own fuse is at the port, not where the supply of all ports comes in."""
    for i in sorted(_two_ended(part) or (), key=lambda i: len(nl.nets[part.pads[i].net])):
        for at in nl.nets[part.pads[i].net]:
            if nl.part(at).prefix in CONNECTORS and part.pads[i].net not in nl.ground:
                return [Link((part.ref, i), at, 1.5, "protection", 10.0)]
    return []


def _clamp_on_its_signal(nl: Netlist, part, own: set[str]) -> list[Link]:
    """A dual diode from a signal to both rails, behind the resistor that limits its current: by
    that resistor, and the two of them nearer to the connector the signal comes in by than to the
    chip, for what is before them is not protected. The pull to the chip is the weakest: round its
    pins its capacitors come first.

    The links are of a kind that ties no channels together: the same clamp of the next channel is
    at another pin of the chip."""
    i = next(k for k, q in enumerate(part.pads) if q.net in own)
    nodes = nl.nets[part.pads[i].net]
    chips = [at for at in nodes if is_chip(nl.part(at))][:1]
    series = [at for at in nodes if nl.part(at).prefix == "R"]
    plug_of = {at: _plug_behind(nl, at) for at in series}
    series.sort(key=lambda at: (not plug_of[at], _pulls(nl, at)))
    out = [Link((part.ref, i), at, 0.3 if series else 1.0, "local", 8.0) for at in chips]
    for at in series[:1]:
        out.append(Link((part.ref, i), at, 1.0, "local", 8.0))
        if plug_of[at]:
            out.append(Link(*plug_of[at], 0.5, "local", 8.0))
    return out


def _pulls(nl: Netlist, at) -> bool:
    """A resistor from a signal to a supply or to ground."""
    return not {q.net for q in nl.part(at).pads}.isdisjoint(nl.ground | nl.supply)


def _plug_behind(nl: Netlist, at) -> tuple | None:
    """``(resistor pin, plug pin)`` of a resistor a signal comes in by from a connector. One whose
    other end a chip has as well is none: what it brings back may be the chip's own output."""
    near = nl.pad(at).net
    for k, pad in enumerate(nl.part(at).pads):
        if not pad.net or pad.net == near or pad.net in nl.ground | nl.supply:
            continue
        far = nl.nets[pad.net]
        plugs = [q for q in far if nl.part(q).prefix in CONNECTORS]
        if plugs and not any(is_chip(nl.part(q)) for q in far):
            return (at[0], k), plugs[0]
    return None


def _others(nl: Netlist, net: str, part) -> set[str]:
    """The other parts on a net. A pin that is not used has none, and a net of its own all the same
    on a board that KiCad has saved."""
    return {at[0] for at in nl.nets[net]} - {part.ref}


def _only_power(nl: Netlist, plug) -> bool:
    """A connector with one net in use besides ground: where a supply comes in, or a battery is."""
    return len({q.net for q in plug.pads if q.net and _others(nl, q.net, plug)} - nl.ground) == 1


def _clamps(nl: Netlist, net: str) -> set[str]:
    """The diodes from a net to ground and to nothing else, whatever the count of their pins."""
    found = set()
    for ref in {at[0] for at in nl.nets[net]}:
        part = nl.problem.by_ref[ref]
        if part.prefix in ("D", "TVS", "Z"):
            used = {q.net for q in part.pads if q.net and _others(nl, q.net, part)}
            if used - nl.ground == {net} and used & nl.ground:
                found.add(ref)
    return found


def _clamp_past_the_fuse(nl: Netlist, part) -> list[Link]:
    """A clamp on a rail that comes from a supply plug by a fuse: at the fuse, and not at some other
    plug the rail goes out by. Of several such clamps the first; the others are for those plugs, and
    so are all of them when there is one before the fuse already.

    The circuit is the same when the rail comes in by a plug with signals, such as USB, and goes
    out by the fuse to a port. What tells them apart is the order: the way in is numbered first.
    Between a J1 and a BT1 there is no order, and the clamp stays at the plug on its rail."""
    for net in sorted({q.net for q in part.pads if q.net} - nl.ground):
        clamps = _clamps(nl, net)
        if part.ref not in clamps or part.ref != min(clamps, key=_natural):
            continue
        i = next(k for k, q in enumerate(part.pads) if q.net == net)
        _, sources, entries = _supply_pins(nl, net)
        out = {at[0] for at in entries}
        if sources or not out or any(_only_power(nl, nl.problem.by_ref[r]) for r in out):
            continue
        for at in nl.nets[net]:
            for ln in _fuse_at_the_plug(nl, nl.part(at)) if nl.part(at).prefix == "F" else ():
                plug, before = nl.part(ln.b), nl.pad(ln.b).net
                if before == net or not _only_power(nl, plug) or _clamps(nl, before):
                    continue
                alike = {nl.problem.by_ref[r].prefix for r in out} == {plug.prefix}
                if alike and plug.ref == min({plug.ref, *out}, key=_natural):
                    return [Link((part.ref, i), at, 2.0, "protection", 8.0)]
    return []


def _clamp_at_the_source(nl: Netlist, part) -> list[Link]:
    """A clamp from a rail to ground, past the fuse: where the rail comes in."""
    for i in _two_ended(part) or ():
        rail = part.pads[i].net
        if rail not in nl.supply:
            continue
        sources = _supply_pins(nl, rail)[1]
        if at := sources[0] if sources else _way_in(nl, rail):
            return [Link((part.ref, i), at, 2.0, "protection", 8.0)]
    return []


def _way_in(nl: Netlist, rail: str) -> tuple[str, int] | None:
    """The plug pin a rail comes from by a transistor that is always on, such as the one against a
    reversed supply, and the fuses and beads before it. ``None`` when several plugs could be it."""
    plugs = _ways_in(nl, rail, ())
    return next(iter(plugs.values())) if len(plugs) == 1 else None


def _ways_in(nl: Netlist, rail: str, seen: tuple) -> dict[str, tuple[str, int]]:
    out: dict[str, tuple[str, int]] = {}
    for at in nl.nets[rail]:
        part = nl.part(at)
        # a fuse on the clamp's own rail may as well be the one of a port the rail goes out by
        if part.prefix in ("F", "FB") and seen:
            far = {part.pads[i].net for i in _two_ended(part) or ()}
        elif part.prefix == "Q" and at[1] in (ends := _carries(part)) and _always_on(nl, part):
            far = set(ends.values())
        else:
            continue
        for net in sorted(far - nl.ground - {rail, *seen}):
            # the first pin of each, where its fuse goes as well
            plugs = {q[0]: q for q in reversed(nl.nets[net]) if nl.part(q).prefix in CONNECTORS}
            out |= plugs or _ways_in(nl, net, (*seen, rail))
    return out


def _always_on(nl: Netlist, part) -> bool:
    """A transistor whose gate a resistor holds at ground, as against a reversed supply. Nothing
    else drives it: what is on its gate leads to ground or to the transistor itself. One with the
    resistor at its input is a switch that something pulls down, or regulates as a follower."""
    through = _carries(part)
    gates = {q.net for i, q in enumerate(part.pads) if q.net and i not in through}
    own = nl.ground | {q.net for q in part.pads}
    held = False
    for at in (at for g in gates for at in nl.nets[g] if at[0] != part.ref):
        nets = {q.net for q in nl.part(at).pads if q.net}
        to_ground = not nets.isdisjoint(nl.ground)
        if nl.part(at).prefix not in ("R", "C", "D", "Z") or not nets <= own:
            return False
        if nl.part(at).prefix in ("D", "Z") and to_ground:
            return False
        held |= nl.part(at).prefix == "R" and to_ground
    return held


def _on_a_plug_pin(nl: Netlist, part) -> list[Link]:
    """A resistor from one connector pin, and nothing else, to ground: a USB-C CC pin's."""
    ends = _two_ended(part)
    live = [i for i in ends or () if part.pads[i].net not in nl.ground]
    if len(live) != 1:
        return []
    hot = live[0]
    others = [at for at in nl.nets[part.pads[hot].net] if at[0] != part.ref]
    if len(others) != 1 or nl.part(others[0]).prefix not in CONNECTORS:
        return []
    return [Link((part.ref, hot), others[0], 1.0, "setting", 8.0)]


def _is_path(nl: Netlist, net: str) -> bool:
    """A supply from the plug to the fuse to the diode is a path, not a rail."""
    refs = {at[0] for at in nl.nets[net]}
    chips = {at[0] for at in nl.nets[net] if is_chip(nl.part(at))}
    return len(chips) <= 1 and len(refs) - len(chips) <= 4


def _feeds_a_converter(nl: Netlist, rail: str) -> bool:
    """Whether a chip makes another supply of this one: then it is a way in, whatever its size."""
    chopping = {at[0] for n in switch_nodes(nl) for at in nl.nets[n]}
    loads = {at[0] for at in _users_and_makers(nl, rail)[0]}
    return any(ref in chopping or _supplies_others(nl, ref, rail) for ref in loads)


def _on_a_plane(nl: Netlist) -> str | None:
    """The one supply that a board with inner layers has a layer to spare for: the rail with the
    most pins, where it has parts enough to be worth a plane, several chips use it and no converter
    does. None where a supply is poured already. A build pours it only when asked
    (``pour_power_planes``). Every other supply is routed, as on two layers."""
    if nl.problem.layers <= 2 or nl.supply & nl.problem.poured:
        return None
    top = max(sorted(nl.supply), key=lambda n: len(nl.nets[n]), default=None)
    if top is None or len({at[0] for at in nl.nets[top]}) < PLANE_PARTS:
        return None
    chips = {at[0] for at in nl.nets[top] if is_chip(nl.part(at))}
    return top if len(chips) > 1 and not _feeds_a_converter(nl, top) else None


def _only_hangs(nl: Netlist, at) -> bool:
    """Whether a part on a supply neither hands its current on nor is what uses it: a capacitor, a
    pull-up, a divider, a clamp, an indicator LED. A resistor below 1 ohm is a shunt or a jumper."""
    part = nl.part(at)
    others = {p.net for p in part.pads if p.net} - {nl.pad(at).net}
    if is_chip(part):  # an LED with a controller in it has the same prefix as one without
        return False
    if part.prefix == "R":
        ohms = _value(part)
        return ohms is None or ohms >= 1.0
    if part.prefix in ("D", "LED", "TVS", "Z", "RV"):
        beyond = {nl.part(q).prefix for n in others - nl.ground for q in nl.nets[n]}
        return bool(others & nl.ground) or beyond <= {"R", part.prefix}
    return part.prefix in ("C", "RN")


def counted_pins(nl: Netlist, net: str, linked: set[str]) -> list[tuple[str, int]]:
    """The pins of a net whose distance from one another counts. Of a supply on a board with inner
    layers it is those the current goes through, and of the parts that only hang on it those that
    nothing else holds: no link (``linked`` has the parts with one) and no signal. Pulling the
    others to the rest of the rail as well took them from the pins they serve. Connectors that
    share a supply which nothing else is on are not drawn together."""
    nodes = nl.nets[net]
    if net not in nl.supply or nl.problem.layers <= 2:
        return nodes

    def held(ref):
        nets = {p.net for p in nl.problem.by_ref[ref].pads if p.net}
        return ref in linked or bool(nets - nl.supply - nl.ground)

    ends = [at for at in nodes if not (_only_hangs(nl, at) and held(at[0]))]
    if all(nl.part(at).prefix in CONNECTORS for at in ends):
        # the way on from a plug is through a part that looks like a pull-up
        ends = nodes if len(ends) < len(nodes) else []
    return ends if len({at[0] for at in ends}) > 1 else []


def net_weights(nl: Netlist) -> dict[str, float]:
    """How much a millimetre of each net's ratsnest costs. Ground and poured nets cost nothing, nor
    does a rail that :func:`_on_a_plane` names."""
    out, switching = {}, set(switch_nodes(nl))
    # the load current itself: between the transistors of a bridge, and through a shunt
    heavy = {net for _, net in half_bridges(nl)}
    heavy |= {q.net for r in _shunts(nl) for q in r.pads if q.net} - nl.supply
    free = nl.ground | nl.problem.poured | {_on_a_plane(nl)}
    for net in nl.nets:
        if net in free:
            continue
        if net in nl.supply:
            out[net] = 1.0 if _is_path(nl, net) else 0.35
        elif net in switching:
            out[net] = 2.5
        elif net in heavy:
            out[net] = 2.0
        elif net in nl.pairs or _CLOCK.search(net) or _XTAL.search(net):
            out[net] = 1.5
        else:
            out[net] = 1.0
    return out


def noisy_and_quiet(nl: Netlist) -> list[tuple[str, str, float]]:
    """``(noisy part, quiet part, mm between them)``: a switching inductor and the motor current
    away from crystals, what makes heat away from what measures the air."""
    coils = {at[0] for n in switch_nodes(nl) for at in nl.nets[n] if nl.part(at).prefix == "L"}
    parts = nl.problem.parts
    crystals = {p.ref for p in parts if is_crystal(p)}
    sensors = {p.ref for p in parts if _SENSOR.search(p.symbol) or _SENSOR.search(p.footprint)}
    far = {(a, b): 6.0 for a in coils | _heavy(nl) for b in crystals}
    far |= {(a, b): 8.0 for a in _regulators(nl) | coils for b in sensors}
    return sorted((a, b, mm) for (a, b), mm in far.items() if a != b)


def _heavy(nl: Netlist) -> set[str]:
    """What carries a current somebody measures with a resistor below an ohm: the resistor, the
    chip that switches it, and the connectors that chip drives."""
    shunts = _shunts(nl)
    hot = {p.net for r in shunts for p in r.pads if p.net} - nl.ground - nl.supply
    chips = {at[0] for n in hot for at in nl.nets[n] if nl.part(at).prefix in ACTIVE}
    chips = {
        c for c in chips if nl.problem.by_ref[c].numbers and len(nl.problem.by_ref[c].numbers) <= 24
    }
    plugs = {ln.b[0] for ln in connector_links(nl) if ln.kind == "interface" and ln.a[0] in chips}
    return {r.ref for r in shunts} | chips | plugs


def isolated_sides(nl: Netlist) -> dict[str, int]:
    """``{part: the side of an isolation barrier it is on}``, the parts that bridge one left out;
    empty when the circuit has none. Relay contacts that only meet connectors are side 0 however
    many relays there are: they keep off the rest, not off each other (:func:`unmeasured`)."""
    plugs, others = _domains(nl)
    sides = {r: 0 for who in plugs for r in who}
    return sides | {r: 1 + n for n, who in enumerate(others) for r in who}


def unmeasured(nl: Netlist) -> list[list[str]]:
    """The domains that only meet connectors, as the refs of each, where there are two or more:
    they are all side 0 of :func:`isolated_sides`, so nothing looks at the room between them."""
    plugs = sorted((sorted(who, key=_natural) for who in _domains(nl)[0]), key=lambda w: w[0])
    return plugs if len(plugs) > 1 else []


def _domains(nl: Netlist) -> tuple[list[set[str]], list[set[str]]]:
    """The parts that the bridges of a barrier keep apart, one set for each domain: those with
    nothing but connectors in them, and the others. Both empty when there is no barrier."""
    parts = nl.problem.parts
    bridges, find = barrier_nets(nl)
    members: dict[str, set[str]] = {}
    for p in parts:
        nets = {find(q.net) for q in p.pads if q.net}
        if len(nets) < 2:
            bridges.discard(p.ref)  # it looked like one, and has all its nets on one side
        if p.ref not in bridges:
            for n in nets:
                members.setdefault(n, set()).add(p.ref)
    if not bridges or len(members) < 2:
        return [], []
    plugs, others = [], []
    for _, who in sorted(members.items()):
        alone = all(nl.problem.by_ref[r].prefix in CONNECTORS for r in who)
        (plugs if alone else others).append(who)
    return plugs, others


def barrier_nets(nl: Netlist):
    """``(parts that may bridge a barrier, find)``: ``find(net)`` is the same for all nets that the
    other parts join, so a part of the first with one answer for all its nets bridges nothing."""
    parts = nl.problem.parts
    bridges = {p.ref for p in parts if _may_bridge(nl, p)}
    bridges |= _across_the_same(nl, bridges)
    root = {n: n for n in nl.nets}

    def find(n):
        while root[n] != n:
            n = root[n]
        return n

    for p in parts:
        nets = sorted({q.net for q in p.pads if q.net}) if p.ref not in bridges else []
        for one, other in pairwise(nets):
            root[find(one)] = find(other)
    grounded = {find(n) for n in nl.ground if n in root}
    for one, other in _beside_a_ground(nl, bridges):
        if find(one) not in grounded:
            root[find(one)] = find(other)
    return bridges, find


def passes_none(part) -> bool:
    """A capacitor, or a resistor so large that it only bleeds one."""
    return part.prefix == "C" or (part.prefix == "R" and (_value(part) or 0) >= BLEEDER_OHMS)


def _across_the_same(nl: Netlist, bridges) -> set[str]:
    """The parts between two grounds that one of ``bridges`` keeps apart and that do not join them:
    a Y-capacitor, the bleeder beside it, a converter for the far side. A transformer does not have
    to be on both grounds itself: the primary of a flyback is on its supply and its switch."""
    grounds = {p.ref: {q.net for q in p.pads if q.net in nl.ground} for p in nl.problem.parts}
    apart = [nets for r, nets in grounds.items() if r in bridges and len(nets) >= 2]
    wound = any(is_transformer(nl.problem.by_ref[r]) for r in bridges)

    return {
        p.ref
        for p in nl.problem.parts
        if (wound and passes_none(p) and len(grounds[p.ref]) >= 2)
        or (
            (passes_none(p) or p.prefix in _ISOLATES)
            and any(len(grounds[p.ref] & nets) >= 2 for nets in apart)
        )
    }


def _beside_a_ground(nl: Netlist, bridges):
    """``(net, ground)`` for the pins of a chip with two grounds: a pin is on the side of the ground
    nearest to it, so a terminator that only meets the bus belongs with the rest of the bus. Not
    those of a transformer: a winding on no ground is on the side of none."""
    for r in sorted(bridges):
        if is_transformer(nl.problem.by_ref[r]):
            continue
        pads = [q for q in nl.problem.by_ref[r].pads if q.net]
        grounds = [q for q in pads if q.net in nl.ground]
        if len({q.net for q in grounds}) < 2:
            continue
        for q in pads:
            if q.net not in nl.ground:
                near = min(grounds, key=lambda g: (math.hypot(g.x - q.x, g.y - q.y), g.net))
                yield q.net, near.net


def bridge_pads(nl: Netlist, sides: dict[str, int]) -> dict[str, dict[int, list[int]]]:
    """``{part that bridges a barrier: {side: its pads there}}``: how it has to stand."""
    side_of = {q.net: sides[p.ref] for p in nl.problem.parts if p.ref in sides for q in p.pads}
    out: dict[str, dict[int, list[int]]] = {}
    for p in nl.problem.parts:
        if not sides or p.ref in sides:
            continue
        ends: dict[int, list[int]] = {}
        for i, q in enumerate(p.pads):
            if q.net and q.net in side_of:
                ends.setdefault(side_of[q.net], []).append(i)
        if len(ends) > 1:
            out[p.ref] = ends
    return out


def is_transformer(part) -> bool:
    """``T1`` or ``TR1`` with the ends of two windings or more, and no gate or base."""
    told = f"{part.symbol} {part.footprint} {part.value}"
    return (
        part.prefix in _TRANSFORMERS
        and len({p.net for p in part.pads if p.net}) >= 4
        and not any(_GATE.match(p.name) for p in part.pads)
        and not _NO_TRANSFORMER.search(told)
    )


def _may_bridge(nl: Netlist, part) -> bool:
    """A relay, a transformer, an isolator by its symbol or its number, a chip with two grounds,
    or one with no ground at all and few pins (an optocoupler). The analog and digital grounds of
    a converter are one; those of an isolator, which its symbol or the name of a ground pin tells,
    never are."""
    if part.prefix in RELAYS or is_transformer(part):
        return True
    nets = {p.net for p in part.pads if p.net}
    if part.prefix not in _ISOLATES or len(nets) < 3:
        return False
    if _ISOLATOR.search(part.symbol) or _COUPLER.match(part.value or ""):
        return True  # one side of it may well be on the board's ground
    grounds = nets & nl.ground
    if not _isolated_grounds(part, grounds):
        grounds = {"GND" if _SAME_GROUND.match(n) else n for n in grounds}
    return len(grounds) >= 2 or (not nets & nl.ground and len(part.numbers) <= 6)


def says_it_isolates(nl: Netlist, part) -> bool:
    """A coupler, an isolator or a transformer by what it or its ground pins are called. A relay,
    solid-state or not, is none here: it switches a load of the same supply just as often."""
    if is_transformer(part):
        return bool(_TRANSFORMER.search(f"{part.symbol} {part.footprint} {part.value}"))
    if part.prefix not in _ISOLATES or not _may_bridge(nl, part):
        return False
    told = _ISOLATOR.search(part.symbol)
    grounds = {p.net for p in part.pads if p.net} & nl.ground
    return bool(
        (told and "relay" not in told.group().lower())
        or _COUPLER.match(part.value or "")
        or _isolated_grounds(part, grounds)
    )


def _isolated_grounds(part, grounds) -> bool:
    """Whether the names of a chip's ground pins say that it isolates. The four half-bridges of a
    motor driver have GND_A to GND_D too, but on one net."""
    pins = [p for p in part.pads if p.net in grounds]
    near = {p.net for p in pins if _NEAR_GROUND.match(p.name)}
    far = {p.net for p in pins if _FAR_GROUND.match(p.name)}
    return any(_ISO_GROUND.match(p.name) for p in pins) or any(a != b for a in near for b in far)


def all_links(nl: Netlist, declared: dict[str, str] | None = None) -> list[Link]:
    caps = capacitor_links(nl, declared or {}) + filter_links(nl, declared or {})
    return caps + bridge_links(nl) + loop_links(nl) + signal_links(nl) + connector_links(nl)
