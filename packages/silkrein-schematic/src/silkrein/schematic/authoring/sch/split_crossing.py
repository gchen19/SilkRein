"""SR-3140 — a wire crossing where ONE wire is drawn as two segments meeting at the
crossing point is still a crossing.

``_axis_aligned_segments_cross_interior`` wants the point strictly inside BOTH
segments, so a lead drawn ``(127, 107.95)-(127, 109.22)`` + ``(127, 109.22)-
(127, 110.49)`` across a foreign wire at ``y = 109.22`` was no crossing at all:
each half merely ENDS on the foreign wire's interior. tps56a37 shipped PG drawn
across the feedback divider's R2 lead that way, uncounted in every lens.

KiCad agrees it is a crossing and not a connection (measured, kicad-cli 10,
SR-1531): two collinear segments meeting ON a foreign wire's interior with no
junction dot do not bond to it.

Tier: a different-net split crossing is SOFT ``split_wire_crossing`` — the
reader's tier for a junction-free crossing (SR-1699). Inside one net (one named
net, or one wire tree) it is the COSMETIC ``same_net_wire_crossing`` the
unsplit case takes, and a crossing between two wires of one converter's power
loop is exempt as it is there.

REPORTER-ONLY, the ``wire_detour`` / ``wire_along_own_pin`` shape:
``score_schematic(detect_split_wire_crossings=True)`` runs it, which the
eyeball lens does (``schematic_inspect.EYEBALL_SCORE_KWARGS`` and
``corpus_render.diagnose``'s default ink frame). It is OFF in
``score_schematic``'s own default and in every ``diagnose(...,
ink_overlaps=False)`` frame, absent from ``score_pool`` (so no refine or
selection frame can ask for it), in neither the legibility floor's nor the
rescue's kind set, and pinned OFF where ``one_global_label`` sums the eyeball
lex (``REPORT_ONLY_KWARGS``). Measured on SR-3140 why: in the pairwise verdict it
moved a selection at either tier — LETHAL dropped ``fb_divider`` on tps56a37,
SOFT moved lt8640 through a pre-ship candidate frame — and a blind judge
preferred main's sheet both times. So it is counted for the reader and steers
nothing. It is its own kind rather than ``inter_net_wire_crossing`` because
that name is keyed on whatever the tier (``legibility_floor.KIND_TIER`` calls
it lethal; the label / glyph stages gate on its count).

The in-pipeline crossing mirrors (``routing._segments_cross_interior``,
``wire_hygiene``, ``wire_cleanup``, ``serialize_glyphs``) are pairwise
strict-interior tests and still cannot see this shape; making the emitter stop
drawing it is a later lane.

What is NOT a split crossing, and stays silent here:

* a dot at the point — that is a drawn junction (a real 4-way node); whether it
  merges two nets is the net-merge detectors' question;
* a wire that merely ENDS on the other's interior with nothing continuing
  beyond it — a dotless T, on a pin or not (``unconnected_wire_endpoint`` and
  ``wire_through_foreign_pin`` own those);
* a corner at the point — the second leg runs ALONG the through wire, which is
  the collinear-overlap family.
"""
from __future__ import annotations

from .boundary_score_model import Tier, Violation, ViolationKind, _wire_endpoints
from .obstacle_pool import Kind, Obstacle, ObstaclePool

Point = tuple[float, float]


def _end_on_interior(end: tuple[Point, Point], thru: tuple[Point, Point],
                     tol: float) -> tuple[Point, Point, int] | None:
    """``(P, far, axis)`` if segment ``end`` is perpendicular to ``thru`` and one
    of its endpoints ``P`` lies strictly inside ``thru``; ``far`` is ``end``'s
    other endpoint and ``axis`` the coordinate index ``end`` runs along."""
    thru_h = abs(thru[0][1] - thru[1][1]) < tol
    thru_v = abs(thru[0][0] - thru[1][0]) < tol
    if thru_h == thru_v:
        return None
    axis = 1 if thru_h else 0           # ``end`` must run along this axis
    run = 1 - axis                      # ``thru`` runs along this one
    if abs(end[0][run] - end[1][run]) >= tol:
        return None                     # not perpendicular to ``thru``
    lo, hi = sorted((thru[0][run], thru[1][run]))
    for p, far in ((end[0], end[1]), (end[1], end[0])):
        if (abs(p[axis] - thru[0][axis]) < tol
                and lo + tol < p[run] < hi - tol
                and abs(far[axis] - p[axis]) >= tol):
            return p, far, axis
    return None


def _continues_beyond(pool: ObstaclePool, skip: tuple[str, str], p: Point,
                      far: Point, axis: int, tol: float) -> bool:
    """True if another wire starts at ``p`` and runs on along ``axis`` AWAY from
    ``far`` — the second half of one straight wire split at ``p``."""
    side = 1.0 if far[axis] < p[axis] else -1.0
    for w in pool.iter_kind(Kind.WIRE_SEGMENT):
        if w.uuid in skip:
            continue
        ep = _wire_endpoints(w)
        if ep is None:
            continue
        for q, other in ((ep[0], ep[1]), (ep[1], ep[0])):
            if (abs(q[0] - p[0]) < tol and abs(q[1] - p[1]) < tol
                    and abs(other[1 - axis] - p[1 - axis]) < tol
                    and (other[axis] - p[axis]) * side >= tol):
                return True
    return False


def split_crossing_point(a: Obstacle, b: Obstacle, ep_a: tuple[Point, Point],
                         ep_b: tuple[Point, Point], pool: ObstaclePool | None,
                         *, tol: float = 0.1) -> Point | None:
    """The point where one of ``a`` / ``b`` crosses the other as the FIRST half
    of a straight wire split there, or None.

    A split crossing is three wires — the through wire and the two halves — so
    two pairs see it. Only the pair holding the half on the low-coordinate side
    reports, so one crossing is one finding. No pool, no verdict: the second
    half is a fact about the sheet, not about the pair."""
    if pool is None:
        return None
    for end, ep_end, thru, ep_thru in ((a, ep_a, b, ep_b), (b, ep_b, a, ep_a)):
        hit = _end_on_interior(ep_end, ep_thru, tol)
        if hit is None:
            continue
        p, far, axis = hit
        if far[axis] > p[axis]:
            continue                    # the high-side half: its twin reports
        if pool.has_junction_at(p):
            return None
        if _continues_beyond(pool, (end.uuid, thru.uuid), p, far, axis, tol):
            return (round(p[0], 3), round(p[1], 3))
    return None



def detect_split_wire_crossings(pool: ObstaclePool, pin_nets=None,
                                dcdc_loop_nets=None) -> list[Violation]:
    """One violation per split crossing on the sheet — SOFT
    ``split_wire_crossing`` between different nets, COSMETIC
    ``same_net_wire_crossing`` inside one. Pure function of the pool; the two
    spec-derived arguments only feed the DCDC power-loop exemption."""
    from .boundary_score_attach import _resolve_dcdc_loop_wires
    from .boundary_score_geometry import _both_in_dcdc_loop
    from .boundary_score_wires import (
        _build_wire_connectivity,
        _infer_wire_nets,
        _wire_components_by_uuid,
    )

    conn = _build_wire_connectivity(pool)
    named = _infer_wire_nets(pool, conn)
    root = _wire_components_by_uuid(pool, conn=conn)
    loops = _resolve_dcdc_loop_wires(pool, pin_nets, named, dcdc_loop_nets)
    wires = [(w, ep) for w in pool.iter_kind(Kind.WIRE_SEGMENT)
             if (ep := _wire_endpoints(w)) is not None]
    out: list[Violation] = []
    for i, (a, ep_a) in enumerate(wires):
        for b, ep_b in wires[i + 1:]:
            cross = split_crossing_point(a, b, ep_a, ep_b, pool)
            if cross is None:
                continue
            same = (bool(named.get(a.uuid, frozenset()) & named.get(b.uuid, frozenset()))
                    or root.get(a.uuid, a.uuid) == root.get(b.uuid, b.uuid))
            if same:
                tier, kind = Tier.COSMETIC, ViolationKind.SAME_NET_WIRE_CROSSING
                text = (f"same-net wires cross at {cross} without a junction "
                        "(one drawn as two segments meeting there)")
            elif _both_in_dcdc_loop(a.uuid, b.uuid, loops):
                continue
            else:
                tier, kind = Tier.SOFT, ViolationKind.SPLIT_WIRE_CROSSING
                text = (f"wires cross at {cross} where one is drawn as two segments "
                        "meeting there (different nets, no junction — not "
                        "connected; visually busy)")
            out.append(Violation(tier=tier, kind=kind, items=(a.uuid, b.uuid),
                                 overlap_area_mm2=0.0, location=cross,
                                 description=text))
    return out
