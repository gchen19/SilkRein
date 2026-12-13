"""R4 — the datasheet-intent placement objective (in-memory).

``recipes.datasheet_intent.score_datasheet_intent`` grades an *emitted*
``.kicad_pcb`` against the datasheet's written guidelines. The refine loop in
:mod:`board_placer`, though, has no emitted board — it holds candidate
``positions``/``rotations`` and would be far too slow to re-emit+parse per move.
This module mirrors the **placement-tier** metrics (loop area, proximity,
side-of-IC, isolation) over candidate *world pad coordinates*, so the hill-climb
can optimise the rubric directly. The objective is a **cost** (lower = better):
``intent_cost = 1 − placement_score``.

A key simplification falls out of the placer's lex tiers: the HARD
courtyard-overlap tier (``BoardScore.lex_tuple()``) already forbids two bodies
from overlapping, so the *physical proximity floor* is enforced for free. The
intent objective therefore only needs "closer / smaller is better" — legality
stops the climb exactly at the courtyard floor, which is the honest proximity
target. So :func:`build_intent_plan` needs only the bound recipe + circuit
(net→pad memberships); no parsed board, no precomputed floor.

The plan resolves every metric to **pad keys** ``(ref, pad_number)`` once, up
front, from ``circuit.nets`` (which carries every node) — the inner loop is then
pure arithmetic on the candidate world coordinates.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from ...authoring.recipes.datasheet_intent import _ramp_high, _ramp_low
from ...authoring.recipes.grader import _ref_ground_net, _ref_pad_on_net
from ...authoring.recipes.schema import SIDE_OCTANTS, octant_distance, side_octant
from . import footprint_geom as geom

PadKey = "tuple[str, str]"



@dataclass(frozen=True)
class IntentPlan:
    """Binding-derived metric targets, resolved to pad keys once. Pure data; the
    refine loop reads it every move."""

    ic_ref: str
    # each loop: (ic_power_pin, comp_power_pad, comp_gnd_pad, (ic_gnd_pads…))
    loops: tuple = ()
    # each proximity: (ic_power_pin, comp_power_pad, budget_mm)
    proximities: tuple = ()
    # each compactness: (ic_power_pin, comp_power_pad, courtyard_floor_mm) — the
    # SAME companions as proximity, but graded against the irreducible courtyard
    # floor instead of the datasheet budget, so the cost keeps falling as a part is
    # tucked tighter (the proximity ramp saturates at the budget, giving the climb
    # no gradient below it — the placer leaves the inductor a cap off SW). Mirrors
    # the scorer's compactness check (recipes.datasheet_intent §2b).
    compacts: tuple = ()
    # isolation: (aggressor_pad_keys, victim_pad_keys) or None
    isolation: Optional[tuple] = None
    # side: (comp_ref, want_octant)
    sides: tuple = ()
    # guard ring: (protected_pad_keys, guard_pad_keys, foreign_pad_keys) or None —
    # the equipotential SET shield; mirrors the scorer's guard_ring check.
    guard: Optional[tuple] = None

    # weights — match recipes.datasheet_intent check weights.
    w_loop: float = 3.0
    w_prox: float = 2.0
    w_side: float = 2.0
    w_iso: float = 1.0
    w_guard: float = 1.0
    w_compact: float = 1.5
    # bands
    loop_good_mm2: float = 15.0
    loop_bad_mm2: float = 60.0
    iso_good_mm: float = 2.5
    iso_bad_mm: float = 0.3
    prox_loose_factor: float = 2.5
    compact_loose_factor: float = 2.5
    guard_good_mm: float = 1.5
    guard_bad_mm: float = 5.0

    def is_empty(self) -> bool:
        return not (self.loops or self.proximities or self.isolation
                    or self.sides or self.guard)


def _ic_gnd_pad_keys(circuit, ic_ref: str, gnd_net: str) -> tuple:
    out = []
    for n in circuit.nets:
        if n.name == gnd_net:
            for (r, pad) in n.nodes:
                if r == ic_ref:
                    out.append((ic_ref, str(pad)))
    return tuple(out)


def _net_pad_keys(circuit, net_name: str) -> tuple:
    out = []
    for n in circuit.nets:
        if n.name == net_name:
            for (r, pad) in n.nodes:
                out.append((r, str(pad)))
    return tuple(out)


def build_intent_plan(bound, circuit, *, side_map=None, thresholds=None) -> IntentPlan:
    """Resolve ``bound`` (a :class:`~recipes.binder.BoundRecipe`) on ``circuit``
    into an :class:`IntentPlan`. ``side_map`` overrides the recipe ``side_hint``
    octants; ``thresholds`` (an ``IntentThresholds``) overrides the bands.

    Decap fan-out across a multi-power-pin IC is owned upstream by the BINDER (it
    distributes the companions' ``ic_pin`` across the net's pins, which drives the
    deterministic cascade that actually places the caps). Doing it here in the
    intent objective was measured INEFFECTIVE — the proximity term is too weak to
    relocate caps the cascade already columned — so the fan lives in the binder."""
    th = thresholds
    hot = set(bound.hot_loop_nets)

    # per-companion courtyard floor (placement-independent): clearance + the part's
    # own half-courtyard — the irreducible distance its pad can sit from the IC pin.
    # The compactness term grades against this, so "closer is better" all the way to
    # contact (where the HARD courtyard tier stops the climb), unlike the budget-
    # anchored proximity ramp which goes flat below the datasheet budget.
    from types import SimpleNamespace
    fp_rot = {p.ref: (p.footprint, p.rotation_deg)
              for p in getattr(circuit, "parts", [])}

    def _comp_floor(ref):
        try:
            fp, rot = fp_rot[ref]
            hw, hh = geom.courtyard_size_half_extents(       # SR-1901: true size
                SimpleNamespace(footprint=fp, rotation_deg=rot))
            return 0.2 + max(hw, hh)
        except Exception:
            return None

    # External-FET inductor → anchor proximity/compactness to the FET SW node (where
    # the inductor physically sits), not the controller sense pin. Empty on integrated
    # converters ⇒ the gold corpus plan is byte-identical. See half_bridge + the
    # matching re-anchor in recipes.datasheet_intent.
    from .half_bridge import inductor_sw_anchors
    _ind_sw_anchors = inductor_sw_anchors(circuit.nets, {bound.ic_ref})

    loops, proximities, compacts = [], [], []
    seen_loop, seen_prox = set(), set()
    for bc in bound.companions:
        if not bc.ic_pin:
            continue
        ic_pin = (bc.ic_ref, str(bc.ic_pin))
        _hb = _ind_sw_anchors.get(bc.ref)
        if _hb is not None:
            fet_ref, sw_net = _hb
            fnum = _ref_pad_on_net(circuit, sw_net, fet_ref)
            if fnum is not None:
                ic_pin = (fet_ref, str(fnum))   # proximity anchor = FET SW pad
        cnum = _ref_pad_on_net(circuit, bc.net, bc.ref)
        if cnum is None:
            continue
        comp_pad = (bc.ref, str(cnum))

        if bc.net in hot and (bc.ref, bc.net) not in seen_loop:
            seen_loop.add((bc.ref, bc.net))
            g = _ref_ground_net(circuit, bc.ref, bc.net)
            if g is not None:
                ic_gnd = _ic_gnd_pad_keys(circuit, bc.ic_ref, g[1])
                if ic_gnd:
                    loops.append((ic_pin, comp_pad, (bc.ref, str(g[0])), ic_gnd))

        if bc.max_dist_mm is not None and (bc.ref, bc.net) not in seen_prox:
            seen_prox.add((bc.ref, bc.net))
            proximities.append((ic_pin, comp_pad, float(bc.max_dist_mm)))
            fl = _comp_floor(bc.ref)
            if fl is not None:
                compacts.append((ic_pin, comp_pad, fl))

    isolation = None
    if bound.keepout_nets is not None:
        aggr_net, victim_nets = bound.keepout_nets
        aggr = _net_pad_keys(circuit, aggr_net)
        victim = tuple(k for vn in victim_nets for k in _net_pad_keys(circuit, vn))
        if aggr and victim:
            isolation = (aggr, victim)

    sides = []
    golden = {}
    if side_map is not None:
        golden = {str(r): str(s) for r, s in side_map.items()}
    else:
        for bc in bound.companions:
            h = getattr(bc, "side_hint", None)
            # external-FET power-stage parts are placed by the half-bridge (inductor at
            # the FET SW node, boot cap at the controller boot pin), not by side_hint —
            # exclude them from the side objective to match the grader.
            if (h and bc.ref not in golden and bc.ref not in _ind_sw_anchors
                    and getattr(bc, "role", None) != "boot"):
                golden[bc.ref] = h
    for ref, oct_ in golden.items():
        if oct_ in SIDE_OCTANTS:
            sides.append((ref, oct_))

    # guard ring — the protected high-Z node should be hugged by the guard net and
    # kept clear of FOREIGN (non-guard, non-GND) nets. Resolve roles → nets → pad
    # keys once (mirrors recipes.datasheet_intent's guard_ring check).
    guard = None
    gr = getattr(getattr(bound, "recipe", None), "guard_ring", None)
    if gr is not None:
        n4r = getattr(bound, "net_for_role", {})
        prot_net, guard_net = n4r.get(gr.encircle), n4r.get(gr.net)
        gnd_net = n4r.get("GND") or n4r.get("PGND")
        ic = bound.ic_ref
        # exclude the IC's own pins everywhere: the SET↔neighbour-pin pitch is
        # fixed and un-moveable, so a placement objective must grade the COMPANION
        # geometry (shield RSET/CSET with the guard caps, away from foreign caps) —
        # the IC-pin-adjacent leakage is the COPPER ring's job, not placement.
        def _comp_keys(net):
            return tuple((r, str(pad)) for n in circuit.nets if n.name == net
                         for (r, pad) in n.nodes if r != ic)
        prot_keys = _comp_keys(prot_net) if prot_net else ()
        guard_keys = _comp_keys(guard_net) if guard_net else ()
        exclude = {prot_net, guard_net, gnd_net, None}
        foreign_keys = tuple((r, str(pad)) for n in circuit.nets
                             if n.name not in exclude
                             for (r, pad) in n.nodes if r != ic)
        if prot_keys and guard_keys:
            guard = (prot_keys, guard_keys, foreign_keys)

    band = {}
    if th is not None:
        band = dict(loop_good_mm2=th.loop_area_good_mm2,
                    loop_bad_mm2=th.loop_area_bad_mm2,
                    iso_good_mm=th.isolation_good_mm,
                    iso_bad_mm=th.isolation_bad_mm,
                    prox_loose_factor=th.proximity_loose_factor,
                    compact_loose_factor=th.compact_loose_factor,
                    guard_good_mm=th.guard_adjacent_good_mm,
                    guard_bad_mm=th.guard_adjacent_bad_mm)
    return IntentPlan(ic_ref=bound.ic_ref, loops=tuple(loops),
                      proximities=tuple(proximities), compacts=tuple(compacts),
                      isolation=isolation, sides=tuple(sides), guard=guard, **band)


def _tri_area(a, b, c) -> float:
    return abs((b[0] - a[0]) * (c[1] - a[1])
               - (c[0] - a[0]) * (b[1] - a[1])) / 2.0


def _loop_area(pts) -> float:
    return sum(_tri_area(pts[0], pts[i], pts[i + 1])
               for i in range(1, len(pts) - 1))


def intent_placement_score(world: dict, positions: dict, plan: IntentPlan) -> float:
    """The placement-tier weighted aggregate ∈ [0,1] for candidate geometry.

    ``world`` maps ``(ref, pad)`` → world ``(x, y)``; ``positions`` maps ``ref``
    → BODY centre (for the side-octant axis — :func:`_body_centres`; SR-1943: not
    the footprint origin, which is pin 1 of a DIP or a pin header). Mirrors
    :func:`recipes.datasheet_intent.score_datasheet_intent`'s placement checks."""
    num = den = 0.0

    # loop — Σ enclosed quad area over hot-loop companions.
    if plan.loops:
        total = 0.0
        ok = True
        for ic_pin, comp_pad, comp_gnd, ic_gnds in plan.loops:
            ip = world.get(ic_pin)
            cp = world.get(comp_pad)
            cg = world.get(comp_gnd)
            ig_pts = [world[k] for k in ic_gnds if k in world]
            if not (ip and cp and cg and ig_pts):
                ok = False
                continue
            ic_gnd = min(ig_pts, key=lambda p: math.hypot(p[0] - ip[0], p[1] - ip[1]))
            total += _loop_area([ip, cp, cg, ic_gnd])
        if ok or total:
            m = _ramp_low(total, plan.loop_good_mm2, plan.loop_bad_mm2)
            num += plan.w_loop * m
            den += plan.w_loop

    # proximity — mean ramp over budgeted companions (floor enforced by the
    # HARD courtyard tier, so "closer is better" all the way to contact).
    if plan.proximities:
        ms = []
        for ic_pin, comp_pad, budget in plan.proximities:
            ip = world.get(ic_pin)
            cp = world.get(comp_pad)
            if ip and cp:
                d = math.hypot(cp[0] - ip[0], cp[1] - ip[1])
                ms.append(_ramp_low(d, budget, budget * plan.prox_loose_factor))
        if ms:
            num += plan.w_prox * (sum(ms) / len(ms))
            den += plan.w_prox

    # compactness — the SAME companions graded against the irreducible courtyard
    # floor (closer is better all the way to contact), the tightness gradient the
    # budget-anchored proximity term lacks below the budget. Mirrors the scorer's
    # compactness check so the placer climbs the same quantity the metric grades.
    if plan.compacts:
        ms = []
        for ic_pin, comp_pad, floor in plan.compacts:
            ip = world.get(ic_pin)
            cp = world.get(comp_pad)
            if ip and cp:
                d = math.hypot(cp[0] - ip[0], cp[1] - ip[1])
                ms.append(_ramp_low(d, floor, floor * plan.compact_loose_factor))
        if ms:
            num += plan.w_compact * (sum(ms) / len(ms))
            den += plan.w_compact

    # side — mean octant credit (exact 1.0 / adjacent 0.5 / else 0).
    if plan.sides and plan.ic_ref in positions:
        icx, icy = positions[plan.ic_ref]
        credits = []
        for ref, want in plan.sides:
            if ref not in positions:
                continue
            got = side_octant(positions[ref][0] - icx, positions[ref][1] - icy)
            d = octant_distance(got, want)
            credits.append(1.0 if d == 0 else (0.5 if d == 1 else 0.0))
        if credits:
            num += plan.w_side * (sum(credits) / len(credits))
            den += plan.w_side

    # isolation — min aggressor↔victim pad clearance.
    if plan.isolation is not None:
        aggr, victim = plan.isolation
        ap = [world[k] for k in aggr if k in world]
        vp = [world[k] for k in victim if k in world]
        if ap and vp:
            clearance = min(math.hypot(a[0] - v[0], a[1] - v[1])
                            for a in ap for v in vp)
            num += plan.w_iso * _ramp_high(clearance, plan.iso_good_mm, plan.iso_bad_mm)
            den += plan.w_iso

    # guard ring — guard net adjacent to the protected node (low-is-better),
    # halved when a FOREIGN pad is nearer than the guard (the shield isn't
    # anchored). Mirrors recipes.datasheet_intent's guard_ring check.
    if plan.guard is not None:
        prot_keys, guard_keys, foreign_keys = plan.guard
        pp = [world[k] for k in prot_keys if k in world]
        gp = [world[k] for k in guard_keys if k in world]
        if pp and gp:
            d_guard = min(math.hypot(a[0] - b[0], a[1] - b[1])
                          for a in pp for b in gp)
            fp = [world[k] for k in foreign_keys if k in world]
            d_foreign = (min(math.hypot(a[0] - b[0], a[1] - b[1])
                             for a in pp for b in fp) if fp else None)
            base = _ramp_low(d_guard, plan.guard_good_mm, plan.guard_bad_mm)
            shielded = d_foreign is None or d_guard <= d_foreign
            num += plan.w_guard * (base if shielded else base * 0.5)
            den += plan.w_guard

    return (num / den) if den else 0.0


def _world_pads(parts, positions, rotations) -> dict:
    """``(ref, padnum) → (x, y)`` world pad map for the candidate placement."""
    world: dict = {}
    for p in parts:
        ref = p.ref
        if ref not in positions:
            continue
        at = positions[ref]
        rot = rotations.get(ref, p.rotation_deg)
        try:
            for num, xy in geom.pad_world_positions(p, at=at, rot_deg=rot).items():
                world[(ref, str(num))] = xy
        except Exception:
            continue
    return world


def _body_centres(parts, positions, rotations, plan: IntentPlan) -> dict:
    """ref → body centre for the refs the plan's side axis reads (SR-1943): the
    footprint origin moved by :func:`footprint_geom.body_centre_offset` at the
    candidate rotation. The origin itself, bit for bit, for an origin-centred
    part — and for a part whose footprint cannot be resolved."""
    if not plan.sides:
        return positions
    want = {plan.ic_ref, *(ref for ref, _oct in plan.sides)}
    out: dict = {}
    for p in parts:
        ref = p.ref
        if ref not in want or ref not in positions:
            continue
        try:
            out[ref] = geom.body_centre_world(
                p, at=positions[ref], rot_deg=rotations.get(ref, p.rotation_deg))
        except Exception:
            out[ref] = positions[ref]
    return out


# Held constant in the relative hot-loop gate (cancel in the seed comparison):
# only the placement-sensitive IC-pin→cap run varies move-to-move.
_GATE_CAP_TO_VIA_MM = 0.5
# SR-1144 deliberately does NOT derive this one from the stackup. Both sides of the
# comparison this feeds (board_placer's non-worsening loop_ceil guard: seed vs
# candidate, same board, same stackup) use the same constant, so it cancels — the
# gate is a *relative* bound and stays exact. The absolute nH it returns is not a
# stackup-accurate figure and must not be reported as one; the graders
# (datasheet_intent / grade_recipe_compliance) are what derive the real height.
_GATE_PLANE_DEPTH_MM = 0.2


def hot_loop_inductance_nh(parts, positions, rotations, plan: IntentPlan) -> float:
    """Σ closed-form mounting-loop inductance (nH) over the plan's hot loops, from
    candidate pad positions — the *real* commutation-loop measure (same
    :func:`mounting_loop_inductance` the recipe grader uses), not the rubric's
    loop term. ``cap_to_via``/``plane_depth`` are held constant so this is a
    faithful *relative* quantity for gating the refine against its seed: a move
    that lengthens an IC-power-pin→cap run raises it. 0 when the plan has no loop."""
    if plan is None or not plan.loops:
        return 0.0
    from silkroute.analysis.analysis.ac_pdn import mounting_loop_inductance
    world = _world_pads(parts, positions, rotations)
    total = 0.0
    for loop in plan.loops:
        a, b = world.get(loop[0]), world.get(loop[1])   # (ic_power_pin, comp_power_pad)
        if a is None or b is None:
            continue
        d = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
        total += mounting_loop_inductance(
            d, _GATE_CAP_TO_VIA_MM, plane_depth_mm=_GATE_PLANE_DEPTH_MM) * 1e9
    return total


def intent_cost(parts, positions, rotations, plan: IntentPlan) -> float:
    """``1 − placement_score`` for the candidate placement — the refine
    objective (lower = better)."""
    if plan is None or plan.is_empty():
        return 0.0
    return 1.0 - intent_placement_score(_world_pads(parts, positions, rotations),
                                        _body_centres(parts, positions, rotations, plan),
                                        plan)
