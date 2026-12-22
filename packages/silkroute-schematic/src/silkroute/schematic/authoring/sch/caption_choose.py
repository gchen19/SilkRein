"""Choose one place per part so that all captions of a sheet read well together.

The deciding half of the caption pass (:mod:`.caption_place`). Each part brings its places
cheapest first (:mod:`.caption_candidates`); two parts interact when their captions could
come near each other, or when they stand in one row or column and should match. Parts that
cannot affect each other are solved apart. Every pair cost is non-negative and looked up
only when the cheaper bound does not settle the question, so most are never computed.
"""
from __future__ import annotations

import random
from collections.abc import Callable

from .caption_candidates import FAR, WORD, Cand
from .caption_ink import center, gaps, hull
from .caption_sheet import Part

_EPS = 1e-9
_ROUNDS = 60


def pair_cost(p: Part, a: Cand, q: Part, b: Cand, row: bool) -> float:
    cost = 0.0
    for u in a.boxes:
        for v in b.boxes:
            gx, gy = gaps(u, v)
            if max(gx, gy) < 0.3:
                cost += FAR
            elif gy < 0.1:
                cost += 2.0 * max(0.0, WORD - gx) / WORD
            elif gx < 0.1:
                cost += 1.5 * max(0.0, 1.0 - gy)
    if row:                                             # neighbours in one row or column look alike
        if a.style != b.style:
            cost += 0.8
        else:
            da, db = ((c.puts[0][0] - s.box[0], c.puts[0][1] - s.box[1])
                      for s, c in ((p, a), (q, b)))
            cost += 0.35 * min(2.0, abs(da[0] - db[0]) + abs(da[1] - db[1]))
    return cost


def _alike(p: Part, q: Part) -> bool:
    if p.kind != q.kind or p.kind == "chip":
        return False
    (px, py), (qx, qy) = center(p.box), center(q.box)
    return (abs(px - qx) < 1.3 and abs(py - qy) < 26) or (abs(py - qy) < 1.3 and abs(px - qx) < 31)


class _Pair:
    """The cost of two parts' places together, computed on demand."""

    def __init__(self, p: Part, cp: list[Cand], q: Part, cq: list[Cand], row: bool):
        self.args = p, cp, q, cq, row
        self.known: dict[tuple[int, int], float] = {}

    def __call__(self, a: int, b: int) -> float:
        v = self.known.get((a, b))
        if v is None:
            p, cp, q, cq, row = self.args
            v = self.known[a, b] = pair_cost(p, cp[a], q, cq[b], row)
        return v


class _Board:
    """The parts, their places and which of them interact."""

    def __init__(self, parts: list[Part], cands: list[list[Cand]], tick: Callable[[], None]):
        self.own = [[c.cost for c in cs] for cs in cands]
        self.tick = tick
        self.pair: dict[tuple[int, int], _Pair] = {}
        self.nb: list[list[int]] = [[] for _ in parts]
        spans = [hull([b for c in cs for b in c.boxes]) for cs in cands]
        for i, p in enumerate(parts):
            for j in range(i + 1, len(parts)):
                gx, gy = gaps(spans[i], spans[j])
                row = _alike(p, parts[j])
                if row or (gx < WORD and gy < 1.0):
                    self.pair[i, j] = _Pair(p, cands[i], parts[j], cands[j], row)
                    self.nb[i].append(j)
                    self.nb[j].append(i)

    def meet(self, i: int, a: int, j: int, b: int) -> float:
        return self.pair[i, j](a, b) if i < j else self.pair[j, i](b, a)

    def pull(self, i: int, a: int, pick: list[int], stop: float, skip: int = -1) -> float:
        """Cost of part i standing at a while the others stay, or at least ``stop``."""
        v = self.own[i][a]
        for j in self.nb[i]:
            if v >= stop:
                return v
            if j != skip:
                v += self.meet(i, a, j, pick[j])
        return v

    def groups(self) -> list[list[int]]:
        """Parts that can affect each other, directly or through a third."""
        seen: set[int] = set()
        out = []
        for i in range(len(self.nb)):
            if i in seen:
                continue
            seen.add(i)
            group = [i]
            for k in group:
                fresh = [j for j in self.nb[k] if j not in seen]
                seen.update(fresh)
                group += fresh
            out.append(sorted(group))
        return out

    # -- improving a choice ----------------------------------------------------
    def _move_one(self, i: int, pick: list[int]) -> bool:
        inf = float("inf")
        best, at = self.pull(i, pick[i], pick, inf) - _EPS, pick[i]
        for a, own in enumerate(self.own[i]):
            if own >= best:
                break                                     # the places come cheapest first
            v = self.pull(i, a, pick, best)
            if v < best:
                best, at = v, a
        moved, pick[i] = at != pick[i], at
        return moved

    def _move_two(self, i: int, j: int, pick: list[int]) -> bool:
        inf = float("inf")
        a0, b0 = pick[i], pick[j]
        best = (self.pull(i, a0, pick, inf, j) + self.pull(j, b0, pick, inf, i)
                + self.meet(i, a0, j, b0) - _EPS)
        at, floor = (a0, b0), self.own[j][0]
        rest: dict[int, float] = {}
        for a, own in enumerate(self.own[i]):
            if own + floor >= best:
                break
            u = self.pull(i, a, pick, best - floor, j)
            if u + floor >= best:
                continue
            for b, other in enumerate(self.own[j]):
                if u + other >= best:
                    break
                if b not in rest:
                    rest[b] = self.pull(j, b, pick, inf, i)
                if u + rest[b] < best:
                    v = u + rest[b] + self.meet(i, a, j, b)
                    if v < best:
                        best, at = v, (a, b)
        pick[i], pick[j] = at
        return at != (a0, b0)

    def descend(self, group: list[int], pick: list[int]) -> list[int]:
        while True:
            self.tick()
            moved = [self._move_one(i, pick) for i in group]          # every one gets its turn
            if any(moved):
                continue
            moved = [self._move_two(i, j, pick) for i in group for j in self.nb[i] if j > i]
            if not any(moved):
                return pick

    def total(self, group: list[int], pick: list[int]) -> float:
        return (sum(self.own[i][pick[i]] for i in group)
                + sum(self.meet(i, pick[i], j, pick[j])
                      for i in group for j in self.nb[i] if i < j))

    def solve(self, group: list[int], pick: list[int], rng: random.Random) -> list[int]:
        """The best choice for one group found from a few shaken starts."""
        best, cost = (now := self.descend(group, list(pick))), self.total(group, now)
        if len(group) < 3 or cost <= sum(self.own[i][0] for i in group) + _EPS:
            return best                     # two at a time is exact, or nothing is left to gain
        for _ in range(_ROUNDS):
            shaken = list(best)
            for i in rng.sample(group, k=min(len(group), rng.randint(2, 5))):
                shaken[i] = rng.randrange(min(len(self.own[i]), 25))
            shaken = self.descend(group, shaken)
            now_cost = self.total(group, shaken)
            if now_cost < cost - _EPS:
                best, cost = shaken, now_cost
        return best


def choose(parts: list[Part], cands: list[list[Cand]],
           tick: Callable[[], None] = lambda: None) -> tuple[list[Cand], float]:
    """``(one place per part, their total cost)``."""
    board = _Board(parts, cands, tick)
    pick = [0] * len(parts)
    rng = random.Random(1)
    for group in board.groups():
        pick = board.solve(group, pick, rng)
    cost = board.total(list(range(len(parts))), pick)
    return [cs[k] for cs, k in zip(cands, pick, strict=True)], cost
