"""SR-2947 — which pose each back-side decoupler takes, planned for the whole array.

:func:`decap_underside.plan_under` used to place the caps one at a time in ref
order, each at its nearest pose that fits (:func:`decap_underside._fit_one`).
Every cap had a pose with its supply pad within one pitch of its ball's via
site when it was alone under the array, yet on the TFBGA-216 fixture 13 of 23
did not get one: an earlier cap took the room. This module plans the caps
together and keeps that plan only when it is at least as good. It is opt-in
(``board.backside_decoupler_plan: "pitch_first"``): on the SR-2549 fixtures the
denser packing near the balls left the fanout fewer escapes and the routed
boards worse (b 17 open against 3, c fab-vetoed against 13 open / 0 errors;
``design/router_bench/2026-11-25-2947-cap-pose-pitch.md``).

The ref-order placement takes only poses the fanout's cap step sees (SR-2986,
:func:`_fit_seen`): a cap that fits only hanging a pad past that box is left
``unfit`` and placed on the top side, as a cap with no room is.

1. **Which ball (an inferred cap only).** A cap whose ``decouples`` was
   inferred (SR-2709) and lands on a ball another cap already decouples is moved
   to another load ball of its rail on the same array (``decap_infer``'s load
   pins — a ``power_in`` ball, never a strap tied to the rail) that has a via
   site: the one with the fewest caps, then the most supply-in-pitch poses on
   an empty field. A move to a ball that ends up as shared as the one left is
   made only for more such poses. A declared ``decouples`` is never moved.
2. **Pitch-first assignment.** Each cap's candidates are the poses that put its
   supply pad within one pitch of its ball's via site (on an empty field).
   :class:`_Search` looks for the most caps that can all take a candidate with
   no two courtyards closer than ``gap_mm``, then the most of those with the
   ground pad in reach of a ground via site (SR-2924): depth first, the cap with
   the fewest candidates left branched first, its candidates in the order that
   leaves no other cap without one, then a ground pad in reach, then removes
   the fewest candidates from the others, then the nearest. It stops after
   ``_BUDGET`` nodes (the first descent is a complete plan). The caps it leaves
   out are placed after, in ref order, by ``_fit_one`` on the room left.
3. **Keep the better plan.** The ref-order plan is made as well. The pitch-first
   plan is kept only when it places at least as many caps, then blocks no more
   escape lanes (SR-2949), then puts more supply pads in pitch (then more ground
   pads, then a shorter total distance); a tie keeps the ref-order plan.

**Escape-aware (SR-2949).** Packed near the balls, the first cut of this plan
put cap pads across the B.Cu tracks the fanout escapes on, and the fanout kept
fewer escapes (b 85 / 100 against 93; routed 17 open against 3). Each pose now
carries the escape lanes it would block (:mod:`.decap_underside_lanes`): a
pitch-first candidate must block none and have its pads in the box the
fanout's cap step looks in (the ball field grown by a pitch; a cap in the
courtyard margin is one the fanout does not connect), a cap left to the fill
takes, within ``_ESCAPE_SLACK_STEPS`` lattice steps of its nearest pose, the
one that blocks the fewest lanes not already blocked (then one in that box,
then a ground pad in reach, then the nearest), and the plans are compared on
the lanes they block.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from . import decap_underside as du
from . import footprint_geom as geom
from .bga_escape import in_cap_box
from .decap_underside_lanes import blocked_by, escape_lanes

# SR-2947: nodes the pitch-first search may visit per array; the first descent is
# a complete plan, the rest improves on it.
_BUDGET = 20000
# SR-2949: how many quarter-pitch lattice steps past its nearest pose a cap the
# fill places may go to block fewer escape lanes (never past ``far_mm`` when
# the nearest is within it).
_ESCAPE_SLACK_STEPS = 4


@dataclass
class _Ctx:
    by_ref: dict
    net_of: dict
    sites: dict
    wanted: dict
    gap: float
    far: float
    nets: list = field(default_factory=list)
    ball_of: dict = field(default_factory=dict)
    lanes: dict = field(default_factory=dict)      # SR-2949: ic ref -> [Lane]
    _blocks: dict = field(default_factory=dict)
    _box: dict = field(default_factory=dict)       # ic ref -> its ball field

    def blocks(self, ref, pose) -> frozenset:
        """SR-2949: the balls whose escape lane ``ref`` at ``pose`` blocks."""
        key = (ref, pose.ball, pose.x, pose.y, pose.rot)
        if key not in self._blocks:
            self._blocks[key] = self._blocks_at(ref, pose)
        return self._blocks[key]

    def _blocks_at(self, ref, pose) -> frozenset:
        ic_ref = self.ic_of(ref)
        vs = self.sites.get(ic_ref)
        if ic_ref not in self.lanes:
            self.lanes[ic_ref] = escape_lanes(self.by_ref[ic_ref], vs, self.wanted[ref])
        if not self.lanes[ic_ref]:
            return frozenset()
        return blocked_by(self._lands(ref, pose), self.lanes[ic_ref])

    def _lands(self, ref, pose) -> list:
        vs = self.sites.get(self.ic_of(ref)) or {}
        return du._cap_lands(self.by_ref[ref], pose.rot, pose.x, pose.y, self.net_of,
                             vs.get("class_of") or {})

    def fanout_sees(self, ref, pose) -> bool:
        """SR-2949: both pad centres lie inside the ball field grown by one pitch
        — the box ``fanout_caps.backside_caps`` looks in, so the fanout
        connects the cap rather than leaving it to the router."""
        ic_ref = self.ic_of(ref)
        if ic_ref not in self._box:
            pts = list(du._pads_local(self.by_ref[ic_ref]).values())
            self._box[ic_ref] = (min(x for x, _ in pts), min(y for _, y in pts),
                                 max(x for x, _ in pts), max(y for _, y in pts))
        # SR-3005: the fanout's own test (``bga_escape.in_cap_box``), tolerance and all
        return in_cap_box(self._box[ic_ref], self.wanted[ref],
                          [land.local_at for land in self._lands(ref, pose)])

    def ic_of(self, ref: str) -> str:
        return self.by_ref[ref].decouples.partition(".")[0]

    def args(self, ref, room, with_sites=True, ball=None):
        """The positional arguments of ``_poses`` / ``_fit_one`` for ``ref``."""
        ic = self.by_ref[self.ic_of(ref)]
        return (self.by_ref[ref], ic, ball or self.ball_of[ref], self.wanted[ref], self.net_of,
                geom.courtyard_offset_rect(ic, rot_deg=0.0), room, self.gap,
                self.sites.get(ic.ref) if with_sites else None)

    def in_pitch(self, ref, ball=None, clear_lanes: bool = False) -> list:
        """``(pose, rect)`` for every supply-in-pitch pose on an empty field;
        with ``clear_lanes`` (SR-2949) only those that block no escape lane and
        that the fanout's cap step sees."""
        if not self.sites.get(self.ic_of(ref)):
            return []
        return [h for h in du._poses(*self.args(ref, [], ball=ball))
                if du._supply_in_pitch(h[0])
                and not (clear_lanes and (self.blocks(ref, h[0])
                                          or not self.fanout_sees(ref, h[0])))]


@dataclass
class Plan:
    poses: dict
    unfit: dict
    rects: dict = field(default_factory=dict)
    blocked: frozenset = frozenset()   # SR-2949: balls whose escape lane a cap blocks

    def merit(self) -> tuple:
        ps = self.poses.values()
        return (len(self.poses), -len(self.blocked), sum(du._supply_in_pitch(p) for p in ps),
                sum(du._ground_in_reach(p) for p in ps),
                -round(sum(p.ball_dist_mm for p in ps), 6))


def plan(circuit, wanted: dict, *, gap_mm: float, far_mm: float, movable=(),
         pitch_first: bool = True) -> Plan:
    """The pose plan of ``plan_under`` (module docstring); with
    ``pitch_first=False`` the ref-order plan alone, on the declared or inferred
    balls (steps 1 and 2 skipped)."""
    by_ref = {p.ref: p for p in circuit.parts}
    net_of = {(str(r), str(pd)): n.name for n in circuit.nets for r, pd in n.nodes}
    ctx = _Ctx(by_ref, net_of, du._via_sites(circuit, wanted, by_ref), wanted, gap_mm, far_mm,
               list(circuit.nets))
    ctx.ball_of = {r: by_ref[r].decouples.partition(".")[2] for r in wanted}
    order = sorted(wanted, key=du._natural)
    if not pitch_first:
        return _greedy(ctx, order, {})
    ctx.ball_of.update(respread(ctx, movable))
    legacy = _with_lanes(ctx, _greedy(ctx, order, {}))
    seed = _assign_in_pitch(ctx)
    aware = _with_lanes(ctx, _greedy(ctx, [r for r in order if r not in seed], seed,
                                     escape_aware=True))
    return max((legacy, aware), key=Plan.merit)


def _with_lanes(ctx: _Ctx, got: Plan) -> Plan:
    """SR-2949: ``got`` with each pose's blocked lanes on it (``pose.crosses``)
    and their union as ``got.blocked``."""
    poses = {r: replace(p, crosses=tuple(sorted(ctx.blocks(r, p), key=du._natural)))
             for r, p in got.poses.items()}
    blocked = frozenset(b for p in poses.values() for b in p.crosses)
    return Plan(poses, got.unfit, got.rects, blocked)


def respread(ctx: _Ctx, movable) -> dict[str, str]:
    """``{ref: ball}`` for each movable cap moved off a ball it shares."""
    load: dict[tuple[str, str], int] = {}
    for ref in ctx.wanted:
        key = (ctx.ic_of(ref), ctx.ball_of[ref])
        load[key] = load.get(key, 0) + 1
    moved = {}
    for ref in sorted((r for r in ctx.wanted if r in set(movable)), key=du._natural):
        ic_ref, ball = ctx.ic_of(ref), ctx.ball_of[ref]
        if load[(ic_ref, ball)] < 2:
            continue
        others = _sibling_balls(ctx, ic_ref, ball)
        here = load[(ic_ref, ball)]
        roomier = [b for b in others if load.get((ic_ref, b), 0) < here]
        if not roomier:
            continue
        n_here = len(ctx.in_pitch(ref))
        rank = {b: (-load.get((ic_ref, b), 0), len(ctx.in_pitch(ref, ball=b))) for b in roomier}
        best = max(roomier, key=rank.get)
        # A move that leaves the new ball as shared as the old one is made only
        # for more room to put the supply pad in pitch.
        if load.get((ic_ref, best), 0) == here - 1 and rank[best][1] <= n_here:
            continue
        load[(ic_ref, ball)] -= 1
        load[(ic_ref, best)] = load.get((ic_ref, best), 0) + 1
        moved[ref] = best
    return moved


def _sibling_balls(ctx: _Ctx, ic_ref: str, ball: str) -> list[str]:
    """The other load balls of ``ball``'s rail on ``ic_ref`` (the pins
    ``decap_infer`` spreads caps over: ``power_in``, not a strap tied to the
    rail) that have a via site."""
    from .decap_infer import _load_pins
    net = ctx.net_of.get((ic_ref, ball))
    rail = next((n for n in ctx.nets if n.name == net), None) if net else None
    loads = {pd for r, pd in (_load_pins(rail, ctx.by_ref) or ()) if r == ic_ref} if rail else set()
    with_site = {s.ball.num for s in (ctx.sites.get(ic_ref) or {}).get("sites", ())}
    return sorted((loads & with_site) - {ball})


def _greedy(ctx: _Ctx, order, seed: dict, escape_aware: bool = False) -> Plan:
    """``seed`` kept, then each ref of ``order`` at ``_fit_one``'s pose (with
    ``escape_aware``, :func:`_fit_aware`'s)."""
    out = Plan({r: h[0] for r, h in seed.items()}, {}, {r: h[1] for r, h in seed.items()})
    taken: dict[str, list] = {}
    shut: set = set()
    for ref, (pose, rect) in seed.items():
        taken.setdefault(ctx.ic_of(ref), []).append(rect)
        if escape_aware:
            shut |= ctx.blocks(ref, pose)
    for ref in order:
        room = taken.setdefault(ctx.ic_of(ref), [])
        hit = (_fit_aware(ctx, ref, room, shut) if escape_aware
               else _fit_seen(ctx, ref, room))
        if hit is not None and escape_aware:
            shut |= ctx.blocks(ref, hit[0])
        if hit is None:
            out.unfit[ref] = _unfit_why(ctx, ref, room)
            continue
        out.poses[ref], out.rects[ref] = hit
        room.append(hit[1])
    return out


def _unfit_why(ctx: _Ctx, ref: str, room: list) -> str:
    ic_ref, ball = ctx.ic_of(ref), ctx.ball_of[ref]
    why = f"no room under {ic_ref} within {du._REACH_PITCHES} pitches of {ball}"
    if du._fit_one(*ctx.args(ref, room), ctx.far) is not None:
        return why + ": every pose that fits puts a pad past the box the fanout searches"
    if ctx.sites.get(ic_ref) and du._fit_one(
            *ctx.args(ref, room, with_sites=False)) is not None:
        why += ": every pose that fits takes another ball's escape via site"
    return why


def _fit_seen(ctx: _Ctx, ref: str, room: list):
    """SR-2986: ``_fit_one``'s pose among those the fanout's cap step sees
    (:meth:`_Ctx.fanout_sees`): a cap the fanout does not see is one it does
    not connect. At JLC's 0.20 mm via-hole rule the UFBGA-81's edge-ring caps
    got poses hanging the ground pad past that box (C5, and C8, which the
    0.25 rule left unfit); the placer now takes the nearest one it sees."""
    return du._fit_one(*ctx.args(ref, room), ctx.far,
                       keep=lambda pose: ctx.fanout_sees(ref, pose))


def _fit_aware(ctx: _Ctx, ref: str, room: list, shut: set):
    """SR-2949: ``(pose, rect)`` or ``None`` — among the poses at most
    ``_ESCAPE_SLACK_STEPS`` lattice steps past the nearest (not past ``far``
    when the nearest is within it), the one that blocks the fewest escape
    lanes not in ``shut``, then one the fanout's cap step sees, then has its
    ground pad in reach, then is nearest."""
    pitch = ctx.wanted[ref]
    best = limit = None
    for pose, r in du._poses(*ctx.args(ref, room)):
        if limit is None:
            limit = pose.ball_dist_mm + _ESCAPE_SLACK_STEPS * pitch / du._STEPS_PER_PITCH
            if pose.ball_dist_mm <= ctx.far:
                limit = min(limit, ctx.far)
        elif pose.ball_dist_mm > limit + 1e-6:
            break
        key = (len(ctx.blocks(ref, pose) - shut), not ctx.fanout_sees(ref, pose),
               not du._ground_in_reach(pose), pose.ball_dist_mm)
        if best is None or key < best[0]:
            best = (key, (pose, r))
    return best[1] if best else None


def _assign_in_pitch(ctx: _Ctx) -> dict:
    """``{ref: (pose, rect)}`` for the caps the pitch-first pass places: each
    cap's candidates are its supply-in-pitch poses that block no escape lane
    (SR-2949)."""
    out = {}
    by_ic: dict[str, dict] = {}
    for ref in ctx.wanted:
        by_ic.setdefault(ctx.ic_of(ref), {})[ref] = ctx.in_pitch(ref, clear_lanes=True)
    for cands in by_ic.values():
        out.update(_Search(cands, ctx.gap).run())
    return out


class _Search:
    """Most caps with a supply-in-pitch pose, then most ground pads in reach:
    a depth-first search over one array's candidates, the cap with the fewest
    candidates left branched first, its candidates tried in the order that
    leaves the others the most room, then with the cap left out. Bounded by
    ``budget`` nodes; the first descent is a complete greedy plan, so a search
    cut short still returns one."""

    def __init__(self, cands: dict, gap: float, budget: int = _BUDGET):
        self.refs = sorted((r for r, c in cands.items() if c), key=du._natural)
        self.hits: list = []          # (ref, (pose, rect))
        self.ids = {}
        for ref in self.refs:
            self.ids[ref] = frozenset(range(len(self.hits), len(self.hits) + len(cands[ref])))
            self.hits.extend((ref, h) for h in cands[ref])
        self.ground = frozenset(i for i, (_r, h) in enumerate(self.hits)
                                if du._ground_in_reach(h[0]))
        self.conflict = [set() for _ in self.hits]
        for i, (ri, hi) in enumerate(self.hits):
            for j in range(i + 1, len(self.hits)):
                rj, hj = self.hits[j]
                if ri == rj or _hits(hi[1], hj[1], gap):
                    self.conflict[i].add(j)
                    self.conflict[j].add(i)
        self.budget = budget
        self.nodes = 0
        self.best = ((-1, -1), {})

    def run(self) -> dict:
        self._go({r: self.ids[r] for r in self.refs}, {}, 0, 0)
        return {self.hits[i][0]: self.hits[i][1] for i in self.best[1].values()}

    def _go(self, live: dict, chosen: dict, n: int, g: int) -> None:
        self.nodes += 1
        bound = (n + len(live), g + sum(1 for c in live.values() if c & self.ground))
        if bound <= self.best[0]:
            return
        if not live:
            self.best = ((n, g), dict(chosen))
            return
        if self._spent():
            return
        ref = min(live, key=lambda r: (len(live[r]), du._natural(r)))
        others = {r: c for r, c in live.items() if r != ref}
        for i in self._order(live[ref], others):
            rest = {r: k for r, c in others.items() if (k := c - self.conflict[i])}
            self._go(rest, {**chosen, ref: i}, n + 1, g + (i in self.ground))
            if self._spent():
                return
        self._go(others, chosen, n, g)

    def _spent(self) -> bool:
        """Out of budget, once a complete plan is in hand (the first descent
        runs to its leaf whatever the budget)."""
        return self.nodes > self.budget and self.best[0][0] >= 0

    def _order(self, mine, others) -> list[int]:
        def key(i):
            lost = [len(c & self.conflict[i]) for c in others.values()]
            kills = sum(k == len(c) for k, c in zip(lost, others.values(), strict=True))
            return (kills, i not in self.ground, sum(lost),
                    self.hits[i][1][0].ball_dist_mm, i)
        return sorted(mine, key=key)


def _hits(a, b, gap: float) -> bool:
    return not du._clear(a, [b], gap)
