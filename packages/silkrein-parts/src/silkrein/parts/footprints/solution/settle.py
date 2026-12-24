"""#595 — the solution of one regulator with the parts that suit it best.

The parts list is built once to see which parts each place could take, :mod:`.search` finds
the best choice for all places together, and the list is built again with it. The inductor
decides how much capacitance is needed and what the regulator's switch carries, so this is
done for each inductance on offer, and the results are held to each other as a whole.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from silkrein.parts.footprints.compare.words import listed

from .choose import Picker, Prices
from .inputs import Spec
from .search import Choice, Search
from .totals import CourtyardOf, total_up
from .verdict import STATUS, WORDS, Solution, figure


def _passed_over(best: Choice, cheap: Choice) -> list[str]:
    """Why cheaper parts than these were not taken."""
    if (cheap.score.unpriced, cheap.score.cost) >= (best.score.unpriced, best.score.cost):
        return []
    what = (f"the limit on the {listed([WORDS[m] for m in cheap.over])} would be broken"
            if cheap.over else "not everything asked would be shown to be kept")
    return [f"cheaper parts were given and are not taken: with them {what}"]


def _left_out(best: Solution, choice: Choice, runs: list[tuple]) -> str:
    """Which smaller parts were not taken only because no price or stock is given for them;
    empty where there is none. ``runs`` are ``(solution, choice, search)`` of each inductance."""
    some = [c for s, own, search in runs
            if _empty(s) <= _empty(best) and _but_for_supply(s) <= _but_for_supply(best)
            and (c := search.smaller(own)).smaller_but_for_blanks(choice)]
    if not some:
        return ""
    least = min(some, key=lambda c: (c.score.unsized, c.score.area, c.names))
    more = Counter(p["mpn"] for p in least.picks) - Counter(p["mpn"] for p in choice.picks)
    new = {k: v for k, v in least.blank.items() if k in more}
    lacks = sorted({w for v in new.values() for w in v.split(" or ")})
    if not new:
        return ""
    less = choice.score.area - least.score.area
    return (f"smaller parts were given and are not taken, only because no "
            f"{' or '.join(lacks)} is known for {listed(sorted(new))}"
            + (f": with {'them' if len(new) > 1 else 'it'} the area would be "
               f"{figure('area_mm2', less, best.currency)} less" if less > 0 else ""))


def _but_for_supply(s: Solution) -> int:
    """The status without what the prices and the stock leave open."""
    checks = [c.status for c in s.checks if not (
        c.metric in ("cost_per_board", "stock_boards") and c.status == "marginal")]
    return max(map(STATUS.index, [*checks, *["marginal"] * bool(s.findings.open),
                                  *["fails"] * bool(s.findings.fails)]), default=0)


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
                          choice.names, sizes), s, choice, search))
    _, best, choice, _ = min(runs, key=lambda r: r[0])
    by = spec.priorities
    area_first = by.index("area_mm2") < by.index("cost_per_board")
    if area_first and (text := _left_out(best, choice, [r[1:] for r in runs])):
        best.findings.left_out.append(text)
        best.findings.notes.append(text)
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
