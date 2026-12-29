"""Channels: one block of parts around a transistor, repeated two to four times. A reader checks
one and expects the others to look the same."""

from __future__ import annotations

import itertools
from dataclasses import dataclass


@dataclass(frozen=True)
class Channel:
    """The transistor of one channel, and its parts in the order of the other channels' parts."""

    hub: str
    parts: tuple[str, ...]

    @property
    def nodes(self):
        return (self.hub, *self.parts)


def _signals(m, node):
    nd = m.nodes[node]
    nets = {n for _p, n, *_ in m.dev_pins(nd.ref)[0]} if nd.kind == "D" else set(nd.nets)
    return {n for n in nets if n and m.c(n) == "S"}


def one_each(at, hubs):
    """Does every part of ``at``, ``{part: [hubs it touches]}``, touch one hub, and every hub one
    part? A part between two hubs belongs to neither."""
    return all(len(hs) == 1 for hs in at.values()) and (
        sorted(h for (h,) in at.values()) == sorted(hubs))


def channels(m, twins):
    """``[(Channel, Channel, ...)]`` of the repeated blocks, from the nodes that are
    alike. A part belongs to the one channel it shares a signal with; a part
    between two channels belongs to none."""
    out, taken = [], set()
    crossed = _cross_coupled(m)
    for hubs in twins:
        if not all(m.is_q(h) for h in hubs) or taken & set(hubs) or crossed & set(hubs):
            continue
        own = {h: _signals(m, h) for h in hubs}
        parts = {h: [] for h in hubs}
        grown = True
        while grown:
            grown = False
            for like in twins:
                if len(like) != len(hubs) or set(like) & {*hubs, *itertools.chain(*parts.values())}:
                    continue
                at = {x: [h for h in hubs if own[h] & _signals(m, x)] for x in like}
                if not one_each(at, hubs):
                    continue
                for x, (h,) in at.items():
                    parts[h].append(x)
                    own[h] |= _signals(m, x)
                grown = True
        if any(parts.values()):
            out.append(tuple(Channel(h, tuple(parts[h])) for h in hubs))
            taken |= set(hubs).union(*parts.values())
    return out


def _cross_coupled(m):
    """Two transistors that drive each other are mirror images, no channels."""
    qs = [r for r in m.dev if m.is_q(r)]
    ends = {r: (set(), set()) for r in qs}
    for r in qs:
        for _p, n, _t, _a, o in m.dev_pins(r)[0]:
            if n and m.c(n) == "S":
                ends[r][o[1] == 0].add(n)
    near = {n: {n} for n in m.cls}
    for _r, a, b in m.S:
        near[a].add(b)
        near[b].add(a)

    def drives(a, b):
        return any(near[n] & ends[b][1] for n in ends[a][0])

    pairs = [(a, b) for a, b in itertools.combinations(qs, 2) if drives(a, b) and drives(b, a)]
    return {r for pair in pairs for r in pair}


def _taught(m, model, node, option):
    """The option of one part, said for its twin: the nets by their place."""
    a, b = m.nodes[model], m.nodes[node]
    if a.kind == "D":
        pins = zip(m.dev_pins(a.ref)[0], m.dev_pins(b.ref)[0], strict=False)
        nets = {p[1]: q[1] for p, q in pins}
    else:
        nets = dict(zip(a.nets, b.nets, strict=False))
    out = dict(option)
    if "left" in out:
        out["left"] = nets.get(out["left"], b.nets[0])
    for k in ("lab", "low"):
        if k in out:
            out[k] = tuple(sorted(nets.get(n, n) for n in out[k]))
    return out


def repeated(m, group, lay, opt):
    """Start states in which every channel is a copy of one of them: over each other in the same
    columns, or side by side."""
    for model in group:
        cols = [lay[x] for x in model.nodes]
        lo, wide = min(cols), max(cols) - min(cols) + 1
        for step in (0, wide):
            at, how = dict(lay), {n: dict(o) for n, o in opt.items()}
            for x in at:
                if step and lay[x] > max(cols):
                    at[x] = lay[x] + step * len(group)
            for i, channel in enumerate(group):
                for x, y in zip(model.nodes, channel.nodes, strict=True):
                    at[y] = lay[x] + i * step + (0.001 * (lay[x] - lo) if step else 0)
                    how[y] = _taught(m, x, y, opt[x])
            yield at, how


def unlike(m, s):
    """The price of channels that are drawn in different ways."""
    out, first = 0.0, {}
    for i, k in enumerate(s.key):
        if k[0] in m.nodes and s.els[i].draw and not s.els[i].row:
            first.setdefault(k[0], s.y[i])
    for group in m.channels:
        for a, b in itertools.pairwise(group):
            if a.hub not in s.at or b.hub not in s.at:
                continue
            row, col = first[b.hub] - first[a.hub], s.at[b.hub] - s.at[a.hub]
            out += 24 * bool(row and col)
            for r in m.conn:  # and all on one side of a header
                if r in s.at:
                    out += 24 * ((s.at[a.hub] > s.at[r]) != (s.at[b.hub] > s.at[r]))
            for x, y in zip(a.nodes, b.nodes, strict=True):
                if x not in s.at or y not in s.at:
                    continue
                p, q = s.opt[x], s.opt[y]
                out += 14 * (s.at[y] - s.at[x] != col)
                out += 14 * (p.get("mir") != q.get("mir")) + 6 * (
                    p.get("pose", "S") != q.get("pose", "S")
                )
                out += min(6, abs(first.get(y, 0) - first.get(x, 0) - row))
    return out


def misfits(m, body):
    """The channels of a finished drawing that do not look like the first: ``[(hub, hub)]``.
    ``body(ref)`` is the drawn box of a part."""

    def shape(channel):
        nodes = [m.nodes[x] for x in channel.nodes]
        refs = [r for nd in nodes for r in (nd.refs if nd.kind == "V" else [nd.ref])]
        boxes = [body(r) for r in refs]
        x0, y0 = boxes[0][:2]
        return [(b[0] - x0, b[1] - y0) for b in boxes]

    found = []
    for group in m.channels:
        a = shape(group[0])
        for channel in group[1:]:
            b = shape(channel)
            if any(abs(p[0] - q[0]) > _WAY or abs(p[1] - q[1]) > _WAY
                   for p, q in zip(a, b, strict=True)):  # fmt: skip
                found.append((group[0].hub, channel.hub))
    return found


_WAY = 12.7  # millimetres a part may stand off its place in the other channel
