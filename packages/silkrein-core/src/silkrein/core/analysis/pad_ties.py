"""Pads of one part tied together at the end of a route count as one end (#833).

A USB-C receptacle carries D+ on A6 and on B6 (D- on A7 and B7), so that the plug
works either way up, and the board joins the two pads beside the connector. That
join is a fork in the net's copper, and a forked net has no single path to measure.
:func:`merge_pad_ties` folds such a tie into the point where the route leaves it.

What is folded is narrow, because folding a branch that matters calls an unmatched
pair matched. ALL of these must hold; anything else is left as it was:

* the pads are on one footprint (not merely under one reference) and are ALL of its
  pads on the net;
* the copper that joins them, via barrels included, is no longer than
  :data:`PAD_TIE_LIMIT_MM` in total;
* nothing else is on that copper: no pad of another part, no stub;
* exactly one route leaves it. A part the net runs THROUGH (in on one pad, out on
  another) is no end: the signal travels that copper, so it stays in the length.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

#: The most copper, in mm, that may join the pads of a tie. Measured, not chosen
#: round: a tie drawn on one layer round the pad between (0.2 mm track and gap) comes
#: to 2.1-3.9 mm on 20 of the 22 USB-C receptacles in KiCad's library that have the
#: four pads (the other two set their rows 3.5 and 4.6 mm apart), and on this
#: repository's routed boards the ties made at the connector are 2.3-3.3 mm. The next
#: join there is 4.1 mm, through vias, then 6.4 mm and up: by then the copper is a
#: route of its own. A tie through a 1.6 mm board and back is about 6 mm, so it is NOT
#: folded: it could hide more skew than most length budgets allow.
PAD_TIE_LIMIT_MM = 4.0
#: Delay of the slowest line the limit is likely to be drawn on: an FR-4 inner layer
#: (epsilon_r 4.4). An outer layer is faster.
_SLOW_PS_PER_MM = 7.0
#: ``PAD_TIE_LIMIT_MM`` in time: the most skew a folded tie can hide.
PAD_TIE_LIMIT_PS = PAD_TIE_LIMIT_MM * _SLOW_PS_PER_MM

PAD_TIE_REASON = (
    f"pads of one part joined by at most {PAD_TIE_LIMIT_MM:g} mm of copper (at most "
    f"{PAD_TIE_LIMIT_PS:g} ps on FR-4) are one end of the route: that is as long as a "
    f"USB-C receptacle's A6/B6 or A7/B7 tie needs to be when drawn at its pads")


@dataclass(frozen=True)
class PadTie:
    """Pads folded into one end. ``copper_mm`` is all the copper joining them and
    ``farthest_mm`` the longest run from the join to one of them; neither is in the
    route's length."""
    pads: tuple[str, ...]
    join: tuple[float, float]
    copper_mm: float
    farthest_mm: float

    @property
    def name(self) -> str:
        return "+".join(self.pads)


def _is_tree(adj: dict) -> bool:
    return sum(len(near) for near in adj.values()) == 2 * (len(adj) - 1)


def _walk(adj: dict, start, inside=None) -> dict:
    """``{node: (the node before it, mm from start)}`` of the tree ``adj``."""
    seen, todo = {start: (None, 0.0)}, [start]
    while todo:
        node = todo.pop()
        for other, mm in adj[node].items():
            if other not in seen and (inside is None or other in inside):
                seen[other] = (node, seen[node][1] + mm)
                todo.append(other)
    return seen


def _joining(adj: dict, pads: list) -> tuple[set, float]:
    """The nodes of the copper that joins ``pads``, and its total length."""
    back = _walk(adj, pads[0])
    nodes, mm = {pads[0]}, 0.0
    for pad in pads[1:]:
        node = pad
        while node not in nodes:
            nodes.add(node)
            before = back[node][0]
            mm += adj[node][before]
            node = before
    return nodes, mm


def merge_pad_ties(adj: dict, pads: list, where) -> tuple[dict, list[str]]:
    """Fold each tie of the graph ``adj`` (``{node: {neighbour: mm}}``, changed in
    place) into the node the route leaves it by.

    ``pads`` are the net's parsed pads, which the nodes ``("pad", i)`` index, and
    ``where`` gives a node's board position. Returns ``({join node: PadTie}, [what
    would have been a tie but for its length])``."""
    ties: dict = {}
    too_long: list[str] = []
    if not _is_tree(adj):           # a loop has no one way through: nothing to fold
        return ties, too_long
    parts: dict[int, list] = defaultdict(list)
    for i, pad in enumerate(pads):
        if pad.part >= 0:
            parts[pad.part].append(("pad", i))
    for own in parts.values():
        if len(own) < 2 or any(p not in adj for p in own):
            continue
        nodes, mm = _joining(adj, own)
        exits = [n for n in nodes for other in adj[n] if other not in nodes]
        if len(exits) != 1 or any(n[0] == "pad" and n not in own for n in nodes):
            continue
        names = tuple(f"{pads[i].ref}.{pads[i].number}" for _, i in own)
        if mm > PAD_TIE_LIMIT_MM + 1e-6:
            too_long.append(f"{', '.join(names)} are joined by {mm:.2f} mm of copper, and "
                            f"only up to {PAD_TIE_LIMIT_MM:g} mm counts as one end")
            continue
        join = exits[0]
        reach = _walk(adj, join, nodes)
        ties[join] = PadTie(names, where(join), mm, max(reach[p][1] for p in own))
        for node in nodes - {join}:
            for other in adj.pop(node):
                if other in adj:
                    del adj[other][node]
    return ties, too_long


def tie_keys(ties: tuple[PadTie, ...], ps_per_mm: float) -> dict:
    """``{"merged_pads": [...]}`` of a measured leg, or ``{}``."""
    if not ties:
        return {}
    return {"merged_pads": [{
        "pads": list(t.pads), "measured_from_mm": [round(v, 3) for v in t.join],
        "joining_copper_mm": round(t.copper_mm, 3),
        "farthest_pad_mm": round(t.farthest_mm, 3),
        "farthest_pad_ps": round(t.farthest_mm * ps_per_mm, 2)} for t in ties]}


def tie_notes(net: str, ties: tuple[PadTie, ...]) -> list[str]:
    """What the reader of a leg's length has to know about its folded ends."""
    return [f"net {net!r}: pads {', '.join(t.pads)} are taken as one end and the length "
            f"starts where the route leaves them, at ({t.join[0]:g}, {t.join[1]:g}); up to "
            f"{t.farthest_mm:.3f} mm more to a pad is not in it" for t in ties]


def tie_rule(groups_report: list[dict]) -> dict:
    """The rule itself, for a report in which some leg had pads merged."""
    if not any("merged_pads" in leg for g in groups_report for leg in g["legs"]):
        return {}
    return {"pad_tie_rule": {"limit_mm": PAD_TIE_LIMIT_MM,
                             "limit_ps": round(PAD_TIE_LIMIT_PS, 1),
                             "why": PAD_TIE_REASON}}
