"""Pull-ups and pull-downs (O6): wired to a pin, also where the net as a whole is joined by name.

Such a net is laid out as two: the resistor with one pin, and all the other pins. Both carry the
name of the net, as the two halves of :mod:`.split_nets` do.
"""

from __future__ import annotations

from collections import Counter

from .copies import ladder_outputs, stage_of
from .guards import guarded
from .split_nets import HALF, piece
from .values import CHIPS, PLUGS

APART = 2 * HALF  # ends the name of the pins that only the name joins to the resistor


def pulls(m):
    """``{resistor: signal}`` of the resistors from a signal to a supply or a ground."""
    out = {}
    for r in m.two:
        ends = [n for n in m.p2[r].nets if m.c(n) == "S"]
        if m.kind[r] == "R" and len(ends) == 1:
            out[r] = ends[0]
    return out


def kept_wired(m, named):
    """``{net: [(part, pad)]}``: what stays on one wire of the nets of ``named`` with such a
    resistor. That is all its two-pin parts and one pin, of a copied stage or else of a chip if
    there is one, and of the same part for as many nets as can be. Of a net that a part protects
    (:mod:`.guards`) it is the pins of that part and of the connector, and the resistor. Of the
    output of a ladder it is all but the connector."""
    pull = pulls(m)
    walled, wanted = m.walled(), set(pull.values()) & set(named)
    guards = guarded(m, set(named) - walled)
    ends = {n: [q for q in m.nodes_of[n] if q[0] in m.dev] for n in wanted - walled}
    many = Counter(r for on in ends.values() for r in {r for r, _p in on})

    figure = stage_of(m)

    def rank(q):
        ref, pad = q
        return ref not in figure, m.d.kinds.get(ref) not in CHIPS, -many[ref], ref, len(pad), pad

    near = {
        n: [min(on, key=rank), *(q for q in m.nodes_of[n] if q[0] in m.two)]
        for n, on in sorted(ends.items())
        if len(on) > 1 and n not in guards
    }
    near |= {n: [q for q in m.nodes_of[n] if m.d.kinds.get(q[0]) not in PLUGS]
             for n in ladder_outputs(m) & set(named)}  # fmt: skip
    return near | {n: [*pins, *(q for q in m.nodes_of[n] if pull.get(q[0]) == n)]
                   for n, pins in guards.items()}  # fmt: skip


def cut_off(nets, kept):
    """The ``nets`` of a spec with the pins that are not ``kept`` on a net of their own."""
    out = []
    for n in nets:
        stay = {(r, str(p)) for r, p in kept.get(n["name"], ())}
        near = [q for q in n["nodes"] if not stay or (q[0], str(q[1])) in stay]
        far = [q for q in n["nodes"] if q not in near]
        if not far:
            out.append({**n, "nodes": near})
            continue
        out += [piece(n, n["name"], near), piece(n, n["name"] + APART, far)]
    return out
