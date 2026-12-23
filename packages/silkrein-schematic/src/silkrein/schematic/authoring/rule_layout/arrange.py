"""One arrangement of the whole sheet: the model, and the best place found for every group."""

from __future__ import annotations

import copy
import itertools
from dataclasses import dataclass, field, replace

from .box import box_id
from .builder import Builder
from .model import Model
from .search import Stop, improve, start_of
from .shapes import half_bridges
from .solver import Solver


class NoDrawing(RuntimeError):
    """The layout gives up on a spec; the message says why."""


@dataclass(frozen=True)
class Found:
    """What a try could be drawn from now: the nets joined by name, whether a bundle may be any
    bus, and ``starts``, one :func:`.search.start_of` for each group whose search is done.
    ``whole``: every group has one, and a search that still runs can only better them. ``near``:
    the starts of another try, from which the groups without one are searched on."""

    named: frozenset = frozenset()
    loose: bool = False
    starts: tuple = ()
    whole: bool = False
    near: tuple = ()

    def also(self, start):
        """This, and the group whose search runs drawn as it is at ``start``."""
        return self if self.whole or start is None else replace(self, starts=(*self.starts, start))

    def once_more(self):
        """For the next try of a sheet whose time is up: the same names, and the same places."""
        return Found(self.named, self.loose, near=(*self.near, *self.starts))


@dataclass
class Task:
    """What a try starts from. The nets of ``cut`` came out wrong before and are joined by name,
    those of ``apart`` get a symbol at each pin; a channel is ``wide`` tracks wider. ``stop`` ends
    all searches of the sheet together. ``found`` is what there is already, and is kept up to
    date."""

    reading: object
    source: dict
    max_evals: int
    stop: Stop = field(default_factory=Stop)
    cut: frozenset = frozenset()
    wide: int = 0
    apart: frozenset = frozenset()
    found: Found = Found()

    def ended(self):
        """Is it time to end, and no time to go on in?"""
        return self.stop() and not self.stop.goes_on(None)


@dataclass
class Arrangement:
    """The groups ``svs`` and their solutions ``sols``. ``named``: nets joined by name because
    their wires were in the way of others; ``loose``: whether a bundle may be a bus whatever its
    nets are called; ``evals``: the drawings tried so far."""

    m: Model
    b: Builder
    svs: list
    sols: list
    named: frozenset = frozenset()
    loose: bool = False
    evals: int = 0

    @property
    def cost(self):
        """What the search paid for all groups together."""
        return sum(s.cost for s in self.sols)

    @property
    def found(self):
        """What it takes to draw it again."""
        return Found(self.named, self.loose, tuple(map(start_of, self.sols)), True)


def first(task):
    """The first arrangement of a try: ``task.found`` as far as it goes, and a search for the
    groups after it. ``task.found`` grows with every group."""
    found = task.found
    m, b, svs = _groups(task, found.named, found.loose)
    near = _where(found.near, found.named | set(m.busof)) if found.near else None
    sols = []
    for sv, start in itertools.zip_longest(svs, found.starts):
        sols.append(sv.solve(*start) if start else improve(sv, task.max_evals, task.stop, near))
        task.found = replace(found, starts=tuple(map(start_of, sols)))
    out = Arrangement(m, b, svs, sols, found.named, found.loose, sum(sv.evals for sv in svs))
    task.found = out.found
    return out


def again(task, before, named, loose, share):
    """Search the sheet once more, from the arrangement ``before`` on and with ``share`` of the
    effort: with the nets of ``named`` joined by name, and any bundle as a bus when ``loose``."""
    m, b, svs = _groups(task, named, loose)
    start = _where(before.found.starts, named | set(m.busof))
    effort = round(task.max_evals * share)
    sols = [improve(sv, effort, task.stop, start) for sv in svs]
    tried = sum(sv.evals for sv in svs) + before.evals
    return Arrangement(m, b, svs, sols, frozenset(named), loose, tried)


def _groups(task, named, loose):
    """The model, its builder, and a solver for each group of nodes that wires join."""
    m = Model(task.source, task.reading, loose)
    if halves := half_bridges(m):
        pairs = " and ".join(f"{a} over {b}" for a, b in halves)
        msg = f"a bridge of transistors ({pairs}) has none here yet"
        raise NoDrawing(msg)
    b = Builder(m, task.cut | named | m.walled(), task.apart)
    return m, b, [Solver(m, b, c, task.wide) for c in groups_of(m, b)]


def _where(starts, done):
    """``({node: column}, {node: options})`` of an arrangement. The nets of ``done`` keep no name
    at a single part: each of their wires ends in one anyway, or runs into a bus."""
    lay, opt = {}, {}
    for at, options, _order in starts:
        lay |= at
        for n, o in options.items():
            opt[n] = {k: v for k, v in o.items() if k != "lab"}
            if lab := tuple(k for k in o.get("lab", ()) if k not in done):
                opt[n]["lab"] = lab
    return lay, opt


def groups_of(m, b):
    """The nodes in groups that no drawn net joins."""
    sv = Solver(m, b, [])
    nets = {n: sv.node_nets(n) for n in m.nodes}
    seen, out = set(), []
    for n in m.nodes:
        if n in seen:
            continue
        comp, todo = [], [n]
        seen.add(n)
        while todo:
            q = todo.pop()
            comp.append(q)
            for k in m.nodes:
                if k not in seen and (
                    nets[k] & nets[q] or m.beside.get(k) == q or m.beside.get(q) == k
                ):
                    seen.add(k)
                    todo.append(k)
        out.append([k for k in m.nodes if k in set(comp)])
    return sorted(out, key=lambda c: -len(c))


def sheet_spec(m, sols):
    """The spec of the finished sheet, with the boxes the search settled on as its symbols."""
    sp = copy.deepcopy({**m.spec, "nets": m.whole})
    if m.strip:
        libs = dict(sp.get("_lib_symbols") or {})
        plan = {n: s.opt[n]["plan"] for s in sols for n in s.opt if "plan" in s.opt[n]}
        for p in sp["parts"]:
            if p["ref"] in plan:
                p["symbol"] = box_id(p.get("value"), p["ref"])
                libs[p["symbol"]] = plan[p["ref"]].block(p["symbol"])
        sp["_lib_symbols"] = libs
    return sp
