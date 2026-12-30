"""One arrangement of the whole sheet: the model, and the best place found for every group."""

from __future__ import annotations

import copy
import itertools
from dataclasses import dataclass, field, replace

from .box import box_id
from .builder import Builder
from .model import Model
from .pulls import APART, kept_wired
from .search import Stop, improve, redo, start_of
from .shapes import half_bridges
from .solver import Solver
from .split_nets import real


class NoDrawing(RuntimeError):
    """The layout gives up on a spec; the message says why."""


@dataclass(frozen=True)
class Found:
    """What a try could be drawn from now: the nets joined by name, and ``starts``, one
    :func:`.search.start_of` for each group whose search is done. ``near``: the starts of
    another arrangement, from which the groups without one are searched on. ``settled``: which nets
    are joined by name is decided."""

    named: frozenset = frozenset()
    starts: tuple = ()
    near: tuple = ()
    settled: bool = False

    def also(self, start):
        """This, and the group whose search runs drawn as it is at ``start``."""
        return self if start is None else replace(self, starts=(*self.starts, start))

    def once_more(self):
        """For the next try of a sheet whose time is up: the same names, and the same places."""
        return Found(self.named, near=(*self.near, *self.starts))

    def with_more_room(self, late):
        """For the next try of a right sheet whose texts need more room: the same nets joined by
        name, and once it is ``late`` the same places too. A sheet of wires alone is searched anew,
        one with names from where it is."""
        if late:
            return self
        start = self.once_more() if self.named else Found()
        return replace(start, settled=True)


@dataclass(frozen=True)
class Rival:
    """A further search of a whole sheet: what it has ``found``, its ``effort``, and the ``margin``
    by which it has to be cheaper than the arrangement there is."""

    found: Found
    effort: int
    margin: float


@dataclass
class Task:
    """What a try starts from. The nets of ``cut`` came out wrong before and are joined by name,
    those of ``apart`` get a symbol at each pin; a channel is ``wide`` tracks wider. ``stop`` ends
    all searches of the sheet together. ``found`` is what there is already, and ``rival`` the
    further search that runs, if one does; both are kept up to date. The nets of ``bare`` are
    joined by name at every pin, those of their pull-ups too. The name of a ``roomy`` chip has a
    column of its own."""

    reading: object
    source: dict
    max_evals: int
    stop: Stop = field(default_factory=Stop)
    cut: frozenset = frozenset()
    wide: int = 0
    apart: frozenset = frozenset()
    found: Found = Found()
    rival: Rival | None = None
    bare: frozenset = frozenset()
    roomy: frozenset = frozenset()

    def now(self, start):
        """``(found, rival)`` with the group whose search runs drawn as it is at ``start``."""
        if self.rival is None:
            return self.found.also(start), None
        return self.found, replace(self.rival, found=self.rival.found.also(start))

    def ended(self):
        """Is it time to end, and no time to go on in?"""
        return self.stop() and not self.stop.goes_on(None)


@dataclass
class Arrangement:
    """The groups ``svs`` and their solutions ``sols``. ``named``: nets joined by name because
    their wires were in the way of others; ``evals``: the drawings tried so far."""

    m: Model
    b: Builder
    svs: list
    sols: list
    named: frozenset = frozenset()
    evals: int = 0

    @property
    def cost(self):
        """What the search paid for all groups together."""
        return sum(s.cost for s in self.sols)

    @property
    def found(self):
        """What it takes to draw it again."""
        return Found(self.named, tuple(map(start_of, self.sols)))


def first(task):
    """The first arrangement of a try: ``task.found`` as far as it goes, and a search for the
    groups after it. ``task.found`` grows with every group. A ``task.rival`` that ran when the
    sheet was asked for is weighed against it."""
    rival, task.rival = task.rival, None

    def tell(found):
        task.found = found

    best = _arranged(task, task.found, task.max_evals, tell)
    return _weighed(task, best, rival) if rival else best


def again(task, best, named, share, margin):
    """Search the sheet once more, from the arrangement ``best`` on and with ``share`` of the
    effort: with the nets of ``named`` joined by name. The new arrangement when it is cheaper by
    more than ``margin``, else ``best``."""
    start = Found(frozenset(named), near=best.found.starts)
    return _weighed(task, best, Rival(start, round(task.max_evals * share), margin))


def _weighed(task, best, rival):
    """The arrangement of the ``rival`` when it is so much cheaper, else ``best``."""

    def tell(found):
        task.rival = replace(rival, found=found)

    tell(rival.found)
    new = _arranged(task, rival.found, rival.effort, tell)
    keep = new if new.cost + rival.margin < best.cost else best
    keep.evals = best.evals + new.evals
    task.found, task.rival = keep.found, None
    return keep


def _arranged(task, found, effort, tell):
    """The arrangement that begins as ``found``, with a search for every group it has no start of.
    ``tell`` hears after each group what there is now."""
    m, b, svs = _groups(task, found.named)
    near = _where(m, found.near, found.named | set(m.busof) | b.cut) if found.near else None
    sols = []
    for sv, start in itertools.zip_longest(svs, found.starts):
        sols.append(redo(sv, start) if start else improve(sv, effort, task.stop, near))
        tell(replace(found, starts=tuple(map(start_of, sols))))
    return Arrangement(m, b, svs, sols, found.named, sum(sv.evals for sv in svs))


def _groups(task, named):
    """The model, its builder, and a solver for each group of nodes that wires join."""
    m = Model(task.source, task.reading)
    if halves := half_bridges(m):
        pairs = " and ".join(f"{a} over {b}" for a, b in halves)
        msg = f"a bridge of transistors ({pairs}) has none here yet"
        raise NoDrawing(msg)
    at_pins = m.at_pins
    cut, apart = ({n for n in m.cls if real(n) in ns}
                  for ns in (task.cut | at_pins | task.reading.folds, task.apart))
    b = Builder(m, cut | named | m.walled(), task.roomy, apart)
    if kept := kept_wired(m, b.cut - task.bare):
        m = Model(task.source, task.reading, kept)
        m.at_pins = at_pins
        named = {n + APART if n in kept else n for n in b.cut}
        b = Builder(m, named, task.roomy, apart)
    return m, b, [Solver(m, b, c, task.wide) for c in groups_of(m, b)]


def _where(m, starts, done):
    """``({node: column}, {node: options})`` of an arrangement. The nets of ``done`` keep no name
    at a single part: each of their wires ends in one anyway, or runs into a bus. A net may be in
    two halves by now: a part in the path has the half that the model ``m`` gives it."""
    lay, opt = {}, {}
    for at, options, _order in starts:
        lay |= at
        for n, o in options.items():
            opt[n] = {k: v for k, v in o.items() if k != "lab"}
            if "left" in o and n in m.nodes:
                here = {real(k): k for k in m.nodes[n].nets}
                opt[n]["left"] = here.get(real(o["left"]), m.left.get(n))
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
