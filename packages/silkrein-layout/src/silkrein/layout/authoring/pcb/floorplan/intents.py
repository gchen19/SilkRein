"""What the netlist asks of a placement, as named, weighted links between pads.

A link says "these two pads belong together, this strongly, within this many millimetres, for
this reason". The reasons are the ordinary PDN and SI rules:

* ``decoupling``  a capacitor's supply pad to one supply pin (never ground, #1011), and the
                  return leg to the nearest ground pin, more weakly: the plane carries it
* ``bulk``        a large capacitor to a regulator's input, else to where its rail comes from
* ``crystal``     crystal to its oscillator pins, load capacitors to the crystal
* ``switching``   inductor and catch diode to the switch pin; the input capacitor first of all
* ``feedback``    the divider to the pin that reads it
* ``terminator``  a series resistor between two signals, to the chip pin on its two-pad net

Which net matters how much is :func:`net_weights`: pairs, clocks and switch nodes are kept short
that way. The rules were checked against 12 routed open-source boards
(``experiments/floorplan_162``): a net name alone does not make a switch node or a crystal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from silkrein.core.component_values import parse_value

from .problem import Problem, dist, is_ground, rail_name

_FEEDBACK = re.compile(r"(?i)(?:^|[/_])(?:fb|vfb|vsense|comp|vfbk?)\d*$")
_FEEDBACK_PIN = re.compile(r"(?i)^(?:v?fb\d?|adj|v?sense|fb/.*)$")
_SWITCH = re.compile(r"(?i)(?:^|[/_])(?:sw|lx|ph|phase)\d*$")
_XTAL = re.compile(r"(?i)(?:x(?:tal)?_?(?:in|out|[12io])|osc_?\w*|xtal\w*|hse\w*|lse\w*|xi|xo)$")
_CRYSTAL_BODY = re.compile(r"(?i)crystal|xtal|resonator|oscillator")
_CLOCK = re.compile(r"(?i)(?:clk|sck|sclk|mclk|bclk|clock)")
_CONTROL = re.compile(r"(?i)(?:^|[/_~{])(?:n?rst|n?reset|en|run|shdn|boot\d?|enable|chip_?pu)")
BULK_FARADS = 2.2e-6
ACTIVE = ("U", "IC", "Q")
#: Parts this small follow the part they serve; bigger ones have a place of their own.
SMALL_PINS = 3


@dataclass(frozen=True)
class Link:
    a: tuple[str, int]  # (ref, pad index), the part that moves
    b: tuple[str, int]
    weight: float
    kind: str
    limit_mm: float | None = None


def pair_mate(net: str) -> str | None:
    """The other half's name of a differential pair, by the usual spellings."""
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
        no_rail = self.feedback | {n for n in self.nets if self._is_switched(n)} | self.ground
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

    def _is_switched(self, net: str) -> bool:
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
            and len(nodes) <= 12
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
    try:
        return parse_value(part.value) if part.value else None
    except ValueError:
        return None


def _regulators(nl: Netlist) -> set[str]:
    """Chips that make a rail: a switch node, or a pin typed as a power output. Their input
    capacitor carries the ripple, so it belongs at the chip and not where the power comes in."""
    out = {at[0] for n in switch_nodes(nl) for at in nl.nets[n] if nl.part(at).prefix in ACTIVE}
    return out | {
        p.ref
        for p in nl.problem.parts
        if p.prefix in ACTIVE
        and any(q.kind == "power_out" and q.net and q.net not in nl.ground for q in p.pads)
    }


def _supply_pins(nl: Netlist, rail: str) -> tuple[list, list, list]:
    """``(loads, sources, entries)`` of a rail as ``(ref, pad index)``: one per chip pin."""
    loads, sources, entries = [], [], []
    ripple = {at[0] for n in switch_nodes(nl) for at in nl.nets[n]}
    for at in nl.nets[rail]:
        part, pad = nl.part(at), nl.pad(at)
        if part.prefix in ("J", "P", "CN", "CON", "BT"):
            entries.append(at)
        elif pad.kind == "power_out" or (part.prefix == "L" and part.ref in ripple):
            sources.append(at)
        elif (is_chip(part) or part.prefix in ("U", "IC", "Q")) and not _CONTROL.search(
            pad.name or ""
        ):
            loads.append(at)
    typed = [at for at in loads if nl.pad(at).kind == "power_in"]
    return typed or loads, sources, entries


def capacitor_links(nl: Netlist, declared: dict[str, str]) -> list[Link]:
    """Which pin each bypass capacitor serves, and the two legs of its loop."""
    prob, out = nl.problem, declared_links(nl, declared)
    taken, regulators = {ln.b for ln in out}, _regulators(nl)
    on_rail: dict[str, list] = {}
    for part in prob.parts:
        ends = _two_ended(part) if part.prefix == "C" else None
        if not ends or part.ref in declared:
            continue
        nets = [part.pads[i].net for i in ends]
        hot = [i for i, n in zip(ends, nets, strict=True) if n not in nl.ground]
        if len(hot) == 1 and nets != hot and part.pads[hot[0]].net in nl.supply:
            on_rail.setdefault(part.pads[hot[0]].net, []).append((part, hot[0], sum(ends) - hot[0]))
    for rail, caps in on_rail.items():
        loads, sources, entries = _supply_pins(nl, rail)
        free = [at for at in _in_turn(loads) if at not in taken]
        hungry = [at for at in free if at[0] in regulators]
        size = {c[0].ref: farads(c[0]) for c in caps}
        in_order = sorted(
            caps, key=lambda c: (size[c[0].ref] is None, size[c[0].ref] or 0.0, c[0].ref)
        )
        for part, hot, cold in in_order:
            big = (size[part.ref] or 0.0) >= BULK_FARADS
            if big and hungry:
                at = hungry.pop(0)
            elif big and (sources or (entries and not free)):
                at = (
                    (sources or entries).pop(0)
                    if len(sources or entries) > 1
                    else (sources or entries)[0]
                )
            else:
                at = free.pop(0) if free else (_in_turn(loads) or sources or entries or [None])[0]
            if at is None:
                continue
            if at in free:
                free.remove(at)
            kind, weight, limit = ("bulk", 1.5, 6.0) if big else ("decoupling", 3.0, 3.0)
            if big and at in loads:
                weight = 3.0
            out += [Link((part.ref, hot), at, weight, kind, limit)]
            out += _return_leg(nl, (part.ref, cold), at, weight, kind)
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
        xtal = [at for at in small if is_crystal(nl.part(at))]
        if not chips and not xtal:
            continue
        if xtal:
            out += [Link(xtal[0], at, 3.0, "crystal", 10.0) for at in chips]
            out += [Link(at, xtal[0], 3.0, "crystal", 4.0) for at in small if at not in xtal]
        elif net in switching:
            out += [Link(at, chips[0], 3.0, "switching", 5.0) for at in small]
        elif net in nl.feedback or _FEEDBACK.search(net):
            out += [Link(at, chips[0], 2.0, "feedback", 5.0) for at in small]
        elif len(nodes) == 2 and len(small) == 1 and nl.part(small[0]).prefix == "R":
            ends = _two_ended(nl.part(small[0]))
            far = {nl.part(small[0]).pads[i].net for i in ends or ()} - {net}
            if far and not far & (nl.ground | nl.supply):
                out.append(Link(small[0], chips[0], 0.5, "terminator"))
    return out


def net_weights(nl: Netlist) -> dict[str, float]:
    """How much a millimetre of each net's ratsnest costs. Ground and poured nets cost nothing, nor
    does a supply on a board with inner layers, where a plane carries it."""
    out, switching = {}, set(switch_nodes(nl))
    for net in nl.nets:
        if (
            net in nl.ground
            or net in nl.problem.poured
            or (net in nl.supply and nl.problem.layers > 2)
        ):
            continue
        if net in nl.supply:
            out[net] = 0.35
        elif net in switching:
            out[net] = 2.5
        elif net in nl.pairs or _CLOCK.search(net) or _XTAL.search(net):
            out[net] = 1.5
        else:
            out[net] = 1.0
    return out


def noisy_and_quiet(nl: Netlist) -> list[tuple[str, str, float]]:
    """``(noisy part, quiet part, mm)``: a switching inductor away from crystals."""
    loud = sorted(
        {at[0] for n in switch_nodes(nl) for at in nl.nets[n] if nl.part(at).prefix == "L"}
    )
    quiet = sorted({p.ref for p in nl.problem.parts if is_crystal(p)})
    return [(a, b, 8.0) for a in loud for b in quiet]


def all_links(nl: Netlist, declared: dict[str, str] | None = None) -> list[Link]:
    return capacitor_links(nl, declared or {}) + signal_links(nl)
