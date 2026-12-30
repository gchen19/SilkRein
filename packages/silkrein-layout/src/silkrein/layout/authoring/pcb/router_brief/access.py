"""How each pad of a dense part can be left: the escape set of a router brief (#1054).

A small raster round each part (:mod:`.window`), at the rules of each net. A track centre is
legal where every foreign pad and hole is further than the track's half width plus the clearance
KiCad asks for between the two, inside the board and outside each rule area that bars tracks; a
via centre where its copper and its hole are. From each pad the legal track cells are flooded:

* ``surface``: a track of the class width gets out of the part's surroundings;
* ``via``: it does not, but reaches a place for a class via beside the lands of its net;
* ``via_in_pad``: it reaches one, but only where the hole is in such a land or cuts into it;
* ``narrow``: neither, but a track or via at the board's own minimum does;
* ``walled``: nothing does.

A pad with no way out over the surface is looked at again on a finer raster. Each pad is judged
alone, with no other track laid, so this is the most a router can hope for.
"""
from __future__ import annotations

import itertools
from collections import Counter

import numpy as np

from ..board_craft import array_geometry
from ..placement_board import BoardPad, BoardPart
from .copper import TOUCH_MM, copper_gap
from .view import View
from .window import FINER, Item, Window

#: A part is dense when it has this many pads with a pitch no larger than this.
MIN_PADS, PITCH_MM = 6, 1.0
EXITS = ("surface", "via", "via_in_pad", "narrow", "walled")


def _r(v: float) -> float:
    return round(float(v), 3)


def _flood(free: np.ndarray, start: list, rim: bool = True) -> tuple[bool, np.ndarray]:
    """``(reaches the rim, the cells reached)`` from ``start`` over ``free``. With ``rim`` it
    ends there, and goes for the side nearest to the start first."""
    rows, cols = free.shape
    seen = np.zeros(free.shape, bool)
    todo = [c for c in start if free[c]]
    for c in todo:
        seen[c] = True
    i, j = todo[0] if todo else (0, 0)
    # the last step put on the stack is the first one taken
    steps = [s for _, s in sorted(((rows - 1 - i, (1, 0)), (i, (-1, 0)), (cols - 1 - j, (0, 1)),
                                   (j, (0, -1))), reverse=True)]
    while todo:
        i, j = todo.pop()
        if rim and (i in (0, rows - 1) or j in (0, cols - 1)):
            return True, seen
        for di, dj in steps:
            a, b = i + di, j + dj
            if 0 <= a < rows and 0 <= b < cols and free[a, b] and not seen[a, b]:
                seen[a, b] = True
                todo.append((a, b))
    return False, seen


def _ways(w: Window, pad: BoardPad, size: dict) -> tuple[np.ndarray, np.ndarray]:
    """``(track, via)``: the cells where the centre of each is legal for the net of ``pad``."""
    v, side, minima = w.v, pad.layers[0], w.v.project["rules"]
    clear, to_hole = size["clearance"], minima["min_hole_clearance"]
    half = size["track_width"] / 2
    edge = minima["min_copper_edge_clearance"]
    free = ((w.foreign(side, pad.net, clear) >= half + clear - 1e-6)
            & (w.holes(pad.net, to_hole) >= half + to_hole - 1e-6)
            & w.edge(half + edge) & ~w.barred("tracks", side, half))
    ring, drill = size["via_diameter"] / 2, size["via_drill"] / 2
    site = ((w.foreign("*", pad.net, clear) >= ring + clear - 1e-6)
            & (w.foreign("*", pad.net) >= drill + to_hole - 1e-6)
            & (w.holes(pad.net, to_hole) >= ring + to_hole - 1e-6)
            & (w.holes() >= drill + v.floors["via_hole_to_hole"] - 1e-6)
            & w.edge(ring + edge) & ~w.barred("vias", "*", ring))
    return free, site


def _exit(w: Window, pad: BoardPad, size: dict, near: float = 0.0) -> str | None:
    """How ``pad`` is left with copper of ``size``; ``None`` when it is not. With ``near`` the
    cells that close to the pad are looked at on the fine raster first."""
    free, site = _ways(w, pad, size)
    own = w.on(pad)
    looks = []
    if near:
        fine, i0, j0 = w.fine(Item.at(None, w.v.copper(pad), w.deg).box, near)
        way, spot = _ways(fine, pad, size)
        start = fine.on(pad)
        seen = _flood(way, start, rim=False)[1]
        looks.append((fine, start, seen, spot))
        rims = ((0, fine.ys[0] == w.ys[0]), (-1, fine.ys[-1] == w.ys[-1]))
        sides = ((0, fine.xs[0] == w.xs[0]), (-1, fine.xs[-1] == w.xs[-1]))
        if any(at and seen[k].any() for k, at in rims) \
                or any(at and seen[:, k].any() for k, at in sides):
            return "surface"
        own = own + [(int(a) + i0, int(b) + j0) for a, b in
                     zip(*np.nonzero(seen[::FINER, ::FINER]), strict=True)]
    out, seen = _flood(free, own)
    if out:
        return "surface"
    looks.append((w, w.on(pad), seen, site))
    best = None
    for raster, start, reached, spot in looks:
        at = spot & reached
        for c in start:                             # a via in the pad needs no track to it
            at[c] = spot[c]
        if at.any():
            best = "via_in_pad"
            # a hole that cuts into a land of the net lets the solder out as one inside it does
            if (at & (raster.lands(pad.layers[0], pad.net) >= size["via_drill"] / 2 - 1e-6)).any():
                return "via"
    return best


def _least(v: View) -> dict:
    m = v.minima
    drill = max(m["min_through_hole_diameter"], 0.1)
    return {"track_width": m["min_track_width"], "clearance": m["min_clearance"],
            "via_drill": drill, "via_diameter": max(m["min_via_diameter"],
                                                    drill + 2 * m["min_via_annular_width"])}


def _apart(v: View, part: BoardPart):
    """``(distance, gap)`` of the pads of ``part``, two by two, the nearest first. Lands that are
    one piece of copper, as a pad drawn in several, are no two pads."""
    pads = [p for p in part.pads if p.layers and not v.is_bare_hole(p)]
    at = np.array([p.at for p in pads]).reshape(-1, 2)
    i, j = np.triu_indices(len(pads), 1)
    dist = np.hypot(*(at[i] - at[j]).T)
    for k in np.argsort(dist, kind="stable"):
        a, b = pads[i[k]], pads[j[k]]
        if v.piece_of.get(id(a), id(a)) != v.piece_of.get(id(b), id(b)) \
                and (gap := copper_gap(v.copper(a), v.copper(b))) > TOUCH_MM:
            yield float(dist[k]), gap


def pitch_of(v: View, part: BoardPart) -> float:
    """The smallest distance between two pads of ``part``, centre to centre; 0 for less than two."""
    return next(_apart(v, part), (0.0, 0.0))[0]


def _between(v: View, part: BoardPart, pitch: float) -> float:
    """The smallest gap between two pads one pitch apart."""
    near = itertools.takewhile(lambda t: t[0] < pitch * 1.05, _apart(v, part))
    return min((gap for _, gap in near), default=0.0)


def _best(w: Window, lands: list[BoardPad], size: dict, pitch: float) -> str | None:
    """The best way out of any of ``lands``, looked at closely where it is not the surface."""
    ways = [_exit(w, p, size) for p in lands]
    if "surface" not in ways:
        ways = [_exit(w, p, size, pitch + 0.6) for p in lands]
    return min((x for x in ways if x), key=EXITS.index, default=None)


def pad_exits(v: View, part: BoardPart, pitch: float) -> list[tuple[BoardPad, str]]:
    """How each netted surface pad of ``part`` is left. Lands that touch share the best way
    out of any of them, and a land with a hole of its net in it needs none."""
    w, least, out = Window.around(v, part, pitch), _least(v), []
    mine = {id(p) for p in part.pads}
    for net in sorted({p.net for p in part.pads if p.net in v.nets}):
        for piece in v.pieces[net]:
            lands = [p for p in piece if id(p) in mine]
            if not lands or any(p.through for p in piece):
                continue
            size = v.of(net)
            low = {k: min(size[k], least[k]) for k in least} | {"clearance": size["clearance"]}
            best = _best(w, lands, size, pitch)
            if best is None:
                best = "narrow" if _best(w, lands, low, pitch) else "walled"
            out += [(p, best) for p in lands]
    return out


def tracks_that_fit(room: float, width: float, clear: float) -> int:
    """Tracks side by side in ``room``, their clearance to what bounds it already taken off."""
    return max(0, int((room + clear + 1e-6) // max(width + clear, 1e-3)))


def dense_parts(v: View) -> list[tuple[BoardPart, float, bool]]:
    out = []
    for part in v.parts:
        if sum(1 for p in part.pads if p.net in v.nets and not p.through) < MIN_PADS:
            continue
        pitch = pitch_of(v, part)
        if 0 < pitch <= PITCH_MM:
            out.append((part, pitch, array_geometry(part.pads)[2]))
    return sorted(out, key=lambda t: (-len(t[0].pads), t[0].ref))


def escape_set(v: View) -> dict:
    """Which pads need what kind of way out, part by part."""
    rows, totals = [], Counter()
    for part, pitch, grid in dense_parts(v):
        nets = [p.net for p in part.pads if p.net in v.nets]
        kind = Counter((v.of(n)["track_width"], v.of(n)["clearance"]) for n in nets)
        width, clear = kind.most_common(1)[0][0]
        gap = _between(v, part, pitch)
        exits = pad_exits(v, part, pitch)
        count = Counter(way for _, way in exits)
        totals.update(count)
        rows.append({
            "part": part.ref, "footprint": part.footprint, "pads": len(part.pads),
            "area_array": grid, "pitch": _r(pitch), "gap_between_pads": _r(gap),
            "tracks_between_two_pads": tracks_that_fit(gap - 2 * clear, width, clear),
            "at_width_and_clearance": [_r(width), _r(clear)],
            "exits": dict(sorted(count.items())),
            "pads_by_exit": {k: sorted({p.num for p, way in exits if way == k})
                             for k in ("via", "via_in_pad", "narrow", "walled") if count[k]}})
    wide = sum(v.mask_margin(p) > (p.own_clearance_mm or v.of(p.net)["clearance"])
               for part, *_ in dense_parts(v) for p in part.pads if p.net in v.nets)
    return {"solder_mask": f"not judged here: {wide} of these pads have a mask opening wider than "
                           "their clearance, and foreign copper has to stay out of it",
            "dense_means": f"{MIN_PADS} or more netted surface pads, pitch up to {PITCH_MM} mm",
            "parts": rows, "exits": dict(sorted(totals.items())),
            "exit_kinds": {"surface": "a class-width track gets clear of the part on its own layer",
                           "via": "only through a via beside the pad, or beside another pad of its "
                                  "net on this part",
                           "via_in_pad": "only through a via whose hole is in a land of the net, "
                                         "or cuts into one (fill and cap it)",
                           "narrow": "only with copper below the class size, above the minimum",
                           "walled": "no legal way out at all"}}
