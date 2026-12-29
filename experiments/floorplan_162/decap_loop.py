"""An independent decap grader: it reads the saved board and shares no code with the engine's cost.

For every IC supply pin on a rail, distinct bypass capacitors are matched one to one (optimal
assignment); a row is pin-to-cap, and pin-to-cap plus cap-ground-to-IC-ground.
"""

from __future__ import annotations

import math
import re
import statistics

from scipy.optimize import linear_sum_assignment
from silkrein.analysis.analysis.rail_names import classify_net, is_ground_name


def _leaf(net):
    return (net or "").rsplit("/", 1)[-1]


def decap_rows(board) -> tuple[int, float | None, float | None]:
    """``(matched pins, median pin-to-cap mm, median loop mm)``."""
    ground = {q.net for q in board.pads if q.net and is_ground_name(_leaf(q.net))}
    caps, pins = {}, {}
    for ref, part in board.parts.items():
        pads = [q for q in part.pads if q.net]
        gnd = [q.at for q in pads if q.net in ground]
        hot = [q for q in pads if q.net not in ground]
        if re.match(r"C\d", ref) and len(gnd) == 1 and len(hot) == 1:
            caps.setdefault(hot[0].net, []).append((hot[0].at, gnd[0]))
        elif re.match(r"(U|IC)\d", ref) and gnd:
            for q in hot:
                pins.setdefault(q.net, []).append((q.at, gnd))
    near, loop = [], []
    for net in sorted(caps):
        if classify_net(_leaf(net)) != "power" or net not in pins:
            continue
        cost = [
            [math.dist(p, c) + min(math.dist(g, x) for x in grounds) for c, g in caps[net]]
            for p, grounds in pins[net]
        ]
        for i, j in zip(*linear_sum_assignment(cost), strict=True):
            loop.append(cost[i][j])
            near.append(math.dist(pins[net][i][0], caps[net][j][0]))
    return (
        (len(near), round(statistics.median(near), 2), round(statistics.median(loop), 2))
        if near
        else (0, None, None)
    )
