"""A protection part stands below the rows of its connector, wired to them."""

from __future__ import annotations

import itertools
import re

from ..rule_layout.grid import G
from ..rule_layout.scene import Scene
from .moving import stretched
from .router import join_pins, net_cost
from .verdict import faults_of, worse
from .wiring import copied, drop_piece, piece_at, take_over

GUARD = re.compile("rotection|ESD")  # in the name of a symbol: a protection part


def guards_wired(d, done):
    """A protection part that names join to a connector of its block is wired below the rows it
    guards."""
    for ref in sorted(r for r, p in d.parts.items() if GUARD.search(p.symbol)):
        lines = [q for q in d.pins(ref) if q.net and not d.is_ground(q.net)]
        rest = [q for q in d.pins(ref) if q.net and d.is_ground(q.net)]
        nets = {q.net for q in lines}
        plugs = [
            r
            for r in d.parts
            if r != ref and d.kinds.get(r) == "connector" and nets <= {q.net for q in d.pins(r)}
        ]
        if (
            not plugs
            or not lines
            or any({o.ref for o in piece_at(d, q.net, q.at)[1]} - {ref} for q in lines)
        ):
            continue
        plug = max(plugs, key=lambda r: len(d.pins(r)))
        rows = [q for q in d.pins(plug) if q.net in nets and q.out[0]]
        if len({q.out for q in rows}) != 1 or rows[0].out[0] < 0:
            continue
        bare = copied(d)
        for q in (*lines, *rest):
            drop_piece(bare, q.net, piece_at(bare, q.net, q.at)[0])
        part = bare.parts.pop(ref)
        bare.text.pop(ref, None)
        edge = max(p[0] for n, a, b in bare.wires if n in nets for p in (a, b)) + 0.5 * G
        old, best = faults_of(d), None
        for wide in (0, 6, 8, 10, 12):
            room = stretched(bare, edge, wide * G) if wide else bare
            if room is None:
                continue
            for mirror, dx, dy in itertools.product((None, "y"), range(2, 10, 2), range(6, 26, 2)):
                new = copied(room)
                new.parts[ref] = part
                spot = (edge - 0.5 * G + dx * G, max(q.at[1] for q in rows) + dy * G)
                got = _guard_at(new, ref, spot, mirror, lines, rest)
                if got is None or (best and got >= best[0] - 1e-6):
                    continue
                if not worse(old, faults_of(new), crossings=2):
                    best = got, new
            if best:
                break
        if best:
            take_over(d, best[1])
            done["protection parts wired"] += 1


def _guard_at(d, ref, spot, mirror, lines, rest):
    """Place it with its lines up and wire them; the cost, or nothing."""
    p = d.parts.pop(ref)
    sc = Scene(d)
    d.parts[ref] = p
    for rot in (0, 90, 180, 270):
        d.place(ref, spot, rot, mirror)
        if all(q.out == (0, -1) for q in d.pins(ref) if q.net in {x.net for x in lines}):
            break
    else:
        return None
    d.text.pop(ref, None)
    x0, y0, x1, y1 = d.body(ref)
    pins = [q.at for q in d.pins(ref)]
    if not sc.clear(
        (
            min(x0, *(p[0] for p in pins)),
            min(y0, *(p[1] for p in pins)),
            x1,
            max(y1, *(p[1] for p in pins)) + 3,
        ),
        0.5,
    ):
        return None
    for q in d.pins(ref):
        if q.net in {x.net for x in rest}:
            d.powers.append((q.net, q.at, 0))
    order = [q for q in d.pins(ref) if q.net in {x.net for x in lines}]
    before = {q.net: net_cost(d, q.net) for q in order}
    for q in sorted(order, key=lambda q: -max(w[1][1] for w in d.wires if w[0] == q.net)):
        if not join_pins(d, q.net, [q]):
            return None
    return sum(net_cost(d, n) - c for n, c in before.items())
