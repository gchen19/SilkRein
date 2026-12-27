"""Splits in a reference plane that no track explains (#862).

``find_reference_plane_crossings`` found the slot a foreign TRACK cuts. A gap
between two pours, a plane that is another net on one half and an island of
another net inside the plane cut the return path the same way, and it called
them all clean. This module takes the exact gaps of :mod:`.plane_cover` and says
which are such a split, and which are only the clearance hole of a pad or a via.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from itertools import pairwise

from silkrein.core.analysis.pdn_parse import copper_layers_on

from .plane_cover import GAP_FLOOR_MM, Gap, Poly, PourCopper, at, layers_beside, union

#: The filler keeps no neck of copper under its minimum width, so the hole round
#: a pad may run on past the pad's clearance: half of KiCad's default 0.25 mm,
#: and a little for the fill's own arcs.
_NECK_MM = 0.15


def _disc(a, b, c, r: float) -> tuple[float, float] | None:
    """The part of ``a -> b``, in 0..1, within ``r`` of point ``c``."""
    ux, uy = b[0] - a[0], b[1] - a[1]
    n2 = ux * ux + uy * uy
    mid = ((c[0] - a[0]) * ux + (c[1] - a[1]) * uy) / n2
    off2 = (a[0] + mid * ux - c[0]) ** 2 + (a[1] + mid * uy - c[1]) ** 2
    if off2 >= r * r:
        return None
    half = math.sqrt((r * r - off2) / n2)
    lo, hi = max(mid - half, 0.0), min(mid + half, 1.0)
    return (lo, hi) if hi > lo else None


def _band(a, b, p, q, r: float) -> tuple[float, float] | None:
    """The part of ``a -> b`` within ``r`` of segment ``p -> q``: one interval,
    since the band is convex. Its ends are on an end disc or on a long side."""
    spans = [s for s in (_disc(a, b, p, r), _disc(a, b, q, r)) if s]
    length = math.dist(p, q)
    if length > 0:
        ex, ey = (q[0] - p[0]) / length, (q[1] - p[1]) / length
        lo, hi = 0.0, 1.0
        for dx, dy, low, high in ((ex, ey, 0.0, length), (-ey, ex, -r, r)):
            u = (a[0] - p[0]) * dx + (a[1] - p[1]) * dy
            v = (b[0] - a[0]) * dx + (b[1] - a[1]) * dy
            if abs(v) < 1e-12:
                if not low <= u <= high:
                    hi = -1.0
                continue
            s0, s1 = sorted(((low - u) / v, (high - u) / v))
            lo, hi = max(lo, s0), min(hi, s1)
        if hi > lo:
            spans.append((lo, hi))
    return (min(s[0] for s in spans), max(s[1] for s in spans)) if spans else None


class _Carved:
    """The copper on one layer that the filler keeps the plane away from: every
    pad and via, and every track that is not the plane's own."""

    def __init__(self, pcb: dict, layer: str, ref_ids: set[int], clearance: float):
        slack = clearance + _NECK_MM
        self.items = [(v.at, v.at, v.size_mm / 2 + slack) for v in pcb["vias"]
                      if layer in v.layers]
        for pad in pcb.get("all_pads") or pcb["pads"].values():
            if copper_layers_on(pad.layers, [layer]):
                r = math.hypot(*pad.size_mm) / 2 + math.hypot(*pad.shape_offset_mm)
                self.items.append((pad.world_at, pad.world_at, r + slack))
        for t in pcb["tracks"]:
            if t.layer == layer and t.net_id not in ref_ids:
                path = t.path()
                self.items += [(p, q, t.width_mm / 2 + slack)
                               for p, q in pairwise(path)]

    def left_mm(self, gap: Gap) -> float:
        """The length of ``gap`` none of them explains."""
        left = 0.0
        for a, b in gap.pieces:
            length = math.dist(a, b)
            if length <= 0:
                continue
            box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
            spans = [(*s, 0) for p, q, r in self.items
                     if min(p[0], q[0]) - r < box[2] and max(p[0], q[0]) + r > box[0]
                     and min(p[1], q[1]) - r < box[3] and max(p[1], q[1]) + r > box[1]
                     and (s := _band(a, b, p, q, r))]
            left += length * (1 - sum(hi - lo for lo, hi, *_ in
                                      union(spans, GAP_FLOOR_MM / length)))
        return left


def _around_mm(poly: Poly, p, q) -> float:
    """The shorter way from ``p`` to ``q``, both on the edge of ``poly``, along it."""
    walked = 0.0
    pts = list(zip(poly.x.tolist(), poly.y.tolist(), poly.nx.tolist(), poly.ny.tolist(),
                   strict=True))
    best = {0: (math.inf, 0.0), 1: (math.inf, 0.0)}
    for x, y, nx, ny in pts:
        a, b = (x, y), (nx, ny)
        length = math.dist(a, b)
        for i, c in enumerate((p, q)):
            f = 0.0 if length <= 0 else min(max(
                ((c[0] - x) * (nx - x) + (c[1] - y) * (ny - y)) / length ** 2, 0.0), 1.0)
            d = math.dist(at(a, b, f), c)
            if d < best[i][0]:
                best[i] = (d, walked + f * length)
        walked += length
    one_way = abs(best[0][1] - best[1][1])
    return min(one_way, walked - one_way)


def _over(pours: PourCopper, gap: Gap, layer: str) -> dict[int, float]:
    """``{net id: length}`` of ``gap`` over the pours of ``pours`` on ``layer``."""
    out: dict[int, float] = {}
    for a, b in gap.pieces:
        if (length := math.dist(a, b)) > 0:
            for lo, hi, p in pours.spans(a, b, [layer]):
                out[p.net_id] = out.get(p.net_id, 0.0) + (hi - lo) * length
    return out


def _touches(gap: Gap, points: Iterable[tuple[float, float]]) -> bool:
    return any(math.dist(a, b) > 0 and _disc(a, b, c, 2 * GAP_FLOOR_MM)
               for c in points for a, b in gap.pieces)


def split_crossings(pcb: dict, sig_ids: set[int], ref_ids: set[int],
                    track_hits: dict[tuple[int, str], list], estimate: Callable
                    ) -> tuple[list[dict], list[dict], str]:
    """``(crossings, not_checked rows, geometry source)``: where a signal net runs
    over a break in its reference plane that is no pad's or via's clearance hole.

    A break is judged on the layer that carries most of the net's plane there.
    It is a crossing when another net's pour is in it (``kind: "pour"``), when it
    parts two pieces of the plane, or when some of it is further from every pad,
    via and track than the filler keeps clear (``kind: "gap"``). One already found
    as a track's slot (``track_hits``: ``{(net, ref layer): points}``) is not
    repeated; a run of track past the plane's edge, over nothing, has no slot to
    cross and becomes a ``not_checked`` row. ``estimate(slot, detour)`` gives the
    ``(est_delay_ps, severity)`` of a crossing."""
    plane = PourCopper(pcb, lambda z: z.net_id in ref_ids)
    other = PourCopper(pcb, lambda z: z.net_id not in ref_ids and not z.teardrop)
    beside = layers_beside(pcb["copper_layers"])
    polys = {p.key: p for ps in plane.by_layer.values() for p in ps}
    keep_off = {ly: max((max(z.clearance_mm or 0.5, z.thermal_gap_mm) for z in pcb["zones"]
                         if z.net_id in ref_ids and ly in z.layers), default=0.5)
                for ly in plane.by_layer}
    carved: dict[str, _Carved] = {}
    rows: list[dict] = []
    off: dict[int, float] = {}
    for sid in sorted(sig_ids):
        by_layer: dict[str, list] = {}
        for t in pcb["tracks"]:
            if t.net_id == sid:
                by_layer.setdefault(t.layer, []).append(t)
        for layer, tracks in by_layer.items():
            refs = [ly for ly in beside(layer) if ly in plane.by_layer]
            if not refs:
                continue
            ref = max(refs, key=lambda ly: plane.cover(tracks, lambda _l, ly=ly: [ly]).covered_mm)
            for gap in plane.cover(tracks, beside).gaps:
                pours = {n: mm for n, mm in _over(other, gap, ref).items()
                         if mm >= GAP_FLOOR_MM}
                if sid in pours:                   # its own copper on that layer
                    continue
                ends = [key for _p, key in gap.ends]
                on_ref = all(k in polys and polys[k] in plane.by_layer[ref] for k in ends)
                parted = on_ref and ends[0] != ends[-1]
                found = _touches(gap, track_hits.get((sid, ref), ()))
                if found and not pours:
                    continue
                if not pours and not parted:
                    if ref not in carved:
                        carved[ref] = _Carved(pcb, ref, ref_ids, keep_off[ref])
                    if (left := carved[ref].left_mm(gap)) < GAP_FLOOR_MM:
                        continue
                    if None in ends:
                        off[sid] = off.get(sid, 0.0) + left
                        continue
                rows.append(_row(gap, layer, ref, max(pours, key=pours.get, default=None),
                                 None if parted or not on_ref else
                                 _around_mm(polys[ends[0]], gap.ends[0][0], gap.ends[-1][0]) / 2,
                                 estimate, pcb["net_names"], sid))
    names = pcb["net_names"]
    unscanned = [{"net": names.get(sid), "why": (
        f"net {names.get(sid)!r}: {mm:.2f} mm of it runs past the edge of the reference "
        f"plane, over nothing: there is no slot to cross there and no return path either "
        f"(analyze_reference_plane_continuity lists where)")} for sid, mm in off.items()]
    return rows, unscanned, plane.source


def _row(gap: Gap, layer: str, ref: str, pour: int | None, detour: float | None,
         estimate: Callable, names: dict[int, str], sid: int) -> dict:
    slot = round(gap.length_mm, 3)
    detour = None if detour is None else round(detour, 3)
    est, severity = estimate(slot, detour)
    ends = [[round(v, 3) for v in p] for p, _key in gap.ends]
    return {"net": names.get(sid, str(sid)),
            "at": [round(v, 3) for v in gap.middle()],
            "layer": layer, "ref_layer": ref,
            "kind": "gap" if pour is None else "pour",
            "offender_net": None if pour is None else names.get(pour, str(pour)),
            "start": ends[0], "end": ends[-1],
            "slot_width_mm": slot, "detour_mm": detour,
            "est_delay_ps": est, "severity": severity}
