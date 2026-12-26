"""#595 — the parts for all the places of a solution, chosen together.

Each place has a list of parts that will do (:class:`~.choose.Option`). What is wanted is one
part for each, so that as few limits as possible are broken and, of what is left, the least is
paid. Cost, area and count add up over the places, so a limit on them is on the choice as a
whole: taking each place's best by one of them says neither that a mix keeps the limit nor what
the least is that it costs. A limit on the height or the stock is broken once, by however many
parts.

The search is exact. It fills the places one after the other and keeps every partial choice
that no other one is at least as good as in each respect; a choice that is dropped could not
have ended better than the one it was dropped for. A part that serves several places is bought
once for all of them (price breaks, minimum order, one stock), so it can fill them in one move.
Where two orders for it would look better than the one there is, only one move may take it.
So a further part in the lists can only leave the outcome as it is or make it better.

Many places that share many parts have too many choices for that. From :data:`MOST_JOINS`
on, a part goes into some places of one kind and into all others that are left or none, only
the :data:`KEPT` best partial choices by each measure go on, and ``exact`` is false: what is
found is then a good choice, and no proof that none is better.

A part without a price goes after one that has a price, and so does one whose stock is not
known. That is counted by the place: where no part has a price, the missing prices put nothing in
an order, and the area decides. Where they do keep a smaller part out,
:meth:`Search.smaller` finds it, so that the result can say so (#724).
"""
from __future__ import annotations

import heapq
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import product
from math import prod
from typing import NamedTuple

from silkrein.parts.footprints.triage_units import _le

from .choose import Option, Prices, number_key
from .inputs import Spec
from .totals import Purchase, Totals, height_in, purchase_of

#: The limits on what adds up over the places.
SUMS = ("area_mm2", "cost_per_board", "part_count")
HEIGHT, STOCK = "height_mm", "stock_boards"
MOST_JOINS = 30_000
KEPT = 10
_NONE: frozenset[str] = frozenset()
Takes = tuple[int, ...]                 # how many places of each kind


class Score(NamedTuple):
    """What a choice goes by, in this order. Each adds up over the parts."""

    behind: int = 0                 # does the job, and others of its kind do it better
    old: int = 0                    # not an active product
    uncovered: int = 0              # places whose order the stock known does not fill
    unpriced: int = 0               # places whose part has no price for the order
    cost: float = 0.0               # per board, what the part adds to the order
    unsized: int = 0
    area: float = 0.0

    def __add__(self, other: Score) -> Score:
        a, b = self, other
        return Score(a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3], round(a[4] + b[4], 9),
                     a[5] + b[5], round(a[6] + b[6], 9))


class Partial(NamedTuple):
    """Parts for some of the places."""

    broken: frozenset[str]          # HEIGHT, STOCK: the limits that one of its parts breaks
    unshown: bool                   # something of it leaves the solution "not shown"
    score: Score
    sums: tuple[float, ...]         # what is limited in sum; less is better in each
    held: frozenset[str]            # parts that a further place may not take on its own
    names: tuple                    # ``(kind of place, part, how many such places)``, ...

    def join(self, other: Partial, open_: frozenset[str]) -> Partial:
        """Both; of the parts held only those that are ``open_`` to the places left are kept."""
        return Partial(self.broken | other.broken, self.unshown or other.unshown,
                       self.score + other.score,
                       tuple([round(a + b, 9) for a, b in zip(self.sums, other.sums, strict=True)]),
                       (self.held | other.held) & open_, self.names + other.names)

    def as_good_as(self, other: Partial) -> bool:
        return (self.score <= other.score and self.unshown <= other.unshown
                and self.held <= other.held and self.broken <= other.broken
                and all(a <= b for a, b in zip(self.sums, other.sums, strict=True)))

    @property
    def order(self) -> tuple:
        return len(self.broken), self.unshown, self.score, self.sums, self.names


@dataclass
class Choice:
    """A part for every place. ``over`` are the limits on a sum that it breaks."""

    picks: list[dict]
    broken: frozenset[str]
    score: Score
    over: tuple[str, ...]
    names: tuple
    blank: dict[str, str]           # its parts whose price or stock is not known: which of them
    scant: int                      # its parts of which there are too few, as is known
    open: bool                      # not all is shown to be kept, whatever the blanks are

    @property
    def fails(self) -> int:
        return len(self.broken) + len(self.over)

    @property
    def worth(self) -> tuple:
        """What it goes by without the limits on a sum."""
        return len(self.broken), self.score, self.names

    def smaller_but_for_blanks(self, other: Choice) -> bool:
        """Does it go after ``other``, though it is smaller, for a price or a stock that is
        not known, and for nothing else?"""
        a, b = self.score, other.score
        return (self.broken <= other.broken and set(self.over) <= set(other.over)
                and self.open <= other.open and self.scant <= other.scant
                and (a.behind, a.old) <= (b.behind, b.old)
                and (a.uncovered, a.unpriced) > (b.uncovered, b.unpriced)
                and (a.unsized, a.area) < (b.unsized, b.area))


@dataclass
class _Kind:
    """Places that ask for the same: any of their parts serves each of them."""

    options: dict[str, Option]
    sizes: dict[str, tuple]         # see Search._size
    places: list[int] = field(default_factory=list)


class _Order(NamedTuple):
    """What so many pieces a board of one part add to the order, or take from it."""

    short: bool
    unshown: bool
    uncovered: bool
    unpriced: bool
    cost: float
    blank: str = ""                 # "price", "stock": what of it nobody gives
    scant: bool = False             # too few, by a stock that is known

    def as_good_as(self, a: _Order, b: _Order) -> bool:
        """Is one order no worse than ``a`` and ``b`` seem to be, each for itself?"""
        return (self.short <= (a.short or b.short) and self.unshown <= (a.unshown or b.unshown)
                # these are counted by the place, so both must have it
                and self.uncovered <= (a.uncovered and b.uncovered)
                and self.unpriced <= (a.unpriced and b.unpriced)
                and self.cost <= a.cost + b.cost + 1e-6)    # order lines have six digits


def _undominated(some: Iterable[Partial]) -> list[Partial]:
    kept: list[Partial] = []
    for p in sorted(some, key=lambda p: p.order):
        if not any(k.as_good_as(p) for k in kept):
            kept.append(p)
    return kept


def _thinned(some: list[Partial], most: int) -> list[Partial]:
    """The best ``most`` by the score and by each sum. One that holds no part back is among
    them if there is any: from it, there is always a way on."""
    if len(some) <= most:
        return some
    keys = [lambda p: p.order,
            lambda p: (len(p.broken), p.score, p.sums, p.unshown, p.names),
            *(lambda p, i=i: (p.sums[i], *p.order) for i in range(len(some[0].sums)))]
    best = {id(p): p for key in keys for p in heapq.nsmallest(most, some, key=key)}
    free = min(some, key=lambda p: (len(p.held), p.order))
    return list({**best, id(free): free}.values())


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
            sizes = {k: self._size(o) for k, o in by.items()}
            what = tuple(sorted((k, o.role, o.qty, o.behind, o.open, o.keeps, repr(sizes[k]))
                                for k, o in by.items()))
            kinds.setdefault(what, _Kind(by, sizes)).places.append(n)
        self.kinds = list(kinds.values())
        self.full: Takes = tuple(len(k.places) for k in self.kinds)
        self._orders: dict[tuple[str, int], _Order] = {}
        self._made: dict[Takes, list[Partial]] = {}
        # whatever is chosen, these limits are broken
        self.lost = frozenset([
            *([HEIGHT] if self._too_high(fixed.height.value) else []),
            *([STOCK] if any(map(self._too_few, fixed.purchases)) else [])])
        self.held = frozenset(k for k in {k for kind in self.kinds for k in kind.options}
                              if self._one_order(k))
        found = self._all()
        self.exact = found is not None
        self.found = self._all(KEPT) or [] if found is None else found

    def surely_broken(self) -> set[str]:
        """The limits that every choice breaks, seen or not: each place at its least.
        Of the cost only what is fixed counts, since a shared order may make a part free."""
        least = {"cost_per_board": 0.0, **{m: sum(
            min(size(k, key) for key in k.options) * len(k.places) for k in self.kinds)
            for m, size in (("part_count", lambda k, key: k.options[key].qty),
                            ("area_mm2", lambda k, key: (k.sizes[key][0] or 0.0)
                             * k.options[key].qty))}}
        alone = [frozenset.intersection(*(p.broken for p in (
            self._item(key, tuple(int(k is kind) for k in self.kinds)) for key in kind.options)))
            for kind in self.kinds]
        return {*(m for m, limit, base in self.limits if not _le(base + least[m], limit)),
                *self.lost.union(*alone)}

    # -- one part ------------------------------------------------------------

    def _size(self, o: Option) -> tuple[float | None, bool, float | None, bool]:
        """``(area, is it a courtyard?, height, is it a maximum?)`` of a part in its place."""
        height = height_in(o.part, o.given)
        return (*self.prices.area(o.part, o.given), height.value, height.at_most)

    def _too_high(self, height: float | None) -> bool:
        limit = self.spec.limits.get(HEIGHT)
        return limit is not None and height is not None and not _le(height, limit)

    def _too_few(self, p: Purchase) -> bool:
        limit = self.spec.limits[STOCK]
        return bool(limit) and p.boards is not None and (
            p.boards < limit or (p.boards >= self.spec.build.boards and not p.plan["covered"]))

    def _order(self, key: str, pieces: int) -> _Order:
        """What ``pieces`` a board more of a part mean, beside those that are fixed."""
        if (key, pieces) not in self._orders:
            part = next(k.options[key].part for k in self.kinds if key in k.options)
            there = self.fixed.get(number_key(part))
            p = self._bought(purchase_of([part, *([there.part] if there else [])],
                                         pieces + (there.per_board if there else 0), self.spec,
                                         self.prices))
            if there:
                was = self._bought(there)
                p = p._replace(unshown=p.unshown > was.unshown, cost=p.cost - was.cost)
            self._orders[key, pieces] = p
        return self._orders[key, pieces]

    def _bought(self, p: Purchase) -> _Order:
        limits, none = self.spec.limits, p.money is None
        unshown = (limits[STOCK] and p.boards is None) or (none and "cost_per_board" in limits)
        covered, unknown = p.plan["covered"], p.boards is None
        blank = " or ".join([*(["price"] if none and (covered or unknown) else []),
                             *(["stock"] if unknown else [])])
        return _Order(self._too_few(p), bool(unshown), not covered, none,
                      (p.money or 0.0) / self.spec.build.boards, blank,
                      not covered and not unknown)

    def _one_order(self, key: str) -> bool:
        """Would two moves with this part seem better than its one order is, since each has
        all of its stock, or its best price? Where that takes long to say, so it is taken to be:
        one move for all the places of a part is always there."""
        counts = {0}
        for kind in self.kinds:
            if key in kind.options:
                qty = kind.options[key].qty
                counts = {c + qty * n for c in counts for n in range(len(kind.places) + 1)}
                if len(counts) > 64:
                    return True
        counts.discard(0)
        return any(not self._order(key, a + b).as_good_as(self._order(key, a), self._order(key, b))
                   for a in counts for b in counts if a <= b and a + b in counts)

    def _item(self, key: str, takes: Takes) -> Partial:
        """One part for ``takes`` places of each kind."""
        some = [(k.options[key], k.sizes[key], n)
                for k, n in zip(self.kinds, takes, strict=True) if n]
        part, pieces = some[0][0].part, sum(o.qty * n for o, _, n in some)
        order = self._order(key, pieces)
        old = number_key(part) not in self.fixed and str(
            part.get("product_status") or "").strip().lower() not in ("", "active")
        area = sum((size[0] or 0.0) * o.qty * n for o, size, n in some)
        unshown = old or order.unshown or any(self._open(o, size) for o, size, _ in some)
        broken = [*([HEIGHT] if any(self._too_high(size[2]) for _, size, _ in some) else []),
                  *([STOCK] if order.short else [])]
        sums = {"area_mm2": area, "cost_per_board": order.cost, "part_count": pieces}
        places = sum(takes)
        score = Score(sum(o.behind * n for o, _, n in some), int(old),
                      places * order.uncovered, places * order.unpriced, round(order.cost, 9),
                      int(any(size[0] is None for _, size, _ in some)), round(area, 9))
        kept = [-sum(o.keeps * n for o, _, n in some if o.role == role) for role, _ in self.wants]
        return Partial(frozenset(broken), unshown, score,
                       tuple(round(x, 9) for x in (*(sums[m] for m, *_ in self.limits), *kept)),
                       frozenset([key]) & self.held,
                       tuple((g, key, n) for g, n in enumerate(takes) if n))

    def _open(self, o: Option, size: tuple) -> bool:
        """Is something not shown with this part in its place, beside its price and stock?"""
        limits = self.spec.limits
        return o.open or ("area_mm2" in limits and not size[1]) or (
            HEIGHT in limits and not size[3])

    def _items(self, takes: Takes) -> list[Partial]:
        """The parts that can fill ``takes`` in one move, but for those that do no better."""
        if takes not in self._made:
            serve = [k.options for k, n in zip(self.kinds, takes, strict=True) if n]
            self._made[takes] = _undominated(self._item(key, takes) for key in serve[0]
                                             if all(key in some for some in serve))
        return self._made[takes]

    # -- all places ----------------------------------------------------------

    def _steps(self) -> int:
        """How many moves an exact search has to look at before it joins any."""
        pairs = prod((n + 1) * (n + 2) // 2 for n in self.full)
        return pairs + sum(prod(len(k.places) + 1 for k in self.kinds if key in k.options)
                           for key in {key for k in self.kinds for key in k.options})

    def _moves(self, left: Takes, all_: bool) -> list[Takes]:
        """What the next move may fill: some of the first kind that has places left, and
        others; if not ``all_``, all others that a part serves, or none."""
        first = next(g for g, n in enumerate(left) if n)
        if all_:
            return list(product(*(range(int(g == first), n + 1) for g, n in enumerate(left))))
        rest = {tuple(n if key in k.options and g != first else 0
                      for g, (k, n) in enumerate(zip(self.kinds, left, strict=True)))
                for key in self.kinds[first].options} | {(0,) * len(left)}
        return [(*r[:first], n, *r[first + 1:]) for r in sorted(rest)
                for n in range(1, left[first] + 1)]

    def _all(self, most: int | None = None) -> list[Partial] | None:
        """Every choice for all the places that no other is as good as; ``None`` where that
        takes too many steps. With ``most``, only so many go on from each step."""
        steps = self._steps() if most is None else 0
        if most is None and steps > MOST_JOINS:
            return None
        none = (0.0,) * (len(self.limits) + len(self.wants))
        waiting = {self.full: [Partial(self.lost, False, Score(), none, _NONE, ())]}
        while True:
            left = max(waiting)                         # a move only ever leads to a lesser one
            some = waiting.pop(left)
            some = _undominated(some if most is None else _thinned(some, 4 * most))
            some = some if most is None else _thinned(some, most)
            if not any(left):
                return some
            for takes in self._moves(left, most is None):
                items = self._items(takes)
                steps += len(some) * len(items)
                if most is None and steps > MOST_JOINS:
                    return None
                rest = tuple([n - t for t, n in zip(takes, left, strict=True)])
                open_ = frozenset(k for n, kind in zip(rest, self.kinds, strict=True) if n
                                  for k in kind.options)
                if made := [a.join(b, open_) for a in some for b in items
                            if not a.held & b.held]:
                    waiting.setdefault(rest, []).extend(made)

    def _choice(self, p: Partial) -> Choice:
        picks: list[dict] = [{}] * self.count
        free = [iter(k.places) for k in self.kinds]
        for g, key, n in p.names:
            for _ in range(n):
                picks[next(free[g])] = self.kinds[g].options[key].part
        over = tuple(m for (m, limit, base), x in zip(self.limits, p.sums, strict=False)
                     if not _le(base + x, limit))
        orders = {key: self._order(key, sum(self.kinds[g].options[key].qty * n
                                            for g, k, n in p.names if k == key))
                  for _, key, _ in p.names}
        return Choice(
            picks, p.broken, p.score, over, tuple(sorted(p.names)),
            {str(next(k.options[key] for k in self.kinds if key in k.options).part["mpn"]): o.blank
             for key, o in sorted(orders.items()) if o.blank},
            sum(o.scant for o in orders.values()),
            not self._keeps(p) or any(self._open(self.kinds[g].options[key], self.kinds[g].sizes[
                key]) for g, key, _ in p.names))

    def _keeps(self, p: Partial) -> bool:
        kept = p.sums[len(self.limits):]
        return all(-x >= farads * 1e6 * (1 - 1e-6) for (_, farads), x
                   in zip(self.wants, kept, strict=True))

    def _shown(self, p: Partial) -> bool:
        return not p.unshown and self._keeps(p)

    def _of(self, names: Iterable[tuple[int, str, int]]) -> Choice:
        """The choice that ``names`` make, each part in one order."""
        takes: dict[str, list[int]] = {}
        for g, key, n in names:
            takes.setdefault(key, [0] * len(self.kinds))[g] += n
        p = Partial(self.lost, False, Score(), (0.0,) * (len(self.limits) + len(self.wants)),
                    _NONE, ())
        for key, some in sorted(takes.items()):
            p = p.join(self._item(key, tuple(some)), _NONE)
        return self._choice(p)

    def smaller(self, choice: Choice) -> Choice:
        """``choice`` with each part changed for the smallest one that goes after it for a
        missing price or stock and for nothing else; ``choice`` where there is none."""
        found = choice
        for g, key, _ in choice.names:
            kind = self.kinds[g]
            others = [self._of([(h, other if (h, k) == (g, key) else k, m)
                                for h, k, m in found.names])
                      for other in kind.options if other != key]
            found = min((c for c in others if c.smaller_but_for_blanks(found)),
                        key=lambda c: (c.score.unsized, c.score.area, c.names), default=found)
        return found

    def choices(self) -> Iterator[Choice]:
        """The best of those that leave nothing of their own open, where there is one; then
        the best of all. What else is open may make the first one no better, only dearer."""
        for only in ([p for p in self.found if self._shown(p)], self.found):
            if only:
                yield min(map(self._choice, only), key=lambda c: (c.fails, c.score, c.names))

    def cheapest(self) -> Choice:
        """The choice there would be without the limits on a sum."""
        return min(map(self._choice, self.found), key=lambda c: c.worth)


def _exact_key(part: dict) -> str:
    return f"{number_key(part)}\0{part['mpn']}\0" + json.dumps(part, sort_keys=True, default=str)


__all__ = ["Choice", "Search"]
