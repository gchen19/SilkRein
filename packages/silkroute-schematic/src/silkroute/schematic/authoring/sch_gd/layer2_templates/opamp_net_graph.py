"""#557 — read the parts between op-amp pins as series / parallel chains.

The ``opamp_network`` motif draws one or several op-amps and every two-pin part
around them by a few rules (``opamp_net_layout``). The rules speak of *branches*,
not parts: a feedback branch may be one resistor, a resistor in series with a
diode pair (a Wien bridge's gain arm) or a whole CR ladder (a phase-shift
oscillator). This module reduces the netlist to those branches.

* A **terminal** is a net a branch may end on: an op-amp signal pin's net, a net with
  one two-pin part on it (an input), a net named as an input or an output (a
  twin-T's input feeds both arms, and would read as a joint), a connector's net.
* A part (or chain) from a net to a rail is a **shunt** of that net.
* A net that is no terminal and joins two branches makes them one **series**
  branch; its shunts stay on the joint. Branches between the same two nets, one of
  them no terminal, make one **parallel** branch.

A network that does not reduce to branches between terminals (a bridge, a foreign
IC on a signal net) is not of this shape: :func:`read` answers ``None``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_OUTPUT_NAME = re.compile(r"(?:^|_)[A-Z]{0,2}OUT\d*(?:$|_)", re.IGNORECASE)
_INPUT_NAME = re.compile(r"(?:^|_)[A-Z]{0,2}IN\d*(?:$|_)", re.IGNORECASE)


@dataclass(frozen=True)
class Part:
    """One two-pin part, ``a`` its pad at the branch's near end."""
    ref: str
    a: str
    b: str

    def turned(self) -> Part:
        return Part(self.ref, self.b, self.a)


@dataclass(frozen=True)
class Series:
    """``items[i]`` and ``items[i + 1]`` meet on net ``joints[i]``."""
    items: tuple
    joints: tuple

    def turned(self) -> Series:
        return Series(tuple(i.turned() for i in reversed(self.items)),
                      tuple(reversed(self.joints)))


@dataclass(frozen=True)
class Parallel:
    items: tuple

    def turned(self) -> Parallel:
        return Parallel(tuple(i.turned() for i in self.items))


@dataclass
class Gate:
    ref: str
    pads: dict                      # in+ / in- / out -> pad
    nets: dict                      # in+ / in- / out -> net (None: a rail or open)


@dataclass
class Network:
    gates: list                                     # Gate, in signal order
    branches: list = field(default_factory=list)    # (net a, net b, tree a -> b)
    shunts: dict = field(default_factory=dict)      # net -> [(tree net -> rail, rail)]
    nodes: dict = field(default_factory=dict)       # signal net -> [(ref, pad)]
    terminals: set = field(default_factory=set)
    connectors: dict = field(default_factory=dict)  # net -> (ref, pad)
    grounds: frozenset = frozenset()

    def is_ground(self, rail: str) -> bool:
        return rail in self.grounds

    def refs(self) -> set:
        return {r for m in self.nodes.values() for r, _p in m}


def parts_of(tree) -> list:
    if isinstance(tree, Part):
        return [tree]
    return [p for i in tree.items for p in parts_of(i)]


def _series(x, y, joint: str) -> Series:
    xs, xj = (x.items, x.joints) if isinstance(x, Series) else ((x,), ())
    ys, yj = (y.items, y.joints) if isinstance(y, Series) else ((y,), ())
    return Series((*xs, *ys), (*xj, joint, *yj))


def _parallel(trees) -> Parallel:
    return Parallel(tuple(i for t in trees
                          for i in (t.items if isinstance(t, Parallel) else (t,))))


def is_output(name: str) -> bool:
    return _OUTPUT_NAME.search(name) is not None


def _from(edge, net: str):
    """``(tree away from net, far net)``."""
    a, b, tree = edge
    return (tree, b) if a == net else (tree.turned(), a)


def _reduce(edges: list, rails: set, terminals: set, outs: set) -> list | None:
    """Merge parallel and series edges until nothing merges. A joint keeps the
    shunts it had: they stay in the list as edges from the joint to a rail."""
    joints: set = set()
    while True:
        by_ends: dict = {}
        for e in edges:
            by_ends.setdefault(frozenset(e[:2]), []).append(e)
        twin = next((es for ends, es in by_ends.items() if len(es) > 1
                     and not ends & rails and not ends <= terminals), None)
        if twin:
            a, b, _t = twin[0]
            edges = [e for e in edges if e not in twin]
            edges.append((a, b, _parallel([e[2] if e[0] == a else e[2].turned()
                                           for e in twin])))
            continue
        merged = False
        for net in sorted({n for e in edges for n in e[:2]} - rails - terminals - joints):
            mine = [e for e in edges if net in e[:2]]
            signal = [e for e in mine if not set(e[:2]) & rails]
            if len(signal) == 2:
                pair = signal
                joints.add(net)
            elif len(signal) == 1 and len(mine) == 2:
                # The far end of a chain to a rail (Rg - Cg). Off an op-amp output
                # the same shape is a loaded output (Riso, C2): that net is drawn
                # as one.
                if _from(signal[0], net)[1] in outs:
                    terminals.add(net)
                    merged = True
                    break
                pair = mine
            elif len(signal) == 1:
                terminals.add(net)
                merged = True
                break
            else:
                return None
            (t1, far1), (t2, far2) = (_from(e, net) for e in pair)
            if far1 == far2:
                return None
            edges = [e for e in edges if e not in pair]
            edges.append((far1, far2, _series(t1.turned(), t2, net)))
            merged = True
            break
        if not merged:
            return edges


def _signal_order(gates: list, branches: list) -> list:
    """Gates from the input to the output: a gate follows the one whose output
    feeds it, ignoring what feeds back. Starts at a gate fed from outside."""
    out_of = {g.nets["out"]: g for g in gates}

    def feeds(g) -> set:
        ins = {g.nets["in+"], g.nets["in-"]}
        return {far for a, b, _t in branches for near, far in ((a, b), (b, a)) if near in ins}

    def rank(g) -> tuple:
        srcs = feeds(g)
        return (not any(s not in out_of for s in srcs), g.ref)

    order: list = []
    todo = sorted(gates, key=rank)
    while todo:
        last = order[-1].nets["out"] if order else None
        nxt = next((g for g in todo if last in feeds(g)), todo[0])
        order.append(nxt)
        todo.remove(nxt)
    return order


def _walk(gates: list, nets: dict, two_pin: dict, rails: set, connectors: set) -> tuple | None:
    """``(nets reached, [(net, net, Part)], {net: connector pin}, op-amp nets)`` from the
    op-amp pins through the two-pin parts, or ``None`` when something else is met."""
    gate_refs = {g.ref for g in gates}
    pads_of: dict = {}
    for name, members in nets.items():
        for ref, pad in members:
            pads_of.setdefault(ref, []).append((pad, name))
    start = {n for g in gates for n in g.nets.values() if n is not None and n not in rails}
    seen, stack = set(), sorted(start)
    edges: list = []
    used: set = set()
    net_conn: dict = {}
    while stack:
        net = stack.pop()
        if net in seen:
            continue
        seen.add(net)
        for ref, pad in nets[net]:
            if ref in gate_refs or ref in used:
                continue
            if ref in connectors:
                if net in net_conn:
                    return None
                net_conn[net] = (ref, pad)
                continue
            if ref not in two_pin:
                return None                         # a foreign part: not ours to draw
            used.add(ref)
            (pa, na), (pb, nb) = pads_of[ref]
            if na == nb:
                return None
            edges.append((na, nb, Part(ref, pa, pb)))
            stack += [n for n in (na, nb) if n not in rails and n not in seen]
    return seen, edges, net_conn, start


def read(gates: list, nets: dict, two_pin: dict, rails: set, connectors: set) -> Network | None:
    """The network of ``gates``, or ``None`` when it is not of this shape.

    ``nets``: ``{net: [(ref, pad)]}``; ``two_pin``: refs of the two-pin parts;
    ``rails``: supply and ground nets; ``connectors``: refs of two-pin connectors with
    one pin on a rail, which end a net like a load."""
    got = _walk(gates, nets, two_pin, rails, connectors)
    if got is None:
        return None
    seen, edges, net_conn, start = got
    if not edges and not any(g.nets["out"] == g.nets["in-"] for g in gates):
        return None
    outs = {g.nets["out"] for g in gates}
    degree = {n: sum(1 for e in edges if n in e[:2]) for n in seen}
    terminals = start | set(net_conn) | {n for n in seen if degree[n] <= 1 or is_output(n)
                                             or _INPUT_NAME.search(n)}
    edges = _reduce(edges, rails & {n for e in edges for n in e[:2]}, terminals, outs)
    if edges is None:
        return None
    net = Network(gates=[], nodes={n: list(nets[n]) for n in seen}, terminals=terminals,
                  connectors=net_conn)
    for a, b, tree in edges:
        if a in rails and b in rails:
            return None
        if a in rails or b in rails:
            near, rail = (b, a) if a in rails else (a, b)
            net.shunts.setdefault(near, []).append((_from((a, b, tree), near)[0], rail))
        else:
            net.branches.append((a, b, tree))
    net.gates = _signal_order(gates, net.branches)
    stacked = any(isinstance(p, Parallel) for s in net.shunts.values() for t, _r in s
                  for p in (t.items if isinstance(t, Series) else (t,)))
    return None if stacked else net
