"""From columns and options to coordinates: the order in each column, the rows, and the tracks of
the wires between two columns."""

from __future__ import annotations

import itertools
import math
from collections import Counter, defaultdict

import numpy as np

from .builder import Builder
from .clock import check
from .cost import price
from .elements import CLR, LANE, Element
from .model import Model
from .oscillator_figure import held, ways

NEG = -1e6


class Solution:
    """One arrangement: elements, columns, rows, tracks and cost. Filled in by :class:`Solver`."""


class Solver:
    """Places one connected set of nodes. State = {node: layer (float)}, {node: options},
    {(layer order hints)}."""

    def __init__(self, m: Model, b: Builder, names, wide=0):
        self.m, self.b, self.names, self.wide = m, b, list(names), wide
        self.lenient = False  # whether a name that KiCad made up is cheap: only on the way
        self.outward = True  # whether an output's name has to stand behind its driver: not at first
        self.apart = False  # whether tracks move until no two wires are on one row: to keep a sheet
        self.afresh()
        self.power = defaultdict(set)  # net -> inductor / fuse / bead that meets a device pin on it
        for r, a, c in m.S:
            if m.kind[r] in ("L", "F", "FB") and r in self.names:
                for n in (a, c):
                    if any(q in m.dev for q, _ in m.nodes_of[n]):
                        self.power[n].add(r)
        self.upright = (
            set()
        )  # a crystal between two neighbour pins of one chip stands between their wires
        for r, a, c in m.S:
            if m.kind[r] == "Y" and {q for q, _s, _t in m.lr[a] if q in m.dev} & {
                q for q, _s, _t in m.lr[c] if q in m.dev
            }:
                self.upright.add(r)
        self.serve = self._serve()
        # crystals between two pins on opposite sides of a chip: under it, not beside it
        clocks = [n for n in self.names if m.nodes[n].kind == "O"]
        self.around = {n for n in clocks if ways(m, m.nodes[n].osc)[0] == "F"}
        # nets that are never taken by name: taps of a string and the nets of a feedback part
        self.tapped = {k for v in m.nodes.values() if v.kind == "V" for k in v.nets[1:-1]}
        self.tapped |= {k for f in m.fb.values() for k in f[:2]}
        base = {
            r: {n for _p, n, _t, _a, o in m.dev_pins(r)[0] if o[1] == 0} for r in m.dev if m.is_q(r)
        }
        near = {
            r: {
                k
                for n in m.nodes_of
                if any(q == r for q, _p in m.nodes_of[n]) and m.c(n) == "S"
                for q, _p in m.nodes_of[n]
                if q in m.two
                for k in m.p2[q].nets
            }
            for r in base
        }
        self.facing = {
            a
            for v in m.twins
            for a in v
            for b in v
            if a != b
            and a in base
            and b in base  # each drives the other:
            and base[a] & near[b]
            and base[b] & near[a]
        }  # they may face each other

    def afresh(self):
        """Forget the last search."""
        self.evals = 0
        self.wishes = []  # what the last steps of the search ask of the drawing besides its price
        self.fronts = False  # whether a wire that goes round its own header costs extra
        self.backs = False  # and whether a header that faces away from its circuit does
        # and while they do: so many crossings are free, and these (node, net) may have a name
        self.most, self.labs = 0, set()

    def _serve(self):
        """[(node, node, cost per grid unit between their columns)]: the parts a pin needs close
        by, nearest its pin."""
        m, out = self.m, []
        for n in self.names:
            nd = m.nodes[n]
            if nd.kind == "S" and n in self.upright:
                devs = {
                    q for k in nd.nets for q, _s, _t in m.lr[k] if q in m.dev and q not in m.conn
                }
                out += [(n, q, 0.5) for q in sorted(devs) if q in self.names]
                out += [
                    (v, n, 0.4)
                    for v in self.names
                    if m.nodes[v].kind == "V"
                    and m.nodes[v].nets[0] in nd.nets
                    and len(m.nodes[v].refs) == 1
                ]
            elif nd.kind == "O" and nd.osc.chip in self.names:
                out.append((n, nd.osc.chip, 0.5))
            elif m.beside.get(n) in self.names:
                out.append((n, m.beside[n], 0.5))
            elif nd.kind == "V" and len(nd.refs) == 1 and m.serves.get(n) in self.names:
                out.append((n, m.serves[n], 0.2))
            elif (
                nd.kind == "V"
                and len(nd.refs) == 1
                and m.kind[nd.refs[0]] == "C"
                and m.c(nd.nets[0]) == "S"
                and m.c(nd.nets[1]) == "G"
            ):
                if not any(nd.nets[0] in m.nodes[r].nets for r in self.upright):
                    devs = {
                        q
                        for q, *_ in m.lr[nd.nets[0]] + m.ud[nd.nets[0]]
                        if q in m.dev and q not in m.conn and q not in m.conv and not m.is_q(q)
                    }
                    out += (
                        [(n, q, 0.2) for q in sorted(devs) if q in self.names]
                        if len(devs) == 1
                        else []
                    )
        return out

    def loop(self, n):
        """A part that closes the loop round an amplifier: it lies in the loop, over or under
        the amplifier."""
        return n in self.m.fb and self.m.fb[n][2] in self.names and self.m.is_amp(self.m.fb[n][2])

    def node_nets(self, n):
        """The nets a node meets with a wire or a name."""
        got = self.__dict__.setdefault("_nn", {}).get(n)
        if got is None:
            got = self._nn[n] = frozenset(self._node_nets(n))
        return got

    def _node_nets(self, n):
        nd = self.m.nodes[n]
        if nd.kind == "D":
            out = []
            pins = self.m.dev_pins(nd.ref)[0]
            for p, k, *_ in pins:
                if (
                    k
                    and self.b.end(k) == "port"
                    and not (self.m.c(k) == "P" and nd.ref not in self.m.lane_dev[k])
                ):
                    out.append(self.m.busof.get(k, k))
                st = self.m.stack.get(nd.ref, {}).get(p)
                if st:
                    out += [x for x in st[1] if self.b.end(x) == "port"]
            return set(out)
        if nd.kind == "T":
            return {nd.net}
        return {self.m.busof.get(k, k) for k in nd.nets if k and self.b.end(k) == "port"}

    # --- evaluation
    def state(self, layf, opt, hint):
        """What `solve` depends on, as a dictionary key."""
        rank = {v: i for i, v in enumerate(sorted(set(layf.values())))}
        return (
            tuple(rank[layf[n]] for n in self.names),
            tuple(self._option_key(opt[n]) for n in self.names),
            None if hint is None else tuple(tuple(v) for _j, v in sorted(hint.items())),
        )

    def _option_key(self, o):
        k = self.__dict__.setdefault("_okeys", {}).get(id(o))
        if k is None:
            k = tuple(
                sorted(
                    (a, b.key() if a == "plan" else b)
                    for a, b in o.items()
                    if b not in (None, False)
                )
            )
            self._okeys[id(o)] = k
            self.__dict__.setdefault("_held", []).append(
                o
            )  # an id is only good while its owner lives
        return k

    def solve(self, layf, opt, hint=None):
        """Rows, tracks and cost for one state. ``layf`` gives every node its column as any
        number, ``hint`` an explicit order: ``{column: [element keys]}``."""
        check()
        self.evals += 1
        s = Solution()
        columns = {v: i for i, v in enumerate(sorted(set(layf.values())))}
        s.at, s.L = {n: columns[v] for n, v in layf.items()}, len(columns)
        s.opt, s.layf = opt, layf
        lone = self._elements(s, opt)
        self._channels(s, opt)
        layers = [[] for _ in range(s.L)]
        for i, j in enumerate(s.layer_of):
            layers[j].append(i)
        s.order = self._order(s, layers, hint)
        _Rows(self, s).settle()
        price(self, s, opt)
        s.cost += 1000 * lone
        return s

    def _elements(self, s, opt):
        """The flat element list of the state. Returns how many named nets show no name."""
        glyph = self._lane_glyphs(s.at)
        named, lone = self._names(s.at, opt)
        s.els, s.links, s.key, s.layer_of = [], [], [], []
        for n in self.names:
            o = dict(opt[n])
            if n in glyph:
                o["glyph"] = True
            if n in named:
                o["name"] = named[n]
            bd = self.b.build(self.m.nodes[n], o)
            i0 = len(s.els)
            s.els += bd.el
            s.key += [(n, j) for j in range(len(bd.el))]
            s.layer_of += [s.at[n]] * len(bd.el)
            s.links += [(a + i0, c + i0, *r) for a, c, *r in bd.links]
        return lone

    def _channels(self, s, opt):
        """Which net runs in which channel (channel ``c`` lies between column ``c - 1`` and
        column ``c``), and the level wires inside the columns."""
        ports = defaultdict(list)
        for i, e in enumerate(s.els):
            for n, side, dx, dy in e.ports:
                ports[n].append((i, side, dx, dy))
        s.chan = defaultdict(dict)  # channel -> net -> ([(element, dy)] on its left, on its right)
        s.horiz = []  # (element, dy, dx, sides) of the level wires inside a column
        for n in sorted(ports):
            pp = ports[n]
            if len(pp) < 2:
                s.horiz += [(i, dy, dx, "") for i, _side, dx, dy in pp]
                continue
            lo, hi, wrap = self._reach(s, pp, opt)
            by_layer = defaultdict(list)
            for q in pp:
                by_layer[s.layer_of[q[0]]].append(q)
            for j in range(lo, hi):  # column j lies between channels j and j + 1
                if not any(q[1] == "LR" for q in by_layer[j]):
                    by_layer[j].append((self._passing(s, n, j), "LR", None, 0))
            for j, qs in by_layer.items():
                self._join(s, n, j, qs, (lo, hi, wrap))

    def _reach(self, s, pp, opt):
        """``(first, last channel of a net, side)``. The side says where two feet of one part on
        one net are joined, when its option asks for that."""
        channels = {"L": (0,), "R": (1,), "LR": (0, 1)}
        lo, hi = self._range(
            [tuple(s.layer_of[i] + k for k in channels[side]) for i, side, _dx, _dy in pp]
        )
        wrap = None
        feet = Counter(s.layer_of[i] for i, side, _dx, _dy in pp if side == "LR")
        for i, side, _dx, _dy in pp:
            w, j = opt.get(s.key[i][0], {}).get("wrap"), s.layer_of[i]
            if w and side == "LR" and feet[j] > 1:
                wrap, lo, hi = w, min(lo, j), max(hi, j + 1)
        return lo, hi, wrap

    @staticmethod
    def _passing(s, n, j):
        """A wire that only passes through column ``j``."""
        s.els.append(Element(0, 0, 0, 0, [(n, "LR", 0, 0)], None, row=True, net=n, dummy=True))
        s.key.append(("|" + n, j))
        s.layer_of.append(j)
        return len(s.els) - 1

    @staticmethod
    def _join(s, n, j, qs, span):
        """The ports of one net in column ``j`` meet the channels beside it."""
        lo, hi, wrap = span
        passed = False
        for i, side, dx, dy in qs:
            left, right = side == "L", side == "R"
            if side == "LR":
                left, right = lo <= j <= hi, lo <= j + 1 <= hi
                if left and right and passed:
                    left, right = wrap == "L", wrap != "L"
                passed = passed or (left and right)
            if left:
                s.chan[j].setdefault(n, ([], []))[1].append((i, dy))
            if right:
                s.chan[j + 1].setdefault(n, ([], []))[0].append((i, dy))
            if dx is None:
                s.horiz.append((i, dy, None, "LR"))
            else:
                s.horiz += [(i, dy, dx, "L")] * left + [(i, dy, dx, "R")] * right

    def _lane_glyphs(self, at):
        """The outermost hanging part of a drawn rail carries the rail's name."""
        out = set()
        m = self.m
        for n in sorted(m.lane):
            vs = [
                v
                for v in self.names
                if m.nodes[v].kind == "V"
                and m.nodes[v].nets[0] == n
                and not self.b.pullup(m.nodes[v])
            ]
            if vs:
                right = (bool(m.drv[n]) and not (m.drv[n] <= set(m.conn))) or not m.use[n]
                out.add((max if right else min)(vs, key=lambda v: (at[v], v)))
        return out

    def _names(self, at, opt):
        """Nets some device takes by label, and those that are cut in two: the wired rest shows
        the name once, on its outermost hanging part."""
        m, out, lone = self.m, {}, 0
        for n in sorted({*m.kept, *(n for r in self.names for n in opt[r].get("lab", ()))}):
            rest = [
                r for r in self.names if n in self.node_nets(r) and n not in opt[r].get("lab", ())
            ]
            vs = [
                v
                for v in self.names
                if m.nodes[v].kind == "V" and n in (m.nodes[v].nets[0], m.nodes[v].nets[-1])
            ]
            ts = [t for t in self.names if m.nodes[t].kind == "T" and m.nodes[t].net == n]
            if vs:
                c = sum(at[r] for r in rest) / len(rest) if rest else 0
                v = max(vs, key=lambda v: (abs(at[v] - c), v))
                out.setdefault(v, n)
                lone += out[v] != n
            elif len(rest) == 1 and m.nodes[rest[0]].kind == "S" and rest[0] not in out:
                out[rest[0]] = n
            elif rest and not ts and n not in m.kept:
                lone += 1
        return out, lone

    @staticmethod
    def _range(allow):
        need = [a[0] for a in allow if len(a) == 1]
        if need:
            lo, hi = min(need), max(need)
        else:
            lo = hi = (
                max(min(a) for a in allow)
                if all(max(min(a) for a in allow) in b for b in allow)
                else None
            )
            if lo is None:
                lo, hi = min(max(a) for a in allow), max(min(a) for a in allow)
                lo, hi = min(lo, hi), max(lo, hi)
        for a in allow:
            if not any(lo <= c <= hi for c in a):
                if a[-1] < lo:
                    lo = a[-1]
                else:
                    hi = a[0]
        return lo, hi

    # --- order inside the columns
    def _order(self, s, layers, hint):
        """The elements of every column from top to bottom: as the hint says, or each near the
        rows of what it is wired to."""
        if hint is not None:
            pos = [{k: i for i, k in enumerate(hint.get(j, []))} for j in range(len(layers))]
            if all(s.key[i] in pos[j] for j, ly in enumerate(layers) for i in ly):
                return [
                    sorted(ly, key=lambda i, p=pos[j]: p[s.key[i]]) for j, ly in enumerate(layers)
                ]
        near = defaultdict(list)  # element -> [(own dy, other element, other dy)]
        for nets in s.chan.values():
            for lt, rt in nets.values():
                for i, dy in lt:
                    near[i] += [(dy, k, dk) for k, dk in rt]
                for i, dy in rt:
                    near[i] += [(dy, k, dk) for k, dk in lt]
        els, y = s.els, {}
        size = [
            max((len(els[i].ports) * 10 + els[i].up + els[i].dn for i in ly), default=0)
            for ly in layers
        ]
        big, last = size.index(max(size)), len(layers)
        out = [None] * last
        away = [big, *range(big - 1, -1, -1), *range(big + 1, last)]
        for j in [*away, *range(last - 1, -1, -1), *range(last)]:
            out[j] = _column(s, layers[j], near, y)
        return out


def _column(s, column, near, y):
    """One column in the order its nodes wish for; ``y`` holds the rows found so far."""
    els, key = s.els, s.key
    unit = {i: key[i] if els[i].dummy else key[i][0] for i in column}
    units, off = defaultdict(list), {}  # node or passing wire -> its elements in order
    for i in column:
        units[unit[i]].append(i)
    for il in units.values():
        il.sort(key=lambda i: key[i][1])
        yy = 0.0
        for a, i in enumerate(il):
            yy += els[il[a - 1]].dn + els[i].up + 0.5 if a else 0
            off[i] = yy
        body = [i for i in il if not els[i].row]
        mid = off[il[-1]] / 2 if len(il) > 1 else 0
        ref = off[max(body, key=lambda i: els[i].up + els[i].dn)] if body else mid
        for i in il:
            off[i] -= ref
    wish = {}
    for u, il in units.items():
        v = [y[k] + dk - dy - off[i] for i in il for dy, k, dk in near[i] if k in y]
        wish[u] = sum(v) / len(v) if v else None

    def first(u):
        return wish[u] if wish[u] is not None else 5.0 if els[units[u][0]].dummy else 0.0

    out, at = [], 0.0
    for u in sorted(units, key=lambda u: (first(u), str(u))):
        for i in units[u]:
            t = (wish[u] or 0) + off[i]
            if out:
                p = els[out[-1]]
                t = max(t, at + p.dn + els[i].up + (LANE if p.row and els[i].row else CLR))
            y[i] = at = t
            out.append(i)
    return out


class _Rows:
    """The rows of one solution. ``D[a, c]`` is the least distance from element ``a`` down to
    element ``c`` that the order and the ties so far ask for."""

    def __init__(self, sv, s):
        self.sv, self.m, self.s = sv, sv.m, s
        n = len(s.els)
        self.D, self.buf = np.full((n, n), NEG), np.empty((n, n))
        np.fill_diagonal(self.D, 0)

    def settle(self):
        """Set ``s.y``: everything apart, then as many straight wires as fit, the most
        important first."""
        s = self.s
        self._keep_apart()
        s.links.sort(key=self._late)
        for a, c, *_r, ms in s.links:
            loose = s.opt.get(s.key[a][0], {}).get("loose") and (
                s.els[a].row or s.els[c].row or s.els[a].cols
            )
            if ms is not None and not loose and not self._passed(a, c):
                self._near(a, c, 0.0)
        for group in self.m.figures:
            if s.opt.get(group[0].hub, {}).get("even"):
                self._even(group)
        if self.sv.facing:
            self._level_halves()
        for a, c in self._linked():
            self._tie(a, c, 0.0)
        pairs = sorted(self._wire_pairs())
        for *_w, n, _far, i, k, dy, dk in pairs:
            # the two sides of a bus are a row apart: no entry runs on through it
            self._tie(i, k, dy - dk + (n in self.m.buses))
        for a, c, *_r in s.links:
            self._near(a, c, 0.0)
        for *_w, i, k, dy, dk in pairs:
            self._near(i, k, dy - dk)
        for ly in s.order:
            for i, k in itertools.pairwise(ly):
                self._near(i, k, 0.0)
        for ly in s.order:  # pieces no net ties together
            for i in ly:
                if self.D[0, i] <= NEG / 2:
                    self._near(0, i, 0.0)
        s.y = [float(v) for v in np.where(self.D[0] > NEG / 2, self.D[0], 0.0)]

    # --- distances
    def _tie(self, a, c, delta):
        """Put ``c`` exactly ``delta`` under ``a`` if that is still possible."""
        D, buf = self.D, self.buf
        if D[a, c] > delta + 1e-6 or D[c, a] > -delta + 1e-6:
            return
        if abs(D[a, c] - delta) < 1e-6 and abs(D[c, a] + delta) < 1e-6:
            return
        u, v = D[:, a : a + 1] + delta, D[c : c + 1, :].copy()
        w, z = D[:, c : c + 1] - delta, D[a : a + 1, :].copy()
        np.maximum(D, np.add(u, v, out=buf), out=D)
        np.maximum(D, np.add(w, z, out=buf), out=D)

    def _near(self, a, c, want):
        """Put ``c`` as near to ``want`` under ``a`` as is still possible."""
        lo, hi = self.D[a, c], -self.D[c, a]
        self._tie(a, c, float(round(min(max(want, lo), hi))))

    def _keep_apart(self):
        s, D, buf, least = self.s, self.D, self.buf, {}
        for a, c, *_r, ms in s.links:
            if ms is not None:
                least[a, c] = max(ms, least.get((a, c), 0))
        for ly in s.order:
            for i, k in itertools.combinations(ly, 2):
                sep = least[i, k] if (i, k) in least else self._gap(i, k)
                D[i, k] = max(D[i, k], math.ceil(sep - 1e-6))
            for k in ly if len(ly) > 2 else ():  # closure inside the column
                np.maximum(D, np.add(D[:, k : k + 1], D[k : k + 1, :], out=buf), out=D)

    def _gap(self, i, k):
        """Least distance of two elements of one column that no wire of their own joins."""
        a, c = self.s.els[i], self.s.els[k]
        both = a.dn + c.up
        rows = a.row and c.row and both < 1
        if self.s.key[i][0] == self.s.key[k][0]:
            return both + (LANE if rows and a.net != c.net else 0)
        if rows:
            return both + LANE
        return both + (0.3 if a.dn < 1.2 and c.up < 1.2 and not a.row and not c.row else CLR)

    # --- wishes
    def _even(self, group):
        """Set like channels at one pitch: the parts of each on its wire, and the channels as far
        apart as the closest pair allows. Where the pins leave room for that, the straight wires
        to them do it better."""
        s, where = self.s, defaultdict(list)
        for i, k in enumerate(s.key):
            where[k[0]].append(i)
        for c in group:
            ports = [(n, i, dy) for x in c.nodes for i in where[x]
                     for n, _s, _x, dy in s.els[i].ports]  # fmt: skip
            for (n, i, dy), (k, j, dk) in itertools.combinations(ports, 2):
                if n == k and s.key[i][0] != s.key[j][0]:
                    self._tie(i, j, dy - dk)
        hubs = [next(i for i in where[c.hub] if s.els[i].draw and not s.els[i].row) for c in group]
        steps = [self.D[a, b] for a, b in itertools.pairwise(hubs)]
        if min(steps) > NEG / 2:
            for a, b in itertools.pairwise(hubs):
                self._tie(a, b, max(steps))

    def _late(self, link):
        """A lead towards an inner tap is tied before the lead towards the rail: the parts of a
        divider stand at their tap."""
        a, c, *_r = link
        nd = self.m.nodes.get(self.s.key[a][0])
        if nd is None or nd.kind != "V":
            return True
        return not any(self.s.els[e].row and self.s.els[e].net in nd.nets[1:-1] for e in (a, c))

    def _passed(self, a, c):
        """Does some wire pass between these two elements of one column?"""
        ly = self.s.order[self.s.layer_of[a]]
        i, k = sorted((ly.index(a), ly.index(c)))
        return any(self.s.els[q].dummy for q in ly[i + 1 : k])

    def _linked(self):
        """The bodies of the neighbours in a chain of equal chips, which stand level."""
        body = {}
        for i, e in enumerate(self.s.els):
            if e.draw and not e.row:
                body.setdefault(self.s.key[i][0], i)
        for chain in self.m.chains:
            for a, c in itertools.pairwise(chain):
                if a in body and c in body:
                    yield body[a], body[c]

    def _level_halves(self):
        """The two halves of a cross-coupled pair stand level, and one base wire runs a lane over
        the other: they cross once, in the middle."""
        s, facing = self.s, self.sv.facing
        where = {}
        for i, e in enumerate(s.els):
            if e.draw and not e.row:
                where.setdefault(s.key[i], i)
        for like in sorted(self.m.twins, key=lambda v: not set(v) & facing):
            for a, c in itertools.combinations(like, 2):
                for (q, j), i in sorted(where.items()):
                    if q == a and (c, j) in where:
                        self._near(i, where[c, j], 0.0)
        for q in sorted(facing):
            body = [
                i
                for (r, _j), i in where.items()
                if r == q
                for _n, _s, _dx, dy in s.els[i].ports
                if dy == 0
            ]
            if body and s.at[q] == s.L - 1:
                mine = {n for n, *_r in s.els[body[0]].ports}
                for i, e in enumerate(s.els):
                    if e.dummy and e.net in mine:
                        self._near(i, body[0], LANE)

    def _wire_pairs(self):
        """Every two ports that a straight wire could join, the most wanted first."""
        s, nodes = self.s, self.m.nodes
        place = {i: x / max(1, len(ly) - 1) for ly in s.order for x, i in enumerate(ly)}
        for ch, nets in s.chan.items():
            for n, (lt, rt) in nets.items():
                for (i, dy), (k, dk) in itertools.product(lt, rt):
                    ends = s.key[i][0], s.key[k][0]
                    loop, w = self._worth(n, ends)
                    far = abs(place[i] - place[k]) if loop else 0
                    w += 0.5 * any(
                        nodes[q].kind == "O" and n == held(nodes[q].osc, s.opt[q])
                        for q in ends
                        if q in nodes
                    )
                    yield -w, len(lt) + len(rt), ch, n, far, i, k, dy, dk

    def _worth(self, n, ends):
        """``(does a loop part meet the outer one of its peers here, weight)``: the same in every
        arrangement."""
        known = self.sv.__dict__.setdefault("_worth", {})
        if (n, ends) not in known:
            loop = any(q in self.m.fb and self.sv.loop(q) for q in ends)
            known[n, ends] = loop, self._weight(n, ends, loop)
        return known[n, ends]

    def _weight(self, n, ends, loop):
        """How much a straight wire between two nodes is worth."""
        nodes, power = self.m.nodes, self.sv.power
        passing = [q[0] == "|" for q in ends]
        kinds = [nodes[q].kind if q in nodes else "" for q in ends]
        w = 10.0 - 2.5 * sum(passing) + sum({"S": 2, "O": 2, "D": 3}.get(k, 0) for k in kinds)
        w += 4 * all(passing)
        if n in power and all(
            p or k == "D" or q in power[n] for q, p, k in zip(ends, passing, kinds, strict=True)
        ):
            w += 8
        if any(q[0] == "~" for q in ends) and "D" not in kinds:
            w -= 12 if loop else 6  # it leaves at the pin
        return w
