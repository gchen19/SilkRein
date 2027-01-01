"""The nodes of the layered drawing: which parts hang, which lie, and which rails are drawn."""

from __future__ import annotations

import itertools
from collections import defaultdict

from .board_names import name_places
from .buses import named_at_pins, shared_bundles
from .channels import channels
from .elements import Node
from .equal_boxes import spread_alike
from .flow import signal_flow
from .guards import guarded, to_the_clamp
from .ladder import ladders
from .likeness import MOST, figures
from .oscillator_figure import rows_between
from .poses import level, standing, upright
from .rails import groups
from .serves import share
from .shapes import amp_pairs, bridges
from .underside import NEAR, chip_over
from .values import AMPLIFIERS, SERIES_KINDS, value_num

_PREFER = {"L": 0, "R": 1, "LED": 1, "FB": 2, "D": 3, "C": 4}


def build_nodes(m):
    """Give the model its nodes. A string is ``(refs, nets)`` from the higher end to the lower;
    a part in the signal path is ``(ref, net, net)``."""
    _read_sides(m)
    path, strings = _sort_branches(m)
    path, strings = ladders(m, *bridges(m, path, strings))
    _drawn_rails(m, path, strings)
    strings = _pin_strings(m, path, strings)
    path, strings = _dividers(m, path, strings)
    m.serves = share(m.d, m.source, m.reading)
    strings = _bypasses(m, strings)
    m.nodes = {r: Node(r, "D", ref=r) for r in m.dev}
    for refs, nets in strings:
        name = "+".join(refs)
        m.nodes[name] = Node(name, "V", refs=refs, nets=nets)
    m.nodes |= {r: Node(r, "S", ref=r, nets=(a, b)) for r, a, b in path}
    m.nodes |= {r: Node(r, "O", ref=r, osc=o, nets=o.nets) for r, o in m.osc.items()}
    m.S = path
    _spread(m)
    signal_flow(m, strings)
    _twins(m)
    m.pairs = amp_pairs(m)
    m.guards = guarded(m, [n for n in m.nodes_of if m.c(n) == "S"])
    m.clamped = to_the_clamp(m)
    m.at_pins = named_at_pins(m)
    m.buses = {"=" + ns[0]: ns for ns in shared_bundles(m)}
    m.busof = {n: b for b, ns in m.buses.items() for n in ns}
    m.name_at = name_places(m)
    for b, ns in m.buses.items():
        m.cls[b] = "S"
        m.nodes_of[b] = [q for n in ns for q in m.nodes_of[n]]
        for t in (m.drv, m.use):
            t[b] = set().union(*(t[n] for n in ns))


def _read_sides(m):
    """``m.lr`` and ``m.ud``: ``{net: [(ref, side, pin type)]}`` of the pins on the left and
    right, and on the top and bottom; ``m.conv``: the chips that give a supply."""
    m.lr, m.ud, m.mirror = defaultdict(list), defaultdict(list), {}
    for r in m.dev:
        m.mirror[r] = upright(m, r) if m.is_q(r) else standing(m, r)
        for _p, n, t, _at, o in m.dev_pins(r, m.mirror[r])[0]:
            if n:
                if o[1]:
                    m.ud[n].append((r, "U" if o[1] < 0 else "D", t))
                else:
                    m.lr[n].append((r, "R" if o[0] > 0 else "L", t))
    m.conv = {
        r
        for r in m.dev
        if r not in m.conn
        and any(
            t == "power_out"
            or m.reading.gives(r, p)
            or (r in m.strip and m.c(n) == "P" and o == (1, 0))
            for p, n, t, _a, o in m.dev_pins(r)[0]
        )
    }


# --- what lies and what hangs
def _sort_branches(m):
    path, strings = [], []
    for branch in m.branches:
        refs, nets = branch
        if level(m, nets[0]) < level(m, nets[-1]):
            refs, nets = refs[::-1], nets[::-1]
        if m.c(nets[0]) == m.c(nets[-1]) == "S" and _lamps(m, refs):
            strings.append(_lamps_down(m, refs, nets))
        elif _lies(m, refs, nets[0], nets[-1]):
            path += [(r, nets[i], nets[i + 1]) for i, r in enumerate(refs)]
        else:
            strings.append((refs, nets))
    return path, strings


def _lamps(m, refs):
    """A string of lamps stands."""
    kinds = {m.kind[r] for r in refs}
    return len(refs) > 2 and "LED" in kinds and kinds <= {"LED", "R"}


def _lamps_down(m, refs, nets):
    """The string with the anodes up."""
    i = next(i for i, r in enumerate(refs) if m.kind[r] == "LED")
    pins = m.d.pins(refs[i])
    anode = next((m.p2[refs[i]].nets[k] for k, q in enumerate(pins) if q.name == "A"), None)
    return (refs[::-1], nets[::-1]) if anode == nets[i + 1] else (refs, nets)


def _lies(m, refs, a, b):
    """Does the branch lie in the signal or power path?"""
    kinds = {m.kind[r] for r in refs}
    ends = m.c(a) + m.c(b)
    if ends == "PP":
        return kinds != {"C"} and b not in m.neg
    return ends == "SS" or (
        ends == "PS" and bool(kinds & SERIES_KINDS) and bool(m.lr[b]) and not m.ud[b]
    )


# --- rails that are drawn as a wire
def _drawn_rails(m, path, strings):
    """``m.lane``: supplies that run as a level wire; ``m.lane_dev``: the parts whose pins meet
    that wire."""
    series = defaultdict(int)
    for _r, a, b in path:
        series[a] += 1
        series[b] += 1
    m.lane, m.lane_dev = set(), defaultdict(set)
    for n in [n for n, c in m.cls.items() if c == "P" and not m.reading.bare & {*m.nodes_of[n]}]:
        chips = {r for r, _s, t in m.lr[n] if t != "input" and r not in m.conn}
        plugs = {r for r, *_ in m.lr[n] if r in m.conn}
        if len(chips) > 2 and not chips <= m.conv:
            many = max(sorted(chips), key=lambda r, n=n: sum(1 for q in m.lr[n] if q[0] == r))
            chips = (chips & m.conv) or {many}
        shunt = any(
            (nets[0] == n and m.c(nets[-1]) == "G") or (n in m.neg and nets[-1] == n)
            for _refs, nets in strings
        )
        on_top = any(r not in m.conn and not m.is_q(r) for r, *_ in m.ud[n])
        joined = (chips or series[n]) and len(chips) + series[n] + shunt + len(plugs) >= 2
        if joined or (plugs and shunt and not on_top):
            m.lane.add(n)
            m.lane_dev[n] = chips | plugs


# --- strings on the top and bottom pins of a transistor or a three-pin passive
def _pin_strings(m, path, strings):
    """``m.stack``: ``{ref: {pin: (refs, nets)}}``, each string listed from the pin outwards.
    Returns the strings that are left; a part taken from ``path`` is removed there. The pins of one
    net on one side, the drain pads of a transistor, have one string between them: they are drawn
    as one point."""
    m.stack = defaultdict(dict)
    left = list(strings)
    for r in m.dev:
        pot = m.kind[r] == "R" and not m.is_q(r) and r not in m.conn and r not in m.strip
        if not (m.is_q(r) or pot or r in m.strip):
            continue
        hung = set()
        for p, n, _t, _at, o in m.dev_pins(r, m.mirror[r])[0]:
            if o[1] == 0 or n is None or m.c(n) != "S" or (n, o) in hung:
                continue
            if r in m.strip and len(m.nodes_of[n]) != 2:
                continue  # several parts on a pin of a box: they stand on its wire
            fits = [s for s in left if n in (s[1][0], s[1][-1]) and _goes_on(m, s[1], n, o)]
            if fits:
                best = min(fits, key=lambda s: (min(_PREFER.get(m.kind[q], 5) for q in s[0]), s[0]))
                left.remove(best)
                refs, nets = best
                m.stack[r][p] = best if nets[0] == n else (refs[::-1], nets[::-1])
            elif pot and len(m.nodes_of[n]) == 2:
                lying = next((s for s in path if n in s[1:]), None)
                if lying:
                    path.remove(lying)
                    m.stack[r][p] = ([lying[0]], [n, m.other(lying[0], n)])
            if p in m.stack.get(r, ()):
                hung.add((n, o))
    return left


def _goes_on(m, nets, n, out):
    """Does the string lead from the pin up to a supply, or down to a ground?"""
    far = nets[-1] if nets[0] == n else nets[0]
    if out[1] < 0:
        return m.c(far) == "P"
    return m.c(far) == "G" or far in m.neg


# --- dividers
def _dividers(m, path, strings):
    """Resistors that share a tap nothing drives become one string."""
    driven = {n for n in m.cls if m.types[n] & {"output", "open_collector", "power_out"}}
    driven |= {n for r in m.dev if m.is_q(r) for _p, n, _t, _a, o in m.dev_pins(r)[0] if o[1]}

    def ohmic(refs):
        return all(m.kind[q] == "R" for q in refs)

    ups = [s for s in strings if m.c(s[1][0]) == "P" and m.c(s[1][-1]) == "S" and ohmic(s[0])]
    merged, left = [], list(strings)
    for u in ups:
        way = _ladder(m, u, left, path, driven, ohmic)
        if not way:
            continue
        used = {r for refs, _nets in way for r in refs}
        left = [s for s in left if s not in way]
        path = [t for t in path if t[0] not in used]
        refs = [r for s in way for r in s[0]]
        merged.append((refs, way[0][1] + [n for s in way[1:] for n in s[1][1:]]))
    for r in sorted(m.upright):
        _reference_divider(m, r, path, left, merged)
    return path, merged + left


def _reference_divider(m, ref, path, strings, merged):
    """The divider that sets a shunt reference stands in one column: cathode, reference, anode."""
    at = {m.reading.role(ref, p): n for p, n, *_ in m.dev_pins(ref)[0]}
    top, tap = at.get("cathode"), at.get("reference")
    if not top or not tap:
        return
    upper = [t for t in path if m.kind[t[0]] == "R" and set(t[1:]) == {top, tap}]
    lower = [s for s in strings if s[1][0] == tap and m.c(s[1][-1]) == "G"]
    lower = [s for s in lower if all(m.kind[q] == "R" for q in s[0])]
    if len(upper) == 1 and lower:
        path.remove(upper[0])
        strings.remove(lower[0])
        merged.append(([upper[0][0], *lower[0][0]], [top, *lower[0][1]]))


def _ladder(m, first, strings, path, driven, ohmic):
    """Shortest resistor way from a supply over taps to ground that starts with ``first``."""
    todo = [[first]]
    while todo:
        way = todo.pop(0)
        n = way[-1][1][-1]
        if n in driven or len(way) > 6:
            continue
        down = [s for s in strings if s[1][0] == n and (m.c(s[1][-1]) == "G" or s[1][-1] in m.neg)]
        down.sort(key=lambda s: (not ohmic(s[0]), s[0]))
        if down and ohmic(down[0][0]):
            return [*way, down[0]]
        for r, a, b in path:
            if m.kind[r] == "R" and n in (a, b) and all(r not in s[0] for s in way):
                far = b if a == n else a
                if far not in driven and m.c(far) == "S":
                    todo.append([*way, ([r], [n, far])])
    return None


# --- bypass capacitors
def _bypasses(m, strings):
    """Capacitors between two rails go to the drawn wire of their rail, else over the supply pin
    they serve (``m.topbank``), else beside it (``m.pincap``, an amplifier), else beside their
    connector (``m.beside``), else, one or two, near the pin on the underside of their chip
    (``m.under``), else into the rail bank (``m.bank``).
    Returns the strings that stay in the drawing as such."""
    m.bank, m.topbank, m.beside, m.pincap = [], defaultdict(list), {}, {}
    m.under = {}  # capacitor -> (chip, rail)

    def cap(refs):
        return len(refs) == 1 and m.kind[refs[0]] == "C"

    m.byname = set()  # capacitors that take a drawn rail by its symbol, beside their chip
    keep, turn, total = [], defaultdict(int), defaultdict(int)
    for refs, nets in strings:
        total[nets[0]] += cap(refs) and m.c(nets[-1]) == "G"
    for refs, nets in strings:
        a, b = nets[0], nets[-1]
        ends = {a, b}
        signal = "S" in {m.c(a), m.c(b)} or len(set(map(m.c, nets))) > 2
        if not signal and a in m.lane and cap(refs) and m.c(b) == "G":
            if not _away_from_rail(m, refs[0], a, strings):
                keep.append((refs, nets))
            continue
        if not signal and b in m.lane and cap(refs) and m.c(a) == "G" \
                and _at_its_pin(m, refs[0], b, "D", strings):  # fmt: skip
            continue
        if signal or ends & m.lane or not cap(refs):
            keep.append((refs, nets))
            continue
        down = m.c(b) == "G"
        own = [r for r, way, _t in m.ud[a] if way == "U" and r not in m.conn]
        own = [r for r in own if not m.is_amp(r) and not m.is_q(r)]
        own = list(dict.fromkeys(own))
        who = m.serves.get(refs[0])
        if who in m.conn and down:  # it belongs to the connector and stands beside it
            m.beside[refs[0]] = who
            keep.append((refs, nets))
            continue
        rail = a if down else b if m.c(a) == "G" else None
        amps = [r for r, *_ in m.ud[rail] if m.is_amp(r) and (r, rail) not in m.pincap]
        if amps and not (own and down):  # one lies at each supply pin of an amplifier
            m.pincap[who if who in amps else amps[0], rail] = refs[0]
        elif own and down:
            share = min(turn[a] * len(own) // total[a], len(own) - 1)
            at = _over(m, a, who if who in own else own[share], own)
            m.topbank[at, a].append(refs[0])
            turn[a] += who not in own
        elif down and total[a] <= NEAR and (chip := chip_over(m, a)):
            m.under[refs[0]] = (chip, a)
        else:
            m.bank.append((refs[0], a, b))
    return keep


def _over(m, rail, chosen, own):
    """``chosen`` when its pin on the rail is on top, where a capacitor can stand; else the part
    of ``own`` with such a pin and the fewest capacitors."""
    top = [r for r in own if any(n == rail and o[1] < 0 for _p, n, _t, _a, o in
                                 m.dev_pins(r, m.mirror[r])[0])]  # fmt: skip
    if chosen in top or not top:
        return chosen
    return min(top, key=lambda r: len(m.topbank.get((r, rail), ())))


def _away_from_rail(m, ref, rail, strings):
    """Put the capacitor of a chip that takes a drawn rail by its symbol at that chip: over its
    supply pin, or beside it. True when it left the rail for good."""
    who = m.serves.get(ref)
    if who is None or who in m.conn or who in m.lane_dev[rail]:
        return False
    if _at_its_pin(m, ref, rail, "U", strings):
        return True
    if not m.is_amp(who) and any((r, way) == (who, "U") for r, way, _t in m.ud[rail]):
        m.topbank[who, rail].append(ref)
        return True
    m.beside[ref] = who
    m.byname.add(ref)
    return False


def _at_its_pin(m, ref, rail, way, strings):
    """Lay the capacitor of an amplifier that takes a drawn rail by its symbol at its supply pin, as
    on a sheet without drawn rails (#1217): the smallest one it has there, of equal ones the first.
    True when this is the one."""
    who = m.serves.get(ref)
    if who is None or m.kind[who] not in AMPLIFIERS or who in m.lane_dev[rail] \
            or not any((r, w) == (who, way) for r, w, _t in m.ud[rail]):  # fmt: skip
        return False
    own = [refs[0] for refs, nets in strings
           if len(refs) == 1 and m.kind[refs[0]] == "C" and m.serves.get(refs[0]) == who
           and rail in nets and {m.c(n) for n in nets if n != rail} == {"G"}]  # fmt: skip
    if ref != min(own, key=lambda c: value_num(m.p2[c].value)):
        return False
    m.pincap[who, rail] = ref
    return True


# --- repeated blocks
def _alike(m, numbers, most=4):
    """Nodes that play the same part in a repeated block, found by refining the colours of the
    netlist. With ``numbers`` a chip and a connector tell their pins apart (the gates of a
    package by the places of the pins); without, two signals from one header count as alike."""
    two = set(m.two)
    blind = two if numbers else {r for r in m.d.parts if not m.is_q(r)}
    rail = {n: n for n, c in m.cls.items() if c in "PG"}
    col = {r: m.kind[r] if r in two else m.d.parts[r].symbol for r in m.d.parts}
    col |= {n: rail.get(n, "S") for n in m.cls}
    pads = defaultdict(list)
    for (r, p), n in m.d.net_of.items():
        pads[r].append((p, n))
    for _ in range(4):
        known = {}  # neighbourhood -> colour

        def paint(old, seen, known=known):
            return known.setdefault((old, tuple(sorted(seen))), f"#{len(known)}")

        new = {}
        for n, nn in m.nodes_of.items():
            turned = {
                (r, p): "" if r in blind and m.kind[r] not in ("D", "LED") else m.d.slot(r, p)
                for r, p in nn
            }
            new[n] = paint(col[n], [f"{col[r]} {turned[r, p]}" for r, p in nn])
        for r in m.d.parts:
            mine = [("" if r in blind else m.d.slot(r, p), n) for p, n in pads[r]]
            new[r] = paint(col[r], [f"{p} {col[n]}" for p, n in mine])
        col = new | rail
    by = defaultdict(list)
    for n, v in m.nodes.items():
        refs = v.refs if v.kind == "V" else [v.ref] if v.kind in "SD" else []
        if refs:
            by[v.kind, tuple(sorted(col[r] for r in refs))].append(n)
    return [v for v in by.values() if 2 <= len(v) <= most]


def _twins(m):
    """``m.twins``, ``m.channels``, ``m.figures``: what is there more than once.
    ``m.section``: the block each node belongs to when the spec names blocks."""
    m.twins, m.channels = _alike(m, True), channels(m, _alike(m, False))
    m.figures = figures(m, _alike(m, False, MOST))
    sec = groups(m.source)
    m.section = {
        n: sec.get(v.refs[0] if v.kind == "V" else v.ref)
        for n, v in m.nodes.items()
        if v.kind != "T"
    }
    m.sections = defaultdict(list)
    for r, g in sec.items():
        if g:
            m.sections[g].append(r)


def _spread(m):
    """Boxes: leave room between two pin rows for the part that stands or lies between them."""
    ladders = [v.nets for v in m.nodes.values() if v.kind == "V" and len(v.nets) > 2]
    near = defaultdict(set)
    for _r, a, b in m.S:
        near[a].add(b)
        near[b].add(a)
    crystal = {frozenset((a, b)) for r, a, b in m.S if m.kind[r] == "Y"}
    for r, pl in m.plan.items():
        gaps = {}
        for s in "LR":
            for i, ((_p, a), (_q, b)) in enumerate(itertools.pairwise(pl.side[s]), 1):
                if a == b or a is None or b is None:
                    continue
                if any(b in v[1:] and v[v.index(b) - 1] in {a, *near[a]} for v in ladders):
                    gaps[s, i] = 4
                elif b in near[a]:
                    gaps[s, i] = 4 if {a, b} in crystal else 2
                for o in m.osc.values():
                    if o.chip == r and {a, b} == set(o.pins):
                        gaps[s, i] = rows_between(m, o, s) - 2
        m.plan[r] = pl.spaced(gaps)
    spread_alike(m)
