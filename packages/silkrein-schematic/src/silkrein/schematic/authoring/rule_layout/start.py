"""Where the search starts: every part to the right of what drives it."""

from __future__ import annotations

import itertools
from collections import defaultdict

from .oscillator_figure import start
from .values import value_num


def initial(sv):
    """``({node: column}, {node: options})``."""
    m, opt = sv.m, {}
    for n in sv.names:
        kind = m.nodes[n].kind
        opt[n] = {"left": m.left[n], "cap": "A"} if kind == "S" else {}
        if kind == "O":
            opt[n] = start(m, m.nodes[n].osc)
        if kind == "D":
            opt[n] = {"mir": m.mirror.get(n)}
            if n in m.strip:
                opt[n]["plan"] = m.plan[n]
    after = defaultdict(set)
    for net in sorted({k for n in sv.names for k in sv.node_nets(n)}):
        for a, b in itertools.pairwise(_along(sv, net)):
            for x, y in itertools.product(a, b):
                if x != y:
                    after[x].add(y)
    _open_cycles(sv, after)
    return _columns(sv, after), opt


def _along(sv, net):
    """What stands on a net from left to right, in groups: drivers, hanging parts, readers."""
    m, inside = sv.m, set(sv.names)
    src = sorted(r for r in m.drv[net] if r in inside)
    dst = sorted(r for r in m.use[net] if r in inside)
    for r, a, b in m.S:
        if r in inside and r not in m.fb and net in (m.busof.get(a, a), m.busof.get(b, b)):
            left = m.busof.get(m.left[r], m.left[r]) == net
            (dst if left else src).append(r)
    hung = [v for v in sv.names if m.nodes[v].kind == "V" and net in m.nodes[v].nets]
    hung.sort(key=lambda v: _hang_rank(m, v), reverse=not src)
    ends = [t for t in sv.names if m.nodes[t].kind == "T" and m.nodes[t].net == net]
    clocks = [v for v in sv.names if m.nodes[v].kind == "O" and net in m.nodes[v].nets]
    mid = [[v] for v in hung + clocks if v not in sv.around]
    row = [src, *mid, dst, ends] if src else [ends, *mid, dst]
    return [group for group in row if group]


def _hang_rank(m, v):
    """A tapped string first, then the single parts, the small ones before the big ones."""
    nd = m.nodes[v]
    single = len(nd.refs) == 1
    tapped = any(m.use.get(k) or m.drv.get(k) for k in nd.nets[1:-1])
    return (0 if tapped else 1 if single else 2, value_num(m.d.parts[nd.refs[0]].value), v)


def _open_cycles(sv, after):
    """Drop the edges that close a cycle, seen from the inputs."""
    m, state, back = sv.m, {}, []
    behind = {n for later in after.values() for n in later}

    def visit(n):
        state[n] = 1
        for k in sorted(after[n]):
            if state.get(k) == 1:
                back.append((n, k))
            elif k not in state:
                visit(k)
        state[n] = 2

    for n in sorted(sv.names, key=lambda n: (n in behind, n not in m.conn, m.nodes[n].kind != "D")):
        if n not in state:
            visit(n)
    for a, b in back:
        after[a].discard(b)


def _columns(sv, after):
    m, lay = sv.m, dict.fromkeys(sv.names, 0)
    for _ in sv.names:
        for n in sv.names:
            for k in after[n]:
                lay[k] = max(lay[k], lay[n] + 1)
    behind = {n for later in after.values() for n in later}
    for _ in sv.names:  # sources sit right before what they feed
        for n in sv.names:
            if n not in behind and after[n]:
                lay[n] = min(lay[k] for k in after[n]) - 1
    for r, (_a, _b, dev) in m.fb.items():
        if r in lay and dev in lay:
            lay[r] = lay[dev]
    for r in sv.around:
        lay[r] = lay[m.nodes[r].osc.chip]
    base = min(lay.values())
    return {n: float(v - base) for n, v in lay.items()}
