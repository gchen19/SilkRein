"""The necktie slot's tie channel — keep the power half's pour off the tie track.

The necktie slot (``shape="slot"`` with a ``tie_pad``) severs a ground plane into
a power half and an analog half and joins them with ONE tie track drawn from the
star pad. The track is on the pour's own layer and net, so wherever it runs over
the power half it is already joined to that copper: the halves then meet where the
track leaves the power half (at the slot, beside the power-ground pad), not at the
star pad, and the slot isolates worse than no slot at all (issue #391: 0.239 mOhm
against 0.218 for a solid plane on the single-IC fixture).

:func:`carve_tie_channel` cuts a channel of the track's width plus the pour's
clearance out of the power-half outline along the tie path, so the only copper
the tie shares with the power half is the star pad. Every outline and tie path
here is axis-aligned, so the cut is done exactly on the grid of their edges.

It returns a reason instead of an outline when no channel can isolate the tie:
the track crosses another pad of the net on that layer (a second junction), or
the channel fences pads off from the star pad, or the star pad is not on the
power half. The caller then falls back to the notched slot and reports it.
"""
from __future__ import annotations

from collections import deque
from itertools import pairwise

Pt = tuple[float, float]
Rect = tuple[float, float, float, float]

_EPS = 1e-6


def _seg_rect(a: Pt, b: Pt, half: float) -> Rect:
    return (min(a[0], b[0]) - half, min(a[1], b[1]) - half,
            max(a[0], b[0]) + half, max(a[1], b[1]) + half)


def _in_rect(p: Pt, r: Rect) -> bool:
    return r[0] < p[0] < r[2] and r[1] < p[1] < r[3]


def _overlap(a: Rect, b: Rect) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _in_polygon(p: Pt, poly: list[Pt]) -> bool:
    """Even-odd ray cast; ``p`` is never on an edge here (cell centres)."""
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _axis(values) -> list[float]:
    out: list[float] = []
    for v in sorted(values):
        if not out or v - out[-1] > _EPS:
            out.append(v)
    return out


def _components(cells: set[tuple[int, int]]) -> list[set[tuple[int, int]]]:
    """4-connected components of a cell set."""
    seen: set[tuple[int, int]] = set()
    comps: list[set[tuple[int, int]]] = []
    for c in sorted(cells):
        if c in seen:
            continue
        comp = {c}
        seen.add(c)
        todo = deque([c])
        while todo:
            i, j = todo.popleft()
            for n in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if n in cells and n not in seen:
                    seen.add(n)
                    comp.add(n)
                    todo.append(n)
        comps.append(comp)
    return comps


def _boundary_loops(comp: set[tuple[int, int]], xs: list[float],
                    ys: list[float]) -> list[list[Pt]] | None:
    """The boundary of a cell set as closed vertex loops (collinear vertices
    dropped), or ``None`` at a pinch vertex (two cells touching only at a
    corner), which no simple outline can draw."""
    nxt: dict[tuple[int, int], tuple[int, int]] = {}
    for (i, j) in comp:
        for (a, b, n) in (((i, j), (i + 1, j), (i, j - 1)),
                          ((i + 1, j), (i + 1, j + 1), (i + 1, j)),
                          ((i + 1, j + 1), (i, j + 1), (i, j + 1)),
                          ((i, j + 1), (i, j), (i - 1, j))):
            if n in comp:
                continue
            if a in nxt:
                return None
            nxt[a] = b
    loops: list[list[Pt]] = []
    while nxt:
        start = min(nxt)
        loop = [start]
        cur = nxt.pop(start)
        while cur != start:
            loop.append(cur)
            cur = nxt.pop(cur)
        pts = []
        m = len(loop)
        for k in range(m):
            (pi, pj), (ci, cj), (ni, nj) = loop[k - 1], loop[k], loop[(k + 1) % m]
            if (pi == ci == ni) or (pj == cj == nj):
                continue
            pts.append((xs[ci], ys[cj]))
        loops.append(pts)
    return loops


def _track_collision(segs, half_t: float, clearance_mm: float,
                     same: dict[str, Rect], foreign: dict[str, Rect]) -> str | None:
    """Why the tie track cannot run here: it touches a pad of its own net (a
    second junction) or comes within ``clearance_mm`` of another net's pad."""
    for name, r in sorted(same.items()):
        if any(_overlap(_seg_rect(a, b, half_t), r) for a, b in segs):
            return f"the tie track crosses pad {name} of the same net"
    for name, r in sorted(foreign.items()):
        if any(_overlap(_seg_rect(a, b, half_t + clearance_mm), r) for a, b in segs):
            return f"the tie track runs within clearance of pad {name}"
    return None


def carve_tie_channel(
    outline: list[Pt],
    path: list[Pt],
    *,
    track_width_mm: float,
    clearance_mm: float,
    star_rect: Rect | None,
    pad_rects: dict[str, Rect],
    foreign_rects: dict[str, Rect] | None = None,
    min_copper_mm: float = 0.5,
) -> tuple[list[Pt] | None, str | None]:
    """``outline`` (the power half) minus a channel around the tie ``path``.

    The channel is the track (``track_width_mm`` wide, square-capped) grown by
    ``clearance_mm``; the star pad's own box ``star_rect`` stays copper, so the
    pour and the tie meet there and nowhere else. ``pad_rects`` are the boxes of
    the net's other pads on this layer, by ``"ref.pad"``: the track may not
    touch one (it would be a second junction). ``foreign_rects`` are other
    nets' pads, which the track must clear by ``clearance_mm``.

    Returns ``(outline, None)`` on success; ``(None, reason)`` when no channel
    isolates the tie. A strip of plane narrower than ``min_copper_mm`` left
    between the channel and the plane's edge is cut away with it (it would only
    fill as a sliver), and copper the channel cuts off from every pad is dropped
    from the outline."""
    if star_rect is None:
        return None, "the tie pad's copper could not be resolved"
    if not _in_polygon(((star_rect[0] + star_rect[2]) / 2.0,
                        (star_rect[1] + star_rect[3]) / 2.0), outline):
        return None, "the tie pad is not on the power half of the slot"
    half_t = track_width_mm / 2.0
    segs = [(a, b) for a, b in pairwise(path)
            if abs(a[0] - b[0]) > _EPS or abs(a[1] - b[1]) > _EPS]
    why = _track_collision(segs, half_t, clearance_mm, pad_rects, foreign_rects or {})
    if why is not None:
        return None, why
    ox0, oy0 = min(p[0] for p in outline), min(p[1] for p in outline)
    ox1, oy1 = max(p[0] for p in outline), max(p[1] for p in outline)
    chan = []
    for a, b in segs:
        x0, y0, x1, y1 = _seg_rect(a, b, half_t + clearance_mm)
        chan.append((ox0 - 1.0 if x0 - ox0 < min_copper_mm else x0,
                     oy0 - 1.0 if y0 - oy0 < min_copper_mm else y0,
                     ox1 + 1.0 if ox1 - x1 < min_copper_mm else x1,
                     oy1 + 1.0 if oy1 - y1 < min_copper_mm else y1))
    xs = _axis([p[0] for p in outline] + [star_rect[0], star_rect[2]]
               + [v for r in chan for v in (r[0], r[2]) if ox0 < v < ox1])
    ys = _axis([p[1] for p in outline] + [star_rect[1], star_rect[3]]
               + [v for r in chan for v in (r[1], r[3]) if oy0 < v < oy1])
    cells: set[tuple[int, int]] = set()
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            c = ((xs[i] + xs[i + 1]) / 2.0, (ys[j] + ys[j + 1]) / 2.0)
            if not _in_polygon(c, outline):
                continue
            if _in_rect(c, star_rect) or not any(_in_rect(c, r) for r in chan):
                cells.add((i, j))

    def holds(comp, p: Pt) -> bool:
        return any(xs[i] <= p[0] <= xs[i + 1] and ys[j] <= p[1] <= ys[j + 1]
                   for (i, j) in comp)

    star_c = ((star_rect[0] + star_rect[2]) / 2.0, (star_rect[1] + star_rect[3]) / 2.0)
    centres = [star_c] + [((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0)
                          for _n, r in sorted(pad_rects.items())]
    kept = [c for c in _components(cells) if any(holds(c, p) for p in centres)]
    if len(kept) != 1:
        return None, "the tie channel would cut pads of the power half off the tie pad"
    loops = _boundary_loops(kept[0], xs, ys)
    if loops is None or len(loops) != 1:
        return None, "the tie channel leaves a power half no single outline can draw"
    return loops[0], None


def pad_boxes_on_layer(circuit, layer: str) -> dict[str, tuple[str | None, Rect]]:
    """``"ref.pad"`` → ``(net, world copper box)`` of every pad with copper on
    ``layer`` (``net`` is ``None`` for an unconnected pad): a through-hole
    footprint's pads are on every layer, an SMD pad only on its part's side."""
    from silkroute.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG

    from .emit_geom import _effective_pose
    from .footprint_geom import _is_through_hole, pad_rect_world, pad_world_positions
    net_of = {(ref, str(pad)): n.name for n in circuit.nets for (ref, pad) in n.nodes}
    out: dict[str, tuple[str | None, Rect]] = {}
    for part in circuit.parts:
        if part.footprint not in FOOTPRINT_CATALOG:
            continue
        if not (_is_through_hole(FOOTPRINT_CATALOG[part.footprint])
                or getattr(part, "layer", "F.Cu") == layer):
            continue
        bx, by, brot = _effective_pose(part)
        for num, p in pad_world_positions(part, at=(bx, by), rot_deg=brot).items():
            box = pad_rect_world(part, num, p, brot)
            if box is not None:
                out[f"{part.ref}.{num}"] = (net_of.get((part.ref, str(num))), box)
    return out


def _swap(p: Pt, transpose: bool) -> Pt:
    return (p[1], p[0]) if transpose else p


def tie_path_candidates(
    tie_a: Pt, cut, main_rect: Rect, iso_rect: Rect, slot_w: float,
    obstacles: list[Rect], grow: float,
) -> list[list[Pt]]:
    """Tie paths from the star pad ``tie_a`` to the analog half, the historical
    one first. Every path has one shape, written in a frame whose ``u`` axis is
    the one the tie's long leg runs along — ``[a, (c, a_v), (c, r), (end, r)]``:
    a jog along the star's row to column ``c``, a run down ``c`` to the
    pad-free strip ``r`` inside a plane edge, and the crossing into the analog
    half. The alternatives move ``c`` just clear of each pad in ``obstacles``
    (by ``grow``) and try the opposite plane edge, so a tie the historical
    column would drag over a pad can go round it."""
    if isinstance(cut, tuple):
        edge = cut[1]
        transpose = edge in ("E", "W")      # the run is along x for N/S bays
    else:
        edge = None
        transpose = cut == "y"
    a = _swap(tie_a, transpose)
    m0, m1 = _swap(main_rect[:2], transpose), _swap(main_rect[2:], transpose)
    i0, i1 = _swap(iso_rect[:2], transpose), _swap(iso_rect[2:], transpose)
    if edge is not None:
        # Bay: run inside the anchor edge, cross the bay's side cut at its middle.
        runs = [m1[1] - 0.5 if edge in ("S", "E") else m0[1] + 0.5]
        end = (i0[0] + i1[0]) / 2.0
        right = (i1[0] + slot_w + 0.05, m1[0] - 0.5)
        left = (m0[0] + 0.5, i0[0] - slot_w - 0.05)
        sides = [right, left] if a[0] >= end else [left, right]
        legacy_c = max(a[0], right[0]) if a[0] >= end else min(a[0], left[1])
    else:
        # Straight cut: run inside a plane edge, cross the cut into the iso half.
        runs = [m1[1] - 0.5, m0[1] + 0.5]
        end = i0[0] + 0.05 if i0[0] > m1[0] else i1[0] - 0.05
        sides = [(m0[0] + 0.5, m1[0] - 0.5)]
        legacy_c = a[0]
    cols = [legacy_c]
    for ob in obstacles:
        o0, o1 = _swap(ob[:2], transpose), _swap(ob[2:], transpose)
        cols += [o0[0] - grow - 0.05, o1[0] + grow + 0.05]
    for lo, hi in sides:
        cols += [lo, hi]
    cols = [c for c in cols if any(lo - _EPS <= c <= hi + _EPS for lo, hi in sides)]
    seen: list[float] = []
    for c in [legacy_c, *sorted(cols, key=lambda c: abs(c - legacy_c))]:
        if all(abs(c - s) > _EPS for s in seen):
            seen.append(c)
    out: list[list[Pt]] = []
    for r in runs:
        for c in seen:
            uv = [a, (c, a[1]), (c, r), (end, r)]
            out.append([_swap(p, transpose) for p in uv])
    return out
