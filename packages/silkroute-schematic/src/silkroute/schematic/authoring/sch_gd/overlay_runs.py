"""SR-3657: count a wire-over-glyph overlay short once per conductor RUN.

The selector's two overlay-short counts — slot [5] of a candidate
(``scoring._serialized_visual``) and the orient lever's metric
(``scoring._orient_override_metrics``) — gate the monotone guard in
``selection._pick_best_lever_run`` (a candidate may not draw more overlay
shorts than the ``{}`` baseline), the fold's ``_override_holds`` and orient's
"overlay strictly down" improvement. The scorer reports
``WIRE_OVER_POWER_GLYPH`` once per (glyph, wire SEGMENT) pair, and a KiCad
``(wire …)`` is a single straight segment, so one wire that turns a corner
inside a glyph's box is two violations for one short.

That is what moved ``indicator_not_anchored`` once SR-3649 repaired the
detached PWR_FLAG of the ``{}`` and ``{connection_aware_orient}`` builds (2 ->
1 each): ``{decap_anchor}``'s "2" is the EN wire bending at (137.16, 111.76)
inside the GND PWR_FLAG's box — two segments, one wire, one glyph. The base
guard refused it against the repaired baseline, and from it the fold took
orient as an overlay "reduction". Counted as one, both compare like with like.

Only ``WIRE_OVER_POWER_GLYPH`` is merged, and only between segments that share
an endpoint INSIDE the same glyph's box (the scorer's ``_power_glyph_box``).
Two separate wires across one glyph — including two collinear wires that meet
somewhere else (max38641's GND glyph) — or one wire across two glyphs, still
count separately. Every other overlay kind counts one
per violation, as before.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path

from silkroute.core import sexpr
from silkroute.core.sexpr import tag_of

from ..sch.boundary_score_model import ViolationKind

_Pt = tuple[int, int]


def _key(x: float, y: float) -> _Pt:
    """Endpoint key at 0.01 mm — absorbs the emitter's float-print noise."""
    return (round(x * 100), round(y * 100))


def wire_endpoints(tree: list) -> dict[str, tuple[_Pt, ...]]:
    """``wire uuid -> its endpoint keys`` for every top-level ``(wire …)``."""
    out: dict[str, tuple[_Pt, ...]] = {}
    for node in tree[1:] if tree else ():
        if not (isinstance(node, list) and tag_of(node) == "wire"):
            continue
        pts: list[_Pt] = []
        uuid = None
        for child in node[1:]:
            if not isinstance(child, list):
                continue
            if tag_of(child) == "pts":
                pts.extend(_key(float(p[1]), float(p[2])) for p in child[1:]
                           if isinstance(p, list) and tag_of(p) == "xy"
                           and len(p) >= 3)
            elif tag_of(child) == "uuid" and len(child) >= 2:
                uuid = str(child[1])
        if uuid is not None and pts:
            out[uuid] = tuple(pts)
    return out


def _glyph_and_wire(items, wires) -> tuple[str, str] | None:
    """``(glyph uuid, wire uuid)`` of a wire-over-glyph violation, else None.

    The pool names a wire segment ``<wire uuid>/<segment index>``."""
    glyph = wire = None
    for it in items:
        base = str(it).rsplit("/", 1)[0]
        if base in wires and wire is None:
            wire = base
        else:
            glyph = str(it)
    if glyph is None or wire is None:
        return None
    return glyph, wire


def _runs(glyph: str, wire_ids: list[str], wires: dict[str, tuple[_Pt, ...]],
          inside: Callable[[str, _Pt], bool]) -> int:
    """Connected components of ``wire_ids`` under endpoints they share INSIDE
    ``glyph`` — a bend drawn in the glyph. Two wires that only meet away from it
    (two conductors laid over the glyph, joined somewhere else) stay two."""
    parent = {w: w for w in wire_ids}

    def find(w: str) -> str:
        while parent[w] != w:
            parent[w] = parent[parent[w]]
            w = parent[w]
        return w

    owner: dict[_Pt, str] = {}
    for w in wire_ids:
        for p in wires[w]:
            if p in owner:
                if find(w) != find(owner[p]) and inside(glyph, p):
                    parent[find(w)] = find(owner[p])
            else:
                owner[p] = w
    return len({find(w) for w in wire_ids})


def overlay_count_by_run(violations: Iterable, overlay_kinds,
                         wires: dict[str, tuple[_Pt, ...]],
                         inside: Callable[[str, _Pt], bool]) -> int:
    """Overlay-short count with each glyph's wire-over-glyph hits merged per run.

    ``inside(glyph uuid, endpoint key)`` says whether a shared endpoint lies in
    that glyph's box; only such a joint merges two segments."""
    n = 0
    per_glyph: dict[str, list[str]] = {}
    for v in violations:
        if v.kind not in overlay_kinds:
            continue
        gw = (_glyph_and_wire(v.items, wires)
              if v.kind == ViolationKind.WIRE_OVER_POWER_GLYPH else None)
        if gw is None:
            n += 1
            continue
        hits = per_glyph.setdefault(gw[0], [])
        if gw[1] not in hits:
            hits.append(gw[1])
    return n + sum(_runs(g, ws, wires, inside) for g, ws in per_glyph.items())


def _glyph_inside(tree: list) -> Callable[[str, _Pt], bool]:
    """``inside`` over the scorer's own glyph box (``_power_glyph_box``), with
    the pool built from ``tree`` on first use — most sheets never ask."""
    from ..sch.boundary_score_geometry import _power_glyph_box
    from ..sch.obstacle_pool_parser_build import build_pool_from_sch
    pool: list = []

    def inside(glyph: str, p: _Pt) -> bool:
        if not pool:
            pool.append(build_pool_from_sch(tree=tree))
        ob = pool[0].get(glyph)
        if ob is None:
            return False
        x0, y0, x1, y1 = _power_glyph_box(ob)
        x, y = p[0] / 100.0, p[1] / 100.0
        tol = 0.01
        return x0 - tol <= x <= x1 + tol and y0 - tol <= y <= y1 + tol

    return inside


def overlay_count_by_run_from_file(score, path: Path | str, kinds=None,
                                   violations=None) -> int:
    """``overlay_count_by_run`` for a scored ``.kicad_sch`` on disk.

    Defaults to the visual-short family (``visual_short_counts``' overlay half);
    the orient metric passes its own ``kinds`` and ``violations`` (LETHAL only)."""
    from ..sch.boundary_score_api import OVERLAY_SHORT_KINDS, visual_short_violations
    if violations is None:
        violations = visual_short_violations(score)
    tree = sexpr.load(path)
    return overlay_count_by_run(violations, OVERLAY_SHORT_KINDS if kinds is None else kinds,
                                wire_endpoints(tree), _glyph_inside(tree))
