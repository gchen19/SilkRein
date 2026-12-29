"""The parts of a crystal oscillator that a reader sees as one figure: the crystal or resonator,
its load capacitors, the resistor across it, and the resistors in line with it.

They are found by what they are and how they are wired, never by a name: a part of the kind
``crystal`` with two signal ends that lead to one chip, and otherwise nothing but ground. A part
with a supply pin is an oscillator module and no crystal. :mod:`.oscillator_figure` draws what is
found here.
"""

from __future__ import annotations

from dataclasses import dataclass

from .values import _padkey


@dataclass(frozen=True)
class Arm:
    """One end of the crystal. ``node`` is its net and ``net`` the one that leaves the figure;
    they differ when a resistor (``lead``) lies between them. ``pin`` is the net at the chip, and
    ``cap`` the load capacitor on ``node``."""

    pin: str
    net: str
    node: str
    lead: str | None = None
    cap: str | None = None


@dataclass(frozen=True)
class Oscillator:
    """A crystal at a chip. ``across`` is the resistor parallel to it; ``ground`` the one net of
    the capacitors and of the case."""

    ref: str
    chip: str
    arms: tuple[Arm, Arm]
    across: str | None = None
    ground: str | None = None

    @property
    def refs(self):
        """Every part of the figure."""
        rest = [self.across, *(r for arm in self.arms for r in (arm.lead, arm.cap))]
        return (self.ref, *(r for r in rest if r))

    @property
    def nets(self):
        """The nets that leave the figure for the chip."""
        return tuple(arm.net for arm in self.arms)

    @property
    def pins(self):
        """The nets at the chip."""
        return tuple(arm.pin for arm in self.arms)


def oscillators(m) -> dict[str, Oscillator]:
    """``{crystal: Oscillator}``. No part and no net is in two of them: a second crystal on the
    same pins is drawn as any other part."""
    out, taken, nets = {}, set(), set()
    for ref in sorted((r for r in m.d.parts if m.kind[r] == "Y"), key=_padkey):
        found = _read(m, ref, taken)
        mine = {n for a in found.arms for n in (a.pin, a.net, a.node)} if found else set()
        if found and not mine & nets:
            out[ref] = found
            taken |= set(found.refs)
            nets |= mine
    return out


def _read(m, ref, taken):
    pins = [q for q in m.d.pins(ref) if q.net]
    live = [q.net for q in pins if m.c(q.net) == "S"]
    grounds = {q.net for q in pins if m.c(q.net) == "G"}
    module = any(m.c(q.net) == "P" or q.type.startswith("power") for q in pins)
    if module or len(live) != 2 or live[0] == live[1] or len(grounds) > 1:
        return None

    def on(net, kind, far):
        """The free parts of a kind between ``net`` and a net that ``far`` accepts."""
        refs = {r for r, _p in m.nodes_of[net] if r in m.two and m.kind[r] == kind}
        good = [r for r in refs - taken if far(m.other(r, net))]
        return sorted(good, key=_padkey)

    ways = [_ways(m, node, set(live), on) for node in live]
    chip = min(set(ways[0]) & set(ways[1]), default=None)
    if chip is None:
        return None
    grounded = [on(n, "C", lambda k: m.c(k) == "G" and k in (grounds or {k})) for n in live]
    ground = next(iter(grounds), None) or next(
        (m.other(c, n) for n, caps in zip(live, grounded, strict=True) for c in caps), None
    )
    caps = [
        next((c for c in found if m.other(c, n) == ground), None)
        for n, found in zip(live, grounded, strict=True)
    ]
    ends = {frozenset(live), frozenset(way[chip][0] for way in ways)}
    across = {r for n in live for r in on(n, "R", lambda _k: True)}
    across |= {r for way in ways for r in on(way[chip][0], "R", lambda _k: True)}
    across = sorted((r for r in across if frozenset(m.p2[r].nets) in ends), key=_padkey)
    arms = []
    for node, way, cap in zip(live, ways, caps, strict=True):
        net, lead = way[chip]
        others = {r for r, _p in m.nodes_of[node]} - {ref, lead, cap, *across}
        # what else hangs on the node needs a wire to it: the resistor stays outside the figure
        arms.append(Arm(net, node, node, None, cap) if others else Arm(net, net, node, lead, cap))
    ends = [{a.net for a in arms}, {a.node for a in arms}]
    across = next((r for r in across if set(m.p2[r].nets) in ends), None)
    return Oscillator(ref, chip, tuple(arms), across, ground)


def _ways(m, node, live, on):
    """``{chip: (net at the chip, resistor in line)}`` from one end of the crystal."""

    def chips(net):
        return sorted({r for r, _p in m.nodes_of[net] if r in m.reading.chips})

    direct = dict.fromkeys(chips(node), (node, None))
    if direct:
        return direct
    out = {}
    for lead in on(node, "R", lambda k: m.c(k) == "S" and k not in live):
        net = m.other(lead, node)
        for r in chips(net):
            out.setdefault(r, (net, lead))
    return out

