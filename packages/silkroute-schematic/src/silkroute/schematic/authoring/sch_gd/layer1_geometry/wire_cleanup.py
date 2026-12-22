"""Wire-hygiene cleanup — eliminate doubled / body-crossing / pin-grazing wires.

The per-net hop router (``glue.run_on_spec``) routes a net's pin pairs
independently and chains them. That produces three classes of *visual* defect the
production scorer's exemptions hide (see :mod:`wire_hygiene`):

  - **doubled (collinear) wires**: chaining ``a→b`` then ``b→c`` where the second
    hop back-tracks over the first leaves two same-net segments drawn on top of
    each other (the opamp 15 mm doubled NINV wire).
  - **wire-through-body**: a hop to a multi-pin IC's pin can cut straight across
    that IC's own body (the OUT wire through the opamp body), or a small part's
    own body (crystal_rotated).
  - **wire-over-foreign-pin**: a hop / power stub grazing a foreign pin tip or a
    power-symbol pin anchor.

This module is a LAST-actor geometry pass over ``geometry.wires`` that does NOT
re-route from scratch (cascade-risky) but repairs the emitted polylines:

  1. :func:`dedup_collinear` — per net, merge collinear overlapping segments into
     a minimal non-overlapping span set. Same-net + collinear, so connectivity
     and every junction point is preserved by construction; always safe.
  2. :func:`reroute_dirty_hops` — for each contiguous same-net wire run that
     crosses a body or grazes a foreign pin, try alternate orthogonal shapes
     (against the FULL obstacle set: every body incl. own, every foreign pin)
     and keep the first that clears the defect. Endpoints (pin tips) are never
     moved, so ERC connectivity holds. The caller score-gates the whole pass.

The caller (``glue``) runs both, re-serializes + re-scores, and reverts if
lethal/HARD rose — so this can only make the drawing cleaner.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from typing import Optional

from ..ir import Geometry, WireSeg
from ..wire_stage import maze_route_clean
from .escape_candidates import _GRID_MM, _escape_candidates  # (SR-2434: moved out)
from .foreign_pin_touch import foreign_pin_count
from .maze_router import maze_obstacles
from .pin_retrace import retrace_count
from .routing import _candidates, _is_clear, _segments_cross_interior, _twinned, _vets_ship_variants
from .same_ink import uncross_key
from .wire_tail import retract_tail

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]
_EPS = 1e-3

# SR-3620: with ``keep_own_pins`` a stretch's replacement may not cross another
# stretch of its own run (opamp_inverter: U1.2 -> Rf.1 drawn over Rf.1 -> Rin.2);
# when every clean shape does, the first is cut into a T where it meets the run
# (``own_run_tee``). ``False`` restores the SR-3391 behaviour, which checked
# only collinear overlaps.
STRETCH_AVOIDS_OWN_RUN = True


def _is_h(a: _XY, b: _XY) -> bool:
    return abs(a[1] - b[1]) <= _EPS


def _is_v(a: _XY, b: _XY) -> bool:
    return abs(a[0] - b[0]) <= _EPS


# --- Pass 1: collinear dedup ------------------------------------------------

def dedup_collinear(geometry: Geometry) -> int:
    """Merge per-net collinear overlapping wire segments into a minimal
    non-overlapping span set, in place. Returns the number of segments removed
    (== overlaps + redundant collinear-adjacent pieces collapsed).

    For each net, segments are bucketed by their line key:
      - horizontal at y → key ('h', y)
      - vertical at x   → key ('v', x)
      - diagonal        → key ('d', a, b) (left untouched individually)
    Within a horizontal/vertical bucket, the 1-D intervals are merged (union),
    so two segments overlapping for any span collapse into one, and abutting
    segments join. Diagonals (rare in orthogonal routing) pass through verbatim.

    This preserves connectivity: a same-net union covers every original
    endpoint, so any junction / tee that landed inside the span is still on a
    wire of the net. KiCad bonds by coincidence, so coverage == connectivity."""
    before = len(geometry.wires)
    by_net: dict[str, list[WireSeg]] = defaultdict(list)
    for w in geometry.wires:
        by_net[w.net].append(w)

    out: list[WireSeg] = []
    for net, segs in by_net.items():
        # Every net vertex (segment endpoint). A merged span MUST be split at any
        # vertex that lands strictly inside it, otherwise a T-junction endpoint
        # would become a mid-span point — and KiCad does NOT bond a wire that
        # merely crosses mid-span of another (no junction dot) → broken net.
        verts = set()
        for w in segs:
            verts.add((round(w.a[0], 3), round(w.a[1], 3)))
            verts.add((round(w.b[0], 3), round(w.b[1], 3)))

        # line key → list of (lo, hi) intervals along the free axis
        h_lines: dict[float, list[tuple[float, float]]] = defaultdict(list)
        v_lines: dict[float, list[tuple[float, float]]] = defaultdict(list)
        for w in segs:
            a, b = w.a, w.b
            if _is_h(a, b) and not _is_v(a, b):
                y = round((a[1] + b[1]) / 2.0, 3)
                h_lines[y].append((min(a[0], b[0]), max(a[0], b[0])))
            elif _is_v(a, b):
                x = round((a[0] + b[0]) / 2.0, 3)
                v_lines[x].append((min(a[1], b[1]), max(a[1], b[1])))
            else:
                out.append(w)  # diagonal — keep as-is

        def _merge(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
            ivs = sorted(intervals)
            merged: list[list[float]] = []
            for lo, hi in ivs:
                if hi - lo <= _EPS:
                    continue  # degenerate
                if merged and lo <= merged[-1][1] + _EPS:
                    merged[-1][1] = max(merged[-1][1], hi)
                else:
                    merged.append([lo, hi])
            return [(lo, hi) for lo, hi in merged]

        def _split_at(lo: float, hi: float, cuts: list[float]) -> list[tuple[float, float]]:
            """Split [lo, hi] at each cut strictly interior to it, preserving the
            connection vertices as shared endpoints."""
            pts = [lo, hi] + [c for c in cuts if lo + _EPS < c < hi - _EPS]
            pts = sorted(set(round(p, 3) for p in pts))
            return [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]

        for y, ivs in h_lines.items():
            cuts = [vx for (vx, vy) in verts if abs(vy - y) <= _EPS]
            for lo, hi in _merge(ivs):
                for s_lo, s_hi in _split_at(lo, hi, cuts):
                    out.append(WireSeg(a=(s_lo, y), b=(s_hi, y), net=net))
        for x, ivs in v_lines.items():
            cuts = [vy for (vx, vy) in verts if abs(vx - x) <= _EPS]
            for lo, hi in _merge(ivs):
                for s_lo, s_hi in _split_at(lo, hi, cuts):
                    out.append(WireSeg(a=(x, s_lo), b=(x, s_hi), net=net))

    geometry.wires[:] = out
    return before - len(geometry.wires)


# --- Pass 2: reroute body-crossing / pin-grazing hops -----------------------

def _seg_through_bbox(a: _XY, b: _XY, bbox: _BBox, *, inset: float = 0.3,
                      steps: int = 40) -> bool:
    x0, y0, x1, y1 = bbox[0] + inset, bbox[1] + inset, bbox[2] - inset, bbox[3] - inset
    if x1 <= x0 or y1 <= y0:
        return False
    for i in range(steps + 1):
        t = i / steps
        px = a[0] + t * (b[0] - a[0])
        py = a[1] + t * (b[1] - a[1])
        if x0 < px < x1 and y0 < py < y1:
            return True
    return False


# A wire may touch a body bbox only briefly (a pin on the body edge); a longer
# run inside/along it means the wire rides the component outline. Mirrors
# wire_hygiene._ON_BODY_MIN_MM / seg_len_in_bbox (the exemption-free detector).
_ON_BODY_MIN_MM = 1.0


def _seg_on_body(a: _XY, b: _XY, bbox: _BBox, *, tol: float = _ON_BODY_MIN_MM) -> bool:
    """True if axis-aligned segment a→b runs ALONG or across ``bbox`` (boundary
    inclusive) for more than ``tol`` — i.e. it rides the component's side, not
    just touches a pin on the edge. Catches what the 0.3-mm-inset interior test
    exempts (a bus down the IC's edge)."""
    x0, y0, x1, y1 = bbox
    if abs(a[1] - b[1]) <= _EPS:  # horizontal
        if not (y0 - _EPS <= a[1] <= y1 + _EPS):
            return False
        lo, hi = sorted((a[0], b[0]))
        return (min(hi, x1) - max(lo, x0)) > tol
    if abs(a[0] - b[0]) <= _EPS:  # vertical
        if not (x0 - _EPS <= a[0] <= x1 + _EPS):
            return False
        lo, hi = sorted((a[1], b[1]))
        return (min(hi, y1) - max(lo, y0)) > tol
    return False


def _near_pin(a: _XY, b: _XY, tip: _XY, tol: float) -> bool:
    """True if segment a→b passes within ``tol`` of ``tip`` (axis-aligned), but
    NOT if ``tip`` is an endpoint of the segment."""
    if (abs(a[0] - tip[0]) <= _EPS and abs(a[1] - tip[1]) <= _EPS) or \
       (abs(b[0] - tip[0]) <= _EPS and abs(b[1] - tip[1]) <= _EPS):
        return False
    if _is_h(a, b):
        if abs(tip[1] - a[1]) > tol:
            return False
        lo, hi = sorted((a[0], b[0]))
        return lo - tol <= tip[0] <= hi + tol
    if _is_v(a, b):
        if abs(tip[0] - a[0]) > tol:
            return False
        lo, hi = sorted((a[1], b[1]))
        return lo - tol <= tip[1] <= hi + tol
    return False


def _collinear_overlap_len(s1: tuple[_XY, _XY], s2: tuple[_XY, _XY]) -> float:
    """Shared overlap length of two collinear axis-aligned segments (0 if not
    collinear / only touching at a point)."""
    a0, a1 = s1
    b0, b1 = s2
    if _is_h(a0, a1) and _is_h(b0, b1) and abs(a0[1] - b0[1]) <= _EPS:
        lo = max(min(a0[0], a1[0]), min(b0[0], b1[0]))
        hi = min(max(a0[0], a1[0]), max(b0[0], b1[0]))
        return max(0.0, hi - lo)
    if _is_v(a0, a1) and _is_v(b0, b1) and abs(a0[0] - b0[0]) <= _EPS:
        lo = max(min(a0[1], a1[1]), min(b0[1], b1[1]))
        hi = min(max(a0[1], a1[1]), max(b0[1], b1[1]))
        return max(0.0, hi - lo)
    return 0.0


@_vets_ship_variants  # SR-2375: vet every polyline serialize may write for the run
def _polyline_clean(points: list[_XY], bodies: list[_BBox],
                    foreign_tips: list[_XY], pin_tol: float,
                    other_segs: Optional[list[tuple[_XY, _XY]]] = None,
                    overlap_min: float = 0.1) -> bool:
    # An INTERIOR corner may never coincide with a foreign pin tip: KiCad bonds
    # a wire vertex touching a pin into the net — an electrical short, not just
    # a graze. ``_near_pin``'s endpoint exemption (correct for the run's OWN
    # terminal pins, points[0]/points[-1]) exempted BOTH segments meeting at
    # such a corner, so a detour candidate whose bend landed exactly on a
    # foreign tip passed as "clean" (canonical-order indicator_not_anchored:
    # the EN run's +2.54 mm detour cornered ON U1.4/DOUT — the netlist-
    # equivalence gate caught the merge).
    for p in points[1:-1]:
        for tip in foreign_tips:
            if abs(p[0] - tip[0]) <= pin_tol and abs(p[1] - tip[1]) <= pin_tol:
                return False
    for i in range(len(points) - 1):
        a, b = points[i], points[i + 1]
        for bb in bodies:
            if _seg_through_bbox(a, b, bb):
                return False
            if _seg_on_body(a, b, bb):  # rides the component's side/edge
                return False
        for tip in foreign_tips:
            if _near_pin(a, b, tip, pin_tol):
                return False
        for os in (other_segs or ()):
            if _collinear_overlap_len((a, b), os) > overlap_min:
                return False
    return True


def _dirty_reason(points: list[_XY], ref_bboxes: dict[str, _BBox],
                  foreign_pins: dict, pin_tol: float,
                  other_segs: list[tuple[_XY, _XY]] | None = None,
                  overlap_min: float = 0.1) -> str:
    """WHY :func:`_polyline_clean` calls a run dirty — the same tests, in the
    same order, naming what was hit. For the SR-1855 report on a posed run a
    repair pass is about to redraw; "" when the legacy predicate finds nothing
    (the stage router's own predicate judged it)."""
    for p in points[1:-1]:
        for key, tip in foreign_pins.items():
            if abs(p[0] - tip[0]) <= pin_tol and abs(p[1] - tip[1]) <= pin_tol:
                return f"corner {p} sits on foreign pin tip {key[0]}.{key[1]}"
    for i in range(len(points) - 1):
        a, b = points[i], points[i + 1]
        for ref, bb in ref_bboxes.items():
            if _seg_through_bbox(a, b, bb):
                return f"{a}->{b} runs through the body of {ref}"
            if _seg_on_body(a, b, bb):
                return f"{a}->{b} rides the body edge of {ref}"
        for key, tip in foreign_pins.items():
            if _near_pin(a, b, tip, pin_tol):
                return f"{a}->{b} crosses foreign pin tip {key[0]}.{key[1]}"
        for os in (other_segs or ()):
            if _collinear_overlap_len((a, b), os) > overlap_min:
                return f"{a}->{b} overlaps another wire {os[0]}->{os[1]}"
    return ""


def _maze_first(maze_router, a: _XY, b: _XY, bodies: list[_BBox], other_segs,
                foreign_tips=(), extra_boxes=(), pin_outward=None):
    """SR-1636: when the active router is tracks-aware (MazeRouter), ask IT for the
    replacement before falling back to the candidate fan — otherwise the hygiene
    passes overwrite a maze route with a ±15 mm fan shape and the router change
    never reaches the sheet (measured: timer_555_pwm byte-identical wire length
    with and without the maze router until this hook existed)."""
    if maze_router is None or not getattr(maze_router, "tracks_aware", False):
        return None
    obs = maze_obstacles(bodies, foreign_tips, pin_outward, extra_boxes)
    ea = (pin_outward or {}).get((round(a[0], 3), round(a[1], 3)))
    eb = (pin_outward or {}).get((round(b[0], 3), round(b[1], 3)))
    try:
        foreign = [(p, q, "\x00foreign") for p, q in (other_segs or ())]
        r = maze_router.route(a, b, obs, foreign_segs=foreign, net="\x00self", esc_a=ea, esc_b=eb)
    except Exception:
        return None
    return list(r.points) if r is not None and r.clear else None


def _stage_clean(maze_router, run, bodies, foreign_tips, pin_tol, other_segs, pin_outward):
    """SR-1638: clean by the stage router's own predicate when there is one, else by
    the legacy ``_polyline_clean`` (see ``wire_stage.maze_route_clean``)."""
    v = maze_route_clean(maze_router, run, bodies, foreign_tips, other_segs, pin_outward)
    return _polyline_clean(run, bodies, foreign_tips, pin_tol, other_segs) if v is None else v


def split_at_own_pins(run: list[_XY], own_tips: list[_XY]) -> list[list[_XY]]:
    """``run`` cut at every own-net pin tip in its INTERIOR — on a vertex, or on
    a segment between two (KiCad joins a pin tip lying on a wire to it). The
    pieces share the cut points, so joined back they are ``run`` again, with a
    vertex added only where a tip sat mid-segment. ``[run]`` when no own pin is
    passed through (SR-3391)."""
    def _on(p: _XY, a: _XY, b: _XY) -> bool:
        if _is_h(a, b) and abs(p[1] - a[1]) <= _EPS:
            return min(a[0], b[0]) + _EPS < p[0] < max(a[0], b[0]) - _EPS
        if _is_v(a, b) and abs(p[0] - a[0]) <= _EPS:
            return min(a[1], b[1]) + _EPS < p[1] < max(a[1], b[1]) - _EPS
        return False

    pieces, cur = [], [run[0]]
    for i in range(1, len(run)):
        a, b = run[i - 1], run[i]
        mids = sorted((t for t in own_tips if _on(t, a, b)),
                      key=lambda t: abs(t[0] - a[0]) + abs(t[1] - a[1]))
        for t in mids:
            cur.append(t)
            pieces.append(cur)
            cur = [t]
        cur.append(b)
        if i < len(run) - 1 and any(_pt_eq(b, t) for t in own_tips):
            pieces.append(cur)
            cur = [b]
    pieces.append(cur)
    return pieces


def _clean_replacement(pts, bodies, foreign_tips, pin_tol, other_segs, pin_outward,
                       maze_router, escape_lengths, later=(), earlier=()):
    """The first clean shape between ``pts``' two ends — the stage router's, then
    the orthogonal escape fan — or ``None`` (keep ``pts``).

    ``later`` / ``earlier`` (SR-3620) are the segments of the run's other stretches,
    after and before this one. A shape crossing one of them is not taken while a
    clean shape crossing none exists; failing that, the first clean shape that does
    cross is cut where it meets the run (``own_run_tee.tee_onto_own_run``), a T onto its
    own net instead of a crossing."""
    own = list(later) + list(earlier)

    def _crosses(cand) -> bool:
        return bool(own) and _crossings_of_segs(list(itertools.pairwise(cand)), own) > 0

    crossing = None
    a, b = pts[0], pts[-1]
    esc_a = (pin_outward or {}).get((round(a[0], 3), round(a[1], 3)))
    esc_b = (pin_outward or {}).get((round(b[0], 3), round(b[1], 3)))
    _mz = _maze_first(maze_router, a, b, bodies, other_segs, foreign_tips,
                      pin_outward=pin_outward)
    if _mz is not None and _stage_clean(maze_router, _mz, bodies, foreign_tips, pin_tol,
                                        other_segs, pin_outward):
        if not _crosses(_mz):
            return _mz
        crossing = _mz
    # SR-2420: twins here only — in the uncross fan they cross foreign wires (tps56a37).
    for cand in _twinned(_escape_candidates)(a, b, esc_a, esc_b, escape_lengths):
        if _polyline_clean(cand, bodies, foreign_tips, pin_tol, other_segs):
            if not _crosses(cand):
                return cand
            crossing = crossing or cand
    if crossing is None:
        return None
    from .own_run_tee import tee_onto_own_run
    return tee_onto_own_run(crossing, later, earlier)


def reroute_dirty_hops(
    geometry: Geometry,
    *,
    ref_bboxes: dict[str, _BBox],
    net_members: dict[str, set[str]],
    pin_tips: dict[tuple[str, str], _XY],
    net_pins: dict[str, set[tuple[str, str]]],
    pin_outward: Optional[dict[tuple[float, float], _XY]] = None,
    power_nets: frozenset = frozenset(),
    pin_tol: float = 0.2,
    maze_router=None,
    only_nets: frozenset | None = None,
    escape_lengths: tuple = (_GRID_MM,),
    keep_own_pins: bool = False,
) -> int:
    """Re-route same-net wire runs that cross a body or graze a foreign pin.

    ``only_nets`` (SR-1877) limits the runs CONSIDERED to those nets; every other
    run is kept verbatim and still stands as an obstacle. ``None`` ⇒ all nets.

    ``keep_own_pins`` (SR-3391) redraws a run that passes THROUGH one of its own
    net's pins stretch by stretch (:func:`split_at_own_pins`), so that pin stays
    on the wire; ``False`` redraws it end to end, which drops the pin. The lock
    re-pose repair (``gd_bridge._gd_repair_reposed_wires``) asks for it: nothing
    runs after it to put the pin back. Wire hygiene keeps the end-to-end redraw
    (SR-3416): ``_repair_floating_pins`` joins the pin back at the end of its stage,
    and that drawing beat the stretch-by-stretch one before a blind judge.

    A "run" is a maximal chain of geometry wires of one net joined end-to-end
    (the hop polyline). For each run whose interior is dirty, try the orthogonal
    candidate shapes between its two endpoints against the FULL obstacle set
    (every body incl. the net's own members, every pin not on the net) and
    replace it with the first clean candidate. Endpoints are pin tips → never
    moved. Returns the number of runs rerouted.

    Bodies of the run's own SMALL 2-terminal members are NOT exempt (a wire must
    reach the pin from outside the tiny body); large IC members ARE obstacles too
    (the wire should hug the body edge, not cut across) — the endpoints sit ON
    the body edge so a perpendicular escape is always available."""
    # Index wires by net and reconstruct runs. Each run carries its net so an
    # other-net collinear-overlap obstacle set can exclude the run's OWN segments.
    _posed = getattr(geometry, "posed_nets", frozenset())
    by_net: dict[str, list[WireSeg]] = defaultdict(list)
    for w in geometry.wires:
        by_net[w.net].append(w)

    all_runs: list[tuple[str, list[_XY]]] = []
    for net, segs in by_net.items():
        for run in _build_runs(segs):
            all_runs.append((net, run))

    def _segs_of(run: list[_XY]) -> list[tuple[_XY, _XY]]:
        return [(run[i], run[i + 1]) for i in range(len(run) - 1)]

    bodies = [bb for r, bb in ref_bboxes.items()]
    rerouted = 0
    out_runs: list[tuple[str, list[_XY]]] = list(all_runs)  # mutated in place

    for ri, (net, run) in enumerate(all_runs):
        if only_nets is not None and net not in only_nets:
            continue
        # Power-net runs (rails + stubs) connect to power symbols at fixed
        # endpoints; rerouting them destabilises symbol placement and cascades the
        # score gate into a full revert (verified on signal_bus). Leave power
        # rails to the placer — EXCEPT a rail that RIDES a component's side
        # (on-body): that is a real defect the placer didn't intend, so allow the
        # score-gated reroute to lift it off the body (the gate reverts if it
        # cascades, so this can't regress).
        if net in power_nets:
            run_on_body = any(_seg_on_body(s0, s1, bb)
                              for (s0, s1) in _segs_of(run) for bb in bodies)
            if not run_on_body:
                continue
        own_pins = net_pins.get(net, set())
        foreign_tips = [xy for key, xy in pin_tips.items() if key not in own_pins]
        # Other-net (and other-run) segments, from the CURRENT accepted geometry,
        # so a reroute that fixes run A doesn't re-collide with run B's new path.
        other_segs: list[tuple[_XY, _XY]] = []
        for rj, (n2, r2) in enumerate(out_runs):
            if rj == ri:
                continue
            other_segs.extend(_segs_of(r2))

        pts = run
        if len(pts) < 2 or _stage_clean(maze_router, pts, bodies, foreign_tips, pin_tol,
                                        other_segs, pin_outward):
            continue  # clean — keep verbatim
        # SR-3391: a run may pass THROUGH one of its own net's pins (wire in and out
        # of R1.2 on NE555 DIS: degree 2 there, so ``_build_runs`` does not end the
        # run on it). Redrawing the whole run between its two ends dropped that pin
        # off the net. Each stretch between the pins it attaches is redrawn alone,
        # the other stretches standing as obstacles; the pins stay on the run.
        pieces = (split_at_own_pins(pts, [pin_tips[k] for k in sorted(own_pins) if k in pin_tips])
                  if keep_own_pins else [pts])
        from .own_run_tee import stretches_teed
        polys, changed, teed_onto = [[]], False, set()
        for pj, piece in enumerate(pieces):
            rest = [s for pk, p2 in enumerate(pieces) if pk != pj for s in _segs_of(p2)]
            replacement = None
            if pj not in teed_onto and (len(pieces) == 1 or not _stage_clean(
                    maze_router, piece, bodies, foreign_tips, pin_tol, other_segs + rest,
                    pin_outward)):
                own = STRETCH_AVOIDS_OWN_RUN and len(pieces) > 1
                replacement = _clean_replacement(
                    piece, bodies, foreign_tips, pin_tol, other_segs + rest, pin_outward,
                    maze_router, escape_lengths,
                    later=[s for p2 in pieces[pj + 1:] for s in _segs_of(p2)] if own else (),
                    earlier=[s for p2 in pieces[:pj] for s in _segs_of(p2)] if own else ())
            if replacement is not None:
                pieces[pj], changed = replacement, True
                # SR-3620: a T onto a later stretch holds that stretch where it is.
                teed_onto |= stretches_teed(replacement, piece, pieces, pj)
                if net in _posed:
                    # SR-1855: a posed run is redrawn only here, where it is DIRTY — say why.
                    _why = _dirty_reason(
                        piece, ref_bboxes,
                        {k: xy for k, xy in pin_tips.items() if k not in own_pins},
                        pin_tol, other_segs + rest)
                    geometry.posed_dirty.setdefault(
                        net, _why or "the stage router calls it unclean")
            drawn = piece if replacement is None else replacement
            if polys[-1] and not _pt_eq(polys[-1][-1], drawn[0]):
                polys.append([])             # SR-3620: after a T the run goes on in a new polyline
            polys[-1] += drawn if not polys[-1] else drawn[1:]
        if not changed:
            continue  # no clean orthogonal shape — keep original (no regression)
        out_runs[ri] = (net, polys[0])
        out_runs.extend((net, poly) for poly in polys[1:])
        rerouted += 1

    geometry.wires[:] = [
        WireSeg(a=run[i], b=run[i + 1], net=net)
        for net, run in out_runs for i in range(len(run) - 1)
    ]
    return rerouted


def _build_runs(segs: list[WireSeg]) -> list[list[_XY]]:
    """Reconstruct maximal end-to-end chains (polylines) from a net's segments.

    Builds an adjacency over endpoints; a vertex of degree != 2 is a terminal
    (pin / junction / branch). Walks each chain between terminals. Cycles and
    pure 2-regular loops fall back to per-segment runs.

    Determinism: every segment is identified by a VALUE-based stable index
    (its sorted-endpoint key + occurrence count), never ``id()`` — the chain seed
    order and therefore the reconstructed run order/decomposition is a pure
    function of the segment geometry, independent of object allocation address
    (which drifts across processes). Runs are also returned in a canonical order
    so the caller's ``geometry.wires`` reassembly is deterministic."""
    def key(p: _XY) -> tuple[float, float]:
        return (round(p[0], 3), round(p[1], 3))

    # Stable, value-based per-segment id: (canonical endpoints, occurrence#). Two
    # genuinely-coincident same-net segments (the same_net_doubled_wire decoy) get
    # distinct occurrence numbers, so they never collide on this key — the seed
    # order stays a total order even there.
    seen: dict[tuple, int] = defaultdict(int)
    sid_of: list[tuple] = []          # parallel to segs: stable id per segment
    seg_by_sid: dict[tuple, WireSeg] = {}
    for w in segs:
        ek = tuple(sorted((key(w.a), key(w.b))))
        occ = seen[ek]
        seen[ek] += 1
        sid = (ek, occ)
        sid_of.append(sid)
        seg_by_sid[sid] = w

    adj: dict[tuple, list[tuple[tuple, tuple]]] = defaultdict(list)
    for w, sid in zip(segs, sid_of):
        ka, kb = key(w.a), key(w.b)
        adj[ka].append((kb, sid))
        adj[kb].append((ka, sid))
    # Deterministic neighbour order so _extend's first-eligible pick is stable.
    for k in adj:
        adj[k].sort(key=lambda t: (t[0], t[1]))

    runs: list[list[_XY]] = []
    # Greedy reconstruction: extend from any unused segment in both directions,
    # stopping at branches (degree != 2) so a tee never gets merged across. Seed
    # in CANONICAL sid order (not id()-set iteration order) → deterministic.
    remaining: set = set(seg_by_sid)
    for sid in sorted(seg_by_sid):
        if sid not in remaining:
            continue
        remaining.discard(sid)
        w = seg_by_sid[sid]
        chain = [key(w.a), key(w.b)]
        _extend(chain, adj, remaining)            # extend the b end
        chain.reverse()
        _extend(chain, adj, remaining)            # extend the (old a) end
        chain.reverse()
        runs.append([(p[0], p[1]) for p in chain])
    # Canonical run order so the caller's geometry.wires reassembly is stable
    # regardless of seed-sweep order.
    runs.sort(key=lambda r: tuple((round(x, 3), round(y, 3)) for x, y in r))
    return runs


def _extend(chain: list[tuple], adj: dict, remaining: set) -> None:
    """Extend ``chain`` from its last endpoint along unused, degree-2-consistent
    segments. Stops at a branch (degree != 2) or when no unused continuation."""
    while True:
        cur = chain[-1]
        prev = chain[-2] if len(chain) >= 2 else None
        nbrs = adj.get(cur, [])
        if len(nbrs) != 2:
            break  # terminal / branch — don't merge across it
        nxt = None
        for nb, sid in nbrs:
            if sid not in remaining:
                continue
            if nb == prev:
                continue
            nxt = (nb, sid)
            break
        if nxt is None:
            break
        nb, sid = nxt
        remaining.discard(sid)
        chain.append(nb)


def _pt_eq(a: _XY, b: _XY) -> bool:
    return abs(a[0] - b[0]) <= _EPS and abs(a[1] - b[1]) <= _EPS


def _bbox_overlap(a: _BBox, b: _BBox) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


# --- Pass 4: power-rail-AWARE wire-over-wire crossing resolution (EXP-F) -----
#
# resolve_inter_net_crossings (routing.py) is hop-LOCAL: it only counts crossings
# BETWEEN signal hops and only reroutes against bodies/pins. But the cluster
# crossings the user sees have a POWER-RAIL or POWER-STUB as the crossing partner
# (a GND stub crossing a VBUS rail, a hop crossing a VBUS rail). The hop resolver
# can't fix those: a flip that uncrosses two hops re-crosses a stub it can't see,
# so the full-artifact score gate rejects it.
#
# This pass repairs that by considering the FULL emitted segment set — every
# geometry wire PLUS every power-symbol stub — when picking an elbow flip. For
# each signal-net run that interior-crosses ANY other segment (not just hops, and
# not sharing an endpoint), it tries the orthogonal candidate shapes between the
# run's endpoints and keeps the FIRST that (a) clears bodies + foreign pins,
# (b) doesn't collinear-overlap any other segment, and (c) reduces this run's
# crossing count against the FULL segment set without raising the GLOBAL crossing
# count. Endpoints (pin tips) are never moved → ERC connectivity holds. Power runs
# (rails + stubs) are NOT rerouted (their endpoints are symbol anchors the placer
# owns); they only act as obstacles to route signals AROUND. The caller
# score-gates the whole cleanup, so a reroute that raises lethal/HARD reverts.

_Seg = tuple[_XY, _XY]


def _interior_cross(s1: _Seg, s2: _Seg) -> bool:
    """One H + one V segment cross strictly interior to both (shared endpoints /
    collinear overlaps are NOT crossings). Mirrors wire_hygiene's test."""
    a0, a1 = s1
    b0, b1 = s2
    tol = 0.1
    if _is_h(a0, a1) and _is_h(b0, b1):
        return False
    if _is_v(a0, a1) and _is_v(b0, b1):
        return False
    if not (_is_h(a0, a1) or _is_v(a0, a1)):
        return False
    if not (_is_h(b0, b1) or _is_v(b0, b1)):
        return False
    if _is_v(a0, a1):
        a0, a1, b0, b1 = b0, b1, a0, a1
    y_h = a0[1]
    x_v = b0[0]
    ax_lo, ax_hi = sorted((a0[0], a1[0]))
    by_lo, by_hi = sorted((b0[1], b1[1]))
    if not (ax_lo + tol < x_v < ax_hi - tol):
        return False
    if not (by_lo + tol < y_h < by_hi - tol):
        return False
    return True


def _share_endpoint(s1: _Seg, s2: _Seg) -> bool:
    pa = {(round(s1[0][0], 3), round(s1[0][1], 3)),
          (round(s1[1][0], 3), round(s1[1][1], 3))}
    pb = {(round(s2[0][0], 3), round(s2[0][1], 3)),
          (round(s2[1][0], 3), round(s2[1][1], 3))}
    return bool(pa & pb)


def _power_stub_segments(power_symbols) -> list[_Seg]:
    """Every power-symbol stub as 2-point segments (the pieces the detector sees
    as wire-over-wire partners but the hop resolver never owns)."""
    out: list[_Seg] = []
    for ps in power_symbols:
        st = list(ps.stub) if ps.stub else []
        if not st:
            sym = ps.sym_at if ps.sym_at is not None else ps.at
            if sym != ps.at:
                st = [ps.at, sym]
        for a, b in zip(st, st[1:]):
            if abs(a[0] - b[0]) > _EPS or abs(a[1] - b[1]) > _EPS:
                out.append((a, b))
    return out


def _crossings_of_segs(segs: list[_Seg], others: list[_Seg]) -> int:
    """How many interior crossings the segment list ``segs`` makes against the
    ``others`` set (not sharing an endpoint)."""
    n = 0
    for s in segs:
        if _is_h(*s) and _is_v(*s):
            continue  # degenerate
        for o in others:
            if _share_endpoint(s, o):
                continue
            if _interior_cross(s, o):
                n += 1
    return n


def pierced_trunk_nets(
    geometry: Geometry,
    *,
    eligible: set[str],
    min_crossings: int = 2,
) -> dict[str, int]:
    """Map each ``eligible`` net → the number of interior crossings its wire
    segments make against FOREIGN-net wire segments, keeping only nets at or above
    ``min_crossings``.

    The L3 archetype is a long net TRUNK pierced by several foreign horizontal
    pin-escapes (tps65263 COMP2/LX2, tps59124 DRVL1, lmr33630 FB, tps546c23
    ADDR*): such a net's segments rack up ``min_crossings`` or more inter-net
    crossings. The caller (``glue`` block (c)) converts the worst offender from a
    wired trunk to net-name labels (connect-by-name) and re-scores — pure geometry
    here, no mutation."""
    by_net: dict[str, list[_Seg]] = {}
    for w in geometry.wires:
        by_net.setdefault(w.net, []).append((w.a, w.b))
    out: dict[str, int] = {}
    for net in eligible:
        segs = by_net.get(net)
        if not segs:
            continue
        others = [s for n, ss in by_net.items() if n != net for s in ss]
        c = _crossings_of_segs(segs, others)
        if c >= min_crossings:
            out[net] = c
    return out


def raking_wire_nets(
    geometry: Geometry,
    foreign_stubs: list[tuple[_XY, _Seg]],
) -> dict[str, int]:
    """Map each net → the number of FOREIGN pin stubs its wire segments RAKE
    (``wire_over_pin_stub`` — a trunk routed in the pin-stub band, not beyond the
    tip). ``foreign_stubs`` is a list of ``(tip, stub_seg)`` for the drawn stubs of
    the ≥3-pin IC pins the scorer registers (see
    ``wire_hygiene`` §3b / ``obstacle_pool`` ``PIN_STUB``); build it from the same
    tips+bodies the detector sees so this SELECTION agrees with the gate's score.

    A wire that legitimately connects AT a stub's tip shares it as an endpoint and
    is EXEMPT (mirrors ``_run_stub_crossings`` / the detector), so a net raking a
    SIBLING pin of the same IC it connects to is still counted (the tps546c25 EN →
    U1.21 case that rakes U1.22/23). Pure geometry, no mutation — the caller
    (``glue``) converts the worst raker to net-name labels and re-scores."""
    out: dict[str, int] = {}
    for w in geometry.wires:
        seg = (w.a, w.b)
        for tip, stub in foreign_stubs:
            if _pt_eq(seg[0], tip) or _pt_eq(seg[1], tip):
                continue
            if _crosses_stub(seg, stub):
                out[w.net] = out.get(w.net, 0) + 1
    return out


def body_riding_nets(
    geometry: Geometry,
    bodies: list[tuple[str, _BBox]],
) -> dict[str, int]:
    """Map each net → the number of its wire segments that RIDE a component BODY edge
    for more than ``_ON_BODY_MIN_MM`` (SR-325 ``wire_on_body``). Mirrors the
    ``wire_hygiene`` detector's edge-ride predicate (``seg_len_in_bbox`` > 1 mm) so this
    SELECTION agrees with the ``detect_wire_hygiene`` gate the caller re-scores on — a
    wire that merely TERMINATES at a pin touches the body bbox at a point (run ≈ 0) and
    is not counted, exactly like the scorer. ``bodies`` is ``[(name, bbox), …]`` (the
    same body set the detector sees; build it from ``ref_bboxes``). Pure geometry, no
    mutation — the caller (``glue`` derake block, ``derake_body_ride``) converts the
    worst body-rider to net-name labels and re-scores, dropping the trunk that rides."""
    from .wire_hygiene import _ON_BODY_MIN_MM as _minmm
    from .wire_hygiene import seg_len_in_bbox as _len_in
    out: dict[str, int] = {}
    for w in geometry.wires:
        seg = (w.a, w.b)
        for _name, bb in bodies:
            if _len_in(seg, bb) > _minmm:
                out[w.net] = out.get(w.net, 0) + 1
                break        # one count per wire-segment (mirrors the detector)
    return out


def collinear_label_runs(
    labels,
    *,
    min_run: int = 3,
    max_gap_mm: float = 5.1,
    collinear_tol_mm: float = 0.05,
) -> list[tuple[str, str, list]]:
    """Find CONTIGUOUS collinear runs of ≥``min_run`` same-net per-pin labels — the
    L4 ``dense_anchor_cluster`` archetype: a wide multi-pin net (SW/VIN/PVIN/VOUT on a
    switcher's pin bank) rendered as one net-label per pin stacks identical glyphs down
    an IC edge into an unreadable smear.

    Returns ``[(net, axis, [label, …]), …]`` where ``axis`` is ``'v'`` (labels share x,
    span y) or ``'h'`` (share y, span x), each run sorted along its span axis. A run
    breaks where the gap between adjacent tips exceeds ``max_gap_mm`` (a foreign pin
    sits between them → a bus bridging it would short). Port labels (``is_port``) are
    skipped — a boundary port is deliberately placed. Pure geometry, no mutation; the
    caller (``glue``) replaces each run with a segmented bus + one label under the
    score/netlist gate. Deterministic: nets and groups sorted, run sorted by span."""
    by_net: dict[str, list] = {}
    for lab in labels:
        if getattr(lab, "is_port", False):
            continue
        by_net.setdefault(lab.net, []).append(lab)
    runs: list[tuple[str, str, list]] = []
    for net in sorted(by_net):
        labs = by_net[net]
        for axis in ("v", "h"):
            ci = 0 if axis == "v" else 1   # constant-axis index
            si = 1 - ci                    # span-axis index
            groups: dict[float, list] = {}
            for l in labs:
                groups.setdefault(round(l.at[ci], 2), []).append(l)
            for _k, grp in sorted(groups.items()):
                consts = [l.at[ci] for l in grp]
                if max(consts) - min(consts) > collinear_tol_mm:
                    continue  # coincidental rounded-key collision, not collinear
                grp = sorted(grp, key=lambda l: l.at[si])
                run = [grp[0]]
                for prev, cur in zip(grp, grp[1:]):
                    if cur.at[si] - prev.at[si] > max_gap_mm:
                        if len(run) >= min_run:
                            runs.append((net, axis, run))
                        run = [cur]
                    else:
                        run.append(cur)
                if len(run) >= min_run:
                    runs.append((net, axis, run))
    return runs


def collinear_power_runs(
    power_symbols,
    *,
    min_run: int = 2,
    max_gap_mm: float = 2.6,
    collinear_tol_mm: float = 0.05,
    span_is_clear=None,
) -> list[tuple[str, str, list]]:
    """Find CONTIGUOUS collinear runs of ≥``min_run`` same-net POWER GLYPHS whose
    host pins sit at adjacent-pad pitch — the SR-443 ``dense_anchor_cluster``
    archetype: a connector with the standard multi-GND pinout (Cortex 10-pin ties
    pads 3/5 to GND at 2.54 mm) gets one GND glyph per pad down its pin column,
    and the glyph anchors (plus the net's coincident PWR_FLAG) chain into a
    zero-width stack the production scorer flags HARD.

    The run is keyed on ``ps.at`` — the PIN the glyph serves — not ``sym_at``:
    the fix (glue's ``power_glyph_column_bus``) bonds the PINS with a bus and
    keeps one glyph, so pin adjacency is the safety property. ``max_gap_mm``
    defaults to one 2.54 mm pitch (+tolerance): only STRICTLY adjacent pads
    merge, so the bus can never lie across an intervening foreign/NC pin tip
    (a Cortex KEY pin between two GND pads breaks the run into singletons).

    ``span_is_clear(a, b) -> bool`` (SR-717, default ``None`` ⇒ the strict-adjacency
    behaviour above, unchanged) lets a LONGER gap join one run when the caller can
    prove the span between the two pins is empty. ``max_gap_mm`` is a PROXY for
    that proof — "adjacent pads ⇒ nothing in between" — and the proxy fails on a
    separated multi-unit part: ``ltm4644``'s two GND columns run 11 glyphs each
    with gaps alternating 2.54 and 5.08 mm, so the strict bound shreds each column
    into four fragments (2, 2, 3, 2) and the ``dense_anchor_cluster`` HARD survives.

    ⚠The proxy must be replaced by a REAL emptiness test, never merely widened.
    A 5.08 mm gap means one pad position is skipped, and the bus would be drawn
    straight across whatever sits there. The caller's accept gate cannot be relied
    on to catch that: it compares the IN-PROCESS netlist partition, which unions
    wire ENDPOINTS only and is structurally blind to a foreign pin or wire touched
    by a segment's INTERIOR (the same blind spot as SR-715). So ``span_is_clear``
    has to test the interior itself.

    Returns ``[(net, axis, [ps, …]), …]``, ``axis`` ``'v'`` (pins share x, span
    y) or ``'h'`` (share y, span x), each run sorted along its span axis. Pure
    geometry, no mutation; deterministic (nets and groups sorted)."""
    by_net: dict[str, list] = {}
    for ps in power_symbols:
        by_net.setdefault(ps.net, []).append(ps)
    runs: list[tuple[str, str, list]] = []
    for net in sorted(by_net):
        syms = by_net[net]
        for axis in ("v", "h"):
            ci = 0 if axis == "v" else 1   # constant-axis index
            si = 1 - ci                    # span-axis index
            groups: dict[float, list] = {}
            for p in syms:
                groups.setdefault(round(p.at[ci], 2), []).append(p)
            for _k, grp in sorted(groups.items()):
                consts = [p.at[ci] for p in grp]
                if max(consts) - min(consts) > collinear_tol_mm:
                    continue  # coincidental rounded-key collision, not collinear
                ordered = sorted(grp, key=lambda p: p.at[si])
                run = [ordered[0]]
                for prev, cur in itertools.pairwise(ordered):
                    joined = cur.at[si] - prev.at[si] <= max_gap_mm
                    if not joined and span_is_clear is not None:
                        try:
                            joined = bool(span_is_clear(prev.at, cur.at))
                        except Exception:
                            joined = False
                    if not joined:
                        if len(run) >= min_run:
                            runs.append((net, axis, run))
                        run = [cur]
                    else:
                        run.append(cur)
                if len(run) >= min_run:
                    runs.append((net, axis, run))
    return runs


# Detour channel offsets (mm), grid-aligned, finest first, both signs. The
# dense cap banks need sub-15-mm channels to squeeze a hop between two stubs;
# the legacy ``_candidates`` only offered ±15 mm, which overshot into the next
# wire. We sweep the full 1.27-mm-multiple fan out to ±19 mm.
_DETOUR_OFFSETS = tuple(
    s * o for o in (2.54, 5.08, 7.62, 10.16, 12.7, 15.24, 19.05) for s in (1.0, -1.0)
)


def _crossing_candidates(a: _XY, b: _XY, esc_a: Optional[_XY], esc_b: Optional[_XY]):
    """Orthogonal reroute candidates between ``a`` and ``b`` for the uncross pass.

    Starts with the standard pin-escape candidates (cheap shapes + escape legs),
    then adds a fine-grained 2-bend detour fan: route via a vertical channel at
    ``a.x ± off`` / ``b.x ± off`` or a horizontal channel at ``a.y ± off`` /
    ``b.y ± off`` for every offset in ``_DETOUR_OFFSETS``. The fine offsets let a
    hop thread the narrow gaps in a dense cap/power bank that the ±15-mm legacy
    fan overshot."""
    yield from _escape_candidates(a, b, esc_a, esc_b)
    for off in _DETOUR_OFFSETS:
        for cx in (a[0] + off, b[0] + off):
            yield [a, (cx, a[1]), (cx, b[1]), b]
        for cy in (a[1] + off, b[1] + off):
            yield [a, (a[0], cy), (b[0], cy), b]


def resolve_wire_crossings(
    geometry: Geometry,
    *,
    ref_bboxes: dict[str, _BBox],
    net_pins: dict[str, set[tuple[str, str]]],
    pin_tips: dict[tuple[str, str], _XY],
    power_nets: frozenset = frozenset(),
    pin_outward: Optional[dict[tuple[float, float], _XY]] = None,
    pin_tol: float = 0.2,
    maze_router=None,
) -> int:
    """Reroute signal-net runs that cross another wire/stub, AROUND it.

    The crossing partner set is the FULL emitted geometry: every other-run wire
    segment + every power-symbol stub (the rails/stubs the hop resolver can't
    see). For each signal run that interior-crosses any of them, try alternate
    orthogonal shapes between its fixed endpoints and accept the first that lowers
    this run's crossing count (and the global count) while staying body/pin/
    overlap clean. Returns the number of runs rerouted."""
    by_net: dict[str, list[WireSeg]] = defaultdict(list)
    for w in geometry.wires:
        by_net[w.net].append(w)

    # Reconstruct runs, tagged by net; power runs are obstacles only.
    runs: list[tuple[str, list[_XY]]] = []
    for net, segs in by_net.items():
        for run in _build_runs(segs):
            runs.append((net, run))

    def _segs_of(run: list[_XY]) -> list[_Seg]:
        return [(run[i], run[i + 1]) for i in range(len(run) - 1)]

    stub_segs = _power_stub_segments(geometry.power_symbols)
    bodies = list(ref_bboxes.values())
    rerouted = 0

    # Run to a fixed point: rerouting run A changes the crossing set for run B,
    # so a single sweep can leave avoidable residuals. Re-sweep until no run is
    # rerouted (bounded — each accepted reroute strictly lowers a run's crossing
    # count, and we only accept strict improvements).
    order = sorted(range(len(runs)), key=lambda i: (runs[i][0], runs[i][1]))
    for _sweep in range(4):
        progressed = False
        for ri in order:
            net, run = runs[ri]
            # SR-1855: a posed net's wires are the author's — never rerouted for
            # legibility (an obstacle to the other runs, like a power rail).
            if net in power_nets or net in geometry.posed_nets or len(run) < 2:
                continue
            own_pins = net_pins.get(net, set())
            foreign_tips = [xy for key, xy in pin_tips.items()
                            if key not in own_pins]
            # Every other run's segments + all power stubs = crossing partners.
            others: list[_Seg] = list(stub_segs)
            for rj, (n2, r2) in enumerate(runs):
                if rj == ri:
                    continue
                others.extend(_segs_of(uncross_key(r2)))

            # SR-3165: count on the drawn line (collinear pass-through vertices
            # dropped), so a vertex ON a foreign wire cannot hide the crossing.
            cur_cross = _crossings_of_segs(_segs_of(uncross_key(run)), others)
            if cur_cross == 0:
                continue
            a, b = run[0], run[-1]
            esc_a = (pin_outward or {}).get((round(a[0], 3), round(a[1], 3)))
            esc_b = (pin_outward or {}).get((round(b[0], 3), round(b[1], 3)))
            best = None
            best_cross = cur_cross
            _mz = _maze_first(maze_router, a, b, bodies, others, foreign_tips,
                              pin_outward=pin_outward)
            _cands = list(_crossing_candidates(a, b, esc_a, esc_b))
            if _mz is not None:
                _cands.insert(0, _mz)
            for cand in _cands:
                if cand == run:
                    continue
                # Must not cut a body / graze a foreign pin / double a wire.
                if not _polyline_clean(cand, bodies, foreign_tips, pin_tol,
                                       others):
                    continue
                cand_cross = _crossings_of_segs(_segs_of(uncross_key(cand)), others)
                if cand_cross < best_cross:
                    best = cand
                    best_cross = cand_cross
                    if best_cross == 0:
                        break
            if best is not None:
                runs[ri] = (net, best)
                rerouted += 1
                progressed = True
        if not progressed:
            break

    geometry.wires[:] = [
        WireSeg(a=run[i], b=run[i + 1], net=net)
        for net, run in runs for i in range(len(run) - 1)
    ]
    return rerouted


# --- Pass 5: pin-text-aware escape routing (EXP-G) --------------------------
#
# The dominant residual SOFT term on dense boards is wire_over_pin_text — a
# signal wire grazing a FOREIGN pin's number/name text as it runs along a dense
# IC pin field to reach its destination pin. The scorer counts it as a pure
# bbox∩bbox overlap (wire-segment bbox, inflated to ±0.05 mm by
# ``make_wire_obstacle``, overlapping a pin-text bbox by ANY area, net-blind).
# Gold carries ~60 of these (largely inherent — a wire reaching a dense pin must
# pass its neighbours); the reducible delta vs gold is small and concentrated on
# bq25622 + crystal_load_caps (see design/sch_gd_pin_text_escape_exp_g).
#
# This last-actor pass reroutes SIGNAL runs to dodge pin-text. The internal
# graze count mirrors the scorer's geometry exactly (segment bbox vs pin-text
# bbox via ``_bbox_overlap``), so a heuristic reduction tracks the scored metric.
# Endpoints (pin tips) never move → ERC holds. The caller gates this pass on
# SOFT not rising (stronger than the EXP-D/F lethal/HARD gate) so it can only
# close the gap. Power runs are obstacles only (placer-owned endpoints).


def _seg_bbox(s: _Seg) -> _BBox:
    """Wire-segment bbox, inflated to ≥0.1 mm on the thin axis — identical to
    ``make_wire_obstacle`` so this matches the scorer's overlap geometry."""
    (x0, y0), (x1, y1) = s
    bb = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    if bb[2] - bb[0] < 0.1:
        bb = (bb[0] - 0.05, bb[1], bb[2] + 0.05, bb[3])
    if bb[3] - bb[1] < 0.1:
        bb = (bb[0], bb[1] - 0.05, bb[2], bb[3] + 0.05)
    return bb


def _run_pin_text_grazes(segs: list[_Seg], pin_text_bboxes: list[_BBox]) -> int:
    """How many (segment, pin-text-bbox) overlaps the run makes — the scorer's
    ``wire_over_pin_text`` geometry, run-local."""
    n = 0
    for s in segs:
        sb = _seg_bbox(s)
        for tb in pin_text_bboxes:
            if _bbox_overlap(sb, tb):
                n += 1
    return n


def _pin_stub_seg(tip: _XY, bb: _BBox):
    """Pin's drawn stub: TIP (just outside the body) → the body edge it abuts.
    Mirrors wire_hygiene.pin_stub_segment. None if the tip isn't just-outside one
    edge (corner / coincident with a tiny body)."""
    tx, ty = tip
    x0, y0, x1, y1 = bb
    iy = y0 - _EPS <= ty <= y1 + _EPS
    ix = x0 - _EPS <= tx <= x1 + _EPS
    if tx > x1 and iy:
        return ((tx, ty), (x1, ty))
    if tx < x0 and iy:
        return ((tx, ty), (x0, ty))
    if ty > y1 and ix:
        return ((tx, ty), (tx, y1))
    if ty < y0 and ix:
        return ((tx, ty), (tx, y0))
    return None


def _crosses_stub(seg: _Seg, stub: _Seg) -> bool:
    """Axis-aligned ``seg`` interior-crosses pin ``stub`` (perpendicular). The
    connecting wire shares the tip endpoint, handled by the caller."""
    (sa, sb) = stub
    if abs(sa[1] - sb[1]) <= _EPS:               # horizontal stub
        lo, hi = sorted((sa[0], sb[0]))
        if _is_v(seg[0], seg[1]):
            wx = seg[0][0]
            ylo, yhi = sorted((seg[0][1], seg[1][1]))
            return lo + _EPS < wx < hi - _EPS and ylo - _EPS <= sa[1] <= yhi + _EPS
    else:                                        # vertical stub
        lo, hi = sorted((sa[1], sb[1]))
        if _is_h(seg[0], seg[1]):
            wy = seg[0][1]
            xlo, xhi = sorted((seg[0][0], seg[1][0]))
            return lo + _EPS < wy < hi - _EPS and xlo - _EPS <= sa[0] <= xhi + _EPS
    return False


def _run_stub_crossings(segs: list[_Seg], stubs: list[tuple[_XY, _Seg]]) -> int:
    """How many foreign pin stubs the run's segments rake (a wire sharing a
    stub's tip is its legit connection → excluded)."""
    n = 0
    for s in segs:
        for tip, stub in stubs:
            if _pt_eq(s[0], tip) or _pt_eq(s[1], tip):
                continue
            if _crosses_stub(s, stub):
                n += 1
    return n


def resolve_pin_stub_crossings(
    geometry: Geometry,
    *,
    ref_bboxes: dict[str, _BBox],
    net_pins: dict[str, set[tuple[str, str]]],
    pin_tips: dict[tuple[str, str], _XY],
    power_nets: frozenset = frozenset(),
    pin_outward: Optional[dict[tuple[float, float], _XY]] = None,
    pin_tol: float = 0.2,
    allow_crossing_trade: bool = False,
) -> int:
    """Reroute signal-net runs so a collector bus runs BEYOND the pin tips rather
    than RAKING the pin-stub band. For each signal run that crosses a FOREIGN
    pin's stub, try alternate orthogonal shapes (incl. the fine detour fan that
    can reach past the tips) and keep the first that lowers the run's foreign-stub
    crossing count while staying body/foreign-pin/collinear clean and not raising
    its wire-wire crossing count. Endpoints fixed → ERC holds. Power runs are
    obstacles only. Returns runs rerouted.

    ``allow_crossing_trade`` (L2 step-2): when True, a candidate may RE-ADD wire
    crossings if doing so lowers the run's TOTAL lethal contact (foreign-stub rakes
    + wire crossings). The default crossing-NEUTRAL engine cannot undo a
    crossing→rake trade an upstream uncross pass made (it removed one crossing by
    routing the run INTO a pin column, raking ~N stubs); both kinds are LETHAL, so
    trading the one crossing back to clear the whole raked column is a net-lethal
    win. Still scoped to rake-bearing runs only (a 0-rake run is skipped, so a
    rake-free board is untouched) and the CALLER must score-gate the result on the
    faithful rake count. Body/foreign-pin/collinear cleanliness is never relaxed."""
    # Foreign-pin stubs, keyed nowhere (we filter per-run by net): list of
    # (tip, stub, owner_pin). Derive owner body by REF (ref_bboxes is ref-keyed).
    all_stubs: list[tuple[tuple[str, str], _XY, _Seg]] = []
    for (ref, pad), xy in pin_tips.items():
        bb = ref_bboxes.get(ref)
        if bb is None:
            continue
        st = _pin_stub_seg(xy, bb)
        if st is not None:
            all_stubs.append(((ref, pad), xy, st))
    if not all_stubs:
        return 0

    by_net: dict[str, list[WireSeg]] = defaultdict(list)
    for w in geometry.wires:
        by_net[w.net].append(w)
    runs: list[tuple[str, list[_XY]]] = []
    for net, segs in by_net.items():
        for run in _build_runs(segs):
            runs.append((net, run))

    def _segs_of(run: list[_XY]) -> list[_Seg]:
        return [(run[i], run[i + 1]) for i in range(len(run) - 1)]

    stub_segs_pwr = _power_stub_segments(geometry.power_symbols)
    bodies = list(ref_bboxes.values())
    rerouted = 0
    order = sorted(range(len(runs)), key=lambda i: (runs[i][0], runs[i][1]))
    for _sweep in range(4):
        progressed = False
        for ri in order:
            net, run = runs[ri]
            if net in power_nets or len(run) < 2:
                continue
            own = net_pins.get(net, set())
            foreign_stubs = [(xy, st) for key, xy, st in all_stubs if key not in own]
            if not foreign_stubs:
                continue
            cur_segs = _segs_of(run)
            cur_stub = _run_stub_crossings(cur_segs, foreign_stubs)
            if cur_stub == 0:
                continue
            # Foreign pins to keep clear of — signal pins NOT on this net PLUS every
            # power-symbol pin (a signal run never connects to a power glyph, and
            # routing a bus over one reads as a short). Power-symbol pins aren't in
            # pin_tips, so add them explicitly or a reroute beyond the tips can rake
            # a GND/VCC glyph pin (four_sided regression).
            foreign_tips = [xy for key, xy in pin_tips.items() if key not in own]
            for ps in geometry.power_symbols:
                foreign_tips.append(ps.at)
                if ps.sym_at is not None:
                    foreign_tips.append(ps.sym_at)  # glyph pin (what the detector flags)
            others: list[_Seg] = list(stub_segs_pwr)
            for rj, (n2, r2) in enumerate(runs):
                if rj != ri:
                    others.extend(_segs_of(r2))
            cur_cross = _crossings_of_segs(cur_segs, others)
            a, b = run[0], run[-1]
            esc_a = (pin_outward or {}).get((round(a[0], 3), round(a[1], 3)))
            esc_b = (pin_outward or {}).get((round(b[0], 3), round(b[1], 3)))
            best = None
            # Objective: crossing-NEUTRAL stub minimisation (default), or — when the
            # caller allows it — TOTAL-lethal (foreign-stub rakes + wire crossings)
            # minimisation, so a run can run beyond the tips even if that re-adds a
            # crossing the upstream uncross removed (net-lethal win; caller gates).
            best_metric = cur_stub + (cur_cross if allow_crossing_trade else 0)
            for cand in _crossing_candidates(a, b, esc_a, esc_b):
                if cand == run:
                    continue
                if not _polyline_clean(cand, bodies, foreign_tips, pin_tol, others):
                    continue
                cseg = _segs_of(cand)
                cand_cross = _crossings_of_segs(cseg, others)
                if not allow_crossing_trade and cand_cross > cur_cross:
                    continue  # don't trade a stub-rake for a wire-crossing
                cstub = _run_stub_crossings(cseg, foreign_stubs)
                metric = cstub + (cand_cross if allow_crossing_trade else 0)
                if metric < best_metric:
                    best, best_metric = cand, metric
                    if best_metric == 0:
                        break
            if best is not None:
                if net in getattr(geometry, "posed_nets", ()):      # SR-1855: say why
                    geometry.posed_dirty.setdefault(
                        net, f"{run[0]}->{run[-1]} rakes a foreign pin's stub")
                runs[ri] = (net, best)
                rerouted += 1
                progressed = True
        if not progressed:
            break

    geometry.wires[:] = [
        WireSeg(a=run[i], b=run[i + 1], net=net)
        for net, run in runs for i in range(len(run) - 1)
    ]
    return rerouted


def resolve_pin_text_grazes(
    geometry: Geometry,
    *,
    ref_bboxes: dict[str, _BBox],
    net_pins: dict[str, set[tuple[str, str]]],
    pin_tips: dict[tuple[str, str], _XY],
    pin_text_bboxes: list[_BBox],
    power_nets: frozenset = frozenset(),
    pin_outward: Optional[dict[tuple[float, float], _XY]] = None,
    pin_tol: float = 0.2,
    maze_router=None,
) -> int:
    """Reroute signal-net runs to dodge pin-text, reducing ``wire_over_pin_text``.

    For each signal run that grazes pin-text, try alternate orthogonal shapes
    between its FIXED pin endpoints and accept the first that lowers the run's
    graze count while staying body/foreign-pin/collinear clean AND not raising
    the run's wire-wire crossing count (so a soft graze is never traded for a
    soft crossing). Runs to a fixed point (≤4 sweeps). Returns runs rerouted."""
    if not pin_text_bboxes:
        return 0
    by_net: dict[str, list[WireSeg]] = defaultdict(list)
    for w in geometry.wires:
        by_net[w.net].append(w)

    runs: list[tuple[str, list[_XY]]] = []
    for net, segs in by_net.items():
        for run in _build_runs(segs):
            runs.append((net, run))

    def _segs_of(run: list[_XY]) -> list[_Seg]:
        return [(run[i], run[i + 1]) for i in range(len(run) - 1)]

    stub_segs = _power_stub_segments(geometry.power_symbols)
    bodies = list(ref_bboxes.values())
    rerouted = 0

    order = sorted(range(len(runs)), key=lambda i: (runs[i][0], runs[i][1]))
    for _sweep in range(4):
        progressed = False
        for ri in order:
            net, run = runs[ri]
            # SR-1855: a posed net's wires are the author's — never rerouted for
            # legibility (an obstacle to the other runs, like a power rail).
            if net in power_nets or net in geometry.posed_nets or len(run) < 2:
                continue
            cur_segs = _segs_of(run)
            cur_graze = _run_pin_text_grazes(cur_segs, pin_text_bboxes)
            if cur_graze == 0:
                continue
            own_pins = net_pins.get(net, set())
            foreign_tips = [xy for key, xy in pin_tips.items()
                            if key not in own_pins]
            others: list[_Seg] = list(stub_segs)
            for rj, (n2, r2) in enumerate(runs):
                if rj == ri:
                    continue
                others.extend(_segs_of(r2))
            cur_cross = _crossings_of_segs(cur_segs, others)
            a, b = run[0], run[-1]
            esc_a = (pin_outward or {}).get((round(a[0], 3), round(a[1], 3)))
            esc_b = (pin_outward or {}).get((round(b[0], 3), round(b[1], 3)))
            best = None
            best_graze = cur_graze
            _mz = _maze_first(maze_router, a, b, bodies, others, foreign_tips,
                              extra_boxes=pin_text_bboxes, pin_outward=pin_outward)
            _gcands = list(_crossing_candidates(a, b, esc_a, esc_b))
            if _mz is not None:
                _gcands.insert(0, _mz)
            for cand in _gcands:
                if cand == run:
                    continue
                if not _polyline_clean(cand, bodies, foreign_tips, pin_tol,
                                       others):
                    continue
                cand_segs = _segs_of(cand)
                # NEVER trade a pin-text graze for a wire-wire crossing. The gold
                # standard reveals the human's preference: gold tolerates ~60
                # pin-text grazes (a wire reaching a dense pin must pass its
                # neighbours) but has ZERO wire crossings. A crossing is the worse
                # defect, so a candidate that lowers grazes by introducing one is
                # rejected — even though both are nominally SOFT. (This is why the
                # bulk of the +20 gap is placement-bound, not routable: dodging the
                # grazes requires either a body-cut (HARD) or a crossing.)
                if _crossings_of_segs(cand_segs, others) > cur_cross:
                    continue
                cand_graze = _run_pin_text_grazes(cand_segs, pin_text_bboxes)
                if cand_graze < best_graze:
                    best = cand
                    best_graze = cand_graze
                    if best_graze == 0:
                        break
            if best is not None:
                runs[ri] = (net, best)
                rerouted += 1
                progressed = True
        if not progressed:
            break

    geometry.wires[:] = [
        WireSeg(a=run[i], b=run[i + 1], net=net)
        for net, run in runs for i in range(len(run) - 1)
    ]
    return rerouted


def orthogonalize_wires(geometry: Geometry, obstacles: Optional[list] = None,
                        avoid_segs: Optional[list] = None,
                        pin_outward_at: dict | None = None,
                        pin_net_at: dict | None = None) -> int:
    """Rewrite any DIAGONAL wire segment as an orthogonal L-dogleg. LAST actor.

    Schematic wires are Manhattan (axis-aligned) by hard convention — a diagonal
    segment "should never happen". A few upstream actors can still leave one (e.g.
    a power node connected straight to an off-axis label drop; ``dedup_collinear``
    explicitly passes diagonals through verbatim), and the boundary score is BLIND
    to it (it isn't any of the scored overlap kinds). This pass replaces each
    diagonal ``a->b`` with the cheapest ORTHOGONAL route between the SAME endpoints,
    reusing the router's own orthogonal candidate set (``_candidates`` + obstacle
    clearance), so:
      * connectivity is preserved — the elbow is just a corner on the same net, and
        both real endpoints are untouched (KiCad bonds the corner by coincidence);
      * the chosen dogleg avoids bodies, does NOT land collinear-overlapping a
        DIFFERENT net's wire, AND minimises wire-wire crossings (a diagonal often
        crosses fewer wires than a naive elbow, so the candidate is picked
        crossing-aware over the router's full orthogonal candidate set incl. detours
        — else the lethal/HARD gate still guards a body cut);
      * the hard orthogonality invariant holds on the emitted artifact.
    Returns the number of diagonals fixed.

    The ``diff_overlap`` key term (bq25622: the VBUS trunk's diagonal dropped to a
    dogleg whose vertical leg landed on the SAME column as PMID's riser → a
    different-net collinear overlap dedup_collinear can't merge, since it's net-
    scoped). It ranks just under ``body_cut``: pick the elbow that doesn't double a
    foreign net's line. BYTE-NEUTRAL by construction — when no candidate overlaps a
    different net the term is 0 for all of them, so the argmin (and every tie-break)
    is identical to the old (body_cut, cross, len) order; it only diverges on the
    pathological dogleg that WOULD create the overlap.

    ``pin_outward_at`` (SR-2761, tip rounded to 3 dp → body→tip unit vector) adds the
    ``retrace`` term just under ``diff_overlap``: a dogleg whose end leaves a pin
    tip back INTO the pin (the corner on the pin line — ``wire_along_own_pin``)
    loses the tie it used to win on candidate order. Without the map the term is 0.

    ``pin_net_at`` (#202, tip rounded to 3 dp → net name) adds the ``foreign_pin``
    term, ranked FIRST: a dogleg whose corner or leg lands on another net's pin tip
    is a short (KiCad bonds the wire to the pin). Without the map the term is 0.
    With it, a dogleg that runs back over its own net's wire no longer leaves the end
    it left as a tail (#546, ``wire_tail.retract_tail``).
    """
    obstacles = obstacles or []

    def _is_diag(w: WireSeg) -> bool:
        return abs(w.a[0] - w.b[0]) > _EPS and abs(w.a[1] - w.b[1]) > _EPS

    # Segments that stay fixed; diagonals are being replaced, so don't count them
    # as crossing partners. Each carries its net so the dogleg can avoid landing
    # collinear on a DIFFERENT net's wire (a same-net collinear is fine — the final
    # dedup_collinear merges it). Power-symbol stubs (avoid_segs) get net ``None`` so
    # a dogleg never rides one. As each dogleg is placed it joins `others` so a later
    # diagonal avoids it too.
    # SR-1543: a power stub carries its NET when the caller gives one (3-tuple),
    # so a dogleg riding the glyph's OWN stub is a same-net collinear (which
    # ``dedup_collinear`` merges) and not a ``diff_overlap``. With every stub
    # tagged ``None`` both near corners of bus_with_third_consumer's 1.27 mm
    # diagonal were rejected — one crossed the VCC stub, the other doubled it
    # "as a foreign net" — and the 15.24 mm detour won on ``cross == 0``.
    # A 2-tuple keeps the old ``None`` (never ride an untagged stub).
    others: list[tuple[_XY, _XY, Optional[str]]] = (
        [(w.a, w.b, w.net) for w in geometry.wires if not _is_diag(w)]
        + [(s[0], s[1], s[2] if len(s) > 2 else None) for s in (avoid_segs or [])])
    out: list[WireSeg] = []
    fixed = 0
    for w in geometry.wires:
        if not _is_diag(w):
            out.append(w)
            continue
        best, best_key = None, None
        for cand in _candidates(w.a, w.b):            # all orthogonal by construction
            segs = [(cand[i], cand[i + 1]) for i in range(len(cand) - 1)]
            body_cut = 0 if _is_clear(cand, obstacles) else 1
            cross = sum(1 for s in segs for (oa, ob, _on) in others
                        if _segments_cross_interior(s[0], s[1], oa, ob))
            diff_overlap = sum(
                1 for s in segs for (oa, ob, on) in others
                if on != w.net
                and _collinear_overlap_len((s[0], s[1]), (oa, ob)) > 0.1)
            retrace = retrace_count(cand, pin_outward_at)
            foreign_pin = foreign_pin_count(cand, w.net, pin_net_at)
            # no short > clear > no foreign-net doubling > not back into a pin
            # > few-crossings > simple
            key = (foreign_pin, body_cut, diff_overlap, retrace, cross, len(cand))
            if best_key is None or key < best_key:
                best, best_key = cand, key
        pts = ([best[0]]
               + [(round(p[0] / _GRID_MM) * _GRID_MM, round(p[1] / _GRID_MM) * _GRID_MM)
                  for p in best[1:-1]]
               + [best[-1]])
        new_segs = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        for s in new_segs:
            out.append(WireSeg(a=s[0], b=s[1], net=w.net))
        others.extend((s[0], s[1], w.net) for s in new_segs)
        fixed += 1
    ends = [(w.net, tuple(e)) for w in geometry.wires if _is_diag(w) for e in (w.a, w.b)]
    geometry.wires[:] = out
    if pin_net_at:                       # #546: a leg back along its own trunk
        for net, end in ends:
            retract_tail(geometry, net, end, pin_net_at, min_wires=2)
    return fixed
