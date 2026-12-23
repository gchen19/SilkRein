"""One arrangement of the whole sheet: the model, and the best place found for every group."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from .box import box_id
from .builder import Builder
from .model import Model
from .search import improve
from .solver import Solver


@dataclass(frozen=True)
class Task:
    """What a try starts from. The nets of ``cut`` came out wrong before and are joined by name;
    a channel is ``wide`` tracks wider."""

    reading: object
    source: dict
    max_evals: int
    deadline: float | None = None
    cut: frozenset = frozenset()
    wide: int = 0


@dataclass
class Arrangement:
    """The groups ``svs`` and their solutions ``sols``. ``named``: nets joined by name because
    their wires were in the way of others; ``loose``: whether a bundle may be a bus whatever its
    nets are called; ``evals``: the drawings tried so far."""

    m: Model
    b: Builder
    svs: list
    sols: list
    named: frozenset = field(default_factory=frozenset)
    loose: bool = False
    evals: int = 0

    @property
    def cost(self):
        """What the search paid for all groups together."""
        return sum(s.cost for s in self.sols)


def arrange(task, named=frozenset(), loose=False, before=None, share=1.0):
    """Search the sheet. With ``before`` the search goes on from that arrangement, with ``share``
    of the effort."""
    m = Model(task.source, task.reading, loose)
    b = Builder(m, task.cut | named | m.walled())
    svs = [Solver(m, b, c, task.wide) for c in groups_of(m, b)]
    start = _where(before, named | set(m.busof)) if before else None
    effort = round(task.max_evals * share)
    sols = [improve(sv, effort, task.deadline, start) for sv in svs]
    tried = sum(sv.evals for sv in svs) + (before.evals if before else 0)
    return Arrangement(m, b, svs, sols, frozenset(named), loose, tried)


def _where(before, done):
    """``({node: column}, {node: options})`` of an arrangement. The nets of ``done`` keep no name
    at a single part: each of their wires ends in one anyway, or runs into a bus."""
    lay, opt = {}, {}
    for s in before.sols:
        lay |= s.at
        for n, o in s.opt.items():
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
