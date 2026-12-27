"""Where a GND stitch via does work (SR-1902) — the ``"targeted"`` stitch style.

:func:`stitching._generate_stitch_vias` used to know one layout: a uniform grid.
A grid spends most of its drill hits under empty board and none where the return
current actually changes layer. This module picks the points instead, in
priority order:

1. **pad** — one via beside each capacitor's ground pad (the bound recipes'
   ``gnd_stitch`` companions first: the switching hot loop's caps) and beside
   each IC ground pad. The via annulus overlaps the pad edge by
   :data:`_PAD_OVERLAP_MM` so the pad is tied to the planes by copper, while the
   drill stays outside the pad (no solder wicking down an in-pad barrel). An
   exposed pad large enough to hold the whole via takes it at its centre — the
   under-IC return (the same spot ``return_vias`` / the thermal via field use).
2. **perimeter** — along the pour perimeter at the stitch pitch.
3. **fill** — a sparse grid (twice the pitch) for whatever is still more than a
   pitch from every via already chosen.

Every point still has to pass SR-1796's rule (inside the net's pour on two copper
layers — the caller's ``joins``) and is checked against real pad copper, not
courtyards alone: a pad via sits inside its own part's courtyard by design, so
the grid's "outside every courtyard" proxy cannot vet it.

``return_vias`` (:func:`recipes.generate_return_vias`) is the *other* realisation
of a recipe's ``gnd_stitch``: a via at the pad centre, stamped after emit, that
ties the pad to a single pour. It is not duplicated here — this style lays
nothing a single-pour board could not join, and the pitch rule both use is the
one helper (:func:`recipes.hot_loop_thermal.thermal_via_pitch_mm`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

#: The styles :func:`stitching._generate_stitch_vias` accepts.
STITCH_STYLES = ("grid", "targeted")

#: How far a pad via's annulus reaches into its pad (mm). With the standard
#: 0.6 / 0.3 via that leaves the drill 0.1 mm outside the pad copper.
_PAD_OVERLAP_MM = 0.05
#: Fallback stand-offs (mm, pad edge → via edge) tried when the touching
#: position is blocked. The via is then *near* the pad, not on it — still inside
#: the 1.5 mm radius the strategic-completeness grader counts as that cap's
#: return via — and the router makes the last hop.
_PAD_STANDOFFS_MM = (0.4, 0.8)
#: An exposed pad takes the via at its centre when it clears the annulus by this
#: much on every side.
_IN_PAD_MARGIN_MM = 0.25

_CATEGORIES = ("recipe_cap_pad", "cap_pad", "ic_pad", "perimeter", "fill")


@dataclass
class _Board:
    """The placed copper a pad via has to respect, in world mm."""
    #: ``(ref, pad, net, (x0, y0, x1, y1))`` for every placed pad.
    pads: list = field(default_factory=list)
    #: ``ref -> (x0, y0, x1, y1)`` courtyard.
    courtyards: dict = field(default_factory=dict)
    #: ``ref -> (cx, cy)`` footprint origin.
    origins: dict = field(default_factory=dict)
    #: ``ref -> pad count`` and the refs with a drilled pad.
    pad_count: dict = field(default_factory=dict)
    drilled_pads: set = field(default_factory=set)


def _board(circuit) -> _Board:
    from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG

    from .emit_geom import _effective_pose
    from .footprint_geom import (
        courtyard_rect_world,
        pad_rect_world,
        pad_world_positions,
    )
    pad_net = {(r, str(p)): n.name for n in circuit.nets for r, p in n.nodes}
    b = _Board()
    for part in circuit.parts:
        bx, by, brot = _effective_pose(part)
        cat = FOOTPRINT_CATALOG.get(part.footprint) or {}
        b.origins[part.ref] = (bx, by)
        b.courtyards[part.ref] = courtyard_rect_world(part, at=(bx, by), rot_deg=brot)
        centres = pad_world_positions(part, at=(bx, by), rot_deg=brot)
        b.pad_count[part.ref] = len(centres)
        meta = cat.get("pad_meta") or {}
        for num, centre in centres.items():
            rect = pad_rect_world(part, num, centre, brot)
            if rect is None:
                continue
            b.pads.append((part.ref, str(num), pad_net.get((part.ref, str(num))), rect))
            if (meta.get(num) or {}).get("drill_mm"):
                b.drilled_pads.add((part.ref, str(num)))
    return b


def _rect_dist(px: float, py: float, r) -> float:
    """Distance from a point to an ``(x0, y0, x1, y1)`` rect (0 inside)."""
    return math.hypot(max(r[0] - px, 0.0, px - r[2]), max(r[1] - py, 0.0, py - r[3]))


def _targets(circuit, board: _Board, net: str, priority_refs) -> list:
    """``(category, ref, pad, rect)`` for every pad a via should sit beside, in
    the order they are served: ``priority_refs`` (the bound recipes' ``gnd_stitch``
    companions — the hot-loop and bypass caps the datasheet wants tied down),
    the other capacitors, then the IC ground pads. Drilled pads are skipped — a through-hole pin
    already joins every layer."""
    hot = list(dict.fromkeys(priority_refs or ()))
    rank = {r: i for i, r in enumerate(hot)}
    out: list = []
    for ref, pad, pnet, rect in board.pads:
        if pnet != net or (ref, pad) in board.drilled_pads:
            continue
        two_pin = board.pad_count.get(ref, 0) == 2
        if ref in rank:
            out.append((0, rank[ref], "recipe_cap_pad", ref, pad, rect))
        elif two_pin and ref.upper().startswith("C"):
            out.append((1, 0, "cap_pad", ref, pad, rect))
        elif not two_pin and board.pad_count.get(ref, 0) >= 3:
            out.append((2, 0, "ic_pad", ref, pad, rect))
    out.sort(key=lambda t: (t[0], t[1], t[3], t[4]))
    return [t[2:] for t in out]


def _pad_candidates(rect, origin, via_r: float, *, in_pad: bool) -> list:
    """Via centres for one pad, best first: the pad centre when ``in_pad`` and
    the pad can hold the whole via (an IC's exposed pad), then touching the pad
    edge on the side away from the part's centre, its two flanks and the outward
    diagonals, then the same directions stood off from the pad."""
    cx, cy = (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0
    hx, hy = (rect[2] - rect[0]) / 2.0, (rect[3] - rect[1]) / 2.0
    out: list = []
    if in_pad and min(hx, hy) >= via_r + _IN_PAD_MARGIN_MM:
        out.append((cx, cy))
    dx, dy = cx - origin[0], cy - origin[1]
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return out                        # a centred pad too small to hold a via
    # Snap "outward" to the dominant axis so the via sits square to the pad.
    u = ((math.copysign(1.0, dx), 0.0) if abs(dx) >= abs(dy)
         else (0.0, math.copysign(1.0, dy)))
    v = (-u[1], u[0])
    s = math.sqrt(0.5)
    dirs = [u, v, (-v[0], -v[1]), ((u[0] + v[0]) * s, (u[1] + v[1]) * s),
            ((u[0] - v[0]) * s, (u[1] - v[1]) * s)]
    for gap in (-_PAD_OVERLAP_MM, *_PAD_STANDOFFS_MM):
        for ddx, ddy in dirs:
            # distance from the pad centre to its edge along (ddx, ddy)
            t = min(hx / abs(ddx) if abs(ddx) > 1e-9 else math.inf,
                    hy / abs(ddy) if abs(ddy) > 1e-9 else math.inf)
            d = t + via_r + gap
            out.append((cx + ddx * d, cy + ddy * d))
    return out


def targeted_stitch_points(
    circuit,
    net: str,
    *,
    rect: tuple[float, float, float, float],
    pitch_mm: float,
    via_size_mm: float,
    pad_clearance_mm: float,
    via_pitch_mm: float,
    grid_clear,
    barred,
    joins,
    priority_refs=None,
    has_room=lambda _x, _y, **_where: True,
) -> tuple[list[tuple[float, float]], dict]:
    """The stitch points for ``net`` and what was decided.

    ``rect`` is the edge-inset rectangle a via centre must stay in.
    ``grid_clear(x, y)`` is the uniform grid's own test (outside every inflated
    courtyard, drill and via keep-out) and vets the perimeter and fill points;
    ``barred(x, y)`` is the part of it a pad via must also respect (drills and
    via keep-outs — not courtyards); ``joins(x, y)`` is SR-1796's two-pour rule.
    ``via_pitch_mm`` is the closest two vias may sit. ``has_room(x, y, **where)``
    (#904) says whether the via keeps its distance from every pad's hole; it is asked
    last, of a point the board would otherwise take.

    Returns ``(points, report)``; ``report`` carries ``by_category``,
    ``candidates`` (geometrically clear points considered), ``pad_targets`` and
    ``pad_targets_unplaced`` (``"REF.PAD"`` for each pad no clear spot was found
    beside).
    """
    board = _board(circuit)
    via_r = via_size_mm / 2.0
    x0, y0, x1, y1 = rect
    chosen: list[tuple[float, float]] = []
    by_cat = dict.fromkeys(_CATEGORIES, 0)
    candidates = 0

    def _spaced(px: float, py: float, d: float) -> bool:
        return all((px - qx) ** 2 + (py - qy) ** 2 >= d * d - 1e-9 for qx, qy in chosen)

    def _pad_clear(px: float, py: float, ref: str, pad: str) -> bool:
        if not (x0 <= px <= x1 and y0 <= py <= y1) or barred(px, py):
            return False
        for oref, crt in board.courtyards.items():
            if oref != ref and _rect_dist(px, py, crt) < via_r:
                return False                       # under another part
        for oref, opad, _onet, orect in board.pads:
            if (oref, opad) != (ref, pad) and \
                    _rect_dist(px, py, orect) < via_r + pad_clearance_mm:
                return False                       # any other pad's copper
        return _spaced(px, py, via_pitch_mm)

    # 1. pad vias.
    targets = _targets(circuit, board, net, priority_refs)
    unplaced: list[str] = []
    for cat, ref, pad, prect in targets:
        clear = [(px, py) for px, py in
                 _pad_candidates(prect, board.origins[ref], via_r,
                                 in_pad=cat == "ic_pad")
                 if _pad_clear(px, py, ref, pad)]
        joining = [p for p in clear if joins(*p)]
        pick = next((p for p in joining if has_room(*p, pad=f"{ref}.{pad}")), None)
        candidates += bool(clear) and (pick is not None or not joining)
        if pick is None:
            unplaced.append(f"{ref}.{pad}")
            continue
        chosen.append(pick)
        by_cat[cat] += 1

    # 2. the pour perimeter, at the stitch pitch.
    def _edge(ax: float, ay: float, bx: float, by: float) -> list:
        n = max(1, round(math.hypot(bx - ax, by - ay) / pitch_mm))
        return [(ax + (bx - ax) * i / n, ay + (by - ay) * i / n) for i in range(n)]

    ring = (_edge(x0, y0, x1, y0) + _edge(x1, y0, x1, y1)
            + _edge(x1, y1, x0, y1) + _edge(x0, y1, x0, y0))
    for px, py in ring:
        if not grid_clear(px, py) or not _spaced(px, py, pitch_mm / 2.0):
            continue
        joining = joins(px, py)
        if joining and not has_room(px, py):
            continue
        candidates += 1
        if joining:
            chosen.append((px, py))
            by_cat["perimeter"] += 1

    # 3. a sparse fill grid for what is still far from every via.
    step = 2.0 * pitch_mm
    nx = max(1, int((x1 - x0) / step) + 1)
    ny = max(1, int((y1 - y0) / step) + 1)
    ox = x0 + ((x1 - x0) - (nx - 1) * step) / 2.0
    oy = y0 + ((y1 - y0) - (ny - 1) * step) / 2.0
    for i in range(nx):
        for j in range(ny):
            px, py = ox + i * step, oy + j * step
            if not grid_clear(px, py) or not _spaced(px, py, pitch_mm):
                continue
            joining = joins(px, py)
            if joining and not has_room(px, py):
                continue
            candidates += 1
            if joining:
                chosen.append((px, py))
                by_cat["fill"] += 1

    return chosen, {"by_category": by_cat, "candidates": candidates,
                    "pad_targets": len(targets), "pad_targets_unplaced": unplaced}
