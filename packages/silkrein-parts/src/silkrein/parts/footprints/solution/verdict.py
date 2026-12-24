"""#595 — solutions held to the limits, and put in order.

A solution **fails** for what is certain: a limit that the known parts alone already break, a
regulator that cannot do the job, a part that does not carry its current, stock that is not
there. It is **marginal**, *not shown*, while something that could still break it is not
known. A total that is only a lower bound can fail an upper limit and never pass one.

The order goes by the status, then by each priority in turn. In a priority whose total is a
lower bound for one solution and known for another, the known one comes first, whatever the
bound: an incomplete list is cheap because it is incomplete. Two lower bounds say nothing
about each other and count as equal, so the next priority decides. Solutions that are equal in
all of this stand in the order of their names, which says nothing: they share a rank, and where
none comes first, none has one (#724).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from silkrein.parts.footprints.compare.words import listed, sentence
from silkrein.parts.footprints.triage_units import _le

from .bill import Line
from .inputs import Candidate, Spec
from .needs import Findings, Needs
from .stage import Stage
from .totals import Total, Totals

STATUS = ("meets", "marginal", "fails")
WORDS = {"cost_per_board": "cost per board", "area_mm2": "summed courtyard area",
         "height_mm": "height", "part_count": "part count", "stock_boards": "stock"}


@dataclass
class Check:
    """One limit against one solution."""

    metric: str
    limit: float
    status: str
    text: str


@dataclass
class Solution:
    candidate: Candidate
    lines: list[Line]
    totals: Totals
    needs: Needs
    findings: Findings
    coil: object
    checks: list[Check]
    currency: str
    wants: dict[str, float] = field(default_factory=dict)   # see bill.Builder

    @property
    def status(self) -> str:
        found = ["fails"] * bool(self.findings.fails) + ["marginal"] * bool(self.findings.open)
        return max([c.status for c in self.checks] + found, key=STATUS.index, default="meets")

    @property
    def name(self) -> str:
        return self.candidate.name

    @property
    def stage(self) -> Stage | None:
        return self.needs.stage

    def failures(self) -> list[str]:
        return [*(c.text for c in self.checks if c.status == "fails"), *self.findings.fails]

    def unshown(self) -> list[str]:
        return [*(c.text for c in self.checks if c.status == "marginal"), *self.findings.open]


def figure(metric: str, value: float, currency: str) -> str:
    """``12.4 mm²``; a cost with what is needed to tell two of them apart."""
    if metric == "cost_per_board":
        return f"{value:.4g} {currency}" if value < 1 else f"{value:.2f} {currency}"
    if metric == "stock_boards":
        return f"{value:,.0f} boards"
    if metric == "part_count":
        return f"{value:g} part{'' if value == 1 else 's'}"
    return f"{value:.4g} {'mm²' if metric == 'area_mm2' else 'mm'}"


def said(metric: str, t: Total, currency: str) -> str:
    """A total in words, with ``at least`` where it is only that."""
    if t.value is None:
        return "unknown"
    bound = "at most " if metric == "stock_boards" else "at least "
    return (bound if t.at_least else "") + figure(metric, t.value, currency)


def _few(names: list[str]) -> str:
    more = len(names) - 4
    return listed(names[:4] + ([f"{more} more"] if more > 0 else []))


def _check(metric: str, limit: float, t: Total, totals: Totals, currency: str,
           boards: int) -> Check:
    stock = metric == "stock_boards"
    name, bound = WORDS[metric], figure(metric, limit, currency)
    broken = t.value is not None and (t.value < limit if stock else not _le(t.value, limit))
    if broken:
        text = {"height_mm": f"{t.of} is {figure(metric, t.value or 0, currency)} high, above the "
                             f"limit of {bound}",
                "stock_boards": f"the stock of {t.of} is enough for "
                                f"{figure(metric, t.value or 0, currency)}, and {bound} are "
                                f"asked for"}.get(
            metric, f"the {name} is {said(metric, t, currency)}, above the limit of {bound}")
        return Check(metric, limit, "fails", text)
    if stock and limit > 0:
        # enough pieces, and yet no order: every vendor's minimum is above its stock
        short = [p for p in totals.purchases
                 if (p.boards or 0) >= boards and not p.plan["covered"]]
        if short:
            return Check(metric, limit, "fails",
                         f"no order for {short[0].lines[0].name} covers the build within the "
                         f"vendors' minimum orders")
    if t.at_least and (not stock or limit > 0):
        what = "is unknown" if t.value is None else f"is {said(metric, t, currency)}"
        return Check(metric, limit, "marginal",
                     f"the {name} {what}, so " + (
                         f"enough for {bound} is not shown" if stock else
                         f"the limit of {bound} is not shown to be kept")
                     + f"; not known for {_few(t.unknown)}")
    return Check(metric, limit, "meets", f"the {name} is {said(metric, t, currency)}, "
                                         f"{'and' if stock else 'within'} {bound}"
                                         f"{' are asked for' if stock else ''}")


def check_limits(spec: Spec, totals: Totals, currency: str) -> list[Check]:
    return [_check(m, limit, totals.metric(m), totals, currency, spec.build.boards)
            for m, limit in sorted(spec.limits.items())]


# --- the order --------------------------------------------------------------

def _axis(s: Solution, metric: str) -> tuple[bool, float]:
    t = s.totals.metric(metric)
    if t.value is None or t.at_least:
        return True, 0.0
    return False, -t.value if metric == "stock_boards" else t.value


def _key(s: Solution, priorities: tuple[str, ...]) -> tuple:
    return (STATUS.index(s.status), *(_axis(s, m) for m in priorities))


def in_order(solutions: list[Solution], priorities: tuple[str, ...]) -> list[Solution]:
    """The solutions that do not fail, best first, then those that do."""
    return sorted(solutions, key=lambda s: (_key(s, priorities), s.name))


def ranks(ordered: list[Solution], priorities: tuple[str, ...]) -> dict[str, int]:
    """The place of each solution that has one, by its name. Equals share the first of theirs."""
    if leader(ordered, priorities)[0] is None:
        return {}
    keys = [_key(s, priorities) for s in ordered]
    return {s.name: keys.index(k) + 1 for s, k in zip(ordered, keys, strict=True)
            if s.status != "fails"}


def level_with(first: Solution, ordered: list[Solution], priorities: tuple[str, ...]) -> str:
    """A sentence for the headline that names those that nothing asked puts after ``first``."""
    names = [s.name for s in ordered
             if s is not first and _key(s, priorities) == _key(first, priorities)]
    return (f"Nothing asked separates it from {_few(names)}: the order is that of the names."
            if names else "")


def _against(first: Solution, s: Solution, metric: str) -> str | None:
    """How two solutions differ in one metric; ``None`` where they do not."""
    a, b = first.totals.metric(metric), s.totals.metric(metric)
    if _axis(first, metric) == _axis(s, metric):
        return None
    name = WORDS[metric]
    ours, theirs = (said(metric, t, first.currency) for t in (a, b))
    if not b.at_least:
        return f"its {name} is {theirs}, against {ours} for {first.name}"
    text = f"its {name} is not fully known ({theirs}, against {ours} for {first.name})"
    if b.value is None or metric == "stock_boards":
        return text
    return text + ("; it is above that in any case" if b.value > (a.value or 0) else
                   "; complete, it may be lower or higher")


def _could_lead(first: Solution, s: Solution, metric: str) -> bool:
    """Could ``s``, whose total is only a bound, be ahead of ``first`` once it is complete?"""
    a, b = first.totals.metric(metric), s.totals.metric(metric)
    if a.value is None or a.at_least or not b.at_least:
        return False
    if b.value is None:
        return True
    return b.value > a.value if metric == "stock_boards" else b.value < a.value


def by_default(first: Solution, ordered: list[Solution], priorities: tuple[str, ...],
               ) -> tuple[str, str]:
    """``(a sentence for the headline, what to supply)`` where ``first`` may be first only
    because what the others come to is not fully known; else two empty strings."""
    others = [s for s in ordered if s is not first and s.status == first.status]
    for metric in priorities:
        if rivals := [s for s in others if _could_lead(first, s, metric)]:
            break
        if any(_axis(s, metric) != _axis(first, metric) for s in others):
            return "", ""               # it is first in this by figures that are known
    else:
        return "", ""
    name, currency = WORDS[metric], first.currency
    bounds = [f"{s.name} ({said(metric, s.totals.metric(metric), currency)})" for s in rivals]
    head = (f"That may be only because its {name} is fully known "
            f"({said(metric, first.totals.metric(metric), currency)}): complete, "
            f"{_few(bounds)} could come first.")
    lacks = [f"for {s.name}: {_few(s.totals.metric(metric).unknown)}" for s in rivals]
    return head, f"To settle the {name}, find it {'; '.join(lacks)}"


def why_after(first: Solution, s: Solution, priorities: tuple[str, ...]) -> list[str]:
    """Why ``s`` is not the first choice."""
    if s.status == "fails":
        return [sentence(t) for t in s.failures()]
    out = []
    if s.status != first.status:
        out.append(f"it is not shown to meet everything asked, and {first.name} is")
    else:
        found = next((t for m in priorities if (t := _against(first, s, m))), None)
        out.append(found or f"nothing asked separates it from {first.name}: the order is that of "
                            f"the names")
    return [sentence(t) for t in (*out, *s.unshown())]


def leader(ordered: list[Solution], priorities: tuple[str, ...]) -> tuple[Solution | None, str]:
    """``(the best, why there is none)``. Where the first priority is unknown for every
    solution that is left, no one is the best."""
    left = [s for s in ordered if s.status != "fails"]
    if not left:
        return None, "None of these solutions fits what is asked."
    top = left[0]
    if _axis(top, priorities[0])[0] and len(left) > 1:
        return None, (f"No solution comes first: the {WORDS[priorities[0]]} is not fully known "
                      f"for any that could.")
    return top, ""


__all__ = ["STATUS", "WORDS", "Check", "Solution", "by_default", "check_limits", "figure",
           "in_order", "leader", "level_with", "ranks", "said", "why_after"]
