"""SR-3620 — a stretch's replacement that would cross its own run becomes a T onto it.

``wire_cleanup.reroute_dirty_hops(keep_own_pins=True)`` (SR-3391) redraws a dirty run
stretch by stretch between the own pins it passes through. When every clean shape
for a stretch crosses another stretch of the same run, the first is cut where it
meets the run (:func:`tee_onto_own_run`); the stretch it now ends inside is held
(:func:`stretches_teed`) so the T keeps something to land on.
"""
from __future__ import annotations

import itertools

from .wire_cleanup import (
    _EPS,
    _XY,
    _crossings_of_segs,
    _interior_cross,
    _is_h,
    _pt_eq,
    _Seg,
    _share_endpoint,
)


def stretches_teed(replacement, piece, pieces, pj) -> set[int]:
    """The later stretches a replacement cut into a T (SR-3620) ends inside of."""
    if _pt_eq(replacement[-1], piece[-1]):
        return set()
    end = replacement[-1]
    return {pk for pk in range(pj + 1, len(pieces))
            if any(_on_seg_closed(end, a, b) for a, b in itertools.pairwise(pieces[pk]))}


def _on_seg_closed(p: _XY, a: _XY, b: _XY) -> bool:
    return (min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
            and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
            and (abs(a[0] - b[0]) <= _EPS or abs(a[1] - b[1]) <= _EPS))


def _cross_point(s: _Seg, o: _Seg) -> _XY | None:
    """Where H/V segments ``s`` and ``o`` cross inside both, else ``None``."""
    if _share_endpoint(s, o) or not _interior_cross(s, o):
        return None
    h, v = (s, o) if _is_h(*s) else (o, s)
    return (v[0][0], h[0][1])


def tee_onto_own_run(cand: list[_XY], later, earlier) -> list[_XY] | None:
    """SR-3620: ``cand`` (a stretch's replacement, its first point on the stretch
    before it and its last on the stretch after) cut where it first meets a LATER
    stretch of its run — keeping ``cand[0] -> p`` — else where it last meets an
    EARLIER one — keeping ``p -> cand[-1]``. The dropped end stays on the run
    through the stretch beside it, so the net is still one piece, and ``p`` lies
    inside a same-net wire (a T, which the serializer dots). ``None`` when the
    kept part still crosses the run."""
    segs = list(itertools.pairwise(cand))
    own = list(later) + list(earlier)

    def _ok(poly):
        return _crossings_of_segs(list(itertools.pairwise(poly)), own) == 0

    for i, s in enumerate(segs):
        hits = [p for o in later if (p := _cross_point(s, o)) is not None]
        if hits:
            p = min(hits, key=lambda q: abs(q[0] - s[0][0]) + abs(q[1] - s[0][1]))
            poly = [*cand[:i + 1], p]
            return poly if _ok(poly) else None
    for i in range(len(segs) - 1, -1, -1):
        s = segs[i]
        hits = [p for o in earlier if (p := _cross_point(s, o)) is not None]
        if hits:
            p = min(hits, key=lambda q: abs(q[0] - s[1][0]) + abs(q[1] - s[1][1]))
            poly = [p, *cand[i + 1:]]
            return poly if _ok(poly) else None
    return None
