"""Pass G: hill-climb refine.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

import math
import random
from collections import Counter
from typing import Optional

from ..pcb_writer import PartSpec
from ..recipes.schema import GROUND_ROLE_ALIASES
from . import footprint_geom as geom
from .board_score import score_board
from .placer_types import (
    _CONSIDERATIONS_ANCHOR_RELAX,
    _CONSIDERATIONS_ANNEAL_GAP_MM,
    _CONSIDERATIONS_GAP_FLOOR_MM,
    _CONSIDERATIONS_OUTLINE_PAD_MM,
    BoardPlacerConfig,
)
from .two_sides import back_refs, side_map

# --- G: hill-climb refine --------------------------------------------------

def _board_partners(ref: str, nets) -> list[tuple[str, str]]:
    """``(partner_ref, partner_pad)`` pairs sharing any net with ``ref`` — one
    entry per partner appearance, so a 5-cap rail gives the IC 5 entries (the
    board mirror of ``cluster_autoplacer._connected_partners``)."""
    partners: list[tuple[str, str]] = []
    for net in nets or ():
        node_refs = {r for r, _ in net.nodes}
        if ref not in node_refs:
            continue
        for r, pad in net.nodes:
            if r != ref:
                partners.append((r, pad))
    return partners


def _pad_net_map(nets) -> dict[tuple[str, str], str]:
    """``(ref, pad) -> net name`` for every node, so the refine can tell which
    pad pairs belong to different nets (and thus need a routing channel)."""
    m: dict[tuple[str, str], str] = {}
    for net in nets or ():
        for (ref, pad) in net.nodes:
            m[(ref, str(pad))] = net.name
    return m


def _min_cross_net_pad_gap(parts, positions, rotations, net_of_pad) -> float:
    """Smallest euclidean gap between pads of *different* nets on *different*
    parts — the routing-channel bottleneck.

    Courtyard non-overlap (score_board tier 0) only stops parts physically
    colliding; it lets pads of adjacent parts sit a fraction of a millimetre
    apart, which the router can't thread a trace through. This is the metric
    that actually predicts routability, so the refine preserves it: a move is
    rejected if it makes the *tightest* cross-net channel tighter than the
    cascade seed's (which routes clean by construction). Returns ``inf`` when
    there is no cross-net pad pair.
    """
    pads: list[tuple[float, float, str]] = []  # (x, y, net) tagged by ref index
    owner: list[int] = []
    for idx, p in enumerate(parts):
        world = geom.pad_world_positions(
            p, at=positions[p.ref], rot_deg=rotations.get(p.ref, p.rotation_deg))
        for num, (x, y) in world.items():
            pads.append((x, y, net_of_pad.get((p.ref, num))))
            owner.append(idx)
    best = math.inf
    sides = side_map(parts)         # #634: a pad on the other side needs no channel
    for i in range(len(pads)):
        xi, yi, ni = pads[i]
        oi = owner[i]
        for j in range(i + 1, len(pads)):
            if owner[j] == oi:
                continue  # same part — no channel needed
            if sides is not None and sides.apart(parts[oi].ref, parts[owner[j]].ref):
                continue
            nj = pads[j][2]
            if ni is not None and ni == nj:
                continue  # same net — no channel needed
            d = math.hypot(xi - pads[j][0], yi - pads[j][1])
            if d < best:
                best = d
    return best


def _sign_step(d: float, step: float) -> float:
    return step if d > 0 else -step


def _orient_facing_count(parts, by_ref, positions, rotations, relative_anchors,
                         net_of_pad) -> int:
    """Number of relative-anchored companions whose ACTIVE pad (the one on the anchor
    pin's net) faces its IC pin — i.e. is the pad nearest that pin (+0.5 mm broadside
    tolerance). The in-memory mirror of ``placement_suite.m3_orient`` over EVERY
    anchored cap (not just the considerations-plan caps), used as a non-worsening
    guard for the annealing refine so it never flips a cap broadside."""
    if not relative_anchors:
        return 0
    n = 0
    for ref, (ic_ref, pin, _d) in relative_anchors.items():
        comp = by_ref.get(ref)
        ic = by_ref.get(ic_ref)
        if comp is None or ic is None or ref not in positions or ic_ref not in positions:
            continue
        try:
            ic_pads = geom.pad_world_positions(
                ic, at=positions[ic_ref], rot_deg=rotations.get(ic_ref, ic.rotation_deg))
            comp_pads = geom.pad_world_positions(
                comp, at=positions[ref], rot_deg=rotations.get(ref, comp.rotation_deg))
        except Exception:
            continue
        pin_xy = ic_pads.get(str(pin))
        if pin_xy is None or len(comp_pads) < 2:
            continue
        anchor_net = net_of_pad.get((ic_ref, str(pin)))
        active = [xy for num, xy in comp_pads.items()
                  if net_of_pad.get((ref, str(num))) == anchor_net]
        if not active:
            continue
        d_active = min(math.hypot(xy[0] - pin_xy[0], xy[1] - pin_xy[1]) for xy in active)
        d_near = min(math.hypot(xy[0] - pin_xy[0], xy[1] - pin_xy[1])
                     for xy in comp_pads.values())
        if d_active - d_near <= 0.5:
            n += 1
    return n


def _reside_move(rng, movable, by_ref, nets, positions, rotations, cfg,
                 relative_anchors):
    """Coarse re-anchor of a relative-anchored companion to a different IC edge.

    For a 2-pad decoupler it BRIDGES the chosen power pin and the nearest IC ground
    pin: pick the rotation whose pad-axis best points from the power pin toward that
    ground pin, then drop the companion's power pad just outboard of the power pin.
    This is the placement that shortens BOTH the decoupling power leg AND the GND
    leg at once — the simultaneous arrangement a 0.5 mm nudge can't reach through a
    barrier (the max38641 OUT-side flip). Returns ``(kind, pos_ovr, rot_ovr)`` or
    ``None`` when the geometry isn't resolvable (caller falls back)."""
    cands = [r for r in movable if r in relative_anchors]
    if not cands:
        return None
    ref = rng.choice(cands)
    ic_ref, pin, _ = relative_anchors[ref]
    ic = by_ref.get(ic_ref)
    comp = by_ref.get(ref)
    if ic is None or comp is None or ic_ref not in positions:
        return None
    try:
        ic_pads = geom.pad_world_positions(
            ic, at=positions[ic_ref], rot_deg=rotations.get(ic_ref, ic.rotation_deg))
    except Exception:
        return None
    net_of_pad = _pad_net_map(nets)
    # the companion's pads + their nets.
    try:
        comp_pads0 = geom.pad_world_positions(comp, at=(0.0, 0.0), rot_deg=0.0)
    except Exception:
        return None
    if pin is None or str(pin) not in {str(k) for k in ic_pads}:
        # generic hop: re-anchor to a random IC pad the companion shares a net with.
        shared = [str(k) for k in ic_pads
                  if net_of_pad.get((ic_ref, str(k)))
                  and any(net_of_pad.get((ref, str(p))) == net_of_pad.get((ic_ref, str(k)))
                          for p in comp_pads0)]
        if not shared:
            return None
        pin = rng.choice(shared)
    pin = str(pin)
    power_pin = ic_pads.get(pin)
    if power_pin is None:
        return None
    power_net = net_of_pad.get((ic_ref, pin))
    # companion's power pad = the one on the anchor net; gnd pad = on a GND-role net.
    power_pad = gnd_pad = None
    for p in comp_pads0:
        n = net_of_pad.get((ref, str(p)))
        if n is not None and n == power_net:
            power_pad = str(p)
        elif n is not None and n.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            gnd_pad = str(p)
    if power_pad is None:
        power_pad = next(iter(comp_pads0))
    # nearest IC ground pin to the power pin (the return vertex).
    gnd_pin = None
    best = math.inf
    for k, xy in ic_pads.items():
        n = net_of_pad.get((ic_ref, str(k)))
        if n is None or n.rsplit("/", 1)[-1].upper() not in GROUND_ROLE_ALIASES:
            continue
        d = math.hypot(xy[0] - power_pin[0], xy[1] - power_pin[1])
        if d < best:
            best, gnd_pin = d, xy
    # An inductor / boot cap (no GND pad, or whose 2nd pad returns to a non-GND IC pin
    # like the boot cap's SW) is NOT re-sided here: the lmr33630 node_min residual is a
    # COORDINATED arrangement — the big inductor must be the node's span driver AND the
    # boot cap tucked inside (the gold reaches it because the inductor sits at its
    # VOUT-cap distance, not for node_min). A single-part re-side can't orchestrate
    # that (pulling the boot cap in alone, or pushing the inductor out alone, each
    # RAISES the considerations cost — measured), and generalising the bridge to the
    # boot cap regressed bq/tps61235 stage-3. That gap needs a multi-part / Metropolis
    # move (see design/placer_fine_arrangement_result_2026-06-26.md next ideas).
    if gnd_pad is None or gnd_pin is None:
        return None
    # SR-1901: the IC's courtyard CENTRE and true half-size — its footprint origin
    # is pin 1 on a DIP, and the origin-centred box is ~2x the package there.
    ic_rot = rotations.get(ic_ref, ic.rotation_deg)
    ix0, iy0, ix1, iy1 = geom.courtyard_offset_rect(ic, rot_deg=ic_rot)
    icx = positions[ic_ref][0] + (ix0 + ix1) / 2.0
    icy = positions[ic_ref][1] + (iy0 + iy1) / 2.0
    # BRIDGE the cap across the power pin and the nearest IC ground pin: centre it on
    # their MIDPOINT pushed OUTBOARD (so its body clears the IC), oriented so each pad
    # faces its pin. This is the max38641 gold arrangement — C1 outboard of the edge,
    # straddling VIN↔GND with both legs short — which a radial nudge from one pin
    # can't reach (the cap must sit BETWEEN the two pins, not radially out from one).
    mx, my = (power_pin[0] + gnd_pin[0]) / 2.0, (power_pin[1] + gnd_pin[1]) / 2.0
    ox, oy = mx - icx, my - icy
    on = math.hypot(ox, oy) or 1.0
    ux, uy = ox / on, oy / on               # outward radial from IC centre
    # rotation: pad-axis (power→gnd) aligned with (power_pin→gnd_pin).
    wx, wy = gnd_pin[0] - power_pin[0], gnd_pin[1] - power_pin[1]
    wn = math.hypot(wx, wy) or 1.0
    wx, wy = wx / wn, wy / wn
    best_rot, best_dot = None, -2.0
    for r in (0.0, 90.0, 180.0, 270.0):
        try:
            pr = geom.pad_world_positions(comp, at=(0.0, 0.0), rot_deg=r)
        except Exception:
            continue
        op, og = pr.get(power_pad), pr.get(gnd_pad)
        if op is None or og is None:
            continue
        ax, ay = og[0] - op[0], og[1] - op[1]
        an = math.hypot(ax, ay) or 1.0
        dot = (ax / an) * wx + (ay / an) * wy
        if dot > best_dot:
            best_dot, best_rot = dot, r
    if best_rot is None:
        return None
    try:
        cx0, cy0, cx1, cy1 = geom.courtyard_offset_rect(comp, rot_deg=best_rot)
    except Exception:
        return None
    chw, chh = (cx1 - cx0) / 2.0, (cy1 - cy0) / 2.0
    cox, coy = (cx0 + cx1) / 2.0, (cy0 + cy1) / 2.0
    ihw, ihh = (ix1 - ix0) / 2.0, (iy1 - iy0) / 2.0
    # MINIMAL outboard offset so the cap's courtyard AABB clears the IC's. Two AABBs
    # separate as soon as they're apart on EITHER axis, so push along u only as far as
    # the cheaper axis needs — projecting onto u's full extent would over-push a wide
    # IC (the lmr33630 buck) and fling the cap off its pins. Pushing by ``offset``
    # along u grows |Δx| by |ux|·offset and |Δy| by |uy|·offset from the midpoint.
    dx0, dy0 = mx - icx, my - icy
    cands = []
    if abs(ux) > 1e-6:
        cands.append(((ihw + chw) - abs(dx0)) / abs(ux))
    if abs(uy) > 1e-6:
        cands.append(((ihh + chh) - abs(dy0)) / abs(uy))
    offset = (min(cands) if cands else 0.0) + cfg.rel_anchor_gap_mm
    offset = max(offset, cfg.rel_anchor_gap_mm)
    cx, cy = mx + ux * offset - cox, my + uy * offset - coy   # centre → origin
    g = cfg.grid_mm
    return ("reside", {ref: (round(cx / g) * g, round(cy / g) * g)},
            {ref: best_rot})


def _gen_board_move(
    rng: random.Random,
    movable: list[str],
    by_ref: dict[str, PartSpec],
    nets,
    positions: dict[str, tuple[float, float]],
    rotations: dict[str, float],
    cfg: BoardPlacerConfig,
    relative_anchors: "Optional[dict]" = None,
) -> tuple[str, dict, dict]:
    """Sample one candidate move → ``(kind, pos_override, rot_override)``.

    Board move set (mirrors the schematic autoplacer, but board footprints
    rotate freely so every part is rotatable, and the HPWL target is a *pad*
    world position):

    - ``shift_toward`` a connected partner's pad (HPWL gradient; weighted 3×)
    - ``shift_random`` ±step kick (escape a directed-move pocket)
    - ``swap`` two parts' positions
    - ``rotate`` to a different 0/90/180/270 orientation
    - ``teleport`` a decoupler adjacent to its named IC pad (re-snap)
    - ``reside`` (opt-in) re-anchor a companion to a DIFFERENT IC pin/edge — the
      coarse, cross-IC-body relocation a 0.5 mm nudge can't make (the TimberWolf
      "displacement to a random location" move). For a 2-pad companion it BRIDGES
      the chosen power pin and the nearest IC ground pin (orient so each pad faces
      its pin), the arrangement the local nudge can't reach through a barrier.
    """
    reside_ok = bool(cfg.reside_move and relative_anchors)
    if len(movable) < 2:
        kinds = ["shift_toward", "shift_random", "rotate"]
    else:
        kinds = ["shift_toward", "shift_toward", "shift_toward",
                 "shift_random", "swap", "rotate", "teleport"]
    if reside_ok:
        kinds = kinds + ["reside", "reside"]
    kind = rng.choice(kinds)
    step = cfg.refine_step_mm

    if kind == "reside":
        out = _reside_move(rng, movable, by_ref, nets, positions, rotations, cfg,
                           relative_anchors)
        if out is not None:
            return out
        kind = "shift_random"

    if kind == "teleport":
        # Re-snap a decoupler to its named IC pad's outward radial.
        decs = [r for r in movable if by_ref[r].decouples]
        if not decs:
            kind = "shift_random"
        else:
            ref = rng.choice(decs)
            tgt = by_ref[ref].decouples.split(".", 1)
            ic = by_ref.get(tgt[0])
            if ic is None or ic.ref not in positions:
                kind = "shift_random"
            else:
                ic_pos = positions[ic.ref]
                ic_pads = geom.pad_world_positions(
                    ic, at=ic_pos, rot_deg=rotations.get(ic.ref, ic.rotation_deg))
                pad = ic_pads.get(tgt[1]) if len(tgt) == 2 else None
                if pad is None:
                    kind = "shift_random"
                else:
                    # outward from the IC's courtyard CENTRE (SR-1901)
                    ix0, iy0, ix1, iy1 = geom.courtyard_offset_rect(
                        ic, rot_deg=rotations.get(ic.ref, ic.rotation_deg))
                    dx = pad[0] - (ic_pos[0] + (ix0 + ix1) / 2.0)
                    dy = pad[1] - (ic_pos[1] + (iy0 + iy1) / 2.0)
                    n = math.hypot(dx, dy)
                    ux, uy = (0.0, 1.0) if n < 1e-6 else (dx / n, dy / n)
                    # SR-1901: the cap's reach back toward the pad, from its
                    # origin (a pin-1-origin THT cap is not centred on it).
                    # SR-1943: at the rotation the cap HAS — a ``rotate`` move
                    # (or the cascade) may have turned it since the spec, and
                    # the box at ``part.rotation_deg`` is then the wrong way
                    # round: the proposal sat the cap in the pad or a body
                    # length off it.
                    bx0, by0, bx1, by1 = geom.courtyard_offset_rect(
                        by_ref[ref], rot_deg=rotations.get(ref, by_ref[ref].rotation_deg))
                    hw, hh = (bx1 - bx0) / 2.0, (by1 - by0) / 2.0
                    reach = (abs(ux) * hw + abs(uy) * hh) - (
                        (bx0 + bx1) / 2.0 * ux + (by0 + by1) / 2.0 * uy)
                    tx = pad[0] + ux * (cfg.decoupler_proximity_mm + reach)
                    ty = pad[1] + uy * (cfg.decoupler_proximity_mm + reach)
                    g = cfg.grid_mm
                    return "teleport", {ref: (round(tx / g) * g, round(ty / g) * g)}, {}

    if kind == "shift_toward":
        ref = rng.choice(movable)
        partners = _board_partners(ref, nets)
        if not partners:
            kind = "shift_random"
        else:
            pr, pp = rng.choice(partners)
            ppart = by_ref.get(pr)
            if ppart is None or pr not in positions:
                kind = "shift_random"
            else:
                pads = geom.pad_world_positions(
                    ppart, at=positions[pr],
                    rot_deg=rotations.get(pr, ppart.rotation_deg))
                target = pads.get(pp) or positions[pr]
                cx, cy = positions[ref]
                dx, dy = target[0] - cx, target[1] - cy
                if abs(dx) < 0.5 * step and abs(dy) < 0.5 * step:
                    kind = "shift_random"
                else:
                    sx = _sign_step(dx, step) if abs(dx) >= abs(dy) else 0.0
                    sy = _sign_step(dy, step) if abs(dy) > abs(dx) else 0.0
                    return "shift_toward", {ref: (cx + sx, cy + sy)}, {}

    if kind == "shift_random":
        ref = rng.choice(movable)
        dx, dy = rng.choice(((step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step)))
        cx, cy = positions[ref]
        return "shift_random", {ref: (cx + dx, cy + dy)}, {}

    if kind == "swap":
        a, b = rng.sample(movable, 2)
        return "swap", {a: positions[b], b: positions[a]}, {}

    # rotate — board footprints rotate freely (unlike polarity-sensitive symbols)
    ref = rng.choice(movable)
    cur = rotations.get(ref, by_ref[ref].rotation_deg)
    new = rng.choice([r for r in (0.0, 90.0, 180.0, 270.0) if abs(r - cur) > 0.5])
    return "rotate", {}, {ref: new}


def _seed_anchor_penalty(positions, rotations, seed_pos, seed_rot, *,
                         rot_w: float) -> float:
    """Mean per-part figure drift from the seed: Euclidean position displacement
    (mm) plus ``rot_w`` × |rotation delta| (deg, wrapped to ±180). Keeps the
    intent-refine near the figure-faithful cascade seed."""
    if not seed_pos:
        return 0.0
    total, n = 0.0, 0
    for ref, (sx, sy) in seed_pos.items():
        if ref not in positions:
            continue
        x, y = positions[ref]
        d = ((x - sx) ** 2 + (y - sy) ** 2) ** 0.5
        if rot_w:
            dr = abs((rotations.get(ref, 0.0) - seed_rot.get(ref, 0.0) + 180.0)
                     % 360.0 - 180.0)
            d += rot_w * dr
        total += d
        n += 1
    return total / n if n else 0.0


def _objective_key(cfg, parts, nets, score, positions, rotations, *, w_len=None,
                   seed_pos=None, seed_rot=None):
    """Refine acceptance key: the HARD ``lex_tuple`` tiers first (never traded),
    then the configured continuous objective. ``"hpwl"`` (default) returns
    exactly ``BoardScore.acceptance_key()`` — byte-identical to the 14c refine.
    ``"routability"`` swaps in the slice-1-validated ``routability_cost``.

    ``w_len`` overrides ``cfg.refine_w_len`` for the demoted length term (the
    slice-4 comfort gate forces it to 0 on already-comfortable boards); when
    ``None`` the configured weight is used. ``seed_pos``/``seed_rot`` enable the
    intent figure-anchor regularizer (``cfg.intent_anchor_w``)."""
    if cfg.refine_objective == "routability":
        from . import routability
        obj = routability.routability_cost(
            parts, positions, rotations, nets,
            target_mm=cfg.refine_target_mm, w_route=cfg.refine_w_route,
            w_len=cfg.refine_w_len if w_len is None else w_len)
    elif cfg.refine_objective == "intent" and cfg.intent_plan is not None:
        from .intent_objective import intent_cost
        # ``intent_plan`` is one IntentPlan or a list of them (one per IC on a
        # multi-IC board) — sum the per-IC datasheet-compliance costs.
        plans = (cfg.intent_plan if isinstance(cfg.intent_plan, (list, tuple))
                 else [cfg.intent_plan])
        obj = sum(intent_cost(parts, positions, rotations, p) for p in plans)
        if cfg.intent_w_route:
            from . import routability
            obj += cfg.intent_w_route * routability.escape_deficit(
                parts, positions, rotations, nets, target_mm=cfg.refine_target_mm)
        if cfg.intent_anchor_w and seed_pos is not None:
            obj += cfg.intent_anchor_w * _seed_anchor_penalty(
                positions, rotations, seed_pos, seed_rot or {},
                rot_w=cfg.intent_anchor_rot_w)
    elif (cfg.refine_objective == "considerations"
          and cfg.considerations_plan is not None):
        # The gate's own placement scorer (in-memory surrogate). NO seed anchor:
        # the whole point is to reach the cross-IC arrangements the anchor forbids;
        # best-of-N selection by the real file scorer tames the resulting variance.
        from .considerations_objective import considerations_cost
        plans = (cfg.considerations_plan
                 if isinstance(cfg.considerations_plan, (list, tuple))
                 else [cfg.considerations_plan])
        obj = sum(considerations_cost(parts, positions, rotations, p) for p in plans)
    else:
        obj = score.hpwl
    return (score.lex_tuple(), obj)


# SR-1528 — the refine's per-proposal verdicts. ``_refine_once`` tallies every
# proposal into a ``Counter`` keyed ``"<move kind>:<verdict>"`` when the caller
# passes one, and ``_refine`` folds the restarts' counters into the placement
# report as ``refine.verdicts``; ``refine.reject_reasons`` is the same tally
# summed over move kinds. Verdicts, in the order the gate applies them:
#
#   empty         the generator produced no move (e.g. ``shift_toward`` within
#                 half a step of its target and no fallback taken)
#   lex_worse     the HARD lex tiers got worse (a new overlap / off-board /
#                 keepout / constraint violation)
#   obj_not_lower the lex tiers held but the continuous objective did not
#                 STRICTLY fall (equal counts here too — a no-op proposal)
#   gap_floor     objective fell, but the tightest cross-net pad gap dropped
#                 below the cascade seed's
#   overlap_ceil  objective fell, but total courtyard overlap grew past the seed's,
#                 or an overlap got deeper than the going-in state's (SR-2137)
#   loop_ceil     objective fell, but the hot-loop inductance rose (intent gate)
#   accepted      committed
#
# Only the FIRST failing guard is charged, so the histogram names what pins the
# board, not everything that would have. The annealing branch records only
# accepted/empty (its acceptance is stochastic by design).
REFINE_VERDICTS = ("empty", "lex_worse", "obj_not_lower", "gap_floor",
                  "overlap_ceil", "loop_ceil", "accepted")


def _undoes_forced_rotation(rot_ovr: dict, cfg: BoardPlacerConfig) -> bool:
    """SR-2062 — would this move turn a part away from an angle the caller forced?

    ``loop_orient_force`` / ``cluster_rot_force`` are how the SR-1404 and SR-596
    trials ask "what does the board look like with THIS part at THIS angle".
    The companion pass honours them, but the refine's ``rotate`` and ``reside``
    moves pick from every movable part, so the hill-climb could turn the part
    straight back and the trial then graded a board that did not carry its own
    candidate. Whether it did depended on the climb's path: on the tps56a37
    fixture main accepted no ``rotate``; with a cap one grid step further off
    the IC it accepted four, one of them C1 back from its forced 90 to 0.

    Such a proposal is discarded (and counted ``empty``: under the constraint
    it is no move). It is drawn first, so the random stream — and every board
    with nothing forced — is unchanged."""
    forced = {**(cfg.loop_orient_force or {}), **(cfg.cluster_rot_force or {})}
    return any(ref in forced
               and abs((new - forced[ref] + 180.0) % 360.0 - 180.0) > 0.5
               for ref, new in rot_ovr.items())


def _courtyard_overlap_measure(parts, positions, rotations):
    """``(area, depth_sum, depth_max)`` over every courtyard pair (SR-2137).

    ``area`` is exactly ``placer_global._total_courtyard_overlap_area`` (same
    rects, same pair order, same summation, so the same float). ``depth`` is how
    far a pair's AABBs interpenetrate on the shorter axis, ``min(dx, dy)`` —
    the ``depth_mm`` ``check_placement`` reports and SR-2115's table lists. A pair
    counts once its area is positive, as in the area sum.

    The refine needs depth beside area because neither of its other overlap
    signals sees one: the lex tier counts pairs, so a one-for-one trade keeps
    the count, and the area ceiling caps a SUM, so a shallow, long graze (0.1 x
    3 mm = 0.3 mm²) can pay for a deep corner bite (0.5 x 0.5 = 0.25 mm²)
    between two other parts."""
    rects = [geom.courtyard_rect_world(
        p, at=positions[p.ref], rot_deg=rotations.get(p.ref, p.rotation_deg))
        for p in parts]
    area = depth_sum = depth_max = 0.0
    sides = side_map(parts)
    for i in range(len(rects)):
        ra = rects[i]
        for j in range(i + 1, len(rects)):
            if sides is not None and sides.apart(parts[i].ref, parts[j].ref):
                continue
            rb = rects[j]
            a = geom.aabb_overlap_area(ra, rb)
            area += a
            if a > 0.0:
                d = min(min(ra[2], rb[2]) - max(ra[0], rb[0]),
                        min(ra[3], rb[3]) - max(ra[1], rb[1]))
                depth_sum += d
                depth_max = max(depth_max, d)
    return area, depth_sum, depth_max


def _deepens_overlap(measure, ref, eps: float) -> bool:
    """SR-2137 — would a candidate with overlap ``measure`` make the board's
    courtyard overlap DEEPER than the going-in state ``ref``? It does if the
    summed depth grows or any pair goes deeper than the deepest one there was.
    Both ``(area, depth_sum, depth_max)`` from ``_courtyard_overlap_measure``."""
    return measure[1] > ref[1] + eps or measure[2] > ref[2] + eps


def _refine_once(
    parts, seed_positions, seed_rotations, outline, cfg, *,
    fixed, switcher_keepouts, nets, seed, w_len=None, locked_refs=frozenset(),
    regions=None, relative_anchors=None, stats=None, keepouts=None,
):
    """One greedy hill-climb from the seed. Returns ``(positions, rotations,
    score, accepted)``. A move commits iff it *strictly* lowers
    ``BoardScore.acceptance_key()`` AND keeps the tightest cross-net pad
    channel no tighter than the cascade seed's — so HPWL gains can't compress
    the board into an unroutable layout (the compactness↔routability trade).

    ``w_len`` (slice-4 comfort gate) overrides the demoted length weight for the
    routability objective; ``None`` ⇒ ``cfg.refine_w_len``.

    ``stats`` (optional ``collections.Counter``) receives one ``"<kind>:<verdict>"``
    tick per proposal — see ``REFINE_VERDICTS`` (SR-1528)."""
    by_ref = {p.ref: p for p in parts}
    movable = [p.ref for p in parts if p.ref not in fixed]
    rng = random.Random(seed)
    net_of_pad = _pad_net_map(nets)

    best_pos = dict(seed_positions)
    best_rot = dict(seed_rotations)

    # Fine-arrangement: the considerations objective grades decoupling proximity
    # holistically (power leg slack + GND-leg return), and the datasheet-tight hand
    # golds straddle the cap BETWEEN its power and ground pins — nearest pad ~1.6 mm
    # from the power pin, BEYOND the recipe's tight max_dist (1.0 mm). That HARD
    # anchor is redundant with (and tighter than) the objective here, so relax its
    # budget for the considerations refine so the gold straddle is reachable; the
    # objective + best-of-N keep the cap close. Other objectives use it unchanged.
    if (cfg.refine_objective == "considerations" and relative_anchors):
        relative_anchors = {
            r: (a, p, max(d * _CONSIDERATIONS_ANCHOR_RELAX, d))
            for r, (a, p, d) in relative_anchors.items()}
    # ...and let companions migrate to a NEW IC edge: the refine outline is the tight
    # seed bbox, so a re-side that puts a cap outboard of the seed footprint reads as
    # off-board and is rejected. The final outline is recomputed after the refine to
    # fit every part, so this in-loop bound is artificial — pad it generously for the
    # considerations refine (no effect on the emitted board).
    if cfg.refine_objective == "considerations" and outline is not None:
        m = _CONSIDERATIONS_OUTLINE_PAD_MM
        outline = (outline[0] - m, outline[1] - m, outline[2] + m, outline[3] + m)

    def _score(pos, rot):
        return score_board(parts, pos, rot, outline,
                           switcher_keepouts=switcher_keepouts, nets=nets,
                           edge_tolerance_mm=cfg.edge_tolerance_mm,
                           locked_refs=locked_refs, regions=regions,
                           relative_anchors=relative_anchors, back_refs=back_refs(parts),
                           keepouts=keepouts)       # SR-3528: the board's areas too

    # Figure-anchor regularizer reference: the seed is the figure-faithful cascade
    # output, so displacement from it = drift off the datasheet figure.
    _seed_pos, _seed_rot = dict(seed_positions), dict(seed_rotations)

    best_score = _score(best_pos, best_rot)
    best_key = _objective_key(cfg, parts, nets, best_score, best_pos, best_rot,
                              w_len=w_len, seed_pos=_seed_pos, seed_rot=_seed_rot)
    # Routability floor: the cascade seed routes clean, so its tightest
    # cross-net channel is a safe lower bound — never let the refine go below it.
    gap_floor = _min_cross_net_pad_gap(parts, best_pos, best_rot, net_of_pad)
    # Fine-arrangement: the considerations objective targets the datasheet-TIGHT
    # arrangement (the hand golds route clean at cross-net gaps BELOW the cascade
    # seed's — max38641 gold 1.32 mm vs seed 1.56 mm), so the seed-relative floor
    # structurally blocks the gold. Relax it to a manufacturability floor (still
    # never tighter than a real clearance); the body-overlap ceiling below remains
    # the HARD no-collision guard, and routability is validated by best-of-N + the
    # route suite, not this per-move proxy.
    if cfg.refine_objective == "considerations":
        gap_floor = min(gap_floor, _CONSIDERATIONS_GAP_FLOOR_MM)
    # Courtyard-overlap ceiling: the seed's total overlap area. The lex tier only
    # counts overlapping pairs, so it can't stop an existing graze from growing
    # into a short (incl. same-net pairs the gap floor ignores). Never accept a
    # move that increases total courtyard overlap beyond the seed.
    #
    # SR-2137: an overlap may also not get DEEPER than the going-in state (the
    # current best; the annealer's current state) — not in total and not by a
    # pair deeper than the deepest there was. The count and the area cap both
    # let a one-for-one trade swap a shallow overlap for a deep one. A board
    # with no overlap is untouched: its seed depth is 0 and the count tier
    # already refuses any. The guard draws nothing, so the random stream of a
    # board it never refuses is the same.
    best_ov = _courtyard_overlap_measure(parts, best_pos, best_rot)
    overlap_ceil = best_ov[0]
    # Real-loop ceiling (intent): the seed's hot-loop mounting inductance. The
    # intent refine never accepts a move that raises it — protects the *real*
    # commutation loop (which the rubric's loop term does not; it's anti-correlated
    # in the gain regime). Constant cap_to_via/plane_depth ⇒ a faithful relative
    # bound. ``None`` ⇒ no gate.
    loop_ceil = None
    if (cfg.intent_loop_gate and cfg.refine_objective == "intent"
            and cfg.intent_plan is not None and getattr(cfg.intent_plan, "loops", ())):
        from .intent_objective import hot_loop_inductance_nh
        loop_ceil = hot_loop_inductance_nh(parts, best_pos, best_rot, cfg.intent_plan)
    eps = 1e-6

    accepted = 0
    stall = 0
    if not movable:
        return best_pos, best_rot, best_score, 0

    def _first_failing_guard(tp, tr, ref_ov):
        """``(name of the first guard the candidate fails or None, its overlap
        measure)``. Evaluated in the gate's historical order (gap, overlap,
        loop); ``ref_ov`` is the going-in state's overlap measure. A deeper
        overlap is charged to ``overlap_ceil``, the overlap guard's verdict."""
        if _min_cross_net_pad_gap(parts, tp, tr, net_of_pad) < gap_floor - eps:
            return "gap_floor", None
        ov = _courtyard_overlap_measure(parts, tp, tr)
        if ov[0] > overlap_ceil + eps or _deepens_overlap(ov, ref_ov, eps):
            return "overlap_ceil", ov
        if (loop_ceil is not None and hot_loop_inductance_nh(
                parts, tp, tr, cfg.intent_plan) > loop_ceil + eps):
            return "loop_ceil", ov
        return None, ov

    def _tick(kind, verdict):
        if stats is not None:
            stats[f"{kind}:{verdict}"] += 1

    anneal = cfg.refine_anneal and cfg.refine_objective == "considerations"
    if anneal:
        # Metropolis: wander a CURRENT state; keep the BEST seen. Accept a move that
        # worsens the continuous objective with prob exp(−Δ/T); never trade the HARD
        # lex tiers (legality). T cools geometrically so late iterations are a pure
        # hill-climb.
        import math as _math
        # Annealing-only safety (a strict climb stays near the safe seed; Metropolis
        # wanders): a stricter cross-net pad-gap floor so it can't compact into a
        # shorting pad pair, and an orient-non-worsening guard so it can't flip a cap
        # broadside — both invisible to placement_mean (the selection metric).
        anneal_gap = max(gap_floor, _CONSIDERATIONS_ANNEAL_GAP_MM)
        seed_facing = _orient_facing_count(parts, by_ref, best_pos, best_rot,
                                           relative_anchors, net_of_pad)

        def _anneal_safe(tp, tr):
            """True iff the move is annealing-safe: legal, plus a stricter pad gap (no
            shorting compaction) and no drop in ANCHORED-cap facing vs the seed.
            (Unanchored caps aren't tracked here — the reason annealing stays opt-in.)"""
            if _min_cross_net_pad_gap(parts, tp, tr, net_of_pad) < anneal_gap - eps:
                return False, None
            if _orient_facing_count(parts, by_ref, tp, tr, relative_anchors,
                                    net_of_pad) < seed_facing:
                return False, None
            failed, ov = _first_failing_guard(tp, tr, cur_ov)
            return failed is None, ov

        cur_pos, cur_rot, cur_key = dict(best_pos), dict(best_rot), best_key
        cur_ov = best_ov
        T = max(cfg.anneal_T0, 1e-9)
        for _ in range(cfg.refine_iters):
            kind, pos_ovr, rot_ovr = _gen_board_move(
                rng, movable, by_ref, nets, cur_pos, cur_rot, cfg,
                relative_anchors=relative_anchors)
            if _undoes_forced_rotation(rot_ovr, cfg):
                pos_ovr, rot_ovr = {}, {}
            T *= cfg.anneal_cooling
            if not pos_ovr and not rot_ovr:
                _tick(kind, "empty")
                continue
            trial_pos = {**cur_pos, **pos_ovr}
            trial_rot = {**cur_rot, **rot_ovr}
            cand = _score(trial_pos, trial_rot)
            cand_key = _objective_key(cfg, parts, nets, cand, trial_pos, trial_rot,
                                      w_len=w_len, seed_pos=_seed_pos, seed_rot=_seed_rot)
            # HARD lex must not worsen; the continuous objective may anneal.
            if cand_key[0] > cur_key[0]:
                continue
            d_obj = cand_key[1] - cur_key[1]
            take = d_obj <= 0 or rng.random() < _math.exp(-d_obj / T)
            if not take:
                continue
            safe, trial_ov = _anneal_safe(trial_pos, trial_rot)
            if not safe:
                continue
            cur_pos, cur_rot, cur_key, cur_ov = trial_pos, trial_rot, cand_key, trial_ov
            accepted += 1
            _tick(kind, "accepted")
            if cand_key < best_key:                 # new best-seen → keep it
                best_pos, best_rot, best_score, best_key = (
                    trial_pos, trial_rot, cand, cand_key)
        return best_pos, best_rot, best_score, accepted

    for _ in range(cfg.refine_iters):
        kind, pos_ovr, rot_ovr = _gen_board_move(
            rng, movable, by_ref, nets, best_pos, best_rot, cfg,
            relative_anchors=relative_anchors)
        if _undoes_forced_rotation(rot_ovr, cfg):
            pos_ovr, rot_ovr = {}, {}
        if not pos_ovr and not rot_ovr:
            _tick(kind, "empty")
            continue
        trial_pos = {**best_pos, **pos_ovr}
        trial_rot = {**best_rot, **rot_ovr}
        cand = _score(trial_pos, trial_rot)
        cand_key = _objective_key(cfg, parts, nets, cand, trial_pos, trial_rot,
                                  w_len=w_len, seed_pos=_seed_pos, seed_rot=_seed_rot)
        if cand_key < best_key:
            failed, trial_ov = _first_failing_guard(trial_pos, trial_rot, best_ov)
            if failed is None:
                best_pos, best_rot = trial_pos, trial_rot
                best_score = cand
                best_key = cand_key
                best_ov = trial_ov
                accepted += 1
                stall = 0
                _tick(kind, "accepted")
                continue
            _tick(kind, failed)
        elif stats is not None:
            _tick(kind, "lex_worse" if cand_key[0] > best_key[0] else "obj_not_lower")
        stall += 1
        if stall >= cfg.refine_stall:
            break
    return best_pos, best_rot, best_score, accepted


def _refine(
    parts, seed_positions, seed_rotations, outline, cfg, *,
    fixed, switcher_keepouts, nets, locked_refs=frozenset(), regions=None,
    relative_anchors=None, stats=None, keepouts=None,
):
    """Multi-restart wrapper: run ``_refine_once`` from ``refine_restarts``
    seeds and keep the lowest-key result (ties → lowest seed). Deterministic.

    ``stats`` (optional ``Counter``) collects every restart's per-proposal
    verdicts (SR-1528); see ``refine_verdict_histogram`` for the report shape."""
    # Slice-4 comfort gate: if the (shared) seed is already comfortable, drop the
    # demoted length term so the routability refine never compacts an
    # already-routable board for length — the large-board channel-erosion failure
    # (mcu routed 0→108). Computed once; all restarts share the seed. Only the
    # routability objective has a length term to gate; "hpwl" is untouched.
    w_len_eff = None
    if cfg.refine_objective == "routability":
        from . import routability
        seed_esc = routability.escape_deficit(
            parts, seed_positions, seed_rotations, nets,
            target_mm=cfg.refine_target_mm)
        if seed_esc <= cfg.refine_comfort_eps:
            w_len_eff = 0.0
    best = None
    best_key = None
    total_accepted = 0
    if stats is None:
        stats = Counter()
    for i in range(max(1, cfg.refine_restarts)):
        pos, rot, score, acc = _refine_once(
            parts, seed_positions, seed_rotations, outline, cfg,
            fixed=fixed, switcher_keepouts=switcher_keepouts, nets=nets,
            seed=cfg.refine_seed + i, w_len=w_len_eff, locked_refs=locked_refs,
            regions=regions, relative_anchors=relative_anchors, stats=stats,
            keepouts=keepouts)
        total_accepted += acc
        key = _objective_key(cfg, parts, nets, score, pos, rot, w_len=w_len_eff,
                             seed_pos=seed_positions, seed_rot=seed_rotations)
        if best is None or key < best_key:
            best = (pos, rot, score)
            best_key = key
    return best[0], best[1], best[2], total_accepted


def refine_verdict_histogram(stats) -> dict:
    """Shape a ``_refine`` verdict ``Counter`` for the placement report:
    ``{"proposed": N, "reject_reasons": {verdict: n}, "verdicts": {kind: {verdict: n}}}``.
    Every verdict in ``REFINE_VERDICTS`` is present (zero when unseen) so a
    reader can diff two boards' histograms without key checks."""
    reasons = dict.fromkeys(REFINE_VERDICTS, 0)
    by_kind: dict[str, dict[str, int]] = {}
    for key, n in sorted(stats.items()):
        kind, verdict = key.split(":", 1)
        reasons[verdict] = reasons.get(verdict, 0) + n
        by_kind.setdefault(kind, dict.fromkeys(REFINE_VERDICTS, 0))[verdict] = n
    return {"proposed": sum(stats.values()), "reject_reasons": reasons,
            "verdicts": by_kind}

