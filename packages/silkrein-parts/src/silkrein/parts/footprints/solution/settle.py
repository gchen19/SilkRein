"""#595 — the solution of one regulator with the parts that suit it best.

The parts list is built once to see which parts each place could take, :mod:`.search` finds
the best choice for all places together, and the list is built again with it. The inductor
decides how much capacitance is needed and what the regulator's switch carries, so this is
done for each inductance on offer, and the results are held to each other as a whole.
"""
from __future__ import annotations

from collections.abc import Callable

from silkrein.parts.footprints.compare.words import listed

from .choose import Picker, Prices
from .inputs import Spec
from .search import Choice, Search
from .totals import CourtyardOf, total_up
from .verdict import STATUS, WORDS, Solution


def _passed_over(best: Choice, cheap: Choice) -> list[str]:
    """Why cheaper parts than these were not taken."""
    if (cheap.score.unpriced, cheap.score.cost) >= (best.score.unpriced, best.score.cost):
        return []
    what = (f"the limit on the {listed([WORDS[m] for m in cheap.over])} would be broken"
            if cheap.over else "not everything asked would be shown to be kept")
    return [f"cheaper parts were given and are not taken: with them {what}"]


def _not_all_seen(s: Solution, certain: set[str]) -> None:
    """There were too many choices: a limit that this one breaks may be kept yet, but for
    those that are ``certain`` to be broken."""
    s.findings.notes.append("not every mix of the parts given was looked at, there are too many: "
                            "a cheaper one may be there")
    for c in s.checks:
        if c.status == "fails" and c.metric not in certain:
            c.status = "marginal"
            c.text += ", and not every mix of the parts given was looked at"


def _empty(s: Solution) -> int:
    """The places that need a part and have none. Without one a list is not cheap, but
    incomplete."""
    return sum(x.state == "wanted" for x in s.lines)


def settle(attempt: Callable[[Picker], Solution], spec: Spec, prices: Prices,
           courtyard: CourtyardOf | None) -> Solution:
    """The solution to show; ``attempt`` builds it with the parts that a picker takes."""
    look = Picker()
    first = attempt(look)
    if not look.places:
        return first
    runs, cheap, exact, certain = [], [], True, set(WORDS)
    for sizes in sorted({o.sizes for some in look.places for o in some if o.sizes}) or [()]:
        picker = Picker(sizes=sizes)
        found = attempt(picker)
        fixed = [x for x in found.lines if not x.chosen]
        search = Search(picker.places, total_up(fixed, spec, prices, courtyard), found.wants,
                        spec, prices)
        cheap.append((_empty(found), search.cheapest()))
        exact, certain = exact and search.exact, certain & search.surely_broken()
        for choice in search.choices():
            s = attempt(Picker(choice.picks, sizes))
            runs.append(((STATUS.index(s.status), choice.fails, _empty(s), choice.score,
                          choice.names, sizes), s, choice))
    _, best, choice = min(runs, key=lambda r: r[0])
    if not exact:
        _not_all_seen(best, certain)
    if best.status == "fails":
        if exact and choice.fails and any(len(some) > 1 for some in look.places):
            best.findings.notes.append("no choice of the parts given keeps every limit")
    else:
        best.findings.notes += _passed_over(choice, min(
            (c for n, c in cheap if n == _empty(best)), key=lambda c: c.worth))
    return best


__all__ = ["settle"]
