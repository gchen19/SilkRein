"""Every overlapping obstacle pair of one frame, kept up to date between frames (SR-3044).

``score_pool`` (the pairwise scan) and ``area_weighted_legibility_cost`` (the raw
and the pin-text scans) each bucket the whole pool into a grid to find the same
thing: the pairs whose bboxes overlap. A refine descent asks for it thousands of
times on frames that differ by one cap and its neighbours. :class:`OverlapIndex`
answers it once per frame and carries the answer over: pairs between obstacles
whose uuid, kind and bbox did not change are kept, pairs of a changed obstacle are
found again from the grid.

**Exact, not approximate.** The result is, for ANY history, the list
:func:`overlap_pairs` builds from scratch: every ``(i, j, area, has)`` with
``i < j`` and ``bbox_touch.overlap_area > 0``, in ascending ``(i, j)`` order. A
pair's area is a function of the two bboxes and the flag of the two kinds, and both
are part of what "unchanged" means. ``KICAD_MCP_OVERLAP_SHADOW=N`` recomputes every
Nth answer from scratch and asserts the two lists equal.

State belongs to one caller (one descent, through ``ScoreCache.overlaps``).
"""
from __future__ import annotations

import os
from itertools import combinations

from .bbox_touch import overlap_area

_CELL = 5.08  # mm; performance knob only: two bboxes that overlap share a cell

#: ``(i, j, overlap area, does the scorer classify this kind pair)``
Pair = tuple[int, int, float, bool]


def _cells(bbox) -> list[tuple[int, int]]:
    x0, y0, x1, y1 = bbox
    ys = range(int(min(y0, y1) // _CELL), int(max(y0, y1) // _CELL) + 1)
    return [(cx, cy)
            for cx in range(int(min(x0, x1) // _CELL), int(max(x0, x1) // _CELL) + 1)
            for cy in ys]


def _is_classified(a, b) -> bool:
    from .pair_classify import has_classifier
    return has_classifier(a.kind, b.kind)


def overlap_pairs(obs) -> list[Pair]:
    """The overlapping pairs of ``obs``, from scratch."""
    grid: dict[tuple[int, int], list[int]] = {}
    for idx, o in enumerate(obs):
        for c in _cells(o.bbox):
            grid.setdefault(c, []).append(idx)
    cand: set[tuple[int, int]] = set()
    for idxs in grid.values():
        # SR-1062: each cell list is strictly ascending (one append per obstacle per
        # cell, in enumerate order), so ``combinations`` yields exactly i<j pairs.
        cand.update(combinations(idxs, 2))
    out: list[Pair] = []
    for i, j in sorted(cand):
        a, b = obs[i], obs[j]
        area = overlap_area(a.bbox, b.bbox)
        if area > 0.0:
            out.append((i, j, area, _is_classified(a, b)))
    return out


class OverlapIndex:
    """One caller's running :func:`overlap_pairs`."""

    def __init__(self) -> None:
        self._obs: list = []
        self._pairs: list[Pair] = []
        self._grid: dict = {}            # cell -> {uuid}
        self.full = 0
        self.updates = 0
        self._shadow_every = int(os.environ.get("KICAD_MCP_OVERLAP_SHADOW", "0") or 0)
        self._shadow_countdown = self._shadow_every

    def pairs(self, obs: list) -> list[Pair]:
        """:func:`overlap_pairs` of ``obs``. The list is the index's own; do not edit."""
        if not self._update(obs):
            self._rebuild(obs)
        if self._shadow_every:
            self._shadow_countdown -= 1
            if self._shadow_countdown <= 0:
                self._shadow_countdown = self._shadow_every
                assert self._pairs == overlap_pairs(obs), (
                    "OverlapIndex shadow: carried-over pairs diverged from a full scan")
        return self._pairs

    def _rebuild(self, obs: list) -> None:
        self.full += 1
        self._obs = list(obs)
        self._pairs = overlap_pairs(obs)
        grid: dict = {}
        for o in obs:
            for c in _cells(o.bbox):
                grid.setdefault(c, set()).add(o.uuid)
        self._grid = grid

    def _update(self, obs: list) -> bool:
        """Carry the last frame over to ``obs``; False when a full scan is cheaper
        or the two frames order their common obstacles differently."""
        prev = self._obs
        if not prev:
            return False
        if len(prev) == len(obs) and all(
                p is o or p.uuid == o.uuid for p, o in zip(prev, obs, strict=True)):
            moved = [i for i, (p, o) in enumerate(zip(prev, obs, strict=True))
                     if p is not o and (p.bbox != o.bbox or p.kind is not o.kind)]
            if len(moved) * 3 > len(obs):
                return False
            dropped, added, remap, pos = set(moved), moved, None, None
        else:
            pos = {o.uuid: i for i, o in enumerate(obs)}
            remap, dropped, last = [-1] * len(prev), set(), -1
            for i, p in enumerate(prev):
                k = pos.get(p.uuid, -1)
                if k < 0:
                    dropped.add(i)
                    continue
                if k < last:
                    return False
                last = k
                o = obs[k]
                if p is not o and (p.bbox != o.bbox or p.kind is not o.kind):
                    dropped.add(i)
                else:
                    remap[i] = k
            kept = {k for k in remap if k >= 0}
            added = [k for k in range(len(obs)) if k not in kept]
            if (len(dropped) + len(added)) * 3 > len(obs):
                return False
        self.updates += 1
        self._obs = list(obs)
        if not dropped and not added:
            return True
        grid = self._grid
        for i in dropped:
            p = prev[i]
            for c in _cells(p.bbox):
                grid[c].discard(p.uuid)
        if remap is None:
            pairs = [t for t in self._pairs if t[0] not in dropped and t[1] not in dropped]
            pos = {o.uuid: i for i, o in enumerate(obs)} if added else {}
        else:
            pairs = [(remap[i], remap[j], area, has) for i, j, area, has in self._pairs
                     if i not in dropped and j not in dropped]
        pairs.extend(self._pairs_of(obs, added, pos))
        pairs.sort(key=_order)
        self._pairs = pairs
        return True

    def _pairs_of(self, obs: list, added: list[int], pos: dict) -> list[Pair]:
        """Register the obstacles at ``added`` in the grid and return their pairs."""
        grid, out = self._grid, []
        for k in added:
            o = obs[k]
            near: set = set()
            cells = _cells(o.bbox)
            for c in cells:
                near.update(grid.get(c, ()))
            for u in near:                 # ``added`` ones so far included, so each
                m = pos[u]                 # added x added pair is found once
                i, j = (m, k) if m < k else (k, m)
                a, b = obs[i], obs[j]
                area = overlap_area(a.bbox, b.bbox)
                if area > 0.0:
                    out.append((i, j, area, _is_classified(a, b)))
            for c in cells:
                grid.setdefault(c, set()).add(o.uuid)
        return out


def _order(pair: Pair) -> tuple[int, int]:
    return pair[0], pair[1]
