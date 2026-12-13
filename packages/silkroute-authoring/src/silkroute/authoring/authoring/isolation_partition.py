"""SR-2596 — the isolation floorplan for THREE OR MORE net-owning domains.

``isolation_layout.plan_isolation_regions`` (SR-751) handles two domains with a
1-D split: two regions and one corridor. A medical board is three — mains /
SELV / patient — and the 1-D split does not generalise: the corridors form a
graph, and every domain PAIR carries its own derived creepage (SR-750). This
module is the different algorithm the SR-751 DEFERRED note asked for; the
two-domain path does not go through it and is unchanged.

The shape: a **region tree**
----------------------------
Barrier parts decide who must be adjacent — a part bridging MAINS and SELV has
to straddle a boundary those two regions share. So the *barrier graph* (one
node per domain, one edge per bridged pair) is the skeleton, and when it is a
tree it maps directly onto a slicing floorplan:

* a node is a **strip** across its cell, perpendicular to the stacking axis;
* its children sit beyond the strip, side by side, each in its own cell;
* the boundary between a node and a child is that pair's **barrier corridor**,
  exactly as wide as that pair's derived creepage — per boundary, never one
  board-wide worst case (the placement twin of the SR-702 collapse);
* sibling cells are separated by a **separation corridor** wide enough for every
  pair that faces across it.

Rooted at one end, mains — SELV — patient becomes a chain ``M | S | P`` and the
8 mm mains/patient pair is not adjacent at all: the whole SELV strip sits
between them. Rooted at SELV it becomes a T, with mains and patient side by
side. Every rooting and child order is tried; the one that spends the least
creepage on boundaries with no barrier wins (SR-2596: "prefer layouts that keep
the highest-creepage pair non-adjacent").

Two things keep it honest rather than merely plausible:

* **every pair is verified, not assumed.** After the cut the planner measures
  the gap between every two regions whose pair has a rule and refuses if any is
  short. A non-adjacent pair is normally cleared by what lies between; when it
  is not, the intermediate strip is widened — the barrier corridors stay at
  their own pair's creepage so a barrier can still span them.
* **barriers are pinned by their copper, not their courtyard.** A barrier is
  rotated so the pads of each declared ``side`` face the domain they belong to
  and positioned so the pad-side gap is centred on the corridor: each side's
  pads then sit at or inside their own region's edge, which is what the
  pad-to-pad isolation gate measures.

What it refuses, by name
------------------------
* a barrier graph with a **cycle** the T-junction cannot draw: a 3-cycle (A–B,
  B–C, C–A all bridged) plans in :mod:`.isolation_junction` (SR-2609) — two of
  the three as siblings, the third barrier across the corridor between them —
  but a chordless ring of four or more has no such layout and refuses there;
* a barrier whose sides touch **three or more** domains — one part cannot
  straddle two corridors;
* an outline that cannot hold the partition — with a creepage-slot proposal per
  corridor attached (reported, never applied), as the two-domain case does.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import islice, permutations, product
from pathlib import Path

from silkroute.authoring.authoring.isolation_layout import (
    _PACK_EFFICIENCY,
    _PROVENANCE,
    _STRADDLE_TOLERANCE_MM,
    MIN_SLOT_WIDTH_MM,
    BarrierCorridor,
    CreepageSlotProposal,
    IsolationFloorplan,
    IsolationFloorplanError,
    barrier_side_gap_mm,
)
from silkroute.layout.authoring.pcb.footprint_geom import (
    courtyard_rect_world,
    courtyard_size_half_extents,
    pad_rect_world,
    pad_world_positions,
    rect_gap,
)

_EPS = 1e-6
# Orderings tried per rooting. A star with five leaves is 120; anything this
# cap truncates is a board with more isolated domains than any fixture here,
# and truncation is deterministic (sorted first).
_MAX_ORDERINGS = 720
_ROTATIONS = (0.0, 90.0, 180.0, 270.0)


@dataclass(frozen=True)
class PairCorridor(BarrierCorridor):
    """One boundary of the region tree.

    ``kind`` is ``"barrier"`` for a node/child boundary (``domains`` is the
    pair; ``width_mm`` is that pair's creepage) or ``"separation"`` for the cut
    between sibling cells, where ``domains`` are the two siblings and
    ``governing`` names the pair across the cut that set the width.
    """
    kind: str = "barrier"
    barrier_refs: tuple[str, ...] = ()
    governing: tuple[str, str] | None = None

    def as_dict(self) -> dict:
        return {**super().as_dict(), "kind": self.kind,
                "barrier_refs": list(self.barrier_refs),
                "governing": list(self.governing) if self.governing else None}


@dataclass
class MultiDomainFloorplan(IsolationFloorplan):
    """A region tree: one region per domain, one corridor per boundary.

    ``corridor`` (singular, inherited) is the widest barrier corridor so a
    reader written for the two-domain plan still sees a real one; ``corridors``
    is the full list and is what :func:`check_corridors_clear` walks.
    """
    corridors: list[PairCorridor] = field(default_factory=list)
    axis: str = "x"
    tree: dict = field(default_factory=dict)
    barrier_poses: dict[str, dict] = field(default_factory=dict)

    def as_dict(self) -> dict:
        out = super().as_dict()
        out["axis"] = self.axis
        out["corridors"] = [c.as_dict() for c in self.corridors]
        out["tree"] = dict(self.tree)
        out["barrier_poses"] = {r: dict(p)
                                for r, p in sorted(self.barrier_poses.items())}
        out["counts"]["corridors"] = len(self.corridors)
        return out

    def to_constraints(self, path=None):
        """The same ``.constraints.json`` region mechanism as the two-domain
        plan, with one difference: a barrier whose sides could be oriented is a
        HARD pose (``x_mm``/``y_mm``/``rotation_deg``, ``lock=True``). Which way
        round a barrier faces decides which domain's pads sit next to which
        region; a soft seed the cascade may turn 180° is not a safety
        property."""
        from silkroute.core.constraints import SCHEMA_VERSION, Constraint, Constraints

        fixed: dict[str, Constraint] = {}
        for ref, rect in sorted(self.regions.items()):
            pose = self.barrier_poses.get(ref)
            if pose is None:
                reason = (f"isolation region for domain "
                          f"{self.part_domain[ref]}" if ref in self.part_domain
                          else "isolation barrier — region only, not "
                               "oriented (see the plan's warnings)")
                fixed[ref] = Constraint(ref=ref, region=rect, lock=False,
                                        reason=reason)
                continue
            a, b = pose["domains"]
            fixed[ref] = Constraint(
                ref=ref, region=rect, lock=True,
                x_mm=pose["x_mm"], y_mm=pose["y_mm"],
                rotation_deg=pose["rotation_deg"],
                reason=(f"isolation barrier — straddles the "
                        f"{pose['corridor_mm']:g} mm {a}/{b} creepage "
                        f"corridor, {a} pads toward {a}"))
        return Constraints(version=SCHEMA_VERSION,
                           path=Path(path) if path else Path("<isolation>"),
                           fixed=fixed)


# --- inputs: pair requirements, barrier pairs, per-domain demand ------------


def _pair_rules(ruleset, domains) -> dict[frozenset, object]:
    """``{frozenset(pair): widest-creepage rule}`` for pairs within ``domains``."""
    out: dict[frozenset, object] = {}
    have = set(domains)
    for r in getattr(ruleset, "rules", []):
        key = frozenset((r.domain_a, r.domain_b))
        if len(key) != 2 or not key <= have:
            continue
        if key not in out or r.creepage_mm > out[key].creepage_mm:
            out[key] = r
    return out


def barrier_side_domains(circuit, ruleset, part) -> list[set[str]]:
    """The domains each declared ``side`` of a barrier part touches.

    Read off the rule set's ``net_domains`` — the Layer-2 checker's assignment
    — so the floorplan pins a barrier across the same pair the ``.kicad_dru``
    and the DSN condition their rules on. A barrier with no ``sides`` reports
    one group holding every pad.
    """
    net_domains = dict(getattr(ruleset, "net_domains", {}) or {})
    pad_dom: dict[str, str] = {}
    for n in circuit.nets:
        dom = net_domains.get(n.name)
        if dom is None:
            continue
        for (ref, pad) in n.nodes:
            if ref == part.ref:
                pad_dom[str(pad)] = dom
    rating = getattr(part, "isolation_rating", None)
    sides = [list(s) for s in (getattr(rating, "sides", None) or [])]
    if not sides:
        return [set(pad_dom.values())]
    return [{pad_dom[str(p)] for p in group if str(p) in pad_dom}
            for group in sides]


def _domain_demand(circuit, part_domain) -> dict[str, tuple[float, float]]:
    """``{domain: (courtyard_area_mm2, largest_part_extent_mm)}``.

    The extent is the LONGER side of the domain's biggest part and is asked of
    the region in both directions: the placer is free to rotate a part, so a
    region that holds it one way round only is a region that might not."""
    by_ref = {p.ref: p for p in circuit.parts}
    out: dict[str, tuple[float, float]] = {}
    for ref, dom in part_domain.items():
        if ref not in by_ref:
            continue
        hw, hh = courtyard_size_half_extents(by_ref[ref])
        area, big = out.get(dom, (0.0, 0.0))
        out[dom] = (area + 4.0 * hw * hh, max(big, 2.0 * hw, 2.0 * hh))
    return out


def _oriented(part, low_pads, high_pads, axis: str) -> dict | None:
    """The rotation that puts ``low_pads`` on the low side of the stacking axis
    and ``high_pads`` on the high side, with the widest gap between them.
    Local frame: footprint origin at (0, 0).

    ``None`` when the footprint or the pads cannot be read, or when no rotation
    separates the two groups along the axis (interleaved pads) — the caller
    then asserts nothing about orientation rather than guessing one."""
    k = 0 if axis == "x" else 1
    best: dict | None = None
    for rot in _ROTATIONS:
        try:
            centres = pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot)
        except (KeyError, TypeError):
            return None
        rects = []
        for pads in (low_pads, high_pads):
            got = [pad_rect_world(part, pad, centres[str(pad)], rot)
                   for pad in pads if str(pad) in centres]
            got = [r for r in got if r is not None]
            if not got:
                return None
            rects.append(got)
        low_max = max(r[k + 2] for r in rects[0])
        high_min = min(r[k] for r in rects[1])
        gap = high_min - low_max
        if best is None or gap > best["gap"] + 1e-9:
            best = {"rot": rot, "gap": gap, "mid": (low_max + high_min) / 2.0,
                    "court": courtyard_rect_world(part, at=(0.0, 0.0),
                                                  rot_deg=rot)}
    return best if best is not None and best["gap"] > 0 else None


@dataclass
class _Barrier:
    ref: str
    part: object
    pair: tuple[str, str]            # sorted
    pads_of: dict[str, list[str]]    # domain -> the pads of its side(s)


def _classify_barriers(circuit, ruleset, barrier_refs, domains, warnings):
    """Split the barrier parts into those bridging a pair of placed domains
    (``_Barrier``), those touching one (``{ref: domain}``), and refuse one
    touching three."""
    by_ref = {p.ref: p for p in circuit.parts}
    have = set(domains)
    bridging: list[_Barrier] = []
    single: dict[str, str] = {}
    for ref in barrier_refs:
        part = by_ref[ref]
        side_doms = barrier_side_domains(circuit, ruleset, part)
        touched = sorted(set().union(*side_doms) & have) if side_doms else []
        if len(touched) > 2 or any(len(s & have) > 1 for s in side_doms):
            msg = (f"barrier {ref} touches isolation domains {touched} — one "
                   f"part cannot straddle two corridors, and a side bonded to "
                   f"two domains is a bridge, not a barrier. Split it into one "
                   f"barrier per domain pair (a multi-output supply: one "
                   f"isolation_rating part per isolated output).")
            raise IsolationFloorplanError(
                msg, detail={"barrier": ref, "domains": touched,
                             "sides": [sorted(s) for s in side_doms]})
        if len(touched) == 2:
            rating = getattr(part, "isolation_rating", None)
            sides = [list(s) for s in (getattr(rating, "sides", None) or [])]
            pads_of: dict[str, list[str]] = {}
            for group, doms in zip(sides, side_doms, strict=False):
                for dom in doms & have:
                    pads_of.setdefault(dom, []).extend(str(p) for p in group)
            bridging.append(_Barrier(ref=ref, part=part,
                                     pair=(touched[0], touched[1]),
                                     pads_of=pads_of))
        elif len(touched) == 1:
            single[ref] = touched[0]
            warnings.append(
                f"barrier {ref} touches only domain {touched[0]} among the "
                f"domains that own parts — it bridges nothing the floorplan "
                f"can see, so it is confined to {touched[0]}'s region rather "
                f"than pinned across a corridor")
        else:
            warnings.append(
                f"barrier {ref} touches no net of a domain that owns parts — "
                f"not assigned to a region")
    return bridging, single


# --- the tree ---------------------------------------------------------------


def _barrier_tree_edges(domains, bridging, need) -> tuple[list[frozenset], list[frozenset]]:
    """``(barrier_edges, virtual_edges)`` forming one spanning tree.

    The barrier graph must be a forest — a cycle refuses by name. Components
    with no barrier between them are joined by a *virtual* edge on the pair
    with the smallest requirement, so the boundary nobody bridges is the cheap
    one."""
    parent = {d: d for d in domains}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    edges: list[frozenset] = []
    for pair in sorted({b.pair for b in bridging}):
        ra, rb = find(pair[0]), find(pair[1])
        if ra == rb:
            bridged = sorted({b.pair for b in bridging})
            msg = (f"isolation barrier graph has a cycle: the barrier pairs "
                   f"{[list(p) for p in bridged]} close a loop at "
                   f"{pair[0]}/{pair[1]}. The region tree gives each domain "
                   f"one boundary with its parent; a loop needs three regions "
                   f"meeting at a T-junction corridor with a barrier on each "
                   f"arm, which this planner does not build. Refusing rather "
                   f"than dropping one barrier's corridor.")
            raise IsolationFloorplanError(
                msg, detail={"domains": list(domains),
                             "barrier_pairs": [list(p) for p in bridged],
                             "reason": "barrier_graph_cycle"})
        parent[ra] = rb
        edges.append(frozenset(pair))

    virtual: list[frozenset] = []
    while True:
        roots = {find(d) for d in domains}
        if len(roots) == 1:
            break
        main = find(domains[0])
        a, b = min(((x, y) for x in domains if find(x) == main
                    for y in domains if find(y) != main),
                   key=lambda xy: (need(*xy), xy))
        parent[find(b)] = main
        virtual.append(frozenset((a, b)))
    return edges, virtual


def _rootings(domains, edges):
    """Every rooted, child-ordered version of the tree — ``(root, children)``."""
    adj: dict[str, list[str]] = {d: [] for d in domains}
    for e in edges:
        a, b = sorted(e)
        adj[a].append(b)
        adj[b].append(a)
    for root in domains:
        order: list[tuple[str, list[str]]] = []
        stack = [(root, None)]
        while stack:
            node, par = stack.pop()
            kids = sorted(n for n in adj[node] if n != par)
            order.append((node, kids))
            stack.extend((k, node) for k in kids)
        choices = [list(permutations(kids)) for _, kids in order]
        for combo in islice(product(*choices), _MAX_ORDERINGS):
            yield root, {node: tuple(perm)
                         for (node, _), perm in zip(order, combo, strict=True)}


class _Solver:
    """Sizes and cuts one rooted tree, in (u, v) — ``u`` the stacking axis.

    ``f`` scales every corridor and ``g`` every part demand; both are 1.0 for a
    real plan. They exist for the refusal: the slot proposals are drawn on the
    layout the outline *can* give, which is this one with the corridors (and,
    if even that does not fit, the demands) shrunk until it does.
    """

    def __init__(self, root, children, demand, need, barrier_len, *,
                 f: float = 1.0, g: float = 1.0):
        self.root, self.children = root, children
        self.demand, self.need, self.barrier_len = demand, need, barrier_len
        self.f, self.g = f, g
        self._sub: dict[str, list[str]] = {}
        self._min_v: dict[str, float] = {}

    def cut(self, a: str, b: str) -> float:
        return self.f * self.need(a, b)

    def subtree(self, n: str) -> list[str]:
        if n not in self._sub:
            self._sub[n] = [n] + [d for c in self.children[n]
                                  for d in self.subtree(c)]
        return self._sub[n]

    def sibling_cuts(self, n: str) -> list[tuple[float, tuple[str, str] | None]]:
        """Width of the cut after each child but the last, with the pair that
        set it. Sized for EVERY pair on opposite sides of the cut, not only the
        two cells that touch it — conservative, and what makes the partition
        correct without reasoning about what a middle cell contributes."""
        kids = self.children[n]
        out = []
        for k in range(len(kids) - 1):
            lo = [d for c in kids[:k + 1] for d in self.subtree(c)]
            hi = [d for c in kids[k + 1:] for d in self.subtree(c)]
            w, pair = max(((self.cut(a, b), (a, b)) for a in lo for b in hi),
                          key=lambda t: (t[0], t[1]))
            out.append((w, pair if w > 0 else None))
        return out

    # Hooks for the SR-2609 T-junction (``isolation_junction``): a sibling cut a
    # barrier bridges, and the length of board it needs beyond the strip. The
    # region tree has neither, so the defaults leave its outputs unchanged.
    def _sibling_kind(self, n: str, i: int) -> str:
        return "separation"

    def _stretch_need(self, n: str) -> float:
        return 0.0

    def _record_strip(self, n: str, u_strip_end: float, u_end: float) -> None:
        return None

    def _edge_len(self, n: str, c: str) -> float:
        return self.g * self.barrier_len.get(frozenset((n, c)), 0.0)

    def min_v(self, n: str) -> float:
        if n not in self._min_v:
            own = self.g * self.demand.get(n, (0.0, 0.0))[1]
            kids = self.children[n]
            tot = (sum(max(self.min_v(c), self._edge_len(n, c)) for c in kids)
                   + sum(w for w, _ in self.sibling_cuts(n)))
            self._min_v[n] = max(own, tot)
        return self._min_v[n]

    def _area(self, n: str) -> float:
        return sum(self.demand.get(d, (0.0, 0.0))[0] for d in self.subtree(n))

    def cells(self, n: str, v_ext: float):
        """``[(child, v_lo, v_hi)]`` offsets within the node's cell, or ``None``
        when the children's minimum heights plus the cuts do not fit."""
        kids = self.children[n]
        cuts = [w for w, _ in self.sibling_cuts(n)]
        mins = [max(self.min_v(c), self._edge_len(n, c)) for c in kids]
        slack = v_ext - sum(cuts) - sum(mins)
        if slack < -_EPS:
            return None
        areas = [self._area(c) for c in kids]
        total = sum(areas)
        out, v = [], 0.0
        for i, c in enumerate(kids):
            share = areas[i] / total if total > 0 else 1.0 / len(kids)
            h = mins[i] + max(0.0, slack) * share
            out.append((c, v, v + h))
            v += h + (cuts[i] if i < len(cuts) else 0.0)
        return out

    def strip_min(self, n: str, v_ext: float, anc) -> float:
        """Minimum u-extent of ``n``'s own strip in a cell ``v_ext`` tall.

        ``anc`` is ``[(ancestor, distance from its strip to n's strip)]``. A
        child of ``n`` must clear every ancestor's pair requirement; when the
        corridors in between do not already add up to it, ``n``'s strip is
        what widens — never a barrier corridor, which a barrier has to span.
        """
        area, big = self.demand.get(n, (0.0, 0.0))
        w = self.g * max(big, area / (v_ext * _PACK_EFFICIENCY)
                         if v_ext > 0 else float("inf"))
        for c in self.children[n]:
            for (a, dist) in anc:
                w = max(w, self.cut(a, c) - dist - self.cut(n, c))
        return w

    def _child_anc(self, n: str, c: str, w: float, anc):
        step = w + self.cut(n, c)
        return [*((a, d + step) for a, d in anc), (n, self.cut(n, c))]

    def measure(self, n: str, v_ext: float, anc=()) -> float:
        """Minimum u-extent of ``n``'s whole subtree in a cell ``v_ext`` tall."""
        if v_ext < self.min_v(n) - _EPS:
            return float("inf")
        w = self.strip_min(n, v_ext, anc)
        if not self.children[n]:
            return w
        cells = self.cells(n, v_ext)
        if cells is None:
            return float("inf")
        return w + max([*(self.cut(n, c)
                          + self.measure(c, hi - lo, self._child_anc(n, c, w, anc))
                          for c, lo, hi in cells), self._stretch_need(n)])

    def layout(self, n: str, cell, anc, regions: dict, cuts: list) -> None:
        """Assign ``n``'s subtree to ``cell`` (``u0, u1, v0, v1``). Appends
        ``(kind, a, b, governing, (u0, u1, v0, v1))`` to ``cuts``."""
        u0, u1, v0, v1 = cell
        kids = self.children[n]
        if not kids:
            regions[n] = cell
            return
        w_min = self.strip_min(n, v1 - v0, anc)
        cells = self.cells(n, v1 - v0) or []
        subs = [self.measure(c, hi - lo, self._child_anc(n, c, w_min, anc))
                for c, lo, hi in cells]
        beyond = max([*(self.cut(n, c) + m
                        for (c, _, _), m in zip(cells, subs, strict=True)),
                      self._stretch_need(n)])
        slack = max(0.0, (u1 - u0) - w_min - beyond)
        denom = w_min + max(subs)
        w = w_min + slack * (w_min / denom if denom > 0 else 0.5)
        regions[n] = (u0, u0 + w, v0, v1)
        self._record_strip(n, u0 + w, u1)
        for i, (c, lo, hi) in enumerate(cells):
            cu = self.cut(n, c)
            cuts.append(("barrier", n, c, (n, c),
                         (u0 + w, u0 + w + cu, v0 + lo, v0 + hi)))
            self.layout(c, (u0 + w + cu, u1, v0 + lo, v0 + hi),
                        self._child_anc(n, c, w, anc), regions, cuts)
            if i + 1 < len(cells):
                _, pair = self.sibling_cuts(n)[i]
                cuts.append((self._sibling_kind(n, i), c, cells[i + 1][0], pair,
                             (u0 + w, u1, v0 + hi, v0 + cells[i + 1][1])))


# --- the planner ------------------------------------------------------------


def _xy(axis: str, uv) -> tuple[float, float, float, float]:
    u0, u1, v0, v1 = uv
    return (u0, v0, u1, v1) if axis == "x" else (v0, u0, v1, u1)


def _uv_extents(rect, axis: str, margin_mm: float):
    x0, y0, x1, y1 = (float(v) for v in rect)
    x0, y0, x1, y1 = x0 + margin_mm, y0 + margin_mm, x1 - margin_mm, y1 - margin_mm
    return (x0, x1, y0, y1) if axis == "x" else (y0, y1, x0, x1)


def _search(domains, edges, demand, need, barrier_len, cell, *, f=1.0, g=1.0):
    """The best rooting for one axis: ``(key, solver, need_u, need_v)``.

    Feasible candidates sort first; among them the one spending the least
    creepage on separation corridors (boundaries no barrier bridges), then the
    one with the fewest such boundaries at all, then the most compact.
    Infeasible ones sort by shortfall, so the refusal reports the layout that
    came closest."""
    u0, u1, v0, v1 = cell
    best = None
    for root, children in _rootings(domains, edges):
        s = _Solver(root, children, demand, need, barrier_len, f=f, g=g)
        need_v = s.min_v(root)
        need_u = s.measure(root, v1 - v0) if need_v <= (v1 - v0) + _EPS else float("inf")
        short_v = max(0.0, need_v - (v1 - v0))
        short_u = 0.0 if need_u <= (u1 - u0) + _EPS else need_u - (u1 - u0)
        spent = sum(w for n in domains for w, _ in s.sibling_cuts(n))
        abutting = sum(max(0, len(k) - 1) for k in children.values())
        order = tuple((n, children[n]) for n in sorted(children))
        key = (short_v > _EPS or short_u > _EPS, round(short_v, 6),
               round(short_u, 6), round(spent, 6), abutting,
               round(need_u, 6), root, order)
        if best is None or key < best[0]:
            best = (key, s, need_u, need_v)
    return best


def plan_multi_domain_regions(circuit, ruleset, *, pdomain, barriers, warnings,
                              rect, axis: str = "x", margin_mm: float = 0.0,
                              slot_width_mm: float = MIN_SLOT_WIDTH_MM,
                              ) -> IsolationFloorplan:
    """Partition ``rect`` for three or more net-owning domains — see the module
    docstring. Called by :func:`.isolation_layout.plan_isolation_regions`,
    which owns the argument validation and the domain membership."""
    domains = sorted(set(pdomain.values()))
    rules = _pair_rules(ruleset, domains)
    warnings = list(warnings)
    if not rules:
        return IsolationFloorplan(
            corridor=None, board_rect=rect, part_domain=pdomain,
            barrier_refs=barriers,
            warnings=[*warnings, (
                f"domains {domains} own parts but the rule set derived no "
                f"spacing rule for any pair (functional insulation, or the "
                f"pairs are undeclared) — no corridor is required, so no "
                f"region partition was imposed")])

    def need(a: str, b: str) -> float:
        r = rules.get(frozenset((a, b)))
        return float(r.creepage_mm) if r is not None else 0.0

    bridging, single = _classify_barriers(circuit, ruleset, barriers, domains,
                                          warnings)
    try:
        edges, virtual = _barrier_tree_edges(domains, bridging, need)
    except IsolationFloorplanError as err:
        if (err.detail or {}).get("reason") != "barrier_graph_cycle":
            raise
        # SR-2609: a cycle is not a tree — the T-junction planner draws the ones
        # a junction can hold and refuses the rest by name.
        from silkroute.authoring.authoring.isolation_junction import plan_junction_regions
        return plan_junction_regions(
            circuit, ruleset, domains=domains, rules=rules, need=need,
            bridging=bridging, single=single, pdomain=pdomain,
            barriers=barriers, warnings=warnings, rect=rect, axis=axis,
            margin_mm=margin_mm, slot_width_mm=slot_width_mm)
    demand = _domain_demand(circuit, pdomain)

    # How much corridor LENGTH each barrier edge needs: its barriers stacked
    # along it. Orientation flips by 180° with the rooting, which does not
    # change a courtyard's extent across the stacking axis.
    posed, barrier_len = _barrier_lengths(bridging, axis)

    cell = _uv_extents(rect, axis, margin_mm)
    tree_edges = edges + virtual
    key, solver, need_u, need_v = _search(domains, tree_edges, demand, need,
                                          barrier_len, cell)
    if key[0]:
        raise _does_not_fit(domains, tree_edges, demand, need, barrier_len,
                            rules, rect, axis, margin_mm, slot_width_mm,
                            solver, need_u, need_v)
    tree = {"root": solver.root,
            "children": {n: list(k) for n, k in sorted(solver.children.items())},
            "barrier_pairs": sorted(sorted(e) for e in edges),
            "unbridged_pairs": sorted(sorted(e) for e in virtual)}
    return _assemble(solver, cell, tree, rules=rules, bridging=bridging,
                     single=single, posed=posed, pdomain=pdomain,
                     barriers=barriers, warnings=warnings, rect=rect,
                     axis=axis, slot_width_mm=slot_width_mm)


def _barrier_lengths(bridging, axis: str):
    """``(posed, barrier_len)``: each barrier oriented across a corridor cut
    along ``axis``, and how much corridor LENGTH each pair's barriers need
    stacked along it."""
    posed: dict[str, dict | None] = {}
    barrier_len: dict[frozenset, float] = {}
    for b in bridging:
        lo, hi = b.pair
        fit = (_oriented(b.part, b.pads_of[lo], b.pads_of[hi], axis)
               if len(b.pads_of) == 2 else None)
        posed[b.ref] = fit
        if fit is not None:
            c = fit["court"]
            ext = (c[3] - c[1]) if axis == "x" else (c[2] - c[0])
        else:
            ext = 2.0 * max(courtyard_size_half_extents(b.part))
        key = frozenset(b.pair)
        barrier_len[key] = barrier_len.get(key, 0.0) + ext
    return posed, barrier_len


# A sibling cut a barrier bridges (SR-2609): a barrier corridor, cut across the
# OTHER axis from the node/child ones.
_CUT_KINDS = {"barrier": (False, "barrier"), "separation": (True, "separation"),
              "sibling_barrier": (True, "barrier")}


def _assemble(solver, cell, tree, *, rules, bridging, single, posed, pdomain,
              barriers, warnings, rect, axis, slot_width_mm):
    """Cut the chosen layout, measure every ruled pair, and pin the
    barriers — the part of the plan the region tree and the T-junction share."""
    regions_uv: dict[str, tuple] = {}
    cuts: list = []
    solver.layout(solver.root, cell, [], regions_uv, cuts)
    domain_regions = {d: _xy(axis, uv) for d, uv in regions_uv.items()}
    _verify_separation(domain_regions, rules)

    by_pair: dict[frozenset, list[_Barrier]] = {}
    for b in bridging:
        by_pair.setdefault(frozenset(b.pair), []).append(b)
    perp = "y" if axis == "x" else "x"
    corridors: list[PairCorridor] = []
    for cut_kind, a, b, governing, uv in cuts:
        across, kind = _CUT_KINDS[cut_kind]
        r = rules.get(frozenset(governing)) if governing else None
        lo, hi = (uv[2], uv[3]) if across else (uv[0], uv[1])
        refs = (tuple(x.ref for x in by_pair.get(frozenset((a, b)), ()))
                if kind == "barrier" else ())
        corridors.append(PairCorridor(
            axis=perp if across else axis, width_mm=round(hi - lo, 9), lo=lo, hi=hi,
            rect_mm=_xy(axis, uv), domains=(a, b),
            creepage_mm=r.creepage_mm if r else 0.0,
            clearance_mm=r.clearance_mm if r else 0.0,
            row_source=r.row_source if r else "", kind=kind,
            barrier_refs=refs, governing=tuple(governing) if governing else None))

    for c in corridors:
        if c.kind == "separation" and c.width_mm <= _EPS:
            warnings.append(
                f"domains {c.domains[0]} and {c.domains[1]} share a boundary "
                f"with NO corridor: no isolation pair across it derived a "
                f"spacing rule (undeclared, or functional insulation). If "
                f"those domains need separating, declare the pair — the "
                f"floorplan does not invent a requirement")
    barrier_corridors = [c for c in corridors if c.kind == "barrier"]
    plan = MultiDomainFloorplan(
        corridor=max(barrier_corridors, key=lambda c: c.width_mm, default=None),
        board_rect=tuple(float(v) for v in rect),
        domain_regions=domain_regions, part_domain=pdomain,
        barrier_refs=barriers, warnings=warnings, corridors=corridors,
        axis=axis, tree=tree)
    for ref, dom in pdomain.items():
        plan.regions[ref] = domain_regions[dom]
    for ref, dom in single.items():
        plan.regions[ref] = domain_regions[dom]
    _pin_barriers(plan, bridging, posed, solver, slot_width_mm)
    return plan


def _verify_separation(domain_regions, rules) -> None:
    """Measure every ruled pair's region-to-region gap. The construction is
    meant to guarantee it; a partition that is meant to be right and is not
    checked is how a safety distance goes missing."""
    short = []
    for key, r in sorted(rules.items(), key=lambda kv: sorted(kv[0])):
        a, b = sorted(key)
        gap = rect_gap(domain_regions[a], domain_regions[b])
        if gap < r.creepage_mm - 1e-6:
            short.append({"domains": [a, b], "gap_mm": round(gap, 4),
                          "required_mm": r.creepage_mm})
    if short:
        msg = (f"isolation partition failed its own separation check: {short}. "
               f"This is a planner defect, not a property of the board — "
               f"refusing rather than handing the placer regions closer than "
               f"the derived creepage.")
        raise IsolationFloorplanError(msg, detail={"short": short})


def _pin_barriers(plan: MultiDomainFloorplan, bridging, posed, solver,
                  slot_width_mm: float) -> None:
    """Pin every bridging barrier across the corridor of ITS pair, or refuse
    when its pad sides sit closer than that pair's creepage.

    Each barrier is oriented across ITS corridor's own axis — a junction arm
    (SR-2609) runs the other way from the node/child corridors — and stacked
    along the stretch ``solver.stretch`` names for its pair when there is one
    (the part of a junction arm where the two regions actually face)."""
    stretch = getattr(solver, "stretch", {})
    by_pair = {frozenset(c.domains): c for c in plan.corridors
               if c.kind == "barrier"}
    stacked: dict[frozenset, float] = {}
    too_narrow: list[tuple[_Barrier, float, PairCorridor]] = []
    for b in sorted(bridging, key=lambda x: x.ref):
        corridor = by_pair[frozenset(b.pair)]
        low, high = corridor.domains          # parent (low u), child (high u)
        axis = corridor.axis
        fit = posed.get(b.ref)
        if fit is not None and (low != b.pair[0] or axis != plan.axis):
            # ``posed`` was built with the sorted pair's first domain low,
            # across the plan's axis; this corridor has it otherwise.
            fit = _oriented(b.part, b.pads_of[low], b.pads_of[high], axis)
        x0, y0, x1, y1 = corridor.rect_mm
        along0, along1 = stretch.get(frozenset(b.pair),
                                     (y0, y1) if axis == "x" else (x0, x1))
        if fit is None:
            hw, hh = courtyard_size_half_extents(b.part)
            half = hw if axis == "x" else hh
            lo, hi = (corridor.centre - half - _STRADDLE_TOLERANCE_MM,
                      corridor.centre + half + _STRADDLE_TOLERANCE_MM)
            plan.regions[b.ref] = _xy(axis, (lo, hi, along0, along1))
            plan.warnings.append(
                f"barrier {b.ref} could not be oriented: its footprint is "
                f"unknown, or no rotation puts its {low} pads on one side of "
                f"the corridor and its {high} pads on the other. Confined to "
                f"the corridor band with the rotation left to the placer — "
                f"which way round it faces is NOT guaranteed")
        else:
            c = fit["court"]
            cu0, cu1, cv0, cv1 = ((c[0], c[2], c[1], c[3]) if axis == "x"
                                  else (c[1], c[3], c[0], c[2]))
            origin_u = corridor.centre - fit["mid"]
            key = frozenset(b.pair)
            total = solver.barrier_len.get(key, 0.0)
            n_here = len(corridor.barrier_refs)
            pad = max(0.0, (along1 - along0) - total) / (n_here + 1)
            start = along0 + pad + stacked.get(key, 0.0)
            stacked[key] = stacked.get(key, 0.0) + (cv1 - cv0) + pad
            origin_v = start - cv0
            ox, oy = (origin_u, origin_v) if axis == "x" else (origin_v, origin_u)
            t = _STRADDLE_TOLERANCE_MM
            plan.regions[b.ref] = _xy(axis, (origin_u + cu0 - t, origin_u + cu1 + t,
                                             along0, along1))
            plan.barrier_poses[b.ref] = {
                "x_mm": ox, "y_mm": oy, "rotation_deg": fit["rot"],
                "domains": [low, high], "corridor_mm": corridor.width_mm,
                "pad_side_gap_mm": round(fit["gap"], 4)}
        span = barrier_side_gap_mm(b.part)
        w = corridor.width_mm
        if span is not None and span < w - _EPS:
            too_narrow.append((b, span, corridor))
            continue
        measured = fit["gap"] if fit is not None else None
        if measured is not None and measured < w - _EPS:
            plan.warnings.append(
                f"barrier {b.ref} declares a CERTIFIED {span:g} mm creepage, "
                f"but its {low} and {high} pads sit {measured:.2f} mm apart on "
                f"the board — below the {w:g} mm {low}/{high} rule. Its pads "
                f"therefore sit INSIDE the corridor: expect iso_* violations "
                f"on {b.ref}'s own terminals (record the exemption with "
                f"check_routed_isolation(certified_barriers=…)), and keep "
                f"{low}/{high} copper {w:g} mm from the far side's pads — the "
                f"regions alone no longer guarantee it. Or cut the proposed "
                f"slot under the package.")
            plan.proposals.append(_slot_under(b, plan, measured, corridor,
                                              slot_width_mm))
    if not too_narrow:
        return
    proposals = [_slot_under(nb, plan, span, c, slot_width_mm)
                 for nb, span, c in too_narrow]
    listing = ", ".join(
        f"{nb.ref} ({span:.2f} mm between pad sides, {c.domains[0]}/"
        f"{c.domains[1]} needs {c.width_mm:g} mm)" for nb, span, c in too_narrow)
    msg = (f"barrier part(s) cannot span the creepage their own pair requires: "
           f"{listing}. A package whose two pad sides sit closer than the "
           f"required creepage has no placement that puts them the required "
           f"distance apart — this is a part-selection verdict, not a "
           f"placement one. Three legal moves: pick a wide-body barrier, "
           f"declare the part's CERTIFIED creepage in its isolation_rating, "
           f"or cut a routed slot under the package (proposal attached). "
           f"{_PROVENANCE}")
    raise IsolationFloorplanError(
        msg, proposals=proposals,
        detail={"barriers": {nb.ref: span for nb, span, _ in too_narrow},
                "corridor_mm": {nb.ref: c.width_mm for nb, _, c in too_narrow},
                "plan": plan.as_dict()})


def _slot_rect(corridor_rect, cut_axis: str, width: float):
    """A slot down the centreline of a corridor, a land bridge of one slot
    width left at each end so the board stays one piece."""
    x0, y0, x1, y1 = corridor_rect
    if cut_axis == "x":
        cx = (x0 + x1) / 2.0
        a, b = y0 + width, y1 - width
        if a >= b:
            a = b = (y0 + y1) / 2.0
        return (cx - width / 2.0, a, cx + width / 2.0, b)
    cy = (y0 + y1) / 2.0
    a, b = x0 + width, x1 - width
    if a >= b:
        a = b = (x0 + x1) / 2.0
    return (a, cy - width / 2.0, b, cy + width / 2.0)


def _slot_under(b: _Barrier, plan, along_mm, corridor,
                slot_width_mm) -> CreepageSlotProposal:
    """A slot under a barrier package whose pad sides are closer than the
    creepage of the pair it bridges — under the package, not the whole
    corridor: it is the part's own gap that is short."""
    width = max(float(slot_width_mm), MIN_SLOT_WIDTH_MM)
    ref = b.ref
    x0, y0, x1, y1 = plan.regions[ref]
    pose = plan.barrier_poses.get(ref)
    if pose is not None:
        x0, y0, x1, y1 = courtyard_rect_world(
            b.part, at=(pose["x_mm"], pose["y_mm"]),
            rot_deg=pose["rotation_deg"])
    if corridor.axis == "x":
        slot = (corridor.centre - width / 2.0, y0, corridor.centre + width / 2.0, y1)
    else:
        slot = (x0, corridor.centre - width / 2.0, x1, corridor.centre + width / 2.0)
    lo, hi = corridor.domains
    return CreepageSlotProposal(
        name=f"iso_creepage_slot_{ref}", rect_mm=slot, width_mm=width,
        reason=(f"barrier {ref} has {along_mm:.2f} mm between its {lo} and "
                f"{hi} pad sides, less than the {corridor.width_mm:g} mm "
                f"creepage that pair requires. A slot under the package "
                f"between its two pad sides lengthens the surface path so the "
                f"pads can stay where the footprint puts them. Verify the "
                f"package's own certified creepage/DTI covers the requirement "
                f"too — a board slot cannot fix an under-rated part."),
        required_creepage_mm=corridor.width_mm,
        achievable_creepage_mm=round(along_mm, 4))


def _does_not_fit(domains, tree_edges, demand, need, barrier_len, rules, rect,
                  axis, margin_mm, slot_width_mm, solver, need_u, need_v,
                  search=None) -> IsolationFloorplanError:
    """The refusal for an outline too small, with one slot proposal per
    corridor drawn on the layout the outline CAN give. ``search`` replaces
    :func:`_search` for the T-junction planner (SR-2609), same signature."""
    find = search or _search
    cell = _uv_extents(rect, axis, margin_mm)
    span_u, span_v = cell[1] - cell[0], cell[3] - cell[2]

    def fits(f, g):
        return not find(domains, tree_edges, demand, need, barrier_len,
                           cell, f=f, g=g)[0][0]

    def bisect(test):
        lo, hi = 0.0, 1.0
        for _ in range(40):
            mid = (lo + hi) / 2.0
            lo, hi = (mid, hi) if test(mid) else (lo, mid)
        return lo

    f, g = 0.0, 1.0
    if fits(0.0, 1.0):
        f = bisect(lambda x: fits(x, 1.0))
    else:
        g = bisect(lambda x: fits(0.0, x))
    _, shrunk, _, _ = find(domains, tree_edges, demand, need, barrier_len,
                              cell, f=f, g=g)
    regions_uv: dict = {}
    cuts: list = []
    shrunk.layout(shrunk.root, cell, [], regions_uv, cuts)
    width = max(float(slot_width_mm), MIN_SLOT_WIDTH_MM)
    perp = "y" if axis == "x" else "x"
    proposals = []
    for kind, a, b, governing, uv in cuts:
        r = rules.get(frozenset(governing)) if governing else None
        if r is None:
            continue
        lo, hi = sorted((a, b))
        proposals.append(CreepageSlotProposal(
            name=f"iso_creepage_slot_{lo}_{hi}",
            rect_mm=_slot_rect(_xy(axis, uv),
                               perp if _CUT_KINDS[kind][0] else axis, width),
            width_mm=width,
            reason=(f"the outline cannot give the {r.creepage_mm:g} mm "
                    f"creepage corridor the {r.domain_a}/{r.domain_b} pair "
                    f"requires ({r.insulation} @ {r.working_voltage_v:g} V) at "
                    f"the {a}/{b} boundary. A slot along that boundary forces "
                    f"the surface path around its ends, buying creepage "
                    f"without buying area. Clearance (through air) is NOT "
                    f"affected by a slot and still needs {r.clearance_mm:g} mm."),
            required_creepage_mm=r.creepage_mm,
            achievable_creepage_mm=round(f * r.creepage_mm, 4)))

    other = "y" if axis == "x" else "x"
    other_fits = not find(domains, tree_edges, demand, need, barrier_len,
                             _uv_extents(rect, other, margin_mm))[0][0]
    perp = "y" if axis == "x" else "x"
    need_txt = ("more than any stacking extent can give at this height"
                if need_u == float("inf") else f"{need_u:.2f} mm")
    msg = (f"isolation floorplan does not fit: the best region tree for "
           f"domains {domains} (root {solver.root}) needs {need_txt} of "
           f"{axis}-extent and {need_v:.2f} mm of {perp}-extent including its "
           f"creepage corridors, but the outline gives {span_u:.2f} mm x "
           f"{span_v:.2f} mm — short by "
           f"{max(0.0, (need_u - span_u) if need_u != float('inf') else 0.0):.2f}"
           f" mm along {axis} and {max(0.0, need_v - span_v):.2f} mm along "
           f"{perp}. The corridors fit at {f * 100:.0f} % of their derived "
           f"width"
           + ("" if g >= 1.0 else f" only with the parts' own area cut to "
                                  f"{g * 100:.0f} %")
           + (f"; stacking along {other} instead WOULD fit (pass axis="
              f"{other!r})" if other_fits else "")
           + f". Widening the board or shrinking a corridor are the two "
             f"obvious moves and only one of them is legal; the third is to "
             f"buy the surface path with routed slots (one proposal per "
             f"corridor attached). {_PROVENANCE}")
    return IsolationFloorplanError(
        msg, proposals=proposals,
        detail={"domains": list(domains), "axis": axis,
                "span_mm": span_u, "perp_mm": span_v,
                "need_mm": None if need_u == float("inf") else round(need_u, 4),
                "need_perp_mm": round(need_v, 4),
                "corridor_mm": {"/".join(sorted(k)): r.creepage_mm
                                for k, r in sorted(rules.items(),
                                                   key=lambda kv: sorted(kv[0]))},
                "corridor_scale": round(f, 4), "demand_scale": round(g, 4),
                "shortfall_mm": round(
                    max(0.0, (need_u - span_u) if need_u != float("inf")
                        else 0.0) + max(0.0, need_v - span_v), 4),
                "tree": {"root": solver.root,
                         "children": {n: list(k) for n, k
                                      in sorted(solver.children.items())}},
                "other_axis_fits": other_fits})


# --- corridor verification --------------------------------------------------


def check_corridors_clear(plan: MultiDomainFloorplan, circuit, placement=None, *,
                          positions=None, rotations=None) -> dict:
    """Is every corridor of the region tree free of everything but the barrier
    parts pinned across it? The N-domain twin of
    :func:`.isolation_layout.check_corridor_clear`, which delegates here.

    Returns ``{ok, intruders, checked, corridor, corridors}``; each intruder
    names the corridor (``domains``, ``kind``) it sits in."""
    if positions is None:
        positions = dict(getattr(placement, "positions", {}) or {})
    if rotations is None:
        rotations = dict(getattr(placement, "rotations", {}) or {})
    by_ref = {p.ref: p for p in circuit.parts}
    live = [c for c in plan.corridors if c.width_mm > _EPS]
    intruders: list[dict] = []
    checked = 0
    for ref, pos in sorted(positions.items()):
        part = by_ref.get(ref)
        if part is None:
            continue
        checked += 1
        x0, y0, x1, y1 = courtyard_rect_world(part, at=pos,
                                              rot_deg=rotations.get(ref))
        for c in live:
            if ref in c.barrier_refs:
                continue
            cx0, cy0, cx1, cy1 = c.rect_mm
            if x1 > cx0 + _EPS and x0 < cx1 - _EPS and y1 > cy0 + _EPS and y0 < cy1 - _EPS:
                intruders.append({
                    "ref": ref, "domain": plan.part_domain.get(ref),
                    "courtyard": [x0, y0, x1, y1],
                    "corridor_domains": list(c.domains), "kind": c.kind,
                    "detail": (f"{ref} courtyard overlaps the {c.width_mm:g} mm "
                               f"{c.kind} corridor between {c.domains[0]} and "
                               f"{c.domains[1]}")})
    return {"ok": not intruders, "checked": checked, "intruders": intruders,
            "corridor": plan.corridor.as_dict() if plan.corridor else None,
            "corridors": [c.as_dict() for c in live]}


def write_constraints_sidecar(fixed, path) -> str:
    """Write a plan's constraints as the ``.constraints.json`` sidecar
    ``place_board`` reads (``constraints.load_constraints``'s schema). Serves
    the two-domain plan as well: it is the hand-off, not the algorithm."""
    import json

    from silkroute.core.constraints import SCHEMA_VERSION

    entries = []
    for ref, c in sorted(fixed.items()):
        e: dict = {"ref": ref}
        if c.x_mm is not None and c.y_mm is not None:
            e["x_mm"], e["y_mm"] = c.x_mm, c.y_mm
        if c.rotation_deg is not None:
            e["rotation_deg"] = c.rotation_deg
        if c.region is not None:
            e["region"] = list(c.region)
        e["lock"] = bool(c.lock)
        e["reason"] = c.reason
        entries.append(e)
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps({"version": SCHEMA_VERSION, "fixed": entries},
                              indent=2) + "\n")
    return str(dst)


__all__ = [
    "MultiDomainFloorplan",
    "PairCorridor",
    "barrier_side_domains",
    "check_corridors_clear",
    "plan_multi_domain_regions",
    "write_constraints_sidecar",
]
