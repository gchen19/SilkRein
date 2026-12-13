"""SR-2949 — the escape lanes a back-side decoupler can block.

The fanout (KRT ``bga_fanout``) escapes a ball that takes a via down that via
and then out on a lower layer: on the SR-2549 fixtures (``design/router_bench/
2026-11-26-2949-escape-aware-pitch-first.md``) every via escape of the
LFBGA-100 leaves on B.Cu, from the via straight to the nearest edge of the ball
field with at most a short jog. KRT does not see a two-pad ``C*`` part as an
obstacle (it expects a later step to move it), so it lays that track across
a decoupler's pad, and the fanout's oracle then refuses the track, and the row
with it (``J3`` against ``C9.2`` on fixture a). The pitch-first plan packed the
caps nearer the balls, across more of those tracks, and the fanout kept fewer
escapes (b 85 / 100 against 93).

A **lane** is that track as a model predicts it: from the ball's escape via
site (``report_bga_escape``'s, the dogbone cell centre or the ball itself) to
the edge of the ball field nearest it, as wide as the ball's class track plus
its clearance on each side. A cap pad of another net closer than that to the
lane blocks it. The model has blind spots: it does not know which layer KRT
gives the escape (a lane on an inner layer is not blocked by a B.Cu pad), nor
the jog KRT may take onto a channel. It is a cost for the planner to minimise,
never a verdict; the fanout's own oracle and the routed board stay the verdict.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from . import decap_underside as du


@dataclass(frozen=True)
class Lane:
    ball: str
    net: str
    start: tuple[float, float]
    end: tuple[float, float]       # axis-aligned with ``start``
    keep_mm: float                 # track half-width + clearance

    def gap(self, land) -> float:
        """Distance from the lane's centre line to ``land``'s copper edge
        (``<= 0`` when they touch)."""
        x0, x1 = sorted((self.start[0], self.end[0]))
        y0, y1 = sorted((self.start[1], self.end[1]))
        cx, cy = land.local_at
        if land.round:
            dx, dy = max(x0 - cx, 0.0, cx - x1), max(y0 - cy, 0.0, cy - y1)
            return math.hypot(dx, dy) - land.size[0] / 2.0
        hw, hh = land.size[0] / 2.0, land.size[1] / 2.0
        dx = max(x0 - (cx + hw), 0.0, (cx - hw) - x1)
        dy = max(y0 - (cy + hh), 0.0, (cy - hh) - y1)
        return math.hypot(dx, dy)


def escape_lanes(ic, vs: dict | None, pitch: float) -> list[Lane]:
    """One lane per ball whose escape takes a via (site ``why == "escape"``),
    in the IC's frame: the via site to the nearest edge of the ball field
    (half a pitch past the outer balls)."""
    if not vs or not vs.get("sites"):
        return []
    balls = du._pads_local(ic)
    xs = [p[0] for p in balls.values()]
    ys = [p[1] for p in balls.values()]
    h = pitch / 2.0
    box = (min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h)
    classes = vs["classes"]
    out = []
    for s in vs["sites"]:
        if s.why != "escape":
            continue
        x, y = s.at
        reach = {"-x": x - box[0], "+x": box[2] - x, "-y": y - box[1], "+y": box[3] - y}
        side = min(reach, key=lambda k: (round(reach[k], 6), k))
        end = {"-x": (box[0], y), "+x": (box[2], y), "-y": (x, box[1]), "+y": (x, box[3])}[side]
        cls = classes.get(s.ball.cls) or classes["Default"]
        out.append(Lane(s.ball.num, s.ball.net, (x, y), end,
                        cls["track_width"] / 2.0 + cls["clearance"]))
    return out


def blocked_by(lands, lanes: list[Lane]) -> frozenset[str]:
    """The balls whose lane a pad of ``lands`` (a cap at a pose, IC frame)
    comes closer to than the lane keeps clear; a pad of the lane's own net
    never blocks it."""
    return frozenset(lane.ball for lane in lanes
                     if any(not (land.net and land.net == lane.net)
                            and lane.gap(land) < lane.keep_mm - 1e-6 for land in lands))
