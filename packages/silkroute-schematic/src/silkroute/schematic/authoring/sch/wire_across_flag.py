"""SR-2036 — a foreign wire drawn straight across a global / hierarchical label's flag.

``pair_classify._wire_x_label`` prices a different-net wire under a label by the AREA
the two boxes share: SOFT ``label_over_foreign_wire`` at 0.5 mm² or more, a COSMETIC
``sub_threshold_graze`` below. A wire's box is 0.1 mm thick, so one that crosses a
flag the short way shares 0.1 mm x the flag's 2.54 mm height = 0.25 mm² — under the
gate whatever it does to the picture. Only a wire running ALONG a label for 5 mm or
more can reach it. (The same unreachable gate SR-1289 found for a wire through a
caption.)

rs485_node's arm-E sheet is the case: ``one_global_label`` hung the ``AIN1`` flag
down from J4.3, across the AIN2 wire and the GND wire of the two pins below it. Both
lenses scored the two crossings as grazes, so the pass — which takes the first place
that costs nothing, else the cheapest — had nothing to weigh against the HARD text
collisions every other place cost.

This module prices the hole, and only the hole:

* the label is a FLAG (``global_label`` / ``hierarchical_label``) — its box is the
  outline KiCad draws. A plain label's box is its text plus an invisible connection
  pad, and a wire over that is not this defect;
* the wire is FOREIGN: no label or power symbol names it with the flag's net, and it
  is not on the wire run the flag's anchor sits on. A run nothing names cannot be the
  flag's net unless it carries the anchor — a net reaches a second run only by name;
* its centreline enters the flag's INTERIOR (:data:`EDGE_TOL_MM` in from the outline,
  so a wire along the edge, or one that ends on it, is not a crossing);
* the pair's shared area is under the pairwise gate, and the wire does not pass
  through the flag's anchor — otherwise ``label_over_foreign_wire`` (SOFT) or
  ``label_anchor_on_foreign_wire`` (LETHAL) already has it, and the two can never
  double-count. Nor does a wire that runs ALONG the flag's text inside its ink band:
  in the ink frame ``_wire_x_label`` prices that as ``label_over_foreign_wire``
  below the gate too (SR-2210), and this reporter leaves it there.

One SOFT ``wire_across_label_flag`` per (flag, wire run): the same tier as the
lengthwise overlap it completes.

REPORTER-ONLY, the ``wire_detour`` shape (SR-1605, SR-1817). ``score_schematic(
detect_wire_across_flag=True)`` runs it; that is ON in the eyeball lens
(``schematic_inspect.EYEBALL_SCORE_KWARGS`` and the default ``corpus_render.diagnose``
call) and OFF in ``score_schematic``'s own default and in every
``diagnose(..., ink_overlaps=False)`` call — the frame each emission-deciding gate
pins — so selection, rescue and the solve are untouched. ``one_global_label`` scores
through the eyeball lens after the solve, so it is the one writer that reads it.
"""
from __future__ import annotations

from .obstacle_pool import Kind, ObstaclePool

#: A wire this close to the flag's outline is on the outline, not across the flag.
EDGE_TOL_MM = 0.3

_FLAG_KINDS = (Kind.GLOBAL_LABEL, Kind.HIER_LABEL)


def _key(p) -> tuple[float, float]:
    return (round(p[0], 3), round(p[1], 3))


def _on_segment(p, a, b, tol: float = 0.01) -> bool:
    """``p`` lies on the axis-aligned segment ``a``-``b``, ends included."""
    return (min(a[0], b[0]) - tol <= p[0] <= max(a[0], b[0]) + tol
            and min(a[1], b[1]) - tol <= p[1] <= max(a[1], b[1]) + tol)


def _crossings(pool: ObstaclePool, cosmetic_area_threshold_mm2: float | None,
               kinds: tuple = _FLAG_KINDS) -> list:
    """``(flag, wire, names)`` per (flag, foreign wire run) the flag is drawn across;
    ``names`` is the sorted nets that colour the wire (empty: nothing names it).
    ``kinds`` picks the label kinds checked (default: the flags, see the module
    docstring; :func:`plain_label_crossings` passes the plain label)."""
    from .boundary_score import (
        DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
        _build_wire_connectivity,
        _infer_wire_nets,
        _overlap_area,
        _wire_endpoints,
    )
    from .cross_cluster import segment_enters_bbox_interior

    flags = [ob for k in kinds for ob in pool.iter_kind(k)]
    if not flags:
        return []
    gate = (DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 if cosmetic_area_threshold_mm2 is None
            else cosmetic_area_threshold_mm2)
    conn = _build_wire_connectivity(pool)
    _parent, find, wires = conn
    named = _infer_wire_nets(pool, conn)
    segs = [(w, find(ka), _wire_endpoints(w)) for w, ka, _kb in wires]

    out = []
    for flag in flags:
        own = {root for _w, root, seg in segs
               if seg is not None and _on_segment(flag.anchor, *seg)}
        seen: set = set()
        for w, root, seg in segs:
            if seg is None or root in own or root in seen:
                continue
            if flag.name in named.get(w.uuid, frozenset()):
                continue
            if _overlap_area(w.bbox, flag.bbox) >= gate:
                continue
            if not segment_enters_bbox_interior(*seg, flag.bbox, edge_tol_mm=EDGE_TOL_MM):
                continue
            seen.add(root)
            out.append((flag, w, sorted(named.get(w.uuid, ()))))
    return out


def crossed_nets(pool: ObstaclePool) -> dict[str, list[str]]:
    """``{flag net: sorted nets its flags are drawn across}`` — ``""`` stands for a wire
    nothing names. Flags that cross nothing are absent."""
    out: dict[str, set] = {}
    for flag, _w, names in _crossings(pool, None):
        out.setdefault(flag.name, set()).update(names or [""])
    return {k: sorted(v) for k, v in out.items()}


def plain_label_crossings(pool: ObstaclePool) -> list:
    """``(label, wire, names)`` per (plain net label, foreign wire run) whose centreline
    runs through the label's box, under the pairwise area gate (SR-2505 / SR-2461).

    Not a scorer kind: a plain label's box is its text plus the invisible connection
    pad, so this is not the flag defect above and no lens reports it. It is what the
    refine pass (``power_glyph_refine``) prices so that, of two rotations that cost
    the same area, it takes the one whose text does not run across another net's
    wire — the shape a blind judge reads as the label sitting on that wire
    (tps546c23's PMB_DATA across R4's VIN lead)."""
    return _crossings(pool, None, kinds=(Kind.LABEL,))


def _priced_as_run_through_text(pool: ObstaclePool, crossings: list,
                                cosmetic_area_threshold_mm2: float | None) -> set:
    """``(flag uuid, wire uuid)`` of the crossings ``pair_classify._wire_x_label``
    already prices as ``label_over_foreign_wire`` because the wire runs along the
    flag's text (SR-2210, ink frame) — so the two never report one wire twice."""
    from .boundary_score import (
        DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
        ViolationKind,
        _build_wire_connectivity,
        _infer_wire_nets,
        _overlap_area,
    )
    from .pair_classify import PairContext, _wire_x_label

    if not crossings:
        return set()
    ctx = PairContext(
        cosmetic_area_threshold_mm2=(DEFAULT_COSMETIC_AREA_THRESHOLD_MM2
                                     if cosmetic_area_threshold_mm2 is None
                                     else cosmetic_area_threshold_mm2),
        pool=pool, wire_nets_by_uuid=_infer_wire_nets(pool, _build_wire_connectivity(pool)),
        detect_overlay_short=True, detect_ink_overlaps=True)
    out = set()
    for flag, w, _names in crossings:
        v = _wire_x_label(w, flag, _overlap_area(w.bbox, flag.bbox), ctx)
        if v is not None and v[1] is ViolationKind.LABEL_OVER_FOREIGN_WIRE:
            out.add((flag.uuid, w.uuid))
    return out


def detect_wires_across_flags(pool: ObstaclePool, *,
                              cosmetic_area_threshold_mm2: float | None = None,
                              detect_ink_overlaps: bool = True) -> list:
    """SOFT ``WIRE_ACROSS_LABEL_FLAG`` violations, one per (flag, foreign wire run).

    With ``detect_ink_overlaps`` (the frame ``score_schematic`` passes through), a
    crossing whose wire runs ALONG the flag's text is left to
    ``label_over_foreign_wire`` (SR-2210), which prices it in that frame."""
    from .boundary_score import Tier, Violation, ViolationKind, _overlap_area, _overlap_center

    crossings = _crossings(pool, cosmetic_area_threshold_mm2)
    skip = (_priced_as_run_through_text(pool, crossings, cosmetic_area_threshold_mm2)
            if detect_ink_overlaps else set())
    return [Violation(
        tier=Tier.SOFT,
        kind=ViolationKind.WIRE_ACROSS_LABEL_FLAG,
        items=(flag.uuid, w.uuid),
        overlap_area_mm2=_overlap_area(w.bbox, flag.bbox),
        location=_overlap_center(w.bbox, flag.bbox),
        description=(
            f"{flag.kind.value} '{flag.name}' is drawn across a wire of "
            f"{'/'.join(names) or 'an unnamed net'} (the flag reads as sitting on that net)"),
    ) for flag, w, names in crossings if (flag.uuid, w.uuid) not in skip]
