"""Equal chips look equal: every box of one part on a sheet has its pins in the same places.

The sides of a box follow the nets of the chip (:mod:`.sides`), so two chips of one part would
come out differently where one has its enable pin on the supply and the other on a resistor. One of
their plans serves for all, and the search leaves its order alone (``Model.settled``): the chips
may stand in parts of the sheet that are searched one by one.
"""

from __future__ import annotations

from collections import defaultdict

from .box import BoxPlan, in_order

_WAY = {"left": "L", "right": "R", "up": "U", "down": "D"}
_WHY = "equal chips look the same"


def equals(parts, refs):
    """The groups of ``refs`` that are one part: the same symbol in the spec and the same value."""
    groups = defaultdict(list)
    for ref in refs:
        if parts[ref].value:
            groups[parts[ref].symbol, parts[ref].value].append(ref)
    return [sorted(g) for g in groups.values() if len(g) > 1]


def settle(m):
    """Give equal chips one plan. Returns their references."""
    settled = set()
    for group in equals(m.d.parts, m.strip):
        plans = [p for r in group if _serves(m, p := m.plan[r], group)]
        if not plans:  # one of them has a pin wired that no plan of the others shows
            continue
        best = min(plans, key=lambda p: (_trouble(m, p, group), group.index(p.ref)))
        gaps = {}
        for r in group:
            for at, more in m.plan[r].gaps.items():
                gaps[at] = max(more, gaps.get(at, 0))
        for r in group:
            m.plan[r] = _worn_by(m, best, r, gaps)
            _note_strays(m, r)
        settled.update(group)
    return settled


def spread_alike(m):
    """The same room between two pin rows of equal chips: the widest that one of them needs."""
    for group in equals(m.d.parts, sorted(m.settled)):
        gaps = {}
        for r in group:
            for at, more in m.plan[r].gaps.items():
                gaps[at] = max(more, gaps.get(at, 0))
        for r in group:
            m.plan[r] = m.plan[r].spaced(gaps)


def _drawn(plan):
    return {p for side in plan.side.values() for p, _n in side}


def _serves(m, plan, group):
    """The same pads, and every pin that is wired at one of the chips is on show."""
    return all(
        set(m.plan[r].pads) == set(plan.pads)
        and {p for p in plan.pads if m.d.net_of.get((r, p))} <= _drawn(plan)
        for r in group
    )


def _trouble(m, plan, group):
    """How badly the plan suits all of them: a signal at the top or the bottom, then a pin on
    another side than the chip's own plan has it."""
    out = 0
    for r in group:
        own = {p: s for s, row in m.plan[r].side.items() for p, _n in row}
        for s, row in plan.side.items():
            for p, _n in row:
                n = m.d.net_of.get((r, p))
                out += 3 * (s in "UD" and bool(n) and m.cls[n] == "S") + (own.get(p, s) != s)
    return out


def _by_number(plan, side):
    """The pads of one side, A0 A1 A2 ... in that order by the names of the pins: their nets may
    count differently at each chip."""
    row = [(p, plan.names.get(p)) for p, _n in plan.side[side]]
    return [p for p, _name in (in_order(row) if side in "LR" else row)]


def _worn_by(m, plan, ref, gaps):
    """The plan with the nets of another chip."""
    own = m.plan[ref]
    rows = ([(p, m.d.net_of.get((ref, p))) for p in _by_number(plan, s)] for s in "LRUD")
    return BoxPlan(ref, own.value, own.pads, *rows, gaps, own.names, own.types)


def _note_strays(m, ref):
    """Say why a pin is not on its usual side."""
    side = {p: s for s, row in m.plan[ref].side.items() for p, n in row if n}
    for p, usual in m.reading.sides(ref).items():
        if side.get(p, _WAY.get(usual)) != _WAY.get(usual):
            m.strays.setdefault((ref, p), _WHY)
        else:
            m.strays.pop((ref, p), None)
