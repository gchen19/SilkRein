"""A resistor ladder (R-2R) as the figure a reader knows: the spine lies in one line, a rung hangs
at each tap, and the name of its bit is at the foot (owner, 2026-12-29: "if this is an R2R cascade,
it would be worthwhile to follow a motif").
"""

from __future__ import annotations

import itertools
from collections import defaultdict

TAPS = 4  # fewer are a divider with a few inputs


def ladders(m, path, strings):
    """Find the ladders among the lying parts and hang their rungs. ``m.ladders``: the taps of each,
    from the far end to its output; ``m.ladder_bits``: the signals at the feet. Returns the parts
    that still lie, and all strings."""
    # {net, net} -> resistors; tap -> [(r, bit)]
    edges, rungs = defaultdict(list), defaultdict(list)
    for r, a, b in path:
        if m.kind[r] == "R" and a != b:
            edges[frozenset((a, b))].append(r)
    for ends, refs in edges.items():
        for tap in ends:
            (bit,) = ends - {tap}
            if len(refs) == 1 and _is_bit(m, bit, refs[0]) and not _is_bit(m, tap, refs[0]):
                rungs[tap].append((refs[0], bit))
    near = {t: {n for e in edges if t in e for n in e - {t} if n in rungs} for t in rungs}
    m.ladders = []
    for end in sorted(t for t, ns in near.items() if len(ns) == 1):
        taps = [end]
        while more := [n for n in near[taps[-1]] if n not in taps]:
            taps.append(more[0])
        if any(end in known for known in m.ladders) or len(taps) < TAPS \
                or any(len(near[t]) > 2 or len(rungs[t]) > 1 for t in taps):  # fmt: skip
            continue
        ends = [any(r in m.dev for r, _p in m.nodes_of[t]) for t in (taps[0], taps[-1])]
        m.ladders.append(taps[::-1] if ends[0] and not ends[1] else taps)
    m.ladder_bits = {bit for taps in m.ladders for t in taps for _r, bit in rungs[t]}
    hung = {r: (t, bit) for taps in m.ladders for t in taps for r, bit in rungs[t]}
    return [s for s in path if s[0] not in hung], strings + [([r], [*on]) for r, on in hung.items()]


def _is_bit(m, net, rung):
    """Does the net lead from the rung to pins of chips and connectors alone?"""
    rest = {r for r, _p in m.nodes_of[net]} - {rung}
    return bool(rest) and all(r in m.dev for r in rest)


def in_line(m, taps, lay, opt):
    """A start for the search: a column for each piece of the spine, with the rung of the tap on its
    left under it. What else hangs at a tap stands before it, and what is on no tap comes after
    the output, in the order it had."""
    at, how = dict(lay), {n: dict(o) for n, o in opt.items()}
    place = {t: 2.0 * i for i, t in enumerate(taps)}
    spine = set()
    for n in lay:
        nets = getattr(m.nodes[n], "nets", ())
        on = sorted({place[k] for k in nets if k in place})
        if not on:
            at[n] = lay[n] - min(lay.values()) + 2 * len(taps)
        elif len(on) == 2:
            how[n] |= {"left": taps[int(on[0]) // 2], "cap": "B" if on[0] in spine else "A"}
            spine.add(on[0])  # of two side by side the lower one has its texts below
            at[n] = on[0]
        else:
            at[n] = on[0] - (nets[-1] not in m.ladder_bits)
    return at, how


def irregular(m, s):
    """The price of the pieces of a ladder that are not drawn alike: the rung under its piece of
    the spine, every piece as high as the first."""
    out = 0.0
    if not m.ladders:
        return out
    first = {}
    for i, k in enumerate(s.key):
        if k[0] in s.at and s.els[i].draw and not s.els[i].row:
            first.setdefault(k[0], s.y[i])
    on = {n: getattr(m.nodes[n], "nets", ()) for n in first if n in m.nodes}
    for taps in m.ladders:
        shapes = []
        for a, b in itertools.pairwise(taps):
            piece = sorted((first[n], n) for n, ns in on.items() if {a, b} <= {*ns})
            rung = [n for n, ns in on.items() if ns and ns[0] == a and ns[-1] in m.ladder_bits]
            if not piece or not rung:
                continue
            out += _ODD * sum(s.at[rung[0]] != s.at[n] for _y, n in piece)
            out += 2 * _ODD * (first[rung[0]] < piece[-1][0])
            out += _ODD * sum(s.opt[n].get("pose", "S") != "S" for _y, n in piece)
            if len(piece) > 1:  # the texts over the upper one and under the lower one
                caps = [s.opt[n].get("cap", "A") for _y, n in (piece[0], piece[-1])]
                out += _ODD * (caps != ["A", "B"])
            shapes.append([y - piece[0][0] for y, _n in piece] + [first[rung[0]] - piece[0][0]])
            shapes[-1].append(piece[0][0])
        for one, two in itertools.pairwise(shapes):
            off = [abs(p - q) for p, q in zip(one, two, strict=False) if p != q]
            out += sum(min(_ODD, _STEP + v) for v in off)
    return out


_ODD = 14.0
_STEP = 6.0  # even one grid step is seen
