"""SR-2609 — the isolation floorplan for a barrier graph with a CYCLE.

:mod:`.isolation_partition` (SR-2596) lays three or more domains out as a region
tree whose skeleton is the barrier graph. A tree gives each domain exactly one
boundary with its parent, so when the barrier graph has a cycle — mains↔SELV
transformer, SELV↔patient isolator, AND a mains↔patient supply — the third
barrier has nowhere to sit. This module draws the cycles a **T-junction** can
hold and refuses the rest by name.

The T-junction
--------------
Drop one barrier pair from the cycle and the rest is a tree; root it at the
domain the two remaining barriers share (the *hub*) and the other two become
**siblings**: two cells beyond the hub's strip, side by side. Three regions
then meet at one point — the end of the hub's strip, where the separation cut
between the siblings starts — and every pair has its own arm:

* hub | sibling A — a node/child barrier corridor at the hub/A creepage;
* hub | sibling B — the same, at the hub/B creepage (the two arms are
  collinear but each is its own width, so A's and B's cells start at
  different distances from the hub);
* A / B — the separation cut between the siblings, here a **barrier corridor
  rotated 90°**, sized to EXACTLY the A/B creepage (not the conservative
  every-pair-across-the-cut width a tree uses, which a barrier might not
  span) and carrying the third barrier.

The third barrier sits on the **facing stretch** of that arm: the stretch
where A's and B's regions actually face each other, clear of the junction
square and of the hub-side barriers' own reach into A and B. The board is made
long enough beyond the hub strip to hold it. Each pair keeps its distance
across the junction point because each pair is separated along one axis by at
least its own arm — and that is MEASURED after the cut (every ruled pair's
region-to-region gap, :func:`.isolation_partition._verify_separation`), not
assumed.

What generalises, and what refuses
----------------------------------
The rule the search applies is general: choose a spanning forest of the
barrier graph, a rooting and a child order such that **every barrier pair not
in the tree joins two LEAF siblings that sit side by side under one parent**.
That draws a 3-cycle, a fan of 3-cycles round one hub (a four-ring with a
chord through the hub), and a 3-cycle with pendant domains on its hub. It does
NOT draw a **chordless ring of four or more** (A–B–C–D–A): two domains of a
tree that are siblings are two steps apart, and a chordless ring's non-tree
edge always joins the two ENDS of a path at least three steps long. Laying a
four-ring out needs four regions meeting at one point — a 2×2 cross, where the
two diagonal pairs meet only corner to corner and the collinear arms of a
straight cross are forced to one width while each barrier needs its own, or a
pinwheel, which is not a slicing floorplan at all. That is not built; it
refuses with ``detail.reason == "barrier_graph_cycle"`` and ``detail.junction
== "no_t_layout"``, naming the cycles it could not draw.
"""
from __future__ import annotations

from itertools import combinations
from types import SimpleNamespace

from silkroute.authoring.authoring.isolation_layout import (
    _STRADDLE_TOLERANCE_MM,
    IsolationFloorplanError,
)
from silkroute.authoring.authoring.isolation_partition import (
    _EPS,
    _assemble,
    _barrier_lengths,
    _barrier_tree_edges,
    _does_not_fit,
    _domain_demand,
    _rootings,
    _Solver,
    _uv_extents,
    _xy,
)
from silkroute.layout.authoring.pcb.footprint_geom import courtyard_size_half_extents, rect_gap


class _JunctionSolver(_Solver):
    """A rooted tree with barrier-bridged sibling cuts.

    ``bridged`` is ``{parent: {i: (x, y)}}`` — the cut after the parent's
    ``i``-th child joins leaves ``x`` (lower v) and ``y``, and a barrier sits
    across it. ``reach`` is ``{pair: half courtyard extent}`` of a node/child
    barrier ACROSS its corridor: how far it pokes into the child's cell, which
    the junction arm's barrier must stay clear of.
    """

    def __init__(self, *args, bridged, reach, **kw):
        super().__init__(*args, **kw)
        self.bridged = bridged
        self.reach = reach
        self.stretch: dict[frozenset, tuple[float, float]] = {}
        self.strip_end: dict[str, float] = {}

    def sibling_cuts(self, n):
        out = super().sibling_cuts(n)
        for i, pair in self.bridged.get(n, {}).items():
            out[i] = (self.cut(*pair), pair)
        return out

    def _sibling_kind(self, n, i):
        return "sibling_barrier" if i in self.bridged.get(n, {}) else "separation"

    def _arm_start(self, n: str, c: str) -> float:
        """Distance beyond ``n``'s strip where ``c``'s cell is clear of the
        ``n``/``c`` corridor AND of the barriers pinned across it."""
        cut = self.cut(n, c)
        poke = self.g * self.reach.get(frozenset((n, c)), 0.0) - cut / 2.0
        return cut + max(0.0, poke) + _STRADDLE_TOLERANCE_MM

    def _facing(self, n: str, x: str, y: str) -> float:
        return max(self._arm_start(n, x), self._arm_start(n, y))

    def _stretch_need(self, n):
        need = 0.0
        for x, y in self.bridged.get(n, {}).values():
            length = self.g * self.barrier_len.get(frozenset((x, y)), 0.0)
            need = max(need, self._facing(n, x, y) + length
                       + 2.0 * _STRADDLE_TOLERANCE_MM)
        return need

    def _record_strip(self, n, u_strip_end, u_end):
        self.strip_end[n] = u_strip_end
        for x, y in self.bridged.get(n, {}).values():
            self.stretch[frozenset((x, y))] = (
                u_strip_end + self._facing(n, x, y), u_end)


def _forests(domains, pairs):
    """Every maximal acyclic subset of the barrier pairs, sorted."""
    def acyclic(sub):
        parent = {d: d for d in domains}

        def find(v):
            while parent[v] != v:
                v = parent[v]
            return v
        for a, b in sub:
            ra, rb = find(a), find(b)
            if ra == rb:
                return False
            parent[ra] = rb
        return True

    best = max((k for k in range(len(pairs) + 1)
                if any(acyclic(s) for s in combinations(pairs, k))), default=0)
    return [list(s) for s in combinations(pairs, best) if acyclic(s)]


def _junction_slots(children, extra):
    """``{parent: {i: (x, y)}}`` when every pair in ``extra`` joins two leaf
    siblings side by side, else ``None``."""
    parent = {c: n for n, ks in children.items() for c in ks}
    bridged: dict[str, dict[int, tuple[str, str]]] = {}
    for a, b in extra:
        p = parent.get(a)
        if p is None or p != parent.get(b) or children[a] or children[b]:
            return None
        kids = children[p]
        i, j = sorted((kids.index(a), kids.index(b)))
        if j != i + 1:
            return None
        bridged.setdefault(p, {})[i] = (kids[i], kids[j])
    return bridged


def _candidates(domains, pairs, need):
    """``(forest, virtual, root, children, bridged)`` for every rooting of
    every spanning forest under which the barrier pairs left out of the tree
    are drawable as junction arms."""
    for forest in _forests(domains, pairs):
        tree_b = [SimpleNamespace(pair=p) for p in forest]
        edges, virtual = _barrier_tree_edges(domains, tree_b, need)
        extra = [p for p in pairs if p not in forest]
        for root, children in _rootings(domains, edges + virtual):
            bridged = _junction_slots(children, extra)
            if bridged is not None:
                yield forest, virtual, root, children, bridged


def _tree_path(forest, a, b):
    adj: dict[str, list[str]] = {}
    for x, y in forest:
        adj.setdefault(x, []).append(y)
        adj.setdefault(y, []).append(x)
    prev, todo = {a: None}, [a]
    while todo:
        v = todo.pop(0)
        for w in sorted(adj.get(v, [])):
            if w not in prev:
                prev[w] = v
                todo.append(w)
    path, v = [], b
    while v is not None:
        path.append(v)
        v = prev.get(v)
    return path[::-1]


def _no_junction(domains, pairs) -> IsolationFloorplanError:
    """The refusal for a cycle no T-junction can hold, naming its cycles."""
    forest = _forests(domains, pairs)[0]
    cycles = [_tree_path(forest, a, b) for a, b in pairs if (a, b) not in forest]
    chordless = []
    pairset = {frozenset(p) for p in pairs}
    for cyc in cycles:
        chords = [(u, v) for u, v in combinations(cyc, 2)
                  if frozenset((u, v)) in pairset
                  and abs(cyc.index(u) - cyc.index(v)) not in (1, len(cyc) - 1)]
        if len(cyc) >= 4 and not chords:
            chordless.append(cyc)
    ring = "; ".join("-".join([*c, c[0]]) for c in (chordless or cycles))
    why = (f"the chordless ring {ring} has {len((chordless or cycles)[0])} "
           f"domains: two siblings of a tree are two steps apart, and a "
           f"chordless ring's left-out barrier always joins the ends of a path "
           f"at least three long. Drawing it needs four regions meeting at one "
           f"point — a 2x2 cross, where the diagonal pairs meet only corner to "
           f"corner and the collinear arms of a straight cross are forced to "
           f"one width while each barrier needs its own, or a pinwheel, which "
           f"is not a slicing floorplan" if chordless else
           f"the cycles {ring} put a barrier on a domain that also has domains "
           f"of its own beyond it, so it cannot be a leaf beside its partner")
    msg = (f"isolation barrier graph has a cycle no T-junction can draw: barrier "
           f"pairs {[list(p) for p in pairs]}. A T-junction draws a "
           f"cycle as two LEAF regions side by side beyond a common neighbour, "
           f"the extra barrier across the corridor between them — which holds "
           f"for a 3-cycle and a fan of 3-cycles round one hub, but here {why}. "
           f"Not built; refusing rather than dropping a barrier's corridor. "
           f"Add a chord (a barrier from one domain to the opposite one) or "
           f"remove a barrier pair.")
    return IsolationFloorplanError(
        msg, detail={"domains": list(domains),
                     "barrier_pairs": [list(p) for p in pairs],
                     "reason": "barrier_graph_cycle", "junction": "no_t_layout",
                     "cycles": [list(c) for c in cycles],
                     "chordless_rings": [list(c) for c in chordless]})


def _barrier_reach(bridging, posed, axis) -> dict[frozenset, float]:
    """``{pair: half courtyard extent ACROSS the corridor}`` of the widest
    barrier on each pair, about the pad-gap centre the pose puts on the
    corridor's centreline (the greater side, since the rooting may flip it)."""
    out: dict[frozenset, float] = {}
    for b in bridging:
        fit = posed.get(b.ref)
        if fit is not None:
            c, mid = fit["court"], fit["mid"]
            lo, hi = (c[0], c[2]) if axis == "x" else (c[1], c[3])
            half = max(hi - mid, mid - lo)
        else:
            half = max(courtyard_size_half_extents(b.part))
        key = frozenset(b.pair)
        out[key] = max(out.get(key, 0.0), half)
    return out


def _separation_deficit(solver, cell, axis, rules, f) -> float:
    """The largest shortfall of any ruled pair's region gap on this layout,
    against ``f`` times its creepage — the junction sizes a bridged cut to
    its own pair only, so the other pairs across it are measured, here."""
    regions: dict = {}
    solver.layout(solver.root, cell, [], regions, [])
    if len(regions) < len(solver.children):
        return float("inf")
    worst = 0.0
    for key, r in rules.items():
        a, b = sorted(key)
        gap = rect_gap(_xy(axis, regions[a]), _xy(axis, regions[b]))
        worst = max(worst, f * r.creepage_mm - gap)
    return worst


def plan_junction_regions(circuit, ruleset, *, domains, rules, need, bridging,
                          single, pdomain, barriers, warnings, rect, axis,
                          margin_mm, slot_width_mm):
    """Plan a barrier graph with a cycle — see the module docstring. Called by
    :func:`.isolation_partition.plan_multi_domain_regions` when the barrier
    graph is not a forest; everything before that (validation, rules, barrier
    classification) is that function's."""
    pairs = sorted({b.pair for b in bridging})
    perp = "y" if axis == "x" else "x"
    posed, len_tree = _barrier_lengths(bridging, axis)
    _, len_arm = _barrier_lengths(bridging, perp)
    reach = _barrier_reach(bridging, posed, axis)
    cands = []
    for forest, virtual, root, children, bridged in _candidates(domains, pairs, need):
        tree_keys = {frozenset(p) for p in forest}
        blen = {k: (len_tree if k in tree_keys else len_arm)[k]
                for k in set(len_tree)}
        cands.append((forest, virtual, root, children, bridged, blen))
    if not cands:
        raise _no_junction(domains, pairs)
    demand = _domain_demand(circuit, pdomain)
    cell = _uv_extents(rect, axis, margin_mm)

    def search(_domains, _edges, demand_, need_, _blen, cell_, *, f=1.0, g=1.0):
        best = None
        for forest, virtual, root, children, bridged, blen in cands:
            s = _JunctionSolver(root, children, demand_, need_, blen, f=f, g=g,
                                bridged=bridged, reach=reach)
            u0, u1, v0, v1 = cell_
            need_v = s.min_v(root)
            fits_v = need_v <= (v1 - v0) + _EPS
            need_u = s.measure(root, v1 - v0) if fits_v else float("inf")
            short_v = max(0.0, need_v - (v1 - v0))
            short_u = 0.0 if need_u <= (u1 - u0) + _EPS else need_u - (u1 - u0)
            deficit = (_separation_deficit(s, cell_, axis, rules, f)
                       if short_u <= _EPS and short_v <= _EPS else 0.0)
            spent = sum(w for n in domains
                        for i, (w, _) in enumerate(s.sibling_cuts(n))
                        if i not in bridged.get(n, {}))
            abutting = sum(max(0, len(k) - 1) - len(bridged.get(n, {}))
                           for n, k in children.items())
            order = tuple((n, children[n]) for n in sorted(children))
            key = (short_v > _EPS or short_u > _EPS or deficit > 1e-6,
                   round(short_v, 6), round(short_u, 6), round(deficit, 6),
                   round(spent, 6), abutting, round(need_u, 6), root, order,
                   tuple(forest))
            if best is None or key < best[0]:
                best = (key, s, need_u, need_v, forest, virtual)
        return best

    key, solver, need_u, need_v, forest, virtual = search(
        domains, None, demand, need, None, cell)
    if key[0]:
        if key[1] <= _EPS and key[2] <= _EPS:
            raise _separation_short(domains, pairs, solver, key[3])
        raise _does_not_fit(domains, None, demand, need, None, rules, rect,
                            axis, margin_mm, slot_width_mm, solver, need_u,
                            need_v, search=lambda *a, **k: search(*a, **k)[:4])
    junction_pairs = sorted(sorted(p) for p in pairs if p not in forest)
    tree = {"root": solver.root,
            "children": {n: list(k) for n, k in sorted(solver.children.items())},
            "barrier_pairs": [sorted(p) for p in pairs],
            "tree_pairs": sorted(sorted(p) for p in forest),
            "junction_pairs": junction_pairs,
            "unbridged_pairs": sorted(sorted(e) for e in virtual)}
    plan = _assemble(solver, cell, tree, rules=rules, bridging=bridging,
                     single=single, posed=posed, pdomain=pdomain,
                     barriers=barriers, warnings=warnings, rect=rect,
                     axis=axis, slot_width_mm=slot_width_mm)
    plan.tree["junctions"] = _junctions(plan, solver)
    return plan


def _junctions(plan, solver) -> list[dict]:
    """Where each T's three regions meet: the end of the hub's strip, on the
    centreline of the arm between the two siblings."""
    out = []
    for hub, slots in sorted(solver.bridged.items()):
        for x, y in slots.values():
            [arm] = [c for c in plan.corridors
                     if c.kind == "barrier" and set(c.domains) == {x, y}]
            u = solver.strip_end[hub]
            point = (u, arm.centre) if plan.axis == "x" else (arm.centre, u)
            out.append({"domains": [hub, x, y], "point_mm": list(point),
                        "arm_mm": {f"{hub}/{x}": solver.cut(hub, x),
                                   f"{hub}/{y}": solver.cut(hub, y),
                                   f"{x}/{y}": arm.width_mm},
                        "facing_mm": list(solver.stretch[frozenset((x, y))])})
    return out


def _separation_short(domains, pairs, solver, deficit) -> IsolationFloorplanError:
    msg = (f"isolation junction layout for domains {domains} fits the outline "
           f"but a pair across a junction arm is {deficit:.2f} mm short of its "
           f"creepage: the arm is sized to the barrier pair it carries, and the "
           f"regions beyond it do not make up the rest. Refusing rather than "
           f"widening an arm a barrier must span; a taller board gives the "
           f"cells beyond the arm room to clear it.")
    return IsolationFloorplanError(
        msg, detail={"domains": list(domains),
                     "barrier_pairs": [list(p) for p in pairs],
                     "reason": "junction_separation_short",
                     "deficit_mm": round(deficit, 4),
                     "tree": {"root": solver.root,
                              "children": {n: list(k) for n, k
                                           in sorted(solver.children.items())}}})


__all__ = ["plan_junction_regions"]
