"""E2 companion groups: output-cap row, input-cap cluster, half bridges, FB dividers,
config pull-ups, orphan tuck.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

import math

from . import footprint_geom as geom
from .placer_anchor_geom import (
    _CARDINAL_NORMALS,
    _escape_normal,
    _is_ground_net,
    _orient_toward,
    _pin_local_target,
)
from .placer_constraints import _part_center_half, _part_reach, _part_rect, _rects_overlap
from .two_sides import in_the_way


def _place_output_cap_row(rel, by_ref, positions, rotations, half, cfg, nets, *,
                          anchored):
    """Lay a buck/boost OUTPUT-cap group as a horizontal row beside the inductor.

    The output caps (VOUT) connect to the inductor's output node, NOT an IC pin, so
    the IC-relative anchor binder can't place them — they fall to the orphan seeder,
    which COLUMNS them vertically (breaking the gold's output-cap row, M4=0). The
    gold instead groups them next to the inductor output. Run *after*
    :func:`_apply_relative_anchors` (so the inductor is placed), this anchors each
    unanchored cap on the inductor's output net into a horizontal row OUTBOARD of
    the inductor (continuing the IC→inductor direction, clear of the pin-side
    companions), then FREEZES the row so the legalizer keeps the axis. Same net as
    the inductor output ⇒ no different-net short to dodge.

    Gated on a ``tight`` SIDE-HINT anchor (recipe ``tight_decaps``: ``tight`` with no
    explicit ``offset``) — NOT the intent realizer, whose tight anchors carry an
    offset — OR on ``cluster_output_caps`` (the no-gold buck path: cluster the VOUT
    caps at the inductor output so the SW→L→VOUT→Cout chain is one local group and
    VOUT doesn't have to cross the board — the max38641 inductor-route fix). Intent
    boards (bq/tps) and every non-tight_decaps board stay byte-identical with the
    flag off. Returns ``(moved, frozen)``."""
    tight_gold = any(getattr(a, "tight", False) and a.offset is None for a in rel)
    if not (tight_gold or cfg.cluster_output_caps):
        return set(), set()
    refs_of_net: dict[str, set] = {}
    nets_of_ref: dict[str, set] = {}
    ind_pad_on_net: dict[tuple, str] = {}
    for n in (nets or ()):
        for (r, pd) in n.nodes:
            refs_of_net.setdefault(n.name, set()).add(r)
            nets_of_ref.setdefault(r, set()).add(n.name)
            ind_pad_on_net[(r, n.name)] = str(pd)
    placed = {a.ref for a in rel} | set(anchored)
    # When clustering output caps, output/bulk-role caps that the binder anchored to
    # the IC's VOUT (sense) pin are RE-CLAIMED to the inductor output — the buck's
    # power output node lives at the inductor, not the IC sense pin, so pulling them
    # here (overriding the IC anchor) keeps the SW→L→VOUT→Cout chain local.
    out_role_refs = ({a.ref for a in rel if a.role in ("output", "bulk")}
                     if cfg.cluster_output_caps else set())
    moved: set[str] = set()
    frozen: set[str] = set()
    for aind in sorted([a for a in rel if a.role == "inductor" and a.ref in positions],
                       key=lambda a: a.ref):
        ind_ref = aind.ref
        # the inductor's output net = the one carrying unanchored caps (not the SW
        # net, which goes to the IC pin the inductor is anchored on). With
        # ``cluster_output_caps`` also reclaim the output/bulk caps the binder pinned
        # to the IC VOUT pin (they're "placed", but belong at the inductor output).
        cand: dict[str, list[str]] = {}
        for net in nets_of_ref.get(ind_ref, set()):
            caps = [r for r in refs_of_net.get(net, set())
                    if r != ind_ref and r in by_ref and r in positions
                    and r.startswith("C")
                    and (r not in placed or r in out_role_refs)]
            if caps:
                cand[net] = sorted(caps)
        if not cand:
            continue
        out_net = max(cand, key=lambda n: (len(cand[n]), n))
        caps = cand[out_net]
        ind = by_ref[ind_ref]
        ind_rot = rotations.get(ind_ref, ind.rotation_deg)
        ind_pads = geom.pad_world_positions(ind, at=positions[ind_ref], rot_deg=ind_rot)
        op = ind_pads.get(ind_pad_on_net.get((ind_ref, out_net)), positions[ind_ref])
        # Compact placement: a HORIZONTAL row (gold's M4 axis) CENTRED on the
        # inductor output pad's x, offset PERPENDICULAR (in y) just clear of the
        # inductor, on the side away from the IC. Centring on the inductor means
        # the row doesn't extend the board's long (IC→inductor) axis the way the
        # old outboard step did (which flung the caps a full row-length past the
        # inductor — board ~3x wide, see the hand-vs-algo render); it only grows
        # the short axis by one cap height. VOUT trace to the inductor stays short.
        # FIRST PRINCIPLES (datasheet rule 7: VOUT path wide + DIRECT — a short,
        # thick VOUT is better PDN; the *direction* follows the downstream load, NOT
        # the datasheet figure). So anchor each output cap's VOUT pad right at the
        # inductor output ``op`` (~one gap away) and lay the group on the VOUT-output
        # side, perpendicular to the inductor→output axis — the VOUT connections are
        # then the bare pad-to-pad gap, whichever way VOUT exits.
        # SR-1901: "away from the body" is from the inductor's COURTYARD centre.
        (iox, ioy), _ihalf = _part_center_half(ind, ind_rot)
        cx0, cy0 = positions[ind_ref][0] + iox, positions[ind_ref][1] + ioy
        ux, uy = op[0] - cx0, op[1] - cy0
        un = math.hypot(ux, uy) or 1.0
        ux, uy = ux / un, uy / un                 # inductor → output, away from body
        perp = (-uy, ux)
        # orient each cap so its VOUT pad faces ``op`` (along −u), pad-aware
        rots, voff, perp_half = {}, {}, {}
        for ref in caps:
            comp = by_ref[ref]
            vpad = ind_pad_on_net.get((ref, out_net))
            r = (_orient_toward(comp, vpad, ux, uy) if vpad is not None
                 else rotations.get(ref, comp.rotation_deg))
            rots[ref] = r
            pads_local = geom.pad_world_positions(comp, at=(0.0, 0.0), rot_deg=r)
            voff[ref] = pads_local.get(str(vpad), (0.0, 0.0))
            _off, (hw, hh) = _part_center_half(comp, r)       # SR-1901: true size
            perp_half[ref] = abs(perp[0]) * hw + abs(perp[1]) * hh
        if cfg.cluster_output_caps:
            # IN-LINE chain along the inductor→output axis: VOUT becomes a straight
            # collinear run L1.VOUT → C2.VOUT → C3.VOUT, so the inductor's large pad
            # has a clear straight escape (the perpendicular row pinched it — the
            # max38641 residual hop). Each cap's VOUT pad faces back toward the
            # inductor (−u); the body steps outward (+u).
            along_half = {r: abs(ux) * _part_center_half(by_ref[r], rots[r])[1][0]
                          + abs(uy) * _part_center_half(by_ref[r], rots[r])[1][1]
                          for r in caps}
            run = cfg.cluster_gap_mm
            for ref in caps:
                tvx = op[0] + ux * run
                tvy = op[1] + uy * run
                positions[ref] = (tvx - voff[ref][0], tvy - voff[ref][1])
                rotations[ref] = rots[ref]
                run += 2 * along_half[ref] + cfg.cluster_gap_mm
                moved.add(ref)
                frozen.add(ref)
            _clear_row_of_inductor(caps, ind, ind_rot, positions[ind_ref], (ux, uy),
                                   by_ref, positions, rotations)
            continue
        total = sum(2 * perp_half[r] for r in caps) + cfg.cluster_gap_mm * (len(caps) - 1)
        lat = -total / 2.0
        for ref in caps:
            lat_c = lat + perp_half[ref]
            # target VOUT-pad world = op + u·gap (clear of the inductor) + perp·lat
            tvx = op[0] + ux * cfg.cluster_gap_mm + perp[0] * lat_c
            tvy = op[1] + uy * cfg.cluster_gap_mm + perp[1] * lat_c
            positions[ref] = (tvx - voff[ref][0], tvy - voff[ref][1])
            rotations[ref] = rots[ref]
            lat += 2 * perp_half[ref] + cfg.cluster_gap_mm
            moved.add(ref)
            frozen.add(ref)
        _clear_row_of_inductor(caps, ind, ind_rot, positions[ind_ref], (ux, uy),
                               by_ref, positions, rotations)
    return moved, frozen


# SR-2115: the farthest an output-cap row steps out along the inductor -> output
# axis to clear the inductor's envelope, and the step it takes.
_ROW_CLEAR_STEP_MM = 0.025
_ROW_CLEAR_MAX_MM = 2.0


def _clear_row_of_inductor(caps, ind, ind_rot, ind_pos, u, by_ref, positions,
                           rotations) -> None:
    """SR-2115 — step a freshly laid output-cap row out along ``u`` (inductor ->
    output, away from the body) until no cap's envelope overlaps the inductor's.

    The row is laid by PAD: each cap's VOUT pad one ``cluster_gap_mm`` past the
    inductor's output pad centre. Two-pad parts at a pad gap of about 0.29 mm
    leave their envelopes 0.225 mm into each other (each envelope is the pads
    plus 0.25 mm), and the row is FROZEN, so the legalizer never separates
    them: lmr33630's C5/C6 against L1, and the integrated-buck C3/L1, were a
    KiCad ``courtyards_overlap`` once SR-2085 drew the envelope as the courtyard.
    The whole row moves together, so its axis and spacing are kept; a row that
    already clears does not move."""
    ind_box = _part_rect(ind, ind_pos, ind_rot)
    boxes = {r: _part_rect(by_ref[r], positions[r],
                           rotations.get(r, by_ref[r].rotation_deg)) for r in caps}
    n = round(_ROW_CLEAR_MAX_MM / _ROW_CLEAR_STEP_MM)
    for k in range(n + 1):
        t = k * _ROW_CLEAR_STEP_MM
        dx, dy = u[0] * t, u[1] * t
        if not any(_rects_overlap(ind_box, (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy))
                   for b in boxes.values()):
            break
    else:
        return                      # no clear step within reach: leave it as laid
    if t == 0.0:
        return
    for r in caps:
        x, y = positions[r]
        positions[r] = (x + dx, y + dy)


_OCTANT_VECTORS = {
    "N": (0.0, -1.0), "S": (0.0, 1.0), "E": (1.0, 0.0), "W": (-1.0, 0.0),
    "NE": (0.7071067811865476, -0.7071067811865476),
    "SE": (0.7071067811865476, 0.7071067811865476),
    "SW": (-0.7071067811865476, 0.7071067811865476),
    "NW": (-0.7071067811865476, -0.7071067811865476),
}

# A recipe side_hint is only honoured as the cluster's outboard direction when it
# has at least this much OUTWARD component (dot with the IC edge normal at the pin).
# A corner VIN pin with an edge-parallel hint (tps546c23 pin 21 is on the SE corner,
# recipe hint N) would otherwise push the input caps UP into the IC body / exposed
# pad — fall back to the edge normal when the hint points inward.
_OUTWARD_MIN = 0.1
# SR-1522: a VIN pin whose off-axis offset is at least this fraction of the IC's
# half-extent sits at a corner, so the input-cap re-snap also tries the other
# edge's outward normal.
_CORNER_FRAC = 0.6
# Clearance back-off: when a re-snapped cluster row's courtyard overlaps the IC or a
# placed neighbour, step the whole row this far further outboard per try, up to this
# cap, before reverting to the (DRC-safe) legalizer spot.
_CLUSTER_BACKOFF_STEP_MM = 0.5
_CLUSTER_BACKOFF_MAX_MM = 6.0


def _placed_obstacle_aabbs(by_ref, positions, rotations, exclude):
    """Courtyard AABBs ``(x0,y0,x1,y1)`` of every placed part NOT in ``exclude`` —
    the obstacle set a re-snap row must clear (the IC's courtyard already covers its
    body + exposed pad, so landing a cap outside every courtyard ⇒ DRC-clean).
    ``exclude`` is the row itself; a part that shares no side with it is no
    obstacle (#634)."""
    out = []
    for ref, pos in in_the_way(positions, exclude, by_ref).items():
        if ref in exclude or ref not in by_ref:
            continue
        # SR-1901: the real box, which is not centred on a pin-1-origin part.
        out.append(_part_rect(by_ref[ref], pos,
                              rotations.get(ref, by_ref[ref].rotation_deg)))
    return out


def _place_input_cap_cluster(by_ref, positions, rotations, cfg, plan,
                             side_hints=None):
    """Re-cluster a converter's hot-loop INPUT (VIN) caps tight against the IC's VIN
    pin after placement settles — the input-side analogue of the output-cap re-snap.

    The VIN input caps bind to the IC's VIN pin via the relative-anchor binder, but
    the legalize/refine sweeps then drift them off the pin (measured tps546c23: C2
    seated 2.8 mm at bind, ended 6.4 mm after legalize; C1 5.7 → 8.2 mm) — they
    columned off the crowded 40-pin edge ring. Re-seat them now that the IC's pose
    is final: each input cap's VIN pad lands one ``cluster_gap`` outboard of the IC
    VIN pin so the hot commutation loop (Cin across PVIN/PGND, closed by the IC's
    internal FETs) stays tight. Then freeze.

    The cluster's outboard direction follows the cap's recipe ``side_hint`` octant
    when given (so a multi-rail board whose ``side`` term is applicable keeps each
    rail's input cap on its datasheet side — tps65263's PVIN1/2/3 are E/W/S); the
    distance to the pin is the gap regardless of direction, so proximity is preserved
    either way. With no usable hint it falls back to the geometric IC-centre→VIN-pin
    outboard (tps546c23, whose side term is N/A on its synthetic footprint).

    Identifies the input caps from the :class:`IntentPlan` ``loops`` (each loop's
    ``comp_power_pad`` is a hot-loop cap's VIN pad, ``ic_power_pin`` the IC VIN pad) —
    the same binding-derived hot-loop signal the refine objective reads. Returns
    ``(moved, frozen)``; empty when no plan / no hot-loop caps. Caller gates on the
    no-gold ``cluster_output_caps`` path so the gold corpus stays byte-identical."""
    if plan is None:
        return set(), set()
    side_hints = side_hints or {}
    plans = plan if isinstance(plan, (list, tuple)) else [plan]
    moved: set[str] = set()
    frozen: set[str] = set()
    for pl in plans:
        by_pin: dict[tuple, list[tuple[str, str]]] = {}
        for loop in (getattr(pl, "loops", ()) or ()):
            ic_pin, comp_pad = loop[0], loop[1]
            ic_ref, ic_pad = ic_pin[0], str(ic_pin[1])
            cap_ref, cap_pad = comp_pad[0], str(comp_pad[1])
            if (ic_ref not in by_ref or ic_ref not in positions
                    or cap_ref not in by_ref or cap_ref not in positions
                    or not cap_ref.startswith("C")):
                continue
            by_pin.setdefault((ic_ref, ic_pad), []).append((cap_ref, cap_pad))
        for (ic_ref, ic_pad), caps in by_pin.items():
            ic = by_ref[ic_ref]
            ic_rot = rotations.get(ic_ref, ic.rotation_deg)
            ic_pads = geom.pad_world_positions(ic, at=positions[ic_ref], rot_deg=ic_rot)
            vp = ic_pads.get(ic_pad)
            if vp is None:
                continue
            # Outboard direction: the OUTWARD EDGE NORMAL of the IC edge the VIN pin
            # sits on (axis-aligned, straight away from the body) — honouring the cap's
            # hinted octant only when the group shares one AND it agrees with that
            # normal (so a side-graded multi-rail cap keeps its datasheet edge). The
            # edge normal is load-bearing over both the raw hint and the centre→pin
            # radial: tps546c23's VIN pin is on the SE CORNER, so the recipe hint N
            # points UP into the IC / exposed pad (a clearance short) AND the radial
            # points DIAGONALLY into the south output-cap/inductor cluster (forcing a
            # large back-off). The edge normal (here E) pushes the caps cleanly off the
            # body into open space. The dominant fractional pin offset picks the edge.
            # SR-1901: fractions of the REAL box about its own centre.
            (icx, icy), (ic_hw, ic_hh) = _part_center_half(ic, ic_rot)
            cx0, cy0 = positions[ic_ref][0] + icx, positions[ic_ref][1] + icy
            fx = (vp[0] - cx0) / (ic_hw or 1.0)
            fy = (vp[1] - cy0) / (ic_hh or 1.0)
            if abs(fx) >= abs(fy):
                ex, ey = (1.0 if fx >= 0 else -1.0), 0.0
            else:
                ex, ey = 0.0, (1.0 if fy >= 0 else -1.0)
            hints = {side_hints.get(c) for c, _ in caps}
            hint = next(iter(hints)) if len(hints) == 1 else None
            if hint in _OCTANT_VECTORS:
                hx, hy = _OCTANT_VECTORS[hint]
                ux, uy = (hx, hy) if (hx * ex + hy * ey) > _OUTWARD_MIN else (ex, ey)
            else:
                ux, uy = ex, ey
            # A PERPENDICULAR row centred on the VIN pin (mirrors the output-cap
            # non-cluster branch): both input caps sit one ``cluster_gap`` outboard of
            # the pin, spread laterally, so BOTH hug it (a chain flings the 2nd cap a
            # body-length out, past its budget). This is the truest realisation of "VIN
            # input-cap clustering" — every input decoupler close to the pin.
            #
            # ⚠ ROUTABILITY TRADE-OFF (measured, deliberately shipped): on the dense
            # 40-pin tps546c23 the tight cluster crowds the pin-ring escapes and FR
            # regresses 13→16 unrouted (every standoff 1.5/3.0/4.5 mm regressed; the
            # legalizer's 6-8 mm drift is FR's most-routable spot). The placement is
            # electrically correct (hot loop → perfect, datasheet rule = minimise the
            # input loop); the FR shortfall is a routing-strategy gap (inner-layer /
            # via-in-pad escape for the blocked GND/SW/BP6, like the gate-escape lever),
            # tracked separately. Integrated bucks with room (max38641 0↔0, adp5052)
            # don't regress. Shipped per the placement-correct, route-later call.
            order = sorted(set(caps))
            obstacles = _placed_obstacle_aabbs(by_ref, positions, rotations,
                                               exclude={c for c, _ in order})

            def _search(ux, uy, slide):
                """The first clear row stepping outboard along ``(ux, uy)``, as
                ``(seats, rots)``, or ``None`` when nothing clears within the cap.
                ``slide`` also tries the row slid along the edge at each step."""
                perp = (-uy, ux)
                rots, voff, perp_half = {}, {}, {}
                for cap_ref, cap_pad in order:
                    comp = by_ref[cap_ref]
                    r = _orient_toward(comp, cap_pad, ux, uy)
                    rots[cap_ref] = r
                    pads_local = geom.pad_world_positions(comp, at=(0.0, 0.0), rot_deg=r)
                    voff[cap_ref] = pads_local.get(cap_pad, (0.0, 0.0))
                    _off, (hw, hh) = _part_center_half(comp, r)   # SR-1901: true size
                    perp_half[cap_ref] = abs(perp[0]) * hw + abs(perp[1]) * hh
                total = (sum(2 * perp_half[c] for c, _ in order)
                         + cfg.cluster_gap_mm * (len(order) - 1))

                def _row_at(standoff, shift=0.0):
                    """Cap origins for the perpendicular row seated ``standoff`` outboard
                    of the VIN pin and slid ``shift`` along it (the part-origin = pad
                    target minus the cap's pad offset, so the VIN pad lands on the
                    row)."""
                    seats, lat = {}, -total / 2.0 + shift
                    for cap_ref, _ in order:
                        lat_c = lat + perp_half[cap_ref]
                        tvx = vp[0] + ux * standoff + perp[0] * lat_c
                        tvy = vp[1] + uy * standoff + perp[1] * lat_c
                        seats[cap_ref] = (tvx - voff[cap_ref][0], tvy - voff[cap_ref][1])
                        lat += 2 * perp_half[cap_ref] + cfg.cluster_gap_mm
                    return seats

                # Clearance guard (the standing lesson: a re-snap that lifts the proximity
                # score but SHORTS pads is a GOODHART trap — validate against DRC, not the
                # scorer). Seat the row one ``cluster_gap`` outboard, then step the WHOLE
                # row further out until no cap courtyard overlaps the IC (incl. its exposed
                # pad) or an already-placed neighbour; if nothing clears within the cap,
                # REVERT to the legalizer spot (DRC-safe) rather than ship a short.
                def _clears(seats):
                    placed = []
                    for cap_ref, _ in order:
                        box = _part_rect(by_ref[cap_ref], seats[cap_ref], rots[cap_ref])
                        if any(geom.aabb_overlap_area(box, ob) > 0.0
                               for ob in obstacles):
                            return False
                        if any(geom.aabb_overlap_area(box, ob) > 0.0 for ob in placed):
                            return False
                        placed.append(box)
                    return True

                # SR-1522: at each standoff also try the row slid along the edge by
                # up to half its own length, nearest first, so a neighbour that
                # clips one end of a centred row does not push it a whole step out.
                n_slide = int(total / 2.0 / _CLUSTER_BACKOFF_STEP_MM) if slide else 0
                shifts = [0.0] + [sg * k * _CLUSTER_BACKOFF_STEP_MM
                                  for k in range(1, n_slide + 1) for sg in (1, -1)]
                standoff = cfg.cluster_gap_mm
                while standoff <= cfg.cluster_gap_mm + _CLUSTER_BACKOFF_MAX_MM:
                    for shift in shifts:
                        cand = _row_at(standoff, shift)
                        if _clears(cand):
                            return cand, rots
                    standoff += _CLUSTER_BACKOFF_STEP_MM
                return None

            # SR-1522: a CORNER VIN pin has two outboard edges. The edge normal is
            # the right first choice, but when the arrangement has filled that
            # corridor (tps546c23 on the corrected LQFN-40_RVF land: the FB/RT
            # divider column holds it, so the row only cleared at 6 mm) the other
            # edge's normal can be open right at the pin. Search both and keep the
            # tighter seat, so the caps take the CLOSEST FEASIBLE standoff whatever
            # basin the rest of the board lands in. A pin on a plain edge (its
            # off-axis fraction below ``_CORNER_FRAC``) has one direction, as before.
            #
            # Only that second direction slides along its edge. The primary row
            # keeps its centred search: sliding it was measured to buy the plan
            # pin a tighter seat at the cost of the grader's other VIN pins and
            # the BST cap (lt8640 placement_mean -0.09, tps546c25 -0.08).
            dirs = [(ux, uy, False)]
            if abs(fx) >= abs(fy) and abs(fy) >= _CORNER_FRAC:
                dirs.append((0.0, 1.0 if fy >= 0 else -1.0, True))
            elif abs(fy) > abs(fx) and abs(fx) >= _CORNER_FRAC:
                dirs.append((1.0 if fx >= 0 else -1.0, 0.0, True))
            found = [r for r in (_search(*d) for d in dirs) if r is not None]
            if not found:
                continue   # leave the caps at their legalizer spot, unfrozen

            # Improvement guard: the re-snap is a RESCUE for legalizer-stranded
            # caps (6-8 mm off the pin) — with the side-hint reliability gate the
            # caps often arrive already pin-tight, and the pin's clear window is
            # then taken, so the row only clears several backoff steps out.
            # Re-seating a 1.5 mm cap at a 5.8 mm row is a strictly worse hot
            # loop; keep the row only when it tightens the WORST cap's VIN-pad →
            # pin distance, else leave the legalizer spots (unfrozen), matching
            # the clearance-revert branch above.
            def _worst_pin_dist(origin_of, rot_of):
                worst = 0.0
                for cap_ref, cap_pad in order:
                    p = geom.pad_world_positions(
                        by_ref[cap_ref], at=origin_of[cap_ref],
                        rot_deg=rot_of(cap_ref)).get(cap_pad)
                    if p is None:
                        return math.inf
                    worst = max(worst, math.hypot(p[0] - vp[0], p[1] - vp[1]))
                return worst

            chosen, rots = min(
                found, key=lambda f: _worst_pin_dist(f[0], lambda c: f[1][c]))
            inc = _worst_pin_dist(
                positions,
                lambda c: rotations.get(c, by_ref[c].rotation_deg))
            new = _worst_pin_dist(chosen, lambda c: rots[c])
            if new >= inc:
                continue   # incumbent already tighter — keep it, unfrozen
            for cap_ref, _ in order:
                positions[cap_ref] = chosen[cap_ref]
                rotations[cap_ref] = rots[cap_ref]
                moved.add(cap_ref)
                frozen.add(cap_ref)
    return moved, frozen


# Min standoff (mm) the frozen half-bridge loop sits PAST the controller courtyard
# (a clean clearance even on a sparse edge). The actual standoff grows to clear the
# analog companion ring on the SW pin's escape edge (computed in-pass), capped at
# ``_HB_MAX_STANDOFF_MM`` so a stray deep part can't fling the loop off the board.
_HB_COMPANION_STANDOFF_MM = 2.0
_HB_MAX_STANDOFF_MM = 7.0
# SW-node channel (mm) between the HS and LS FET — a routing lane for the SW / gate
# escape on a constrained 2-layer board, kept small so the commutation loop stays tight.
_HB_PAIR_GAP_MM = 1.5


def _place_half_bridges(bridges, by_ref, positions, rotations, half, cfg, nets,
                        *, already_placed=frozenset()):
    """Pull each recognized discrete half-bridge into a TIGHT commutation loop at
    its controller's switch pin — killing the far "leftover" FET column.

    For a synchronous-buck CONTROLLER the power stage (HS-FET, LS-FET, input cap,
    inductor) is external and binds to no IC pin, so the FETs land in the placer's
    south column far from the controller; the commutation loop
    (Cin → HS drain → SW → LS source → PGND → Cin) is then huge. This pass places
    each rail's {HS, LS, Cin, L} as a compact group hugging the controller's SW pin
    for that rail:

    * the FET pair stacks side-by-side ALONG the controller edge (perpendicular to
      the SW pin's escape normal ``u``) — HS nearest the SW pin, LS next to it — so
      the SW node (HS source ↔ LS drain) is the short segment between them;
    * the input cap Cin tucks just outboard of the pair (it returns to the LS
      source / PGND, closing the high-di/dt loop over the FET pair);
    * the inductor sits on the SW node just past the pair toward the output.

    Each FET is oriented so its switch-node (SW) pad faces the controller. The whole
    group is placed beyond the controller courtyard along ``u`` and returned as the
    FROZEN set, so the orphan column-puller skips these FETs and the legalizer keeps
    the tight loop (pushing other clusters off it). No recognized bridge ⇒ no-op
    (the integrated-converter / gold corpus path is untouched). Returns
    ``(moved, frozen)``."""
    moved: set[str] = set()
    frozen: set[str] = set()
    if not bridges:
        return moved, frozen

    # (ref, net) -> pad number, so each member can be oriented by its net pad.
    pad_on_net: dict[tuple, str] = {}
    for n in (nets or ()):
        for (r, pd) in n.nodes:
            pad_on_net[(r, n.name)] = str(pd)

    gap = cfg.cluster_gap_mm
    for b in sorted(bridges, key=lambda b: b.sw_net):
        ctrl = by_ref.get(b.ctrl_ref)
        if ctrl is None or b.ctrl_ref not in positions:
            continue
        ic_pos = positions[b.ctrl_ref]
        ic_rot = rotations.get(b.ctrl_ref, ctrl.rotation_deg)
        ic_pads = geom.pad_world_positions(ctrl, at=ic_pos, rot_deg=ic_rot)
        sw_pad = ic_pads.get(b.ctrl_sw_pin) if b.ctrl_sw_pin else None
        if sw_pad is None:
            continue
        u = _escape_normal(ctrl, ic_pos, ic_rot, sw_pad)   # outward edge normal
        perp = (-u[1], u[0])                                # along the controller edge

        # Members in loop order, each with the pad that should face the SW pin.
        # HS source / LS drain are both on SW; Cin power pad on the input net; L
        # input pad on SW. We orient FETs so their SW pad points back toward ``u``.
        hs = by_ref.get(b.hs_fet)
        ls = by_ref.get(b.ls_fet)
        if hs is None or ls is None:
            continue

        # Orient each FET so its SW pad faces the controller (along −u), SNAPPED to a
        # cardinal so the body stays axis-aligned and packs tight (a fractional
        # angle balloons the perp half-extent and scatters the pair). The SW node is
        # the abutting edge between the two FETs.
        def _orient_member(ref, net, default):
            comp = by_ref.get(ref)
            if comp is None:
                return default
            pad = pad_on_net.get((ref, net))
            if pad is None:
                return default
            return round(_orient_toward(comp, pad, u[0], u[1]) / 90.0) * 90.0 % 360.0

        hs_rot = _orient_member(b.hs_fet, b.sw_net, rotations.get(b.hs_fet, hs.rotation_deg))
        ls_rot = _orient_member(b.ls_fet, b.sw_net, rotations.get(b.ls_fet, ls.rotation_deg))

        # Layout origin: push past the controller courtyard along ``u`` so the group
        # clears the IC body, anchored on the SW pin's escape line.
        x0, y0, x1, y1 = geom.courtyard_rect_world(ctrl, at=ic_pos, rot_deg=ic_rot)
        ic_reach = abs(u[0]) * (x1 - x0) / 2.0 + abs(u[1]) * (y1 - y0) / 2.0
        # SR-1901: measured from the controller's ORIGIN (``ic_pos``), which is not
        # its courtyard centre on a pin-1-origin package.
        (_cox, _coy), _chalf = _part_center_half(ctrl, ic_rot)
        ic_reach = ic_reach + (_cox * u[0] + _coy * u[1])
        pin_u = sw_pad[0] * u[0] + sw_pad[1] * u[1]
        ic_far_u = (ic_pos[0] * u[0] + ic_pos[1] * u[1]) + ic_reach

        # Place the FET pair side-by-side along ``perp``, centred on the SW pin's
        # escape line. HS on the −perp side (toward the SW pin tangentially), LS on
        # +perp; the SW node is the abutting edge between them.
        _hs_off, (hs_hw, hs_hh) = _part_center_half(hs, hs_rot)   # SR-1901: true sizes
        _ls_off, (ls_hw, ls_hh) = _part_center_half(ls, ls_rot)
        hs_u = abs(u[0]) * hs_hw + abs(u[1]) * hs_hh     # half-extent along u
        ls_u = abs(u[0]) * ls_hw + abs(u[1]) * ls_hh
        hs_p = abs(perp[0]) * hs_hw + abs(perp[1]) * hs_hh
        ls_p = abs(perp[0]) * ls_hw + abs(perp[1]) * ls_hh

        # along-u offset that clears the controller courtyard for the deeper FET,
        # PLUS a standoff past the analog companion RING (the FB/TRIP/V5FILT/boot
        # parts the binder tucks on the same edges). Landing the frozen FET loop
        # *beyond* that ring keeps it from colliding with the scored companions
        # (which the legalizer would otherwise have to scatter to resolve, tanking
        # their proximity/side grades). The standoff is computed ADAPTIVELY: how deep
        # along ``u`` the already-placed companions that overlap the FET pair's perp
        # footprint reach, past the IC courtyard — so a sparse edge stands off little
        # and a crowded one stands off just enough. Floored at a small clearance.
        clear = max(hs_u, ls_u)
        pair_perp_half = hs_p + ls_p + gap          # FET pair half-span along perp
        ring_depth = 0.0
        for oref in (already_placed or ()):
            opos = positions.get(oref)
            if opos is None or oref in (b.hs_fet, b.ls_fet) or oref not in by_ref:
                continue
            orot = rotations.get(oref, by_ref[oref].rotation_deg)
            (oox, ooy), (ohw, ohh) = _part_center_half(by_ref[oref], orot)
            opos = (opos[0] + oox, opos[1] + ooy)        # SR-1901: its courtyard centre
            o_u = (opos[0] - ic_pos[0]) * u[0] + (opos[1] - ic_pos[1]) * u[1]
            o_p = (opos[0] - sw_pad[0]) * perp[0] + (opos[1] - sw_pad[1]) * perp[1]
            o_perp_half = abs(perp[0]) * ohw + abs(perp[1]) * ohh
            o_u_half = abs(u[0]) * ohw + abs(u[1]) * ohh
            # only companions on this escape side whose body straddles the perp lane
            if o_u <= ic_reach or abs(o_p) > pair_perp_half + o_perp_half:
                continue
            ring_depth = max(ring_depth, (o_u + o_u_half) - ic_reach)
        # cap so a stray deep companion can't fling the loop off the controller
        standoff = min(max(ring_depth + gap, _HB_COMPANION_STANDOFF_MM),
                       _HB_MAX_STANDOFF_MM)
        a = max(ic_far_u + standoff + clear - pin_u, gap + clear)
        # base centre on the SW escape line at depth ``a``
        bx = sw_pad[0] + u[0] * a
        by = sw_pad[1] + u[1] * a

        def _set(ref, rot, cu, cp):
            """Place ``ref`` at along-u offset ``cu`` from the base centre and perp
            offset ``cp``, and FREEZE it so the tight commutation loop survives the
            legalizer. The standoff (``a``) lands the loop past the analog companion
            ring, so freezing it doesn't collide with the scored companions."""
            # (cu, cp) seat the part's courtyard CENTRE; emit its origin (SR-1901).
            (ox, oy), _h = _part_center_half(by_ref[ref], rot)
            positions[ref] = (bx + u[0] * (cu - a) + perp[0] * cp - ox,
                              by + u[1] * (cu - a) + perp[1] * cp - oy)
            rotations[ref] = rot
            moved.add(ref)
            frozen.add(ref)

        # FET pair: HS at perp = -(hs_p), LS at perp = +(ls_p), separated by a small
        # SW-node channel at perp 0. A hair of channel between the two FETs (rather
        # than hard-abutting) gives the autorouter a lane to escape the SW / gate
        # pins on a constrained 2-layer board while keeping the commutation loop tight.
        pair_gap = max(gap, _HB_PAIR_GAP_MM)
        _set(b.hs_fet, hs_rot, a, -(hs_p + pair_gap / 2.0))
        _set(b.ls_fet, ls_rot, a, +(ls_p + pair_gap / 2.0))

        # Input cap Cin: just outboard (further along ``u``) of the FET pair,
        # centred — its power pad returns over the FET pair, closing the loop tight.
        # Only relocate it when it is a genuine orphan (not already placed as a
        # recipe companion / output-cap row). The inductor + boot caps are recipe
        # companions placed (and scored) at the controller pin by the binder; the
        # half-bridge pass deliberately leaves them there so the proximity/side
        # grades for those pin-anchored parts are unchanged — it only claims the
        # otherwise-columned FETs and the unbound input cap.
        if (b.input_cap and b.input_cap in by_ref and b.input_cap not in frozen
                and b.input_cap not in already_placed):
            cap = by_ref[b.input_cap]
            cpad = pad_on_net.get((b.input_cap, b.in_net))
            crot = (round(_orient_toward(cap, cpad, u[0], u[1]) / 90.0) * 90.0 % 360.0
                    if cpad is not None
                    else rotations.get(b.input_cap, cap.rotation_deg))
            _coff, (chw, chh) = _part_center_half(cap, crot)
            c_perp = abs(perp[0]) * chw + abs(perp[1]) * chh
            # beside the LS FET (+perp) so it clears the inductor on the SW-node line.
            _set(b.input_cap, crot, a, (ls_p + pair_gap / 2.0) + gap + c_perp)

        # Inductor: seat it on the SW NODE LINE (perp 0) just OUTBOARD of the FET pair
        # — symmetric to both FET switch pads — SW pad facing back toward the pair, and
        # FREEZE it, completing the power stage. On an external-FET controller the
        # inductor's controller SW pin is OCCUPIED by this frozen FET cluster, so
        # leaving it to the binder strands it; placing it on the SW node clusters it
        # where it physically belongs. The intent grader/objective re-anchor its
        # proximity to the FET SW pad to match (recipes.datasheet_intent /
        # intent_objective), so it no longer reads as "far from the SW pin". Relocated
        # even though it is a recipe companion (in ``already_placed``) — that's lever A.
        lpad = pad_on_net.get((b.inductor, b.sw_net)) if b.inductor else None
        if (b.inductor and b.inductor in by_ref and b.inductor not in frozen
                and lpad is not None):
            L = by_ref[b.inductor]
            # the FET switch node: midpoint of the HS/LS pads on sw_net (now placed).
            hs_swp = geom.pad_world_positions(
                hs, at=positions[b.hs_fet], rot_deg=hs_rot).get(pad_on_net.get((b.hs_fet, b.sw_net)))
            ls_swp = geom.pad_world_positions(
                ls, at=positions[b.ls_fet], rot_deg=ls_rot).get(pad_on_net.get((b.ls_fet, b.sw_net)))
            if hs_swp is not None and ls_swp is not None:
                mx, my = (hs_swp[0] + ls_swp[0]) / 2.0, (hs_swp[1] + ls_swp[1]) / 2.0
                lrot = round(_orient_toward(L, lpad, -u[0], -u[1]) / 90.0) * 90.0 % 360.0
                op = geom.pad_world_positions(L, at=(0.0, 0.0), rot_deg=lrot).get(lpad, (0.0, 0.0))
                # place L so its SW pad sits one gap OUTBOARD of the FET switch node.
                g = cfg.grid_mm
                cx = mx + u[0] * cfg.cluster_gap_mm - op[0]
                cy = my + u[1] * cfg.cluster_gap_mm - op[1]
                positions[b.inductor] = (round(cx / g) * g, round(cy / g) * g)
                rotations[b.inductor] = lrot
                moved.add(b.inductor)
                frozen.add(b.inductor)

        # Boot cap (VBSTx ↔ SWx): like the inductor, its controller boot pin is on the
        # same edge as the SW pin and gets shoved off by the frozen FET cluster. But it
        # is graded at the BOOT pin (not the SW node), so TUCK it tight at the
        # controller boot pin (boot pad facing the pin) and FREEZE it — it stays near
        # its pin (proximity preserved, no re-grade) and the legalizer can't scatter it.
        sw_members = {r for n in (nets or ()) if n.name == b.sw_net for (r, _p) in n.nodes}
        used = {b.hs_fet, b.ls_fet, b.input_cap, b.inductor, b.ctrl_ref}
        for r in sorted(sw_members - used):
            comp = by_ref.get(r)
            if comp is None or r in frozen or r in already_placed and False:
                continue
            try:
                cpads = geom.pad_world_positions(comp, at=(0.0, 0.0), rot_deg=0.0)
            except Exception:
                continue
            if len(cpads) != 2:
                continue                              # boot cap is a 2-pad passive
            # its non-SW net that lands on a controller pin = the boot/VBST net.
            boot_net = boot_pin = None
            for n in (nets or ()):
                if n.name == b.sw_net or r not in {x for x, _ in n.nodes}:
                    continue
                cp = pad_on_net.get((b.ctrl_ref, n.name))
                if cp is not None and cp in ic_pads:
                    boot_net, boot_pin = n.name, ic_pads[cp]
                    break
            if boot_pin is None:
                continue
            bpad = pad_on_net.get((r, boot_net))
            brot = (round(_orient_toward(comp, bpad, *_escape_normal(ctrl, ic_pos, ic_rot, boot_pin)) / 90.0) * 90.0 % 360.0
                    if bpad is not None else rotations.get(r, comp.rotation_deg))
            bu = _escape_normal(ctrl, ic_pos, ic_rot, boot_pin)
            # SR-1901: the cap's reach back TOWARD the pin, from its origin.
            reach = _part_reach(comp, brot, -bu[0], -bu[1])
            g = cfg.grid_mm
            cx = boot_pin[0] + bu[0] * (cfg.rel_anchor_gap_mm + reach)
            cy = boot_pin[1] + bu[1] * (cfg.rel_anchor_gap_mm + reach)
            positions[r] = (round(cx / g) * g, round(cy / g) * g)
            rotations[r] = brot
            moved.add(r)
            frozen.add(r)
            break                                     # one boot cap per rail
    return moved, frozen


# How far (mm) to lean an FB/TRIP divider cluster toward its hinted octant along the
# IC-edge tangent. DISABLED (0.0): the lean only ever helped the `side` term, and that
# term is now correctly marked NOT-APPLICABLE for these synthetic-footprint multi-rail
# parts (their hints don't reproduce the datasheet pinout — score_datasheet_intent's
# systematic-mismatch guard; design/leverc_floorplan_scoping_2026-06-27.md). With side
# ungraded, the lean was pure Goodhart: pulling the dividers off their pins toward a
# phantom hint REGRESSED every physical term (tps59124 proximity 0.962→0.925,
# compactness 0.84→0.79, isolation 0.571→0.442, score 0.834→0.773). At 0.0 the pass
# still does its real job — freezing each divider as a cohesive 1-D stack so the
# legalizer can't scatter a leg (R4↔R6 7.1 mm→3.5 mm, proximity 0.944→0.962). Kept as
# a knob in case a REAL-footprint multi-rail part (side reliable) ever wants the lean.
_FB_HINT_BIAS_MM = 0.0


def _place_fb_trip_dividers(rel_anchors, by_ref, positions, rotations, cfg,
                            *, bridges):
    """Keep each rail's FB/TRIP resistor divider WHOLE at its controller pin.

    On a multi-rail external-FET controller the FB / TRIP dividers are recipe
    companions; the edge-ring packer (``_apply_relative_anchors``) already SEEDS each
    group cohesively at the pin's hinted corner. But the group is left un-frozen, so
    the courtyard legalizer — resolving the dense ring of frozen FET / inductor /
    boot-cap clusters this part class adds — SCATTERS a divider's second leg to the
    OPPOSITE IC edge (VFB2's R4 lands SW where R6 sits NE; TRIP2's R3 lands NW where
    its hint is S). That is the residual ``side`` miss on tps59124.

    This pass re-seats each multi-leg divider as a cohesive 1-D stack along the IC
    edge at the pin and FREEZES it, so the legalizer can't split it. The stack centre
    is the seed centroid leaned toward the hinted octant (``_FB_HINT_BIAS_MM``) so
    both legs land in the hint octant. Distinct from the boot-cap tuck (which de-traps
    a part off an SW edge the FET cluster occupies): here it's pair-cohesion — keep
    each ``{VFBx: 2 R}`` group whole on its datasheet side.

    Gated on ``bridges`` (a recognized discrete half-bridge ⇒ a multi-rail external-
    FET controller). No bridge ⇒ no-op ⇒ the integrated-converter gold corpus is
    byte-identical. Returns ``(moved, frozen)``."""
    moved: set[str] = set()
    frozen: set[str] = set()
    if not bridges:
        return moved, frozen

    # Group resistor anchors by (anchor IC, anchor pin) — one divider / pull group.
    groups: dict[tuple[str, str], list] = {}
    for a in rel_anchors:
        if (a.role == "resistor" and a.pin and a.ref in by_ref
                and a.ic_ref in by_ref and a.ref in positions):
            groups.setdefault((a.ic_ref, str(a.pin)), []).append(a)

    g = cfg.grid_mm
    gap = cfg.cluster_gap_mm
    for (ic_ref, pin), grp in sorted(groups.items()):
        if ic_ref not in positions:
            continue
        members = sorted(grp, key=lambda a: (a.order, a.ref))
        ctrl = by_ref[ic_ref]
        ic_pos = positions[ic_ref]
        ic_rot = rotations.get(ic_ref, ctrl.rotation_deg)
        ic_pads = geom.pad_world_positions(ctrl, at=ic_pos, rot_deg=ic_rot)
        pin_pad = ic_pads.get(pin)
        if pin_pad is None:
            continue
        u = _escape_normal(ctrl, ic_pos, ic_rot, pin_pad)   # outward edge normal
        perp = (-u[1], u[0])                                # along the IC edge
        # SR-1901: the pack works on courtyard CENTRES (origin + offset).
        boxes = {a.ref: _part_center_half(
            by_ref[a.ref], rotations.get(a.ref, by_ref[a.ref].rotation_deg))
            for a in members}
        ctr = {r: (positions[r][0] + off[0], positions[r][1] + off[1])
               for r, (off, _h) in boxes.items()}
        cx = sum(ctr[a.ref][0] for a in members) / len(members)
        cy = sum(ctr[a.ref][1] for a in members) / len(members)
        hint = next((a.side_hint for a in members if a.side_hint), None)
        if hint:
            hv = (sum(_CARDINAL_NORMALS.get(c, (0.0, 0.0))[0] for c in hint),
                  sum(_CARDINAL_NORMALS.get(c, (0.0, 0.0))[1] for c in hint))
            hlen = math.hypot(*hv) or 1.0
            # lean only along ``perp`` (the spread axis): a lean along ``u`` would
            # change proximity to the pin, not the octant. Project the hint onto perp.
            hp = (hv[0] * perp[0] + hv[1] * perp[1]) / hlen
            cx += perp[0] * hp * _FB_HINT_BIAS_MM
            cy += perp[1] * hp * _FB_HINT_BIAS_MM
        # order members by seeded tangential coordinate, then pack along ``perp`` with
        # body-clearance separations centred on the leaned centre.
        seeded_t = {a.ref: (ctr[a.ref][0] - cx) * perp[0]
                    + (ctr[a.ref][1] - cy) * perp[1] for a in members}
        ordered = sorted(members, key=lambda a: seeded_t[a.ref])
        phalf = []
        for a in ordered:
            _off, (hw, hh) = boxes[a.ref]
            phalf.append(abs(perp[0]) * hw + abs(perp[1]) * hh)
        span = sum(2 * p for p in phalf) + gap * (len(ordered) - 1)
        t = -span / 2.0
        for a, p in zip(ordered, phalf):
            tc = t + p
            (ox, oy), _h = boxes[a.ref]
            nx = cx + perp[0] * tc - ox
            ny = cy + perp[1] * tc - oy
            positions[a.ref] = (round(nx / g) * g, round(ny / g) * g)
            moved.add(a.ref); frozen.add(a.ref)
            t += 2 * p + gap
    return moved, frozen


def _place_config_pullups(rel_anchors, by_ref, positions, rotations, cfg):
    """Re-seat a controller's CONFIG-PIN pull-up resistors adjacent to their IC pin.

    A PMBus/alert/config pull-up (recipe role ``pullup``: SMB_ALERT, PMB_CLK/DATA, EN)
    ties a signal pin to a rail. Its recipe ``side_hint`` is often an octant off the
    pin on a synthetic footprint (tps546c23's pins 4/5/6 are on the W edge but the
    hints are SW), so the edge-ring packer + courtyard legalizer DRAG it ~6 mm south
    into the analog FB/RT divider column — stranding SMB_ALERT's R8 ~6.5 mm from pin 6
    (the genuine cooperative-route ``needs_placement`` residual).

    Re-seat each IC's pull-ups as a cohesive 1-D stack one ``cluster_gap`` outboard of
    the edge their pins sit on, ordered by pin position, then FREEZE — the same shape
    as :func:`_place_fb_trip_dividers` but keyed on role ``pullup`` and grouped across
    the pins that share an edge (not per-pin). Each is oriented so a pad faces its pin.

    Clearance-guarded (the standing lesson — validate vs DRC, not the score): if the
    stack can't clear the IC / its neighbours within the back-off cap, REVERT (leave it
    columned) rather than ship a short. The W-edge gap is bounded by the divider column,
    so the guard here mostly acts as the revert safety. Caller gates on the no-gold
    ``cluster_output_caps`` path ⇒ golds byte-identical. Returns ``(moved, frozen)``."""
    moved: set[str] = set()
    frozen: set[str] = set()
    by_ic_edge: dict[tuple[str, tuple[float, float]], list] = {}
    for a in rel_anchors:
        if not (a.role == "pullup" and a.pin and a.ref.startswith("R")
                and a.ref in by_ref and a.ref in positions
                and a.ic_ref in by_ref and a.ic_ref in positions):
            continue
        ic = by_ref[a.ic_ref]
        ic_rot = rotations.get(a.ic_ref, ic.rotation_deg)
        pin_pad = geom.pad_world_positions(
            ic, at=positions[a.ic_ref], rot_deg=ic_rot).get(str(a.pin))
        if pin_pad is None:
            continue
        u = _escape_normal(ic, positions[a.ic_ref], ic_rot, pin_pad)
        by_ic_edge.setdefault((a.ic_ref, u), []).append((a, pin_pad))

    g = cfg.grid_mm
    gap = cfg.cluster_gap_mm
    for (ic_ref, u), members in sorted(by_ic_edge.items(),
                                       key=lambda kv: (kv[0][0], kv[0][1])):
        perp = (-u[1], u[0])
        refs = {a.ref for a, _ in members}
        rots = {}
        for a, _ in members:
            comp = by_ref[a.ref]
            # Orient THIN — long axis along the edge (``perp``), so the body tucks flat
            # in the narrow gap between the IC and the analog divider column (a wide
            # 0805 turned pad-toward-pin is too fat for the ~2 mm channel; turned flat
            # it fits, with its pads facing along the edge). Snap to the 0/90 grid.
            rots[a.ref] = (round(_orient_toward(comp, None, perp[0], perp[1])
                                 / 90.0) * 90.0 % 360.0)
        cx0 = sum(pp[0] for _, pp in members) / len(members)
        cy0 = sum(pp[1] for _, pp in members) / len(members)
        ordered = sorted(members, key=lambda m: (m[1][0] - cx0) * perp[0]
                         + (m[1][1] - cy0) * perp[1])
        phalf, nhalf = [], []
        offs = {}
        for a, _ in ordered:
            # SR-1901: true size + the centre's offset from the footprint origin.
            offs[a.ref], (hw, hh) = _part_center_half(by_ref[a.ref], rots[a.ref])
            phalf.append(abs(perp[0]) * hw + abs(perp[1]) * hh)   # along-edge half
            nhalf.append(abs(u[0]) * hw + abs(u[1]) * hh)         # edge-normal half
        span = sum(2 * p for p in phalf) + gap * (len(ordered) - 1)
        base = gap + (max(nhalf) if nhalf else 0.0)

        def _stack_at(shift, offs=offs):
            """Stack one ``base`` outboard of the edge, slid ``shift`` along it."""
            seats, t = {}, -span / 2.0 + shift
            for (a, _), p in zip(ordered, phalf):
                tc = t + p
                nx = cx0 + u[0] * base + perp[0] * tc - offs[a.ref][0]
                ny = cy0 + u[1] * base + perp[1] * tc - offs[a.ref][1]
                seats[a.ref] = (round(nx / g) * g, round(ny / g) * g)
                t += 2 * p + gap
            return seats

        obstacles = _placed_obstacle_aabbs(by_ref, positions, rotations, exclude=refs)

        def _clears(seats):
            placed = []
            for a, _ in ordered:
                box = _part_rect(by_ref[a.ref], seats[a.ref], rots[a.ref])
                if any(geom.aabb_overlap_area(box, ob) > 0.0 for ob in obstacles):
                    return False
                if any(geom.aabb_overlap_area(box, ob) > 0.0 for ob in placed):
                    return False
                placed.append(box)
            return True

        # The normal direction is bounded by the analog divider column, so don't back
        # off outboard (that walks INTO the column). Instead SLIDE the cohesive stack
        # along the edge to find a clear window — the W-edge channel is blocked at one
        # end by the inductor (tps546c23 L1 to the south), so a small tangential shift
        # clears it while keeping every pull-up near its pin. Revert if none clears.
        chosen = None
        steps = int(_CLUSTER_BACKOFF_MAX_MM / _CLUSTER_BACKOFF_STEP_MM)
        for k in range(steps + 1):
            for shift in ((0.0,) if k == 0
                          else (k * _CLUSTER_BACKOFF_STEP_MM,
                                -k * _CLUSTER_BACKOFF_STEP_MM)):
                cand = _stack_at(shift)
                if _clears(cand):
                    chosen = cand
                    break
            if chosen is not None:
                break
        if chosen is None:
            # SR-1522: the cohesive stack needs one window for ALL the pull-ups on
            # the edge. When there is none, seat each pull-up on its own nearest
            # clear spot instead of leaving every one of them where the legalizer
            # put it.
            m2, f2 = _seat_pullups_singly(ordered, rots, by_ref, positions,
                                          rotations, obstacles)
            moved |= m2
            frozen |= f2
            continue
        for a, _ in ordered:
            positions[a.ref] = chosen[a.ref]
            rotations[a.ref] = rots[a.ref]
            moved.add(a.ref)
            frozen.add(a.ref)
    return moved, frozen


# A single-part pull-up seat must beat the incumbent by at least this much (mm),
# so the fallback never moves a part for a negligible gain.
_PULLUP_SEAT_MIN_GAIN_MM = 0.5
# Seat-search step (mm), on a lattice anchored at the IC pin. Not the placement
# grid: snapping to the 0.5 mm grid missed a clear seat 2 mm nearer on one
# tps546c23 nuisance member. The cap rows are not grid-snapped either.
_PULLUP_SEAT_STEP_MM = 0.25


def _seat_pullups_singly(ordered, rots, by_ref, positions, rotations, obstacles):
    """SR-1522 — per-part fallback for :func:`_place_config_pullups`.

    Each pull-up, in pin order, takes the clear seat nearest its own IC pin
    (thin orientation first, then turned 90°) on a ``_PULLUP_SEAT_STEP_MM``
    lattice anchored at the pin. It moves only when that seat is at least
    ``_PULLUP_SEAT_MIN_GAIN_MM`` nearer than where it stands. A seat must clear
    every non-pull-up courtyard (``obstacles``) and every other pull-up as it
    stands at that moment, so the result is overlap-free by construction. Boxes
    are the real courtyards (SR-1901). Returns ``(moved, frozen)``."""
    g = _PULLUP_SEAT_STEP_MM
    moved: set[str] = set()
    for a, pin in ordered:
        comp = by_ref[a.ref]
        cur = positions[a.ref]
        d_cur = math.hypot(cur[0] - pin[0], cur[1] - pin[1])
        others = [_part_rect(by_ref[b.ref], positions[b.ref],
                             rotations.get(b.ref, by_ref[b.ref].rotation_deg))
                  for b, _ in ordered if b.ref != a.ref]
        n = math.ceil(d_cur / g)
        cands = sorted(
            ((math.hypot(ix * g, iy * g), ix, iy)
             for ix in range(-n, n + 1) for iy in range(-n, n + 1)),
            key=lambda t: t[0])
        best = None
        for d, ix, iy in cands:            # nearest first: the first clear seat wins
            if best is not None or d > d_cur - _PULLUP_SEAT_MIN_GAIN_MM:
                break
            c = (pin[0] + ix * g, pin[1] + iy * g)
            for r in (rots[a.ref], (rots[a.ref] + 90.0) % 360.0):
                box = _part_rect(comp, c, r)
                if not any(geom.aabb_overlap_area(box, ob) > 0.0
                           for ob in (*obstacles, *others)):
                    best = (d, c, r)
                    break
        if best is None:
            continue
        positions[a.ref] = best[1]
        rotations[a.ref] = best[2]
        moved.add(a.ref)
    return moved, set(moved)


# Largest body half-extent (mm) an orphan may have to be pin-TUCKED rather than
# columned. A two-terminal chip passive (0402…0805, even a small inductor) clears
# this; a power MOSFET / SOIC body does not — those want commutation-loop grouping,
# not a single-pin tuck, so they fall to the legacy column.
_ORPHAN_TUCK_MAX_HALF_MM = 1.6


def _is_tuckable_orphan(comp) -> bool:
    """A small two-terminal passive that should tuck at its IC pin. Multi-pad or
    large-bodied orphans (FETs, controllers) are NOT tuckable — they keep the
    legacy column so their bigger bodies don't scatter across the IC ring."""
    cat = geom.FOOTPRINT_CATALOG.get(comp.footprint)
    if cat is None:
        return False
    if len([p for p in cat.get("pads", ()) if p]) > 2:
        return False
    _off, (hw, hh) = _part_center_half(comp, comp.rotation_deg)   # SR-1901: true size
    return max(hw, hh) <= _ORPHAN_TUCK_MAX_HALF_MM


def _pull_orphans_near_ic(parts, by_ref, positions, rotations, half, cfg, *,
                          anchored, companion_refs, ic_refs, nets):
    """TUCK IC-connected ORPHAN parts at the IC PIN they share a net with, so the
    single ``misc`` cluster's shelf-pack doesn't strand them across the board.

    An *orphan* is a non-connector, non-anchored, non-companion part that shares
    a net with exactly ONE recipe-anchored IC (e.g. an LDO's PG / feedback-divider
    resistors, which the datasheet doesn't call out as layout-critical companions
    so the recipe omits them — yet they belong by their IC, not in a leftover row).

    Each orphan is anchored at the IC pin of its (highest-priority, non-ground)
    shared net, tucked just off the IC courtyard along that pin's escape normal —
    the same compact pin-local seed the recipe companions get — instead of being
    flung into a far vertical column straight south of the IC (the old behaviour,
    which strung an LDO's feedback resistors 7-10 mm below the IC and forced power
    traces to detour around the whole board). Several orphans escaping the same IC
    edge fan out *laterally along that edge* (perpendicular to the escape normal),
    not radially, so the cluster stays a tight ring at the pins. Orphans with no
    resolvable IC-pin position fall back to the legacy south column.

    Sorted by ref ⇒ deterministic. **No-op unless recipe anchors exist**
    (``ic_refs`` empty ⇒ generic / no-recipe boards untouched) **and** a genuine
    orphan is present (boards where every IC-connected part is already a companion
    — bq25622, tps25810 — stay byte-identical). An orphan that bridges two ICs is
    left alone (ambiguous). Returns the set of reseeded refs.
    """
    if not ic_refs:
        return set()
    nets_of: dict[str, set[int]] = {}
    for i, net in enumerate(nets or ()):
        for (ref, _pad) in net.nodes:
            nets_of.setdefault(ref, set()).add(i)
    # (ref, pad) -> net name, to find the IC pin an orphan shares a (non-GND) net
    # with and to skip ground returns (those go to the plane, not a specific pin).
    net_name_of: dict[tuple, str] = {}
    for net in (nets or ()):
        for (ref, pad) in net.nodes:
            net_name_of[(ref, str(pad))] = net.name

    # group orphans by their (single) IC, deterministic by ref
    by_ic: dict[str, list[str]] = {}
    for p in sorted(parts, key=lambda q: q.ref):
        ref = p.ref
        if (ref in anchored or ref in companion_refs or ref in ic_refs
                or p.role == "connector" or ref not in positions):
            continue
        my = nets_of.get(ref)
        if not my:
            continue
        ics = [ic for ic in ic_refs
               if ic in positions and (my & nets_of.get(ic, set()))]
        if len(ics) != 1:
            continue
        by_ic.setdefault(ics[0], []).append(ref)

    gap = cfg.rel_anchor_gap_mm
    moved: set[str] = set()
    for ic_ref, refs in by_ic.items():
        ic = by_ref.get(ic_ref)
        cx, cy = positions[ic_ref]
        ic_pos = positions[ic_ref]
        ic_rot = rotations.get(ic_ref, ic.rotation_deg) if ic is not None else 0.0
        ic_pads = (geom.pad_world_positions(ic, at=ic_pos, rot_deg=ic_rot)
                   if ic is not None else {})
        # The set of nets each orphan shares with this IC, and which IC pad sits on
        # a given net — so an orphan can be tucked at its actual connecting pin.
        ic_pin_on_net: dict[str, str] = {}
        for pad in ic_pads:
            nm = net_name_of.get((ic_ref, pad))
            if nm is not None and not _is_ground_net(nm):
                ic_pin_on_net.setdefault(nm, pad)

        # For each orphan, pick the IC pin to tuck at: a non-ground net shared with
        # the IC (prefer the alphabetically-first net name for determinism). Bucket
        # by the escape edge so caps/resistors fan ALONG the edge, not in a column.
        edge_buckets: dict[tuple, list[tuple]] = {}
        leftover: list[str] = []
        for ref in sorted(refs):
            comp = by_ref.get(ref)
            # Only TUCK small two-terminal passives (the stranded R/C divider /
            # feedback resistors — Problem A). A larger / multi-terminal orphan (a
            # MOSFET, a connector-like part) wants commutation-loop recognition, not
            # a pin-tuck that scatters its big body across the IC ring; route those
            # to the legacy column where the legalizer + refine can group them.
            if comp is None or not _is_tuckable_orphan(comp):
                leftover.append(ref)
                continue
            orphan_nets = {nm for (r2, pd), nm in net_name_of.items()
                           if r2 == ref}
            shared = sorted(nm for nm in orphan_nets if nm in ic_pin_on_net)
            pad = ic_pin_on_net.get(shared[0]) if shared else None
            pad_pos = ic_pads.get(pad) if pad is not None else None
            if pad_pos is None:
                leftover.append(ref)
                continue
            u = _escape_normal(ic, ic_pos, ic_rot, pad_pos)
            edge_buckets.setdefault((ic_ref, u), []).append((ref, comp, pad, pad_pos))

        for (gic, u), items in edge_buckets.items():
            perp = (-u[1], u[0])
            # lateral fan: order by the pin's tangential position so caps sit in
            # pin order; pins sharing an exact pad get offset side by side.
            items.sort(key=lambda it: (it[3][0] * perp[0] + it[3][1] * perp[1],
                                       it[0]))
            # parts landing on the SAME pin fan laterally off the escape line so
            # they don't stack; the running offset accumulates each body width.
            lateral_used: dict[str, float] = {}
            for ref, comp, pad, pad_pos in items:
                comp_rot = rotations.get(ref, comp.rotation_deg)
                _coff, (chw, chh) = _part_center_half(comp, comp_rot)
                perp_half = abs(perp[0]) * chw + abs(perp[1]) * chh
                lat = lateral_used.get(pad, 0.0)
                positions[ref] = _pin_local_target(
                    ic, ic_pos, ic_rot, comp, comp_rot, pad_pos, None, gap, u,
                    lateral=lat, ic_pin=pad)
                lateral_used[pad] = lat + 2 * perp_half + cfg.cluster_gap_mm
                moved.add(ref)

        # legacy south column for orphans with no resolvable connecting pin
        if leftover:
            # SR-1901: column the courtyard CENTRES under the IC's real bottom
            # edge. ``half`` (the channel-inflated box) is the size of an
            # origin-centred part, exactly as before; a pin-1-origin part uses
            # its real box, which ``half`` over-states.
            def _column_box(ref):
                part = by_ref[ref]
                off, true_half = _part_center_half(
                    part, rotations.get(ref, part.rotation_deg))
                return (off, half[ref]) if off == (0.0, 0.0) else (off, true_half)

            (iox, ioy), (_ihw, ihh) = _column_box(ic_ref)
            y = cy + ioy + ihh + cfg.cluster_gap_mm
            for ref in leftover:
                (ox, oy), (hw, hh) = _column_box(ref)
                positions[ref] = (cx + iox - ox, y + hh - oy)
                y += 2 * hh + cfg.cluster_gap_mm
                moved.add(ref)
    return moved

