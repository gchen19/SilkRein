"""#595 — the parts for all the places of a solution, chosen together.

Each place has a list of parts that will do (:class:`~.choose.Option`). What is wanted is one
part for each, so that as few limits as possible are broken and, of what is left, the least is
paid. Cost, area and count add up over the places, so a limit on them is on the choice as a
whole: taking each place's best by one of them says neither that a mix keeps the limit nor what
the least is that it costs.

The search is exact. It fills the places one after the other and keeps every partial choice
that no other one is at least as good as in each respect; a choice that is dropped could not
have ended better than the one it was dropped for. A part that serves several places is bought
once for all of them (price breaks, minimum order, one stock), so it fills them in one move.
So a further part in the lists can only leave the outcome as it is or make it better.

Many places that share many parts of short stock have too many choices for that. From
:data:`MOST_JOINS` steps on, only the :data:`KEPT` best partial choices by each measure go on,
and ``exact`` is false: what is found is then a good choice, and no proof that none is better.
"""
from __future__ import annotations

import heapq
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import product
from typing import NamedTuple

from silkroute.parts.footprints.triage_size import height_of
from silkroute.parts.footprints.triage_units import _le

from .choose import Option, Prices, number_key
from .inputs import Spec
from .totals import Purchase, Totals, purchase_of

#: The limits on what adds up over the places.
SUMS = ("area_mm2", "cost_per_board", "part_count")
MOST_JOINS = 30_000
KEPT = 40


class Score(NamedTuple):
    """What a choice goes by, in this order. Each adds up over the parts."""

    fails: int = 0                  # a height or a stock that breaks its limit
    behind: int = 0                 # does the job, and others of its kind do it better
    old: int = 0                    # not an active product
    uncovered: int = 0              # the stock known does not fill the order
    unpriced: int = 0
    cost: float = 0.0               # per board, what the part adds to the order
    unsized: int = 0
    area: float = 0.0

    def __add__(self, other: Score) -> Score:
        return Score(*(round(a + b, 9) for a, b in zip(self, other, strict=True)))


#: Order lines carry prices of six digits.
_ROUNDING = Score(cost=1e-6)


class Partial(NamedTuple):
    """Parts for some of the places."""

    unshown: bool                   # something of it leaves the solution "not shown"
    score: Score
    sums: tuple[float, ...]         # what is limited in sum; less is better in each
    held: frozenset[str]            # parts that a further place may not take on its own
    names: tuple                    # ``(kind of place, part, how many such places)``, ...

    def join(self, other: Partial) -> Partial:
        return Partial(self.unshown or other.unshown, self.score + other.score,
                       tuple(round(a + b, 9) for a, b in zip(self.sums, other.sums, strict=True)),
                       self.held | other.held, self.names + other.names)

    def as_good_as(self, other: Partial) -> bool:
        return (self.unshown <= other.unshown and self.score <= other.score
                and self.held <= other.held
                and all(a <= b for a, b in zip(self.sums, other.sums, strict=True)))


@dataclass
class Choice:
    """A part for every place. ``over`` are the limits on a sum that it breaks."""

    picks: list[dict]
    score: Score
    over: tuple[str, ...]
    names: tuple

    @property
    def fails(self) -> int:
        return self.score.fails + len(self.over)

    @property
    def key(self) -> tuple:
        return self.fails, self.score, self.names


@dataclass
class _Kind:
    """Places that ask for the same: any of their parts serves each of them."""

    options: dict[str, Option]
    places: list[int] = field(default_factory=list)


def _undominated(some: Iterable[Partial]) -> list[Partial]:
    kept: list[Partial] = []
    for p in sorted(some, key=lambda p: (p.unshown, p.score, p.sums, p.names)):
        if not any(k.as_good_as(p) for k in kept):
            kept.append(p)
    return kept


def _thinned(some: list[Partial], most: int) -> list[Partial]:
    """The best ``most`` by the score and by each sum."""
    if len(some) <= most:
        return some
    keys = [lambda p: (p.unshown, p.score, p.sums, p.names),
            lambda p: (p.score, p.sums, p.unshown, p.names),
            *(lambda p, i=i: (p.sums[i], p.unshown, p.score, p.sums, p.names)
              for i in range(len(some[0].sums)))]
    best = {id(p): p for key in keys for p in heapq.nsmallest(most, some, key=key)}
    return list(best.values())


class Search:
    """The choices for ``places``, beside lines that are fixed: ``fixed`` are their totals.
    ``wants``: the farads that the choice must keep in a role to be shown to do."""

    def __init__(self, places: list[list[Option]], fixed: Totals, wants: dict[str, float],
                 spec: Spec, prices: Prices) -> None:
        self.spec, self.prices, self.count = spec, prices, len(places)
        self.fixed = {number_key(p.part): p for p in fixed.purchases}
        self.limits = [(m, spec.limits[m], fixed.metric(m).value or 0.0)
                       for m in SUMS if m in spec.limits]
        self.wants = sorted(wants.items())
        kinds: dict[tuple, _Kind] = {}
        for n, options in enumerate(places):
            by = {_exact_key(o.part): o for o in options}
            what = tuple(sorted((k, o.role, o.qty, o.behind, o.open) for k, o in by.items()))
            kinds.setdefault(what, _Kind(by)).places.append(n)
        self.kinds = list(kinds.values())
        self.items = self._items()
        found = self._all()
        self.exact = found is not None
        self.found = self._all(KEPT) or [] if found is None else found

    def surely_over(self) -> set[str]:
        """The limits on a sum that every choice breaks, seen or not: each place at its least.
        Of the cost only what is fixed counts, since a shared order may make a part free."""
        least = {"cost_per_board": 0.0, **{m: sum(
            min(size(o) for o in k.options.values()) * len(k.places) for k in self.kinds)
            for m, size in (("part_count", lambda o: o.qty),
                            ("area_mm2", lambda o: (self.prices.area(o.part)[0] or 0.0) * o.qty))}}
        return {m for m, limit, base in self.limits if not _le(base + least[m], limit)}

    # -- one part ------------------------------------------------------------

    def _item(self, key: str, takes: tuple[int, ...]) -> Partial:
        """One part for ``takes`` places of each kind."""
        some = [(k.options[key], n) for k, n in zip(self.kinds, takes, strict=True) if n]
        part, pieces = some[0][0].part, sum(o.qty * n for o, n in some)
        there = self.fixed.get(number_key(part))
        bought = purchase_of([part, *([there.part] if there else [])],
                             pieces + (there.per_board if there else 0), self.spec, self.prices)
        limits, fails = self.spec.limits, 0
        area, exact = self.prices.area(part)
        old = str(part.get("product_status") or "").strip().lower() not in ("", "active")
        unshown = old or any(o.open for o, _ in some) or ("area_mm2" in limits and not exact)
        if "height_mm" in limits:
            size = height_of(part)
            fails += size.value is not None and not _le(size.value, limits["height_mm"])
            unshown = unshown or size.value is None or not size.at_most
        if limits["stock_boards"]:
            fails += _too_few(bought, limits["stock_boards"], self.spec.build.boards)
            unshown = unshown or bought.boards is None
        money = bought.money
        if money is None:
            unshown = unshown or "cost_per_board" in limits
        elif there:
            money -= there.money or 0.0
        cost = (money or 0.0) / self.spec.build.boards
        sums = {"area_mm2": (area or 0.0) * pieces, "cost_per_board": cost, "part_count": pieces}
        score = Score(int(fails), sum(o.behind * n for o, n in some), int(old),
                      int(not bought.plan["covered"]), int(money is None), cost,
                      int(area is None), (area or 0.0) * pieces)
        kept = [-sum(o.keeps * n for o, n in some if o.role == role) for role, _ in self.wants]
        return Partial(unshown, Score() + score,
                       tuple(round(x, 9) for x in (*(sums[m] for m, *_ in self.limits), *kept)),
                       frozenset(), tuple((g, key, n) for g, n in enumerate(takes) if n))

    def _items(self) -> dict[tuple[int, ...], list[Partial]]:
        """What can be done in one move, by how many places of each kind it fills."""
        out: dict[tuple[int, ...], list[Partial]] = {}
        for key in sorted({k for kind in self.kinds for k in kind.options}):
            ranges = [range(len(k.places) + 1) if key in k.options else (0,) for k in self.kinds]
            every = [t for t in product(*ranges) if any(t)]
            made = {t: self._item(key, t) for t in every}
            # bought for all its places at once, does it do worse than one at a time? Then two
            # moves with it would count its stock, or its best price, twice
            apart = Score()
            for g, n in enumerate(every[-1]):
                for _ in range(n):
                    apart += made[tuple(int(i == g) for i in range(len(self.kinds)))].score
            whole = made[every[-1]]
            held = frozenset([key]) if whole.score > apart + _ROUNDING or whole.unshown > any(
                p.unshown for t, p in made.items() if sum(t) == 1) else frozenset()
            for t, p in made.items():
                out.setdefault(t, []).append(p._replace(held=held))
        return {t: _undominated(some) for t, some in out.items()}

    # -- all places ----------------------------------------------------------

    def _all(self, most: int | None = None) -> list[Partial] | None:
        """Every choice for all the places that no other is as good as; ``None`` where that
        takes too many steps. With ``most``, only so many go on from each step."""
        full = tuple(len(k.places) for k in self.kinds)
        none = (0.0,) * (len(self.limits) + len(self.wants))
        empty = Partial(False, Score(), none, frozenset(), ())
        waiting, joins = {full: [empty]}, 0
        for left in sorted(product(*(range(n + 1) for n in full)), reverse=True):
            some = waiting.pop(left, [])
            joins += len(some)
            if most is None and joins > MOST_JOINS:
                return None
            some = _undominated(some if most is None else _thinned(some, 4 * most))
            some = some if most is None else _thinned(some, most)
            if not any(left):
                return some
            first = next(g for g, n in enumerate(left) if n)
            for takes, items in self.items.items() if some else ():
                if takes[first] and all(t <= n for t, n in zip(takes, left, strict=True)):
                    rest = tuple(n - t for t, n in zip(takes, left, strict=True))
                    waiting.setdefault(rest, []).extend(
                        self._freed(a.join(b), rest) for a in some for b in items
                        if not a.held & b.held)
        return []

    def _freed(self, p: Partial, left: tuple[int, ...]) -> Partial:
        """A part that no place left could take holds nothing back."""
        return p._replace(held=frozenset(k for k in p.held if any(
            n and k in kind.options for n, kind in zip(left, self.kinds, strict=True))))

    def _choice(self, p: Partial) -> Choice:
        picks: list[dict] = [{}] * self.count
        free = [iter(k.places) for k in self.kinds]
        for g, key, n in p.names:
            for _ in range(n):
                picks[next(free[g])] = self.kinds[g].options[key].part
        over = tuple(m for (m, limit, base), x in zip(self.limits, p.sums, strict=False)
                     if not _le(base + x, limit))
        return Choice(picks, p.score, over, tuple(sorted(p.names)))

    def _shown(self, p: Partial) -> bool:
        kept = p.sums[len(self.limits):]
        return not p.unshown and all(-x >= farads * 1e6 * (1 - 1e-6) for (_, farads), x
                                     in zip(self.wants, kept, strict=True))

    def choices(self) -> Iterator[Choice]:
        """The best of those that leave nothing of their own open, where there is one; then
        the best of all. What else is open may make the first one no better, only dearer."""
        for only in ([p for p in self.found if self._shown(p)], self.found):
            if only:
                yield min(map(self._choice, only), key=lambda c: c.key)

    def cheapest(self) -> Choice:
        """The choice there would be without the limits on a sum."""
        return min(map(self._choice, self.found), key=lambda c: (c.score, c.names))


def _too_few(p: Purchase, limit: float, boards: int) -> bool:
    if p.boards is None:
        return False
    return p.boards < limit or (p.boards >= boards and not p.plan["covered"])


def _exact_key(part: dict) -> str:
    return f"{number_key(part)}\0{part['mpn']}\0" + json.dumps(part, sort_keys=True, default=str)


__all__ = ["Choice", "Search"]
