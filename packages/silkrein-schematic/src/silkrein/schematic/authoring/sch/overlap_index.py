"""Every overlapping obstacle pair of one frame, kept up to date between frames (SR-3044).

``score_pool`` (the pairwise scan) and ``area_weighted_legibility_cost`` (the raw
and the pin-text scans) each bucket the whole pool into a grid to find the same
thing: the pairs whose bboxes overlap. A refine descent asks for it thousands of
times on frames that differ by one cap and its neighbours. :class:`OverlapIndex`
answers it once per frame and carries the answer over: pairs between obstacles
whose kind and bbox did not change are kept, pairs of a changed obstacle are
found again from the grid. Obstacles are matched between frames by kind and bbox
(:func:`_carried`), not by uuid: a wire's uuid counts the wires before it, so one
stub segment more renames every later wire without moving any (#910).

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
from bisect import bisect_left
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
        self._ids: list[int] = []        # one per obstacle, kept while it is carried over
        self._next = 0
        self._grid: dict = {}            # cell -> {id}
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
        self._ids = [self._new_id() for _ in obs]
        grid: dict = {}
        for u, o in zip(self._ids, obs, strict=True):
            for c in _cells(o.bbox):
                grid.setdefault(c, set()).add(u)
        self._grid = grid

    def _new_id(self) -> int:
        self._next += 1
        return self._next

    def _update(self, obs: list) -> bool:
        """Carry the last frame over to ``obs``; False when a full scan is cheaper."""
        prev = self._obs
        if not prev:
            return False
        remap = _carried(prev, obs)
        kept = {k for k in remap if k >= 0}
        added = [k for k in range(len(obs)) if k not in kept]
        dropped = [i for i, k in enumerate(remap) if k < 0]
        if max(len(dropped), len(added)) * 3 > len(obs):
            return False
        self.updates += 1
        self._obs = list(obs)
        if not dropped and not added:
            return True
        grid, ids = self._grid, [0] * len(obs)
        for i, k in enumerate(remap):
            if k >= 0:
                ids[k] = self._ids[i]
            else:
                for c in _cells(prev[i].bbox):
                    grid[c].discard(self._ids[i])
        for k in added:
            ids[k] = self._new_id()
        self._ids = ids
        # ``remap`` ascends over the kept ones, so i < j still holds.
        pairs = [(remap[i], remap[j], area, has) for i, j, area, has in self._pairs
                 if remap[i] >= 0 and remap[j] >= 0]
        if added:
            pairs.extend(self._pairs_of(obs, added))
            pairs.sort(key=_order)
        self._pairs = pairs
        return True

    def _pairs_of(self, obs: list, added: list[int]) -> list[Pair]:
        """Register the obstacles at ``added`` in the grid and return their pairs."""
        grid, out = self._grid, []
        pos = {u: i for i, u in enumerate(self._ids)}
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
                grid.setdefault(c, set()).add(self._ids[k])
        return out


def _order(pair: Pair) -> tuple[int, int]:
    return pair[0], pair[1]


def _same(p, o) -> bool:
    return p is o or (p.bbox == o.bbox and p.kind is o.kind)


def _carried(prev: list, obs: list) -> list[int]:
    """Per obstacle of ``prev``, the index in ``obs`` of the one that stands for it (same
    kind, same bbox), or -1. The indices ascend. Which of two equal obstacles stands for
    which does not matter: a pair is a function of kinds and bboxes."""
    out = [-1] * len(prev)
    lo, top = 0, min(len(prev), len(obs))
    while lo < top and _same(prev[lo], obs[lo]):
        out[lo] = lo
        lo += 1
    end, shift = len(prev), len(obs) - len(prev)
    while end > lo and end + shift > lo and _same(prev[end - 1], obs[end - 1 + shift]):
        end -= 1
        out[end] = end + shift
    # Between the first and the last change: equal ones paired off in order, and of those
    # pairs the longest ascending run, so one obstacle that swapped places costs itself.
    at: dict = {}
    for k in range(end + shift - 1, lo - 1, -1):
        at.setdefault((obs[k].kind, obs[k].bbox), []).append(k)
    tails: list[int] = []                # the smallest k ending an ascending run, by length
    run_end: list[int] = []              # and the i it came from
    before = {}
    for i in range(lo, end):
        ks = at.get((prev[i].kind, prev[i].bbox))
        if not ks:
            continue
        k = out[i] = ks.pop()
        n = bisect_left(tails, k)
        before[i] = run_end[n - 1] if n else -1
        tails[n:n + 1], run_end[n:n + 1] = [k], [i]
    in_run, i = set(), run_end[-1] if run_end else -1
    while i >= 0:
        in_run.add(i)
        i = before[i]
    for i in before.keys() - in_run:
        out[i] = -1
    return out
