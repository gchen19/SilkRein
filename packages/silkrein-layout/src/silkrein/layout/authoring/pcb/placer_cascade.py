"""The cascade: ``place_board`` and the SR-1404 loop-orient trial.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

import math
import warnings
from collections import Counter
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Optional

from ..pcb_writer import CircuitSpec
from . import footprint_geom as geom
from .back_side_settle import (
    pack_on_back,
    parts_as_placed,
    planned_back_refs,
    settle_on_back,
)
from .board_score import score_board
from .companion_infer import companion_report
from .connector_edges import seat_connectors, settle_against_connectors
from .crystal_seat import legalize_with_preseat, seat_oscillators
from .decap_supply import guess_report, on_pads, unresolved, with_supply_pins, without_pad
from .edge_seats import resolve_anchors, with_edge_connectors
from .enclosure_side_first import SideFirst
from .enclosure_side_first import as_placed as _as_placed
from .pin_order import arrange_around_hub, fanout_rules, pin_order_wanted, ratsnest
from .placer_anchor_geom import (
    _infer_decouples,
    _is_ground_net,
    _relative_anchors,
    _strip_systematic_side_hints,
)
from .placer_bridge import (
    _LOOP_ORIENT_PLC_TOL_PCT,
    _LOOP_ORIENT_ROLES,
    _quad_abs_area,
    _quad_perimeter,
)
from .placer_cluster import (
    _arrange_clusters,
    _cluster_of,
    _cluster_order,
    _group_clusters,
    _pack_cluster,
    _snap_decouplers,
)
from .placer_companions import (
    _place_config_pullups,
    _place_fb_trip_dividers,
    _place_half_bridges,
    _place_input_cap_cluster,
    _place_output_cap_row,
    _pull_orphans_near_ic,
)
from .placer_constraints import (
    _apply_keep_together,
    _explicit_outline_rect,
    _part_center_half,
    _placement_boxes,
)
from .placer_edge_guard import clear_the_edge
from .placer_envelope_guard import resolve_envelope_overlaps
from .placer_function_groups import cascade_reseat, function_grouping, snap_followers
from .placer_global import (
    _global_connector_edges,
    _global_place_adaptive,
    _keep_or_fall_back,
    _resolve_enclosure_heights,
)
from .placer_keepouts import (
    cascade_blocker,
    cascade_guard,
    cascade_legalize,
    cascade_snap,
    keepout_field,
)
from .placer_legalize import (
    _clamp_to_region,
    _compute_outline,
    _legalize,
    _resolve_cluster_clearances,
    _resolve_pad_shorts,
    _resolve_routing_channel,
    _silk_room_inflation,
    _snap_to_grid_keeping_courtyards,
    outline_as_drawn,
)
from .placer_lock_frame import seat_column_then_frame
from .placer_refine import _refine, refine_verdict_histogram
from .placer_rel_anchor import _apply_relative_anchors
from .placer_types import BoardPlacement, BoardPlacerConfig
from .placer_walls import (
    bring_caps_back,
    clear_the_walls,
    torn_off,
)
from .recipe_group import clear_of_ic, fit_groups
from .terminal_facing import face_outward, is_connector
from .two_sides import Packings, back_refs

if TYPE_CHECKING:
    from silkrein.core.constraints import Constraints


# --- the cascade -----------------------------------------------------------


def _loop_orient_requested(cfg, constraints, circuit) -> bool:
    """SR-1511 — does anything ask for the SR-1404 orientation trial on this board?

    ``cfg.loop_orient_trial`` is the board-wide switch (a caller who wants it
    everywhere); a recipe may also ask for it on its own companions via
    ``LayoutRecipe.loop_orient_trial`` -> ``Constraint.loop_orient``. Default-ON
    for the whole corpus was measured and rejected in SR-1511: the trial buys
    11.6-48.4 % of enclosed hot-loop area on 9 of 21 recipes but costs
    datasheet-side agreement on 5 of those 9, and on ``tps25810`` it breaks the
    pinned ``>= 1.0`` side-fidelity floor (1.0 -> 0.9). Per-recipe takes the
    clean wins and leaves the losing boards untouched.
    """
    if cfg.loop_orient_trial:
        return True
    fixed = getattr(constraints, "fixed", None) or {}
    return any(getattr(c, "loop_orient", False) for c in fixed.values())


def _loop_orient_metrics(circuit, placement, rel, by_ref, net_of):
    """``(area_mm2, perimeter_mm, pin_to_cap_mm)`` summed over the hot-loop
    companions of ``placement`` — the three quantities ``recipes.grader`` reports
    as ``hot_loop_area_mm2`` / ``hot_loop_perimeter_mm`` /
    ``hot_loop_placement_inductance_nh``, read straight off positions+rotations.

    Computing them here rather than importing the grader keeps the placer free of
    that dependency and makes a trial cost one placement instead of an emit,
    parse and grade. The quad and the ground vertex mirror T2b exactly:

        IC power pin -> cap power pad -> cap ground pad -> IC ground pin

    with the IC ground vertex being the ground pad nearest the **power pin** — a
    package-fixed return point, *not* the pad nearest wherever the cap's own
    ground pad lands. That distinction is not cosmetic: scoring the cap-nearest
    vertex instead picks rotations that make the board measurably worse
    (tps56a37 8.1074 -> 8.8324 mm^2).

    Membership is the grader's, carried on ``_RelAnchor.on_hot_loop`` (``bc.net in
    bound.hot_loop_nets``, ``grader.py:493``) — **not** a role guess. On tps56a37
    four companions carry a hot-loop role and only two are on the hot loop; summing
    the role set optimises a different quantity and picks rotations the grade
    rejects (tps546c23 4.8225 -> 6.5900 mm^2 when it did).

    ``pin_to_cap`` is the grader's own pad-CENTRE distance, and
    ``ac_pdn.mounting_loop_inductance`` is linear in it at a fixed return
    (``L = mu0*h*l/w``), so the sum here rises and falls exactly with the
    placement inductance the grader reports.
    """
    pos, rot = placement.positions, placement.rotations
    by_ref = _as_placed(placement, by_ref)      # SR-3519: the pads the file has
    area = perim = run = 0.0
    for a in rel:
        if not a.on_hot_loop:
            continue
        comp, ic = by_ref.get(a.ref), by_ref.get(a.ic_ref)
        if comp is None or ic is None or a.face_pad is None or a.pin is None:
            continue
        if a.ref not in pos or a.ic_ref not in pos:
            continue
        cap_pads = {str(pd): nm for (r, pd), nm in net_of.items() if r == a.ref}
        gnd = [pd for pd, nm in cap_pads.items() if _is_ground_net(nm)]
        if len(cap_pads) != 2 or len(gnd) != 1 \
                or _is_ground_net(cap_pads.get(str(a.face_pad))):
            continue
        cpads = geom.pad_world_positions(comp, at=pos[a.ref],
                                         rot_deg=rot.get(a.ref, 0.0))
        ipads = geom.pad_world_positions(ic, at=pos[a.ic_ref],
                                         rot_deg=rot.get(a.ic_ref, 0.0))
        fw, gw, pin = (cpads.get(str(a.face_pad)), cpads.get(str(gnd[0])),
                       ipads.get(str(a.pin)))
        if fw is None or gw is None or pin is None:
            continue
        # The grader takes the IC pads on the CAP'S OWN ground net
        # (``_ic_pads_on_net(circuit, pads, bc.ic_ref, g[1])``), not on any
        # ground-ish net — on a board carrying both AGND and PGND those are
        # different pins. No pad on that net ⇒ the grader scores no quad here,
        # so neither do we.
        gnet = cap_pads[gnd[0]]
        ic_gnd = [ipads[str(pd)] for (r, pd), nm in net_of.items()
                  if r == a.ic_ref and nm == gnet and str(pd) in ipads]
        if not ic_gnd:
            continue
        quad = [pin, fw, gw, min(ic_gnd, key=lambda p: math.dist(p, pin))]
        area += _quad_abs_area(quad)
        perim += _quad_perimeter(quad)
        run += math.dist(pin, fw)
    return (area, perim, run)


def _loop_orient_candidates(rel, rotations) -> list[str]:
    """SR-1404 — which companions the orientation trial may rotate, hot-loop ones
    FIRST.

    The candidate set is deliberately NOT restricted to hot-loop companions,
    even though the objective (:func:`_loop_orient_metrics`) is the hot loop.
    Rotating a cap re-flows the row packer, so a cap that is not itself on the
    hot loop still MOVES the ones that are.

    Measured on ``tps56a37`` (2026-09-13): the boot cap ``C5`` is
    ``on_hot_loop=False`` and so was never tried, yet

        C2@180         area 7.1649  perim 19.9136  run 2.8302   <- what shipped
        C2@180,C5@0    area 6.6047  perim 19.7410  run 2.5426   <- strictly better

    — a composition better on ALL THREE axes than both the baseline and the
    shipped result, unreachable because the cap that carries it is off the loop
    it improves. The ACCEPTANCE rule in :func:`_loop_orient_search` is unchanged
    (strictly lower area, no worse perimeter, run within
    :data:`_LOOP_ORIENT_PLC_TOL_PCT` of the base), so widening the SEARCH cannot
    make a board worse on the graded axes — it can only find more wins. The cost
    is the documented ``1 + 3N`` placements with a larger ``N``, and only for a
    caller that opts in.

    Hot-loop companions are ordered first so the cheap wins land before the
    speculative ones and the greedy sequence is unchanged wherever it already
    won.
    """
    elig = [a for a in rel
            if (a.role or "") in _LOOP_ORIENT_ROLES and a.orient
            and a.side_hint is not None and a.offset is None
            and a.ref in rotations]
    return ([a.ref for a in elig if a.on_hot_loop]
            + [a.ref for a in elig if not a.on_hot_loop])


def _loop_orient_search(circuit, cfg, **kw) -> BoardPlacement:
    """SR-1404 — greedily trial each hot-loop decoupler's three other grid rotations
    by RE-PLACING the board, keeping one only when the finished hot loop is
    strictly better on all three of area, perimeter and the pin->cap run.

    Why a finished-board trial and not an objective at the point of rotation:
    **the placer's seed is not the placement.** After ``_orient_toward`` picks an
    angle, the row packer re-centres the cap, ``rank_wrap_overflow`` may push it
    into a deeper radial rank, the legalizer separates it and the intent refine
    moves it again — and the ranking inverts on the way. Three seed-time
    objectives were built and measured on SR-1404 (the return leg; the grader's own
    quad at the pin-local seed; the same under a row-span budget) and every one
    of them made tps56a37 worse than doing nothing: 8.83 and 12.16 mm^2 against a
    base of 8.11. The one rotation that IS a strict win there costs 1.06 mm of
    *seed* anchor gap — which any band-based guard refuses — and the refine pass
    then gives that gap back. Only the finished board is evidence.

    Acceptance is deliberately conjunctive (``loop_compact``'s shape, SR-1319 / PR
    SR-1356): enclosed area alone is degenerate — a sliver wins on area by
    stretching — and buying area with pin->cap run is the trade the anchor tie
    band exists to refuse. A candidate must lower the area, not raise the
    perimeter, and stay within :data:`_LOOP_ORIENT_PLC_TOL_PCT` on the run.

    Cost is ``1 + 3N`` placements for ``N`` eligible companions, and *only* for a
    caller that opts in. Measured on the recipe corpus
    (``scripts/probe_1404_orient_census.py``): 7 of 19 gradable recipes carry a
    strictly-dominant rotation, several large — tps546c23 area -43.5 %, perimeter
    -26.6 %, run -41.0 %; lt8640s -32.0 % / -13.4 % / -14.1 %.
    """
    base = place_board(circuit, config=replace(
        cfg, loop_orient_trial=False, loop_orient_force={}), **kw)
    cons = kw.get("constraints")
    by_ref = {p.ref: p for p in circuit.parts}
    rel = _relative_anchors(cons, by_ref) if cons is not None else []
    cands = _loop_orient_candidates(rel, base.rotations)
    if not cands:
        return base
    net_of = {(str(r), str(pd)): n.name
              for n in (circuit.nets or ()) for (r, pd) in n.nodes}
    best, forced = base, {}
    base_m = _loop_orient_metrics(circuit, base, rel, by_ref, net_of)
    b_area, b_perim, b_run = base_m
    taken: list[str] = []
    for ref in cands:
        base_rot = base.rotations.get(ref, 0.0)
        win = None
        for k in (1, 2, 3):
            trial_force = {**forced, ref: (base_rot + 90.0 * k) % 360.0}
            trial = place_board(circuit, config=replace(
                cfg, loop_orient_trial=False, loop_orient_force=trial_force), **kw)
            area, perim, run = _loop_orient_metrics(
                circuit, trial, rel, by_ref, net_of)
            if area >= b_area - 1e-9 or perim > b_perim + 1e-9:
                continue
            # against the ORIGINAL base, not the moving best: judged per step, a
            # sequence of accepted moves could each cost <1 % and drift the run
            # arbitrarily far. The tolerance is on the total.
            if base_m[2] > 0 and ((run - base_m[2]) / base_m[2] * 100.0
                                  > _LOOP_ORIENT_PLC_TOL_PCT):
                continue
            if win is None or area < win[0]:
                win = (area, perim, run, trial, trial_force, k)
        if win is not None:
            b_area, b_perim, b_run = win[0], win[1], win[2]
            best, forced = win[3], win[4]
            taken.append(f"{ref}+{win[5] * 90}deg")
    if taken:
        best.report["loop_orient_trial"] = {
            "taken": taken, "candidates": cands,
            "area_mm2": [round(base_m[0], 4), round(b_area, 4)],
            "perimeter_mm": [round(base_m[1], 4), round(b_perim, 4)],
            "pin_to_cap_mm": [round(base_m[2], 4), round(b_run, 4)],
            "placements": 1 + 3 * len(cands),
        }
    return best


# SR-596 — roles excluded from the per-cluster rotation trial. The inductor (and
# anything else in ``_BRIDGE_BALANCE_ROLES``) already gets the FULL grid inside
# ``_orient_min_trace`` — it is the one companion whose 90° is not restricted —
# and its objective there is BALANCE across two pins, not the single active-pad
# gap this search minimises. Forcing a cluster delta onto it would overwrite a
# choice made on a better objective, so it is left alone and its cluster-mates
# still rotate around it.
_CLUSTER_ROT_EXCLUDE_ROLES = frozenset({"inductor"})


def _cluster_key(a) -> tuple[str, str]:
    """SR-596 — the cluster a companion belongs to: its anchor IC and the IC EDGE it
    was hinted onto. That is the placer's OWN grouping (the edge-ring packer packs
    a ``side_hint`` group as one row), so it is also the unit whose collinearity a
    per-cluster rotation is supposed to preserve. A companion with no hint falls
    into the IC's single ``*`` bucket rather than being rotated alone."""
    return (a.ic_ref, a.side_hint or "*")


def _cluster_rot_candidates(rel, rotations) -> dict[tuple[str, str], list[str]]:
    """SR-596 — ``{cluster key: [refs]}`` eligible for the per-cluster rotation.

    Eligible = an ``orient`` anchor with a resolvable ``face_pad``/``pin`` pair
    (the active-pad→pin gap is the objective, so a companion without one has no
    score), not a between-pins bridge (``pin2`` — rotating one destroys the
    straddle the bridge exists to make), and not a full-grid role
    (:data:`_CLUSTER_ROT_EXCLUDE_ROLES`).

    ⚠ The ``pin2`` filter only catches bridges the RECIPE declares. A cap that
    ``_maybe_bridge_to_gnd`` auto-bridges is rebound to a between-pins anchor
    *during* placement, which no pre-placement filter can see — it stays a
    candidate here, and its forced rotation is then silently ignored by the
    between-pins branch. :func:`_cluster_rotation_search` detects that from the
    finished board and reports it as ``rotation_not_reached`` (on the corpus:
    every eligible cap of ams1117 and lm2662)."""
    groups: dict[tuple[str, str], list[str]] = {}
    for a in rel:
        if not a.orient or a.ref not in rotations:
            continue
        if a.pin2 is not None or a.face_pad is None or a.pin is None:
            continue
        if (a.role or "") in _CLUSTER_ROT_EXCLUDE_ROLES:
            continue
        groups.setdefault(_cluster_key(a), []).append(a.ref)
    return {k: sorted(v) for k, v in groups.items() if v}


def _active_pad_gaps(placement, rel, by_ref) -> dict[str, float]:
    """SR-596 objective — each companion's ACTIVE-pad→pin **edge** gap (mm) on the
    FINISHED board. This is the quantity LIMITATIONS quotes as the measured cost of
    the 180°-only restriction (bq25622 C5 5.07 vs 4.04 mm), and the same edge-gap
    convention the M-suite's ``extract_poses`` uses, so the numbers are comparable.

    Measured on the finished placement, never at the seed: the row packer, the rank
    wrap, the legalizer and the intent refine all move a companion after its angle
    is chosen (the SR-1404 lesson — *the placer's seed is not the placement*)."""
    pos, rot = placement.positions, placement.rotations
    by_ref = _as_placed(placement, by_ref)      # SR-3519: the pads the file has
    out: dict[str, float] = {}
    for a in rel:
        if a.face_pad is None or a.pin is None:
            continue
        comp, ic = by_ref.get(a.ref), by_ref.get(a.ic_ref)
        if comp is None or ic is None or a.ref not in pos or a.ic_ref not in pos:
            continue
        crot, irot = rot.get(a.ref, 0.0), rot.get(a.ic_ref, 0.0)
        cw = geom.pad_world_positions(comp, at=pos[a.ref], rot_deg=crot).get(
            str(a.face_pad))
        pw = geom.pad_world_positions(ic, at=pos[a.ic_ref], rot_deg=irot).get(
            str(a.pin))
        if cw is None or pw is None:
            continue
        g = geom.pad_edge_gap(comp, str(a.face_pad), cw, crot,
                              ic, str(a.pin), pw, irot)
        if math.isfinite(g):
            out[a.ref] = g
    return out


def _cluster_rotation_search(circuit, cfg, **kw) -> BoardPlacement:
    """SR-596 framing 1 — pick ONE rotation per CLUSTER and re-place the board.

    ``_orient_min_trace`` evaluates only ``{base, base+180}``, so a companion can
    never turn onto the other axis. Freeing every companion independently *does*
    cut trace length (LIMITATIONS: tps61235 −20 %) but breaks the column, because
    rotation, the part's AABB and the legalizer's packing are coupled: the rotated
    caps re-pack off-axis and M4 collapses 1.0 → 0.5. Framing 1 is the bounded
    alternative — the DOF is the CLUSTER, not the part: one rotation **delta**
    (0/90/180/270) applied to every member of an IC-edge group, so members keep
    their relative orientation by construction.

    Greedy, one cluster at a time, judged on the FINISHED board:
    :func:`_active_pad_gaps` summed over every eligible companion. Acceptance is
    the BOARD-WIDE sum, not the cluster's own — rotating one cluster re-flows the
    packer for the others, so a cluster-local win paid for by its neighbours is not
    a win. Cost is ``1 + 3C`` placements for ``C`` clusters.

    This search deliberately does NOT guard M1-M4: whether per-cluster rotation
    preserves the structure is the question being measured, so building the answer
    into the acceptance rule would beg it. See
    ``design/rotation_per_cluster_m1m4_2026-09-19.md``.
    """
    # The SR-1404 trial is disabled inside every trial placement: both searches
    # re-place the whole board, so composing them is 4C x (1+3N) placements. They
    # are independent opt-ins measured independently; no shipped recipe sets both.
    trial_cfg = replace(cfg, cluster_rotation=False, cluster_rot_force={},
                        loop_orient_trial=False, loop_orient_force={})
    if cfg.loop_orient_trial:
        warnings.warn(
            "cluster_rotation and loop_orient_trial are both set; the "
            "loop-orient trial is skipped inside the cluster search (composing "
            "them is 4C x (1+3N) placements).", stacklevel=2)
    base = place_board(circuit, config=trial_cfg, **kw)
    cons = kw.get("constraints")
    by_ref = {p.ref: p for p in circuit.parts}
    rel = _relative_anchors(cons, by_ref) if cons is not None else []
    clusters = _cluster_rot_candidates(rel, base.rotations)
    if not clusters:
        return base
    base_g = _active_pad_gaps(base, rel, by_ref)
    base_total = sum(base_g.values())
    best, best_g, best_total, forced = base, base_g, base_total, {}
    taken: list[str] = []
    unreached: set[str] = set()
    for key in sorted(clusters):
        members = clusters[key]
        win = None
        for k in (1, 2, 3):
            tf = {**forced,
                  **{r: (base.rotations.get(r, 0.0) + 90.0 * k) % 360.0
                     for r in members}}
            trial = place_board(
                circuit, config=replace(trial_cfg, cluster_rot_force=tf), **kw)
            # A forced angle that does not appear on the finished board was
            # DROPPED, not declined: the between-pins branch (a recipe ``pin2``
            # bridge, or a cap ``_maybe_bridge_to_gnd`` auto-bridges at placement
            # time, which no candidate filter can see in advance) derives its
            # rotation from the straddle geometry and never consults the force.
            # Report it rather than let a board look "measured and declined" when
            # the lever never reached it — that is the vacuous-gate shape this
            # repo keeps finding.
            unreached |= {r for r in members
                          if abs((trial.rotations.get(r, 0.0) - tf[r]) % 360.0)
                          > 1e-6}
            g = _active_pad_gaps(trial, rel, by_ref)
            tot = sum(g.values())
            if tot < best_total - 1e-6 and (win is None or tot < win[0]):
                win = (tot, trial, tf, k, g)
        if win is not None:
            best_total, best, forced, best_g = win[0], win[1], win[2], win[4]
            taken.append(f"{key[0]}/{key[1]}+{win[3] * 90}deg")
    best.report["cluster_rotation_trial"] = {
        "clusters": {f"{a}/{b}": v for (a, b), v in sorted(clusters.items())},
        "taken": taken,
        "rotation_not_reached": sorted(unreached),
        "active_pad_gap_mm": [round(base_total, 4), round(best_total, 4)],
        "per_ref_before_mm": {r: round(v, 4) for r, v in sorted(base_g.items())},
        "per_ref_after_mm": {r: round(v, 4) for r, v in sorted(best_g.items())},
        "placements": 1 + 3 * len(clusters),
    }
    return best


def _pack_interior(cfg, *, clusters, order, box_half, degree, flow_rank):
    """Cascade B-D for the interior: shelf-pack each cluster, then lay the
    clusters out in signal-flow reading order (left→right, wrapping onto new
    rows so the board stays roughly square; ≤3 clusters stay on one row).
    Returns ``(packed, origins, (w, h))`` — ``(w, h)`` the whole block."""
    packed = {name: _pack_cluster(refs, box_half, cfg, degree, flow_rank)
              for name, refs in clusters.items()}
    origins = _arrange_clusters([(name, packed[name][1]) for name in order], cfg)
    return packed, origins, (
        max((origins[n][0] + packed[n][1][0] for n in order), default=0.0),
        max((origins[n][1] + packed[n][1][1] for n in order), default=0.0))


class _CascadePass:
    """SR-1838 — the state ``place_board`` threads through its stages.

    One instance per (non-trial) call. Every name the function body shared between its
    sections is an attribute, ``None`` until the stage that assigns it runs. Each stage
    method binds the attributes it touches to the local names its body always used,
    runs the original statements, and writes back the ones it assigned; containers are
    shared, so in-place mutation carries over exactly as it did between sections.
    """

    #: SR-3513 — the refs already held as a ``B.Cu`` part at its back-side pose.
    back_settled: frozenset = frozenset()
    #: SR-3528 — the rule areas that bar footprints (None: the circuit has none),
    #: and what the snap stage and the final guard had to do about them.
    keepouts = keepout_report = None
    #: #634 — ``Packings.pack``, the interior pack of the board being made.
    pack = None

    def __init__(self, circuit, cfg, switcher_keepouts, constraints, enclosure,
                 part_heights, board_thickness_mm):
        self.board = None
        self.parts = None
        self.decouples_inferred = None
        self.by_ref = None
        self.rotations = None
        self.locked = None
        self.soft = None
        self.regions = None
        self.locked_refs = None
        self.soft_refs = None
        self.anchored = None
        self.region_rects = None
        self.expl = None
        self.channel = None
        self.half = None
        self.box_half = None
        self.offsets = None
        self.connectors = None
        self.interior = None
        self.flow_report = None
        self.flow_rank = None
        self.fd_report = None
        self.positions = None
        self.clusters = None
        self.order = None
        self.decoupled = None
        self.rel_anchors = None
        self._board = None
        self.rel_moved = None
        self.rel_fixed = None
        self.rel_targets = None
        self.between_pins_notes = None
        self.outcap_moved = None
        self.outcap_frozen = None
        self.bridges = None
        self.hb_moved = None
        self.hb_frozen = None
        self.fb_moved = None
        self.fb_frozen = None
        self.orphan_moved = None
        self.backside_refs = None
        self.fixed = None
        self.outline = None
        self.refine_report = None
        self.pad_short_notes = None
        self.cluster_clear_notes = None
        self.enclosure_report = self.edge_plan = self.pin_order = None
        self.circuit, self.cfg, self.switcher_keepouts = circuit, cfg, switcher_keepouts
        self.constraints, self.enclosure = constraints, enclosure
        self.part_heights, self.board_thickness_mm = part_heights, board_thickness_mm

    def setup(self):
        """Resolve parts, constraints, anchors and the placement courtyards."""
        circuit, cfg, constraints, board = self.circuit, self.cfg, self.constraints, self.board
        parts, decouples_inferred, by_ref = self.parts, self.decouples_inferred, self.by_ref
        rotations, locked, soft, regions = self.rotations, self.locked, self.soft, self.regions
        locked_refs, soft_refs, anchored = self.locked_refs, self.soft_refs, self.anchored
        region_rects, expl, channel = self.region_rects, self.expl, self.channel
        half = self.half
        # SR-337 M5: fold keep_together adjacency groups into the subsystem clustering
        # BEFORE anything reads parts/subsystems (byte-identical when unset).
        circuit = _apply_keep_together(circuit)
        board = getattr(circuit, "board", None)
        parts = list(circuit.parts)
        decouples_inferred: dict[str, str] = {}
        if cfg.infer_decouples:
            decouples_inferred = _infer_decouples(parts, circuit.nets, constraints,
                                                  circuit.decoupling)
            if decouples_inferred:
                parts = [replace(p, decouples=decouples_inferred[p.ref])
                         if p.ref in decouples_inferred else p for p in parts]
        parts, self.decouples_resolved = with_supply_pins(parts, circuit.nets)   # #1011
        by_ref = {p.ref: p for p in parts}
        rotations = {p.ref: p.rotation_deg for p in parts}
        self.keepouts = keepout_field(parts, board)

        # SR-337 M4: synthesize hard edge anchors for the spec's edge connectors
        # (per-part ``edge`` / ``role == "edge_connector"`` / ``placement_prefs.
        # edge_connectors``) and merge them UNDER any user/recipe constraints so an
        # on-disk sidecar entry that places the same ref still wins. Resolved by the same
        # ``_resolve_constraints`` edge machinery below, so an edge connector needs
        # an explicit board outline (else that call raises with a clear message).
        constraints = with_edge_connectors(circuit, constraints)
        # SR-3513: a part whose side is known now is packed as a back-side part.
        self.back_settled = pack_on_back(
            planned_back_refs(cfg, constraints, by_ref), parts, by_ref)
        face_outward(parts, by_ref, rotations, constraints, cfg.infer_connectors)   # #1234, #1300

        # Phase 16 A1/A2: resolve user placement constraints into hard anchors
        # (locked), soft anchor seeds (soft), and region keep-ins (regions, keyed
        # ``{ref: (rect, (hw, hh))}``). Mutates ``rotations`` with any pinned angle.
        # Edge anchors inset by ``edge_anchor_inset_mm`` so pinned copper keeps its
        # board-edge clearance without breaching the connector-on-edge tolerance.
        # Parts pinned to one edge stand side by side (#1079).
        locked, soft, regions = resolve_anchors(self, constraints, board, by_ref, rotations)
        locked_refs = frozenset(locked)
        soft_refs = frozenset(soft)
        anchored = locked_refs | soft_refs
        region_rects = {ref: rect for ref, (rect, _hh) in regions.items()}
        expl = _explicit_outline_rect(board)

        # Phase 14c: grow the *placement* courtyard by a routing-channel margin so
        # the packer + legalizer leave room for a trace to pass between parts. The
        # scorer (score_board) recomputes courtyards at the bare manufacturability
        # clearance, so the overlap metric stays honest.
        channel = _resolve_routing_channel(circuit, cfg)
        # SR-337 M3: density='spaced' / silk_room inflate the placement courtyard so
        # each part gets room for its ref/value/pin silkscreen. Additive with the
        # routing channel; the scorer still recomputes at bare clearance so the
        # honesty of the overlap metric is preserved.
        channel += _silk_room_inflation(circuit)
        # SR-1901: at the rotation the part will be PLACED at — ``rotations``
        # already carries any angle a constraint pinned (an ``edge=`` connector
        # turned along its edge, a user ``rotation_deg``). This read
        # ``part.rotation_deg``, so such a part was packed and legalized with
        # its box turned 90°. Same value whenever nothing pinned an angle.
        half = {p.ref: geom._envelope_half_extents(
            p, rotations[p.ref], geom.COURTYARD_CLEARANCE_MM + channel) for p in parts}
        # SR-1804: ``half`` is the box centred on the footprint ORIGIN. A
        # pin-1-origin part (pin header, DIP, axial THT) has a real courtyard
        # offset from its origin, so that box is up to 2x too big — a 1x20
        # header packed and legalized as a ~100 mm phantom. The pack / connector
        # strip / global place / legalize passes use the real box instead:
        # ``box_half`` (true half-size) about ``position + offsets[ref]``.
        # Identical to ``half`` with no offsets for an origin-centred part. The
        # IC-relative companion passes size a part by its real box too (SR-1901:
        # ``_part_center_half`` / ``_part_reach`` / ``_part_rect``).
        self.box_half, self.offsets = _placement_boxes(
            parts, rotations, half, geom.COURTYARD_CLEARANCE_MM + channel)
        self.circuit, self.constraints, self.board = circuit, constraints, board
        self.parts, self.decouples_inferred, self.by_ref = parts, decouples_inferred, by_ref
        self.rotations, self.locked, self.soft, self.regions = rotations, locked, soft, regions
        self.locked_refs, self.soft_refs, self.anchored = locked_refs, soft_refs, anchored
        self.region_rects, self.expl, self.channel = region_rects, expl, channel
        self.half = half

    def partition(self):
        """Split connectors from interior parts; derive the power-flow rank."""
        circuit, cfg, parts, anchored = self.circuit, self.cfg, self.parts, self.anchored
        connectors, interior, flow_report = self.connectors, self.interior, self.flow_report
        flow_rank = self.flow_rank
        # Anchored parts (hard or soft) are positioned by the user, not auto-
        # arranged: drop them from the connector left-edge rule and the interior
        # cluster/pack passes (the cascade seeds them explicitly below; the FD path
        # pins only the hard anchors and relaxes the soft ones as interior).
        # SR-1327: same inferred predicate as the edge anchors above, so a J-prefixed
        # header is arranged as a connector rather than packed into the interior.
        free = [p for p in parts if p.ref not in anchored]
        connectors = [p for p in free if is_connector(p, cfg.infer_connectors)]
        interior = [p for p in free if not is_connector(p, cfg.infer_connectors)]

        # SR-1015 lane F: the power-flow anchors. Derived from the circuit alone (net
        # names + non-ground topology — NOT from a recipe or a datasheet figure, and
        # NOT from analysis.power_tree, which needs pin functions an authored spec
        # does not carry; see power_flow.py's docstring for that measurement).
        # Computed ONLY when the opt-in key is selected, so the default cascade does
        # not even build the graph.
        flow_report: dict | None = None
        flow_rank: dict[str, float] = {}
        if getattr(cfg, "pack_order", "height") == "power_flow":
            from .power_flow import power_flow
            _flow = power_flow(circuit)
            flow_report = _flow.to_dict()
            flow_rank = _flow.rank
        self.connectors, self.interior, self.flow_report = connectors, interior, flow_report
        self.flow_rank = flow_rank

    def seed(self):
        """First placement: the force-directed global place, or the cascade B-E."""
        circuit, cfg, parts, by_ref = self.circuit, self.cfg, self.parts, self.by_ref
        rotations, locked, soft = self.rotations, self.locked, self.soft
        anchored, expl, half, connectors = self.anchored, self.expl, self.half, self.connectors
        box_half, offsets = self.box_half, self.offsets
        interior, flow_rank, fd_report = self.interior, self.flow_rank, self.fd_report
        positions, clusters, order = self.positions, self.clusters, self.order
        decoupled = self.decoupled
        fd_report: dict = {"enabled": cfg.global_place}
        if cfg.global_place:
            # Phase 15 idea C: force-directed *global* placement replaces the
            # constructive B/C/D/E steps. Net springs minimise wirelength globally;
            # courtyard repulsion spreads for clearance. Connectors are pinned to
            # the left edge inside the relaxation, and decouplers are pulled to
            # their IC by the net springs (no explicit cluster/pack/snap needed).
            # The same F legalize + G refine then polish it; routability comes from
            # running the refine with refine_objective="routability". With
            # ``fd_adaptive`` the clearance band self-tunes to the board's scale
            # (slice-4 P2); otherwise it's the fixed slice-3 band.
            # SR-1914: one connector column is the arrangement only while it fits
            # — the cascade's own rule (SR-1899), asked of the same planner. The
            # column kept ⇒ ``fd_fixed`` is ``locked``, ``centre`` None, byte-identical.
            self.edge_plan, fd_fixed, centre = _global_connector_edges(
                connectors, interior, locked, cfg=cfg, expl=expl,
                clearance_mm=geom.COURTYARD_CLEARANCE_MM + self.channel,
                tables=(rotations, box_half, offsets, half))
            if cfg.fd_adaptive:
                positions, fd_report = _global_place_adaptive(
                    circuit, cfg, box_half, rotations, parts, connectors,
                    locked_positions=fd_fixed, offsets=offsets, seed_centre=centre)
            else:
                from .force_directed import force_directed_layout
                positions, fd_report = force_directed_layout(
                    circuit, cfg, box_half, rotations, fixed_positions=fd_fixed,
                    offsets=offsets, seed_centre=centre)
            clusters, order, decoupled = {}, [], []
        else:
            # B + C: cluster interior parts and pack each into a rectangle.
            by_function = function_grouping(circuit, interior)   # #162, opt-in
            self.function_groups = by_function and by_function.report
            clusters = by_function.clusters if by_function else _group_clusters(interior)
            # SR-1013: connected-net count per ref, for the connectivity-ordered pack
            # keys. Computed once; the default "height" key never reads it.
            _degree: dict[str, int] = {}
            for _n in circuit.nets:
                for (_r, _pad) in _n.nodes:
                    _degree[_r] = _degree.get(_r, 0) + 1
            order = by_function.order if by_function else _cluster_order(
                clusters, circuit.nets, _cluster_of(clusters))
            pack = partial(self.pack, _pack_interior, clusters=clusters, order=order,
                           by_ref=by_ref, box_half=box_half, degree=_degree,
                           flow_rank=flow_rank)
            packed, cl_origins, interior_dims = pack(cfg)
            positions = {}
            conn_strip_w = max((2 * box_half[c.ref][0] for c in connectors), default=0.0)
            interior_x0 = (conn_strip_w + cfg.inter_cluster_gap_mm
                           if connectors else cfg.board_margin_mm)
            interior_y0 = cfg.board_margin_mm
            # SR-1899: one left-edge column is the arrangement only while it fits.
            # ``None`` (the column fits / is not what stretches the board) keeps
            # every line below byte-identical.
            self.edge_plan = edge_plan = seat_connectors(
                connectors, [box_half[p.ref] for p in interior], cfg=cfg, expl=expl,
                clearance_mm=geom.COURTYARD_CLEARANCE_MM + self.channel,
                pack=pack, interior_dims=interior_dims,
                tables=(rotations, box_half, offsets, half))
            if edge_plan is not None:
                packed, cl_origins, (interior_x0, interior_y0) = edge_plan.interior
                positions.update(edge_plan.positions)
            for name in order:
                centers, _dims = packed[name]
                ox, oy = cl_origins[name]
                base_x, base_y = interior_x0 + ox, interior_y0 + oy
                for ref, (lx, ly) in centers.items():
                    # the pack hands back courtyard CENTRES; a footprint is
                    # emitted at its origin (SR-1804).
                    ox, oy = offsets.get(ref, (0.0, 0.0))
                    positions[ref] = (base_x + lx - ox, base_y + ly - oy)

            # A: connectors stacked along the left edge (courtyard left edge at x≈0);
            # then (SR-3279) with no outline, the free block moves beside the held parts.
            seat_column_then_frame(positions, connectors, locked, cfg=cfg, expl=expl,
                                   edge_plan=edge_plan, box_half=box_half, offsets=offsets)

            # Seed user anchors (hard + soft) *before* the decoupler snap so a cap
            # whose IC is anchored snaps next to the IC's pose (an anchored IC isn't
            # in the cluster pass, so without this it would be absent from
            # ``positions`` and the snap would skip the cap, stranding it).
            for ref, pos in locked.items():
                positions[ref] = pos
            for ref, pos in soft.items():
                positions[ref] = pos

            # SR-1917: on a board whose connectors left the column, arrange it
            # around its main IC's pin order. ``None`` (no edge plan / no hub /
            # not asked for) leaves every line here byte-identical.
            if edge_plan is not None and pin_order_wanted(cfg, expl):
                self.pin_order = arrange_around_hub(
                    edge_plan, parts=parts, nets=circuit.nets, connectors=connectors,
                    interior=interior, positions=positions, rotations=rotations,
                    tables=(rotations, box_half, offsets, half), cfg=cfg, expl=expl,
                    clearance_mm=geom.COURTYARD_CLEARANCE_MM + self.channel,
                    interior_dims=interior_dims, fanout=fanout_rules(circuit))
            seated = frozenset((self.pin_order or {}).get("seated", ()))

            # E: snap decouplers adjacent to their IC power pad (anchored caps keep
            # their user-given pose; so does a cap SR-1917 seated at its pin).
            decoupled = _snap_decouplers(
                parts, by_ref, positions, rotations, half, cfg, skip=anchored | seated,
                outline=expl, inset_mm=cfg.edge_anchor_inset_mm,
                box_half=box_half, offsets=offsets)
            if by_function:   # #162: a follower beside the pin it serves
                snap_followers(by_function, by_ref, positions, rotations, half, cfg,
                               skip=anchored | seated | frozenset(decoupled), outline=expl,
                               inset_mm=cfg.edge_anchor_inset_mm, box_half=box_half,
                               offsets=offsets)
        self.fd_report, self.positions, self.clusters = fd_report, positions, clusters
        self.order, self.decoupled = order, decoupled

    def companions(self):
        """Relative anchors, output caps, half-bridges, dividers, orphans, backside."""
        circuit, cfg, constraints, parts = self.circuit, self.cfg, self.constraints, self.parts
        by_ref, rotations, anchored = self.by_ref, self.rotations, self.anchored
        channel, half, positions = self.channel, self.half, self.positions
        rel_anchors, _board, rel_moved = self.rel_anchors, self._board, self.rel_moved
        rel_fixed, rel_targets = self.rel_fixed, self.rel_targets
        between_pins_notes, outcap_moved = self.between_pins_notes, self.outcap_moved
        outcap_frozen, bridges, hb_moved = self.outcap_frozen, self.bridges, self.hb_moved
        hb_frozen, fb_moved, fb_frozen = self.hb_frozen, self.fb_moved, self.fb_frozen
        orphan_moved, backside_refs = self.orphan_moved, self.backside_refs
        # Phase 17 D2: relative-to-pin anchors — now that every part (incl. each
        # anchor IC) has a position, place each companion next to its anchor pad.
        # Hard anchors join ``fixed`` (the legalizer pins them, pushing neighbours
        # instead); soft ones seed and may be nudged. ``rel_targets`` feeds the
        # scorer's relative_anchor_violation. Default-off byte-identical: no relative
        # entries ⇒ this is a no-op.
        rel_anchors = _relative_anchors(constraints, by_ref)
        # Scorer-coherent hint gate (opt-in — see the config field's FR verdict):
        # an IC whose datasheet side hints don't reproduce its footprint pinout
        # gets them dropped — the scorer N/As the side check on exactly this
        # signal, so placing by the ungraded junk hints only tanks the
        # proximity/compactness terms the board IS graded on.
        if cfg.strip_unreliable_side_hints:
            rel_anchors = _strip_systematic_side_hints(
                rel_anchors, by_ref, positions, rotations, circuit.nets)
        # Device-pin decap bridging only where there is NO inner GND plane: on a 2-layer
        # board the GND return is a bottom pour (real via inductance), so bridging the cap
        # to the device's GND pin shortens the loop; with a dedicated inner plane (≥4
        # layer) the via-to-plane return is already excellent and bridging only perturbs.
        _board = getattr(circuit, "board", None)
        _bridge = (_board is None) or (getattr(_board, "layers", 2) <= 2)
        rel_moved, rel_fixed, rel_targets, between_pins_notes = _apply_relative_anchors(
            rel_anchors, by_ref, positions, rotations, half, cfg, channel_mm=channel,
            nets=circuit.nets, bridge_decaps=_bridge)
        # SR-890: a between-pins bridge the placer accepted but DECLINED to use (the cap
        # cannot straddle the pin pair, so the bridged pose loses to the single-pin
        # anchor on both loop terms). Surfaced the same way the pad-short guard surfaces
        # an unresolvable short — in the report AND as a warning — because a lever that
        # silently does nothing is the defect SR-850 was about.
        if between_pins_notes:
            warnings.warn("between_pins: " + "; ".join(between_pins_notes),
                          stacklevel=3)
        if cfg.fit_recipe_groups:     # #1169
            clear_of_ic(rel_anchors, rel_fixed, by_ref, positions, rotations)
        # Phase 19: parts electrically tied to an anchored IC but absent from the
        # recipe (an LDO's PG / feedback-divider resistors) get stranded in the misc
        # cluster's leftover row. Reseed them under their IC so they cluster with it
        # (the legalizer below spreads the column). Tightly gated ⇒ byte-identical on
        # boards with no recipe anchors or no such orphans (bq25622, tps25810, solar).
        # Output-cap row (buck/boost VOUT caps): place them by the inductor as a
        # horizontal row + freeze, BEFORE the orphan seeder would column them.
        outcap_moved, outcap_frozen = _place_output_cap_row(
            rel_anchors, by_ref, positions, rotations, half, cfg, circuit.nets,
            anchored=anchored)
        # Discrete external power-stage (controller half-bridge) recognition: pull each
        # rail's {HS-FET, LS-FET, input cap, inductor} into a tight commutation loop at
        # the controller's switch pin instead of stranding the FETs in the south column.
        # No-op on integrated converters / no-recipe boards (recognizer finds no
        # discrete half-bridge) ⇒ the gold corpus is byte-identical.
        from .half_bridge import recognize_half_bridges
        bridges = recognize_half_bridges(circuit.nets, {a.ic_ref for a in rel_anchors})
        hb_moved, hb_frozen = _place_half_bridges(
            bridges, by_ref, positions, rotations, half, cfg, circuit.nets,
            already_placed=({a.ref for a in rel_anchors} | outcap_moved | anchored))
        # Multi-rail follow-on: keep each rail's FB/TRIP resistor divider whole on its
        # datasheet side (the legalizer otherwise scatters a divider's second leg to the
        # opposite IC edge — the residual `side` miss). Gated on a recognized half-bridge
        # ⇒ the integrated-converter gold corpus is byte-identical.
        fb_moved, fb_frozen = _place_fb_trip_dividers(
            rel_anchors, by_ref, positions, rotations, cfg, bridges=bridges)
        orphan_moved = _pull_orphans_near_ic(
            parts, by_ref, positions, rotations, half, cfg, anchored=anchored,
            companion_refs=({a.ref for a in rel_anchors} | outcap_moved | hb_moved
                            | fb_moved),
            ic_refs={a.ic_ref for a in rel_anchors}, nets=circuit.nets)
        if cfg.fit_recipe_groups:     # #1169: on the board, as one body
            self.recipe_groups = fit_groups(
                self, rel_anchors, rel_fixed | outcap_frozen | hb_frozen | fb_frozen,
                set(rel_moved) | outcap_moved | hb_moved | fb_moved | set(orphan_moved),
                positions, rotations)
        # §11 pt 6 (opt-in): a ``side="opposite"`` companion lands on the BACK (B.Cu).
        backside_refs = (frozenset(a.ref for a in rel_anchors
                                   if a.side == "opposite" and a.ref in positions)
                         if cfg.backside_opposite else frozenset())
        # Density-driven relocation (opt-in): non-critical parts the eligibility
        # classifier selected (config/strap resistors, bulk caps) move to the back to
        # free top-side routing channels for the critical nets — keeps the relocated
        # part's packed 2-D pose, just flips its layer (authoring.pcb.backside).
        if cfg.backside_relocate_refs:
            backside_refs = backside_refs | frozenset(
                r for r in cfg.backside_relocate_refs if r in positions)
        # SR-3513: they were packed as back-side parts (``setup``); one that was
        # not is turned in place, so the legalizer, the guards and the score
        # read the pads the board file will have.
        self.back_settled = backside_refs & settle_on_back(
            backside_refs, parts, by_ref, positions, rotations, self.back_settled)
        self.rel_anchors, self._board, self.rel_moved = rel_anchors, _board, rel_moved
        self.rel_fixed, self.rel_targets = rel_fixed, rel_targets
        self.between_pins_notes, self.outcap_moved = between_pins_notes, outcap_moved
        self.outcap_frozen, self.bridges, self.hb_moved = outcap_frozen, bridges, hb_moved
        self.hb_frozen, self.fb_moved, self.fb_frozen = hb_frozen, fb_moved, fb_frozen
        self.orphan_moved, self.backside_refs = orphan_moved, backside_refs

    def legalize(self):
        """Pin the hard anchors, keep parts on the outline, legalize, snap to grid."""
        cfg, parts, by_ref, rotations = self.cfg, self.parts, self.by_ref, self.rotations
        locked, regions, locked_refs = self.locked, self.regions, self.locked_refs
        anchored, expl, half, connectors = self.anchored, self.expl, self.half, self.connectors
        positions, decoupled, rel_fixed = self.positions, self.decoupled, self.rel_fixed
        outcap_frozen, hb_frozen = self.outcap_frozen, self.hb_frozen
        fb_frozen, fixed = self.fb_frozen, self.fixed
        # SR-1804: re-derive the real boxes — the companion passes may have rotated
        # an offset part since ``setup``, and its offset rotates with it.
        box_half, offsets = _placement_boxes(
            parts, rotations, half, geom.COURTYARD_CLEARANCE_MM + self.channel)
        self.box_half, self.offsets = box_half, offsets
        # Phase 16 A1: re-assert the exact pose for every *hard* anchor (the FD
        # branch seeds them inside the relaxation; the cascade seeded them above) so
        # nothing has nudged them; ``fixed`` then keeps the legalizer off them. Soft
        # anchors are intentionally left wherever the arrangement settled them.
        for ref, pos in locked.items():
            positions[ref] = pos
        fixed = (frozenset(c.ref for c in connectors) | locked_refs | rel_fixed
                 | outcap_frozen | hb_frozen | fb_frozen)

        # A2: when the user pinned parts against an explicit outline, a decoupler
        # auto-snapped outward from an *edge-pinned* IC can land off the board. Pull
        # such caps back inside (board outline inset by the margin so copper keeps
        # its edge clearance). Scoped to the constraint path ⇒ the unconstrained
        # explicit-outline path stays byte-identical.
        if expl is not None and (anchored or regions) and decoupled:
            keep = (expl[0] + cfg.board_margin_mm, expl[1] + cfg.board_margin_mm,
                    expl[2] - cfg.board_margin_mm, expl[3] - cfg.board_margin_mm)
            for ref in decoupled:
                if ref in anchored:
                    continue
                off, (hw, hh) = _part_center_half(      # SR-1901: the real box
                    by_ref[ref], rotations.get(ref, by_ref[ref].rotation_deg))
                positions[ref] = _clamp_to_region(positions[ref], keep, hw, hh, off)

        # SR-1050: the one-shot clamp above (and the snap's own clamp) is undone by
        # the legalizer — its push-apart knows nothing about the outline, so it
        # carries the cap back over the edge (toy T4: C1 snapped to y=1.77,
        # legalized to y=0.00 on a 36×24 board), and if only the cap is held, it
        # carries the IC off instead (U1 to y=−3). With an explicit outline every
        # movable part gets the outline as a keep-in REGION, so each legalizer
        # sweep re-clamps it and a push that would escape goes to the free partner
        # (see ``_legalize``). Inset by the edge-anchor inset (copper keeps its
        # board-edge clearance), not the interior margin, so a part already legally
        # near the edge does not move: boards that never escaped stay byte-identical.
        if expl is not None:
            keep_edge = (expl[0] + cfg.edge_anchor_inset_mm,
                         expl[1] + cfg.edge_anchor_inset_mm,
                         expl[2] - cfg.edge_anchor_inset_mm,
                         expl[3] - cfg.edge_anchor_inset_mm)
            for ref in positions:
                if (ref in anchored or ref in fixed or ref in regions
                        or ref not in by_ref):
                    continue
                regions[ref] = (keep_edge, _part_center_half(
                    by_ref[ref], rotations.get(ref, by_ref[ref].rotation_deg))[1])

        def snap_caps(held):
            _snap_decouplers(parts, by_ref, positions, rotations, half, cfg,
                             skip=anchored | held, outline=expl,
                             inset_mm=cfg.edge_anchor_inset_mm,
                             box_half=box_half, offsets=offsets)

        seated = clear_the_walls(self, fixed)              # #633

        # F: legalize courtyard overlaps (connectors + hard anchors pinned; region-
        # constrained parts clamped back inside their keep-in box each sweep).
        def run(held):
            ko = cascade_legalize(self, offsets)      # SR-3528: per-side obstacles
            wedged = _legalize(parts, positions, box_half, cfg, fixed=held,
                               clamp_regions=regions, offsets=offsets, keepouts=ko)
            # SR-1050: a wedged IC (sandwiched between the outline keep-in and a
            # locked part, toy T4) is thrown clear of its cluster by
            # ``_escape_wedged`` and its snapped decouplers stay behind — 12.9 mm
            # from the pin they decouple. Re-snap them to the IC's new pose and
            # legalize once more. Scoped to the wedged case, so every board that
            # legalizes cleanly is byte-identical.
            # #633: a hole or a notch parts them the same way.
            if decoupled and (wedged or torn_off(self, seated)):
                snap_caps(held)
                _legalize(parts, positions, box_half, cfg, fixed=held,
                          clamp_regions=regions, offsets=offsets, keepouts=ko)

            # SR-2829: crystal load caps and reset / enable caps, no longer inferred
            # as decouplers (SR-2709), go next to the crystal pad / IC pin they
            # serve — seated AFTER the legalizer, which can carry the anchor part
            # away from them (the TFBGA-216 MCU moves 16 mm). A seat that is not
            # legal as it stands is declined: nothing else moves for a companion.
            self.crystals_seated = {}
            kept = (self._seat_companions(fixed, box_half, offsets, regions)
                    if cfg.infer_decouples else {})
            return kept, self.crystals_seated

        # SR-2879: on a board with an inferred crystal, the legalize is also tried
        # with the crystal pre-seated at its OSC pins (crystal + IC pinned), and
        # that arm kept only when it is worth it (crystal_seat docstring, #42).
        self.crystals_preseated, (self.companions_inferred, self.crystals_seated) = (
            legalize_with_preseat(
                parts, self.circuit.nets, self.constraints, by_ref, positions,
                rotations, cfg, run=run, fixed=fixed, skip=self._crystal_owned(fixed),
                boxes=(box_half, offsets, regions, half), channel_mm=self.channel))

        # Snap to grid for reproducible coordinates — but never the hard anchors,
        # whose user-supplied coordinate is honoured exactly (off the grid if asked).
        g = cfg.grid_mm
        pre_snap = dict(positions)
        snapped: set[str] = set()
        for r in list(positions):
            if (r in locked_refs or r in rel_fixed or r in outcap_frozen
                    or r in hb_frozen or r in fb_frozen):
                continue  # hard anchors + frozen output-cap row + half-bridge loops + FB/TRIP dividers keep their pose
            x, y = positions[r]
            positions[r] = (round(x / g) * g, round(y / g) * g)
            snapped.add(r)
        # Re-clamp region parts after the snap (a 0.5 mm snap can nudge a part a hair
        # out of its keep-in box).
        for ref, (rect, (hw, hh)) in regions.items():
            if ref not in locked_refs and ref in positions:
                positions[ref] = _clamp_to_region(
                    positions[ref], rect, hw, hh, offsets.get(ref, (0.0, 0.0)))
        # SR-2062: each part rounds on its own, so a part the legalizer left in
        # contact with an IC can round into it, under its pin row. Step it out.
        self.snap_repairs = _snap_to_grid_keeping_courtyards(
            parts, pre_snap, positions, rotations, g, snapped,
            clamp_regions=regions, offsets=offsets, two_pad=True,
            shallow_two_pad=True,
            blocked=cascade_blocker(self))
        cascade_snap(self, snapped, fixed)
        bring_caps_back(self, lambda: snap_caps(fixed), anchored | fixed)      # #633
        if self.edge_plan is not None:
            # SR-1899: only on a board whose connectors left the column.
            self.edge_plan.detail["settled"] = settle_against_connectors(
                parts, positions, rotations, self.edge_plan, fixed=fixed, grid=g,
                outline=expl)
        self.fixed = fixed

    def _crystal_owned(self, fixed) -> frozenset:
        """Parts another pass owns: a crystal / companion seat never moves them."""
        return frozenset(self.anchored | fixed | {a.ref for a in self.rel_anchors}
                         | self.outcap_moved | self.hb_moved | self.fb_moved
                         | frozenset((self.pin_order or {}).get("seated", ())))

    def _seat_companions(self, fixed, box_half, offsets, regions):
        """SR-2829: seat the inferred crystal / reset companions (companion_infer).
        A part SR-1917 already seated at its pin keeps that seat."""
        owned = self._crystal_owned(fixed)
        # SR-2848: the crystal first — its load caps anchor to where it lands.
        kept, self.crystals_seated = seat_oscillators(
            self.parts, self.circuit.nets, self.constraints, self.by_ref, self.positions,
            self.rotations, self.half, self.cfg, channel_mm=self.channel, skip=owned,
            boxes=(box_half, offsets, regions))
        return kept

    def outline_refine(self):
        """Fit the outline and run the opt-in hill-climb refine."""
        circuit, cfg, switcher_keepouts = self.circuit, self.cfg, self.switcher_keepouts
        board, parts, rotations, regions = self.board, self.parts, self.rotations, self.regions
        locked_refs, anchored = self.locked_refs, self.anchored
        region_rects, expl, positions = self.region_rects, self.expl, self.positions
        rel_targets, fixed, outline = self.rel_targets, self.fixed, self.outline
        refine_report = self.refine_report
        # Outline: when the user pinned anything in board coords (a hard/soft anchor
        # or a region), an explicit board outline is taken verbatim — ``_compute_
        # outline`` would rigidly shift every part to fit its courtyard bbox to the
        # origin, dragging anchors/regions off their absolute coords. An anchor
        # outside the rect then surfaces as a ``locked_off_board`` violation.
        # Otherwise the historical behaviour (shift-to-fit / tight bbox) is kept.
        if (anchored or regions) and expl is not None:
            outline = expl
        else:
            outline = _compute_outline(board, parts, positions, rotations)

        # G: opt-in hill-climb refine (connectors + hard anchors pinned; region keep-
        # ins enforced by the scorer's hard ``constraint_violations`` tier, which the
        # refine never trades up). Scores in-process every iteration; cascade is the
        # seed. Re-fit the outline (verbatim when the user pinned board coords).
        refine_report: dict = {"enabled": cfg.refine}
        if cfg.refine:
            seed_score = score_board(
                parts, positions, rotations, outline,
                switcher_keepouts=switcher_keepouts, nets=circuit.nets,
                edge_tolerance_mm=cfg.edge_tolerance_mm, locked_refs=locked_refs,
                regions=region_rects, relative_anchors=rel_targets,
                back_refs=back_refs(parts))
            verdicts = Counter()
            positions, rotations, _rscore, accepted = _refine(
                parts, positions, rotations, outline, cfg,
                fixed=fixed,
                switcher_keepouts=switcher_keepouts, nets=circuit.nets,
                locked_refs=locked_refs, regions=region_rects,
                relative_anchors=rel_targets, stats=verdicts, keepouts=self.keepouts)
            if (anchored or regions) and expl is not None:
                outline = expl
            else:
                outline = _compute_outline(board, parts, positions, rotations)
            refine_report.update(
                restarts=cfg.refine_restarts, accepted_moves=accepted,
                seed_hpwl=round(seed_score.hpwl, 3),
                movable=sorted(p.ref for p in parts if p.ref not in fixed),
                **refine_verdict_histogram(verdicts))
        self.rotations, self.positions, self.outline = rotations, positions, outline
        self.refine_report = refine_report

    def resnap(self):
        """Re-seat the output/input caps and pull-ups on the settled converter."""
        circuit, cfg, by_ref, rotations = self.circuit, self.cfg, self.by_ref, self.rotations
        anchored, half, positions = self.anchored, self.half, self.positions
        rel_anchors, bridges = self.rel_anchors, self.bridges
        # Output-cap re-snap (cluster path only). The cascade chains + freezes the VOUT
        # output caps tight at the inductor's output pad, but the inductor is a SOFT
        # anchor the legalize/refine then drifts toward the IC — STRANDING the frozen
        # caps off the output node (measured tps546c23: chained at 1.5/6.6 mm, ended 8-14
        # mm out because L1 moved ~4 mm north). Re-chain them now that placement is final
        # (idempotent: same logic, the inductor's SETTLED position). Freezing the inductor
        # with its caps in the cascade was measured net-NEGATIVE (it pins L1 4 mm south of
        # the legalizer's IC-SW spot, tanking the VIN caps + loop) — re-snapping keeps the
        # inductor's good settled spot AND the tight output chain. Gated on
        # ``cluster_output_caps`` ⇒ the gold ``tight_decaps`` path is untouched
        # (byte-identical); integrated/no-recipe boards no-op.
        #
        # ONLY for integrated converters (no recognized half-bridge): an external-FET
        # buck's inductor is hard-seated + FROZEN at the FET SW node by
        # _place_half_bridges, so it never drifts and its output caps never strand — and
        # re-chaining them to that far standoff inductor DISTURBS the tuned commutation
        # cluster (measured tps59124 0.839 → 0.693). Skip the re-snap when a half-bridge
        # is present.
        if cfg.cluster_output_caps and not bridges:
            _place_output_cap_row(rel_anchors, by_ref, positions, rotations, half, cfg,
                                  circuit.nets, anchored=anchored)
            # Input-cap re-snap — SINGLE-RAIL converters only. The VIN hot-loop caps drift
            # off the IC VIN pin during legalize/refine just as the output caps drift off
            # the inductor; re-seat them tight against the (now-settled) IC VIN pin, leaning
            # toward each cap's datasheet side_hint octant. External-FET bucks (bridges)
            # seat + freeze their input cap at the FET via _place_half_bridges, so skip.
            #
            # ⚠ Gated to ONE output rail (a single inductor). On a MULTI-rail converter
            # each rail's tight input cluster crowds the shared inter-rail routing channels
            # and FR routability regresses badly — measured adp5052 (quad buck): the re-snap
            # lifts the proximity score 0.75→0.83 but regresses FR routability +7 at EVERY
            # seed (11→18), and the cooperative finish only claws it back to +2 net (8→10).
            # tps546c23/max38641 (single rail) route to their cooperative residual cleanly
            # (tps546c23 12→4). The score gain on multi-rail is the misaligned proxy the
            # standing lesson warns about, so single-rail is the safe envelope.
            _n_rails = len({a.ref for a in rel_anchors if a.role == "inductor"})
            if _n_rails <= 1:
                _in_hints = {a.ref: a.side_hint for a in rel_anchors if a.side_hint}
                _place_input_cap_cluster(by_ref, positions, rotations, cfg,
                                         cfg.intent_plan, side_hints=_in_hints)
                # Config-pin pull-ups (SMB_ALERT / PMBus / EN): re-seat adjacent to their
                # IC pin, off the SW-dragged analog divider column — pulls the SMB_ALERT
                # pull-up R8 tight to pin 6 (tps546c23: 6.5 mm → 2.6 mm) so it isn't
                # stranded in the overcrowded W-edge column. Clearance-guarded; reverts if
                # the gap between the IC and the divider column can't hold the stack.
                # Single-rail only (matching the input-cap re-snap): a multi-rail board
                # gets no routing benefit and the move only perturbs its packing.
                _place_config_pullups(rel_anchors, by_ref, positions, rotations, cfg)

    def guards(self):
        """Pad-short guard, half-bridge clearance nudge, enclosure heights."""
        circuit, enclosure, part_heights = self.circuit, self.enclosure, self.part_heights
        board_thickness_mm, parts, by_ref = self.board_thickness_mm, self.parts, self.by_ref
        rotations, regions, locked_refs = self.rotations, self.regions, self.locked_refs
        connectors, positions, rel_anchors = self.connectors, self.positions, self.rel_anchors
        _board, hb_frozen, backside_refs = self._board, self.hb_frozen, self.backside_refs
        outline, pad_short_notes = self.outline, self.pad_short_notes
        cluster_clear_notes, enclosure_report = self.cluster_clear_notes, self.enclosure_report
        # Final manufacturability guard: slide apart any different-net pad OVERLAP the
        # crowded multi-rail packing left behind (a hard DRC short the courtyard
        # legalizer + grid snap miss). Anchor ICs, frozen rows, connectors, and
        # region-clamped parts are held; the loose companion slides clear. No-op unless
        # a true pad overlap exists ⇒ short-free boards are byte-identical.
        #
        # SR-1222: a FROZEN COMPANION is movable here. ``fixed`` freezes each hard
        # anchor together with its IC so the courtyard legalizer cannot split a
        # tight pair — it never meant "two companions may stack". Three 0603s
        # anchored to adjacent 0.5 mm pins (TPS62130 R1/R2 on FB, R3 on PG) landed
        # pad-on-pad, every party was pinned, and the board shipped with three
        # ``shorting_items`` recorded only as a "review" note. Anchor ICs,
        # connectors, user locks, region-clamped and backside parts stay pinned;
        # a frozen companion slides to the nearest clear axis-aligned pose (its
        # ``targets`` entry still grades the distance it gave up). Strictly a no-op
        # on any board with no different-net pad overlap ⇒ short-free boards stay
        # byte-identical.
        pad_short_pinned = (frozenset(c.ref for c in connectors) | locked_refs
                            | frozenset(a.ic_ref for a in rel_anchors)
                            | frozenset(regions) | backside_refs)
        pad_short_notes = _resolve_pad_shorts(
            parts, by_ref, positions, rotations, circuit.nets, pinned=pad_short_pinned)
        _unresolved = [n for n in pad_short_notes
                       if n.startswith(("UNRESOLVED", "pinned pad-overlaps"))]
        if _unresolved:
            warnings.warn("pad-short guard: " + "; ".join(_unresolved))

        # Cluster-clearance nudge: the commutation-loop seating grid-snaps the frozen
        # boot cap / inductor a hair (< design clearance) from an adjacent different-net
        # pad. The legalizer won't re-open a frozen graze, so nudge the half-bridge
        # members clear of the design-rule clearance. Movable = the half-bridge frozen
        # set only; no half-bridge ⇒ no-op (golds byte-identical).
        cluster_clear_notes: list[str] = []
        if hb_frozen:
            _hb_clear = geom.COURTYARD_CLEARANCE_MM
            if _board is not None:
                from silkrein.core.authoring.board_spec import resolve_design_rules
                _hb_clear = (resolve_design_rules(_board).default_clearance_mm or 0.0) + 0.03
            cluster_clear_notes = _resolve_cluster_clearances(
                parts, by_ref, positions, rotations, circuit.nets,
                movable=hb_frozen, clearance=_hb_clear)
        # SR-2115/SR-2120/SR-2141: the passes above space packed parts to PAD clearance;
        # clear the envelopes (= the courtyards KiCad checks) last. No-op when clean.
        self.envelope_notes = resolve_envelope_overlaps(
            parts, by_ref, positions, rotations, pinned=pad_short_pinned,
            outline=outline)

        # Issue SR-90 slice 2 (opt-in): height-aware side assignment against an
        # enclosure. Default-``None`` leaves the placement byte-identical; when an
        # enclosure is supplied, parts that bust their side's head room flip to the
        # bottom where it fits, and the residual is surfaced as a penalty report.
        enclosure_report: Optional[dict] = None
        if enclosure is not None:
            backside_refs, enclosure_report = _resolve_enclosure_heights(
                parts, positions, rotations, outline, backside_refs,
                enclosure, part_heights, board_thickness_mm)
            self.back_settled = settle_on_back(   # SR-3513: scored as it is emitted
                backside_refs, parts, by_ref, positions, rotations, self.back_settled)
        self.backside_refs, self.pad_short_notes = backside_refs, pad_short_notes
        self.cluster_clear_notes, self.enclosure_report = cluster_clear_notes, enclosure_report

    def result(self):
        """Score the board and build the placement report."""
        circuit, cfg, switcher_keepouts = self.circuit, self.cfg, self.switcher_keepouts
        parts, decouples_inferred = self.parts, self.decouples_inferred
        rotations, locked, soft = self.rotations, self.locked, self.soft
        locked_refs, region_rects, channel = self.locked_refs, self.region_rects, self.channel
        connectors, flow_report, fd_report = self.connectors, self.flow_report, self.fd_report
        positions, clusters, order = self.positions, self.clusters, self.order
        decoupled, rel_moved, rel_targets = self.decoupled, self.rel_moved, self.rel_targets
        between_pins_notes, orphan_moved = self.between_pins_notes, self.orphan_moved
        backside_refs, outline = self.backside_refs, outline_as_drawn(self)
        refine_report, pad_short_notes = self.refine_report, self.pad_short_notes
        cluster_clear_notes, enclosure_report = self.cluster_clear_notes, self.enclosure_report
        score = score_board(
            parts, positions, rotations, outline,
            switcher_keepouts=switcher_keepouts, nets=circuit.nets,
            edge_tolerance_mm=cfg.edge_tolerance_mm, locked_refs=locked_refs - self.edge_full,
            regions=region_rects, relative_anchors=rel_targets, keepouts=self.keepouts,
            back_refs=back_refs(parts))
        report = {
            "clusters": {name: list(refs) for name, refs in clusters.items()},
            "cluster_order": order,
            "connectors": [c.ref for c in connectors],
            "decouplers_snapped": decoupled,
            "decouples_inferred": dict(sorted(decouples_inferred.items())),   # SR-1230
            "decouples_resolved": dict(sorted(self.decouples_resolved.items())),   # #1011
            "decouples_unresolved": unresolved(parts, self.decouples_resolved),
            **guess_report(decouples_inferred, circuit),
            "orphans_pulled_to_ic": sorted(orphan_moved),
            "relative_anchors_placed": sorted(rel_moved),
            "relative_anchors": {ref: {"to": t[0], "pin": t[1], "max_dist_mm": t[2]}
                                 for ref, t in sorted(rel_targets.items())},
            "locked_anchors": {ref: [round(p[0], 3), round(p[1], 3)]
                               for ref, p in sorted(locked.items())},
            "soft_anchors": {ref: [round(p[0], 3), round(p[1], 3)]
                             for ref, p in sorted(soft.items())},
            "regions": {ref: [round(v, 3) for v in rect]
                        for ref, rect in sorted(region_rects.items())},
            "routing_channel_mm": round(channel, 4),
            "global_place": fd_report,
            "refine": refine_report,
            "outline_bbox": [round(v, 3) for v in outline],
            "pad_short_notes": pad_short_notes,
            "cluster_clearance_notes": cluster_clear_notes,
            "between_pins_notes": between_pins_notes,     # SR-890 declined bridges
        }
        if getattr(self, "companions_inferred", None):
            report["companions_inferred"] = companion_report(   # SR-2829
                self.companions_inferred, parts, positions, rotations, circuit.nets)
        if getattr(self, "crystals_seated", None):
            report["crystals_seated"] = self.crystals_seated   # SR-2848
        if getattr(self, "crystals_preseated", None):
            report["crystals_preseated"] = self.crystals_preseated   # SR-2879
        if getattr(self, "envelope_notes", None):
            # SR-2141: present only when the envelope guard had to slide a part.
            report["envelope_notes"] = self.envelope_notes
        if self.keepout_report:
            report["footprint_keepouts"] = self.keepout_report    # SR-3528
        for key in ("function_groups", "decoupler_reseat", "edge_clearance", "edge_seats",
                    "recipe_groups"):
            if getattr(self, key, None):
                report[key] = getattr(self, key)
        if getattr(self, "snap_repairs", None):
            # SR-2136: present only when the grid snap rounded parts into each
            # other and had to step them back out.
            report["snap_repairs"] = self.snap_repairs
        if self.edge_plan is not None:
            # SR-1899: present only when the connectors left the one-column strip.
            report["connector_arrangement"] = self.edge_plan.report()
        if self.pin_order is not None:
            report["pin_order"] = {**self.pin_order, "ratsnest": ratsnest(
                parts, positions, rotations, circuit.nets)}
        if enclosure_report is not None:
            report["enclosure"] = enclosure_report
        # SR-2564: the snap list says which caps are NEAR their pin, measured on
        # the final poses, not which ones the snap touched.
        annotate_decoupler_distances(report, parts, positions, rotations,
                                     circuit.nets, backside_refs, cfg)
        if flow_report is not None:
            # SR-1015: the derived anchors, reported whether or not they were usable —
            # a lever that silently does nothing is the SR-850/SR-890 defect shape. A
            # circuit with no derivable flow reports ok=False + the reason, and the
            # pack key falls back to "height".
            report["power_flow"] = flow_report
        return BoardPlacement(
            positions=positions, rotations=rotations,
            outline_bbox=outline, score=score, report=report,
            backside_refs=backside_refs, back_posed_refs=self.back_settled,
        )



def annotate_decoupler_distances(report, parts, positions, rotations, nets,
                                 backside_refs, cfg) -> None:
    """SR-2564: ``decoupler_distances`` (every measurable ``decouples`` cap),
    ``decouplers_far`` (past ``cfg.decoupler_far_mm``; ``build_project`` turns
    it into a warning) and a ``decouplers_snapped`` that keeps only the caps
    within that bound."""
    from .decap_distance import decoupler_distance_rows, reseat_as_shipped, split_snapped
    bound, lost = cfg.decoupler_far_mm, without_pad(parts)
    side = {p.ref: p.layer for p in parts}
    rows = decoupler_distance_rows(
        parts, positions, rotations, nets,
        layer_of=lambda r: "B.Cu" if r in (backside_refs or ()) else side.get(r, "F.Cu"),
        inferred=frozenset(report.get("decouples_inferred") or ())
        | frozenset(report.get("decouples_resolved") or ()))
    report["decouplers_snapped"], far = split_snapped(
        [r for r in report.get("decouplers_snapped") or ()
         if r not in {**(report.get("decouples_unresolved") or {}), **lost}], rows, bound)
    report["decoupler_distances"] = rows
    reseat_as_shipped(report, rows)       # #1251
    report["decouplers_far"] = far
    report.update({"decouples_without_pad": lost} if lost else {})     # #1269
    report["decoupler_far_bound_mm"] = bound


def _place_with_underside(circuit, cfg, **kw) -> BoardPlacement | None:
    """SR-2564: :func:`place_board` with the back-side decouplers planned, or
    ``None`` when no cap asks for it."""
    from .decap_underside import place_with_underside
    from .decap_underside_score import annotate_rescore
    placement = place_with_underside(
        circuit, cfg, kw["constraints"],
        lambda c: place_board(c, config=cfg, _underside=False, **kw))
    if placement is not None:
        _annotate_full_circuit(placement, circuit, cfg)
        # SR-2926: the score over the whole circuit, caps included
        annotate_rescore(placement, circuit, cfg, kw.get("switcher_keepouts"))
    return placement


def _annotate_full_circuit(placement, circuit, cfg) -> None:
    """SR-2564: re-measure the decouplers over the WHOLE circuit once the caps
    placed under an array are back on the board."""
    inferred = placement.report.get("decouples_inferred") or {}
    parts = [replace(p, decouples=inferred[p.ref]) if p.ref in inferred else p
             for p in parts_as_placed(placement, circuit.parts)]
    annotate_decoupler_distances(placement.report, parts, placement.positions,
                                 placement.rotations, circuit.nets,
                                 placement.backside_refs, cfg)


def place_board(
    circuit: CircuitSpec,
    *,
    config: Optional[BoardPlacerConfig] = None,
    switcher_keepouts: Optional[list] = None,
    refine: Optional[bool] = None,
    constraints: Optional["Constraints"] = None,
    enclosure: Optional[object] = None,
    part_heights: Optional[dict[str, float]] = None,
    board_thickness_mm: float = 1.6,
    _underside: bool = True,
) -> BoardPlacement:
    """Generate a board floorplan for ``circuit`` via the deterministic cascade.

    ``switcher_keepouts`` is an optional list of
    ``analysis.layout_rules.SwitcherKeepout`` (from ``derive_switcher_keepouts``)
    used to score sensitive-net keepout violations. It is advisory in V1 — the
    cascade keeps a switcher loop tight by clustering, it does not actively
    repel sensitive nets.

    ``refine`` (overrides ``config.refine``) runs the opt-in Pass G hill-climb
    after the cascade, scoring in-process with ``BoardScore`` to lower HPWL
    without trading up a hard tier or eroding the routing channels.

    ``constraints`` (Phase 16 A1/A2) is a
    :class:`kicad_mcp.constraints.Constraints` — the same ``.constraints.json``
    sidecar the IPC mutation guard honours. Each entry resolves to:

    - a **hard anchor** (absolute ``x_mm``+``y_mm``, or an ``edge`` with ``lock``
      true): seeded at that pose (with pinned ``rotation_deg``), added to the
      ``fixed`` set so neither the legalizer, the global placer, nor the refine
      moves it, excluded from auto-arrangement + the final grid-snap so its
      coordinate is honoured exactly. A locked IC's decouplers still snap to it.
    - a **soft anchor** (``lock`` false, or a ``region``-only entry's centre):
      seeded at its target but free to be nudged by the surrounding arrangement.
    - a **region** keep-in (``region`` rect): the legalizer + refine hold the
      part's courtyard inside it; an infeasible region surfaces as a
      ``region_violation`` (constraint tier).

    An ``edge`` constraint needs an explicit board outline (``board.size_mm`` /
    ``outline_polygon``) to resolve, else ``ValueError``. Entries without any
    pose field are placer no-ops (the "don't touch the existing board" IPC
    case). ``None`` / no actionable entry ⇒ byte-identical to the unconstrained
    placer.
    """
    if circuit.placement is not None:      # #162: the spec's placement brief
        from .floorplan.from_circuit import place_by_brief
        return place_by_brief(circuit, constraints, config, refine=refine, enclosure=enclosure,
                              part_heights=part_heights, switcher_keepouts=switcher_keepouts)
    circuit = replace(circuit, parts=on_pads(circuit.parts))     # #1269
    cfg = config or BoardPlacerConfig()
    if refine is not None:
        cfg = replace(cfg, refine=refine)
    # SR-2564: caps declared for an area-array ball, asked onto B.Cu, go under it;
    # the cascade places the rest of the board without them. Kept OUT of this
    # frame's body (the stages warn at a stacklevel counted from here).
    if _underside:
        under = _place_with_underside(
            circuit, cfg, switcher_keepouts=switcher_keepouts, constraints=constraints,
            enclosure=enclosure, part_heights=part_heights,
            board_thickness_mm=board_thickness_mm)
        if under is not None:
            return under
    # SR-596 — per-cluster rotation trial. Same recursion-guard shape as SR-1404
    # below: ``cluster_rot_force is None`` means "not inside a trial", and the
    # search sets it ({} for its own baseline, the forced rotations for a
    # candidate) on every re-entry. Checked FIRST so the cluster search is the
    # outer loop when a caller (wrongly) asks for both; it clears
    # ``loop_orient_*`` on its trials rather than multiplying the two searches.
    if cfg.cluster_rot_force is None and cfg.cluster_rotation:
        return _cluster_rotation_search(
            circuit, cfg, switcher_keepouts=switcher_keepouts,
            constraints=constraints, enclosure=enclosure,
            part_heights=part_heights, board_thickness_mm=board_thickness_mm)
    # SR-1404 — orientation trial. Re-enters this function once per candidate with
    # ``loop_orient_trial`` cleared, so the recursion is one level deep and a
    # caller who does not opt in pays nothing and gets a byte-identical board.
    # SR-1511 — the board-wide flag OR this board's own recipe asking for it.
    # ``constraints`` is per-IC, so a per-companion opt-in is genuinely per-IC:
    # one recipe's choice cannot change how another IC's board is placed (the
    # same shape SR-1372's ``rank_wrap`` uses). Default-ON was measured and
    # REJECTED — it breaks tps25810's pinned >= 1.0 side-fidelity floor.
    # ``loop_orient_force is None`` means "not inside a trial". The search sets
    # it (to {} for its own baseline placement, or to the forced rotations for a
    # candidate) precisely so this re-entry is the ONE recursion guard: clearing
    # ``loop_orient_trial`` alone is NOT enough, because a per-recipe opt-in
    # (SR-1511) lives on the ANCHORS and re-triggers on every inner call.
    if cfg.loop_orient_force is None and _loop_orient_requested(
            cfg, constraints, circuit):
        return _loop_orient_search(
            circuit, cfg, switcher_keepouts=switcher_keepouts,
            constraints=constraints, enclosure=enclosure,
            part_heights=part_heights, board_thickness_mm=board_thickness_mm)
    # SR-1914: a second pass only when the global arm could not legalize inside a
    # requested outline (``_keep_or_fall_back``). A loop, not a helper: the
    # stages warn at a stacklevel that counts frames up to ``place_board``'s
    # caller.
    # SR-3519: and again when the enclosure flipped a part whose pads move, with
    # that part on the back from the start (``enclosure_side_first``).
    # #634: and all of it once more with a two-sided board's parts packed the other
    # way; the better board counts (``two_sides.Packings``).
    packings = Packings(circuit, cfg, constraints, enclosure)
    for _board in packings.boards():
        side, placement = SideFirst(cfg, circuit, enclosure), None
        while placement is None or not side.settled(placement):
            placement = None
            with packings.heard():
                for run_cfg in (side.cfg, replace(side.cfg, global_place=False)):
                    p = _CascadePass(circuit, run_cfg, switcher_keepouts, constraints, enclosure,
                                     part_heights, board_thickness_mm)
                    p.pack = packings.pack
                    p.setup()
                    p.partition()
                    p.seed()
                    p.companions()
                    p.legalize()
                    p.outline_refine()
                    p.resnap()
                    p.guards()
                    cascade_reseat(p)   # #162: opt-in; before the guard with the last word
                    cascade_guard(p)    # SR-3528: last, on the sides and poses that ship
                    clear_the_edge(p)   # #120: and then the board's copper-to-edge rule
                    placement, done = _keep_or_fall_back(
                        placement, p.result(), run_cfg, p.expl)
                    if done:
                        break
        packings.add(placement, fitted=p.expl is None)
    return packings.best()

