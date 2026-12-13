"""The corridor punched through a keep-out so an ``allow_nets`` net reaches its
own pad inside it: one rule the board emitter (which punches it) and the
layout-rules reader (which predicts it) share.

Moved out of ``kicad_mcp.authoring.pcb.board_features`` by SR-3091, so analysis
can ask it without importing the board emitter. ``board_features`` re-exports
both names under their old private spellings.
"""
from __future__ import annotations

# SR-547 ask 1c — width of the corridor punched through a keep-out so an
# ``allow_nets`` net can reach its own pad inside the region. Wide enough for a
# default 0.25 mm track plus 0.2 mm clearance on both sides, with margin; the
# corridor is a *routing* affordance only — the ``.kicad_dru`` rule is what
# actually decides who is allowed in there.
KEEPOUT_ALLOW_CORRIDOR_MM = 1.0


def corridor_rect(
    px: float, py: float, region: tuple[float, float, float, float],
    outside: list[tuple[float, float]], half: float,
) -> list[float]:
    """One axis-aligned corridor from ``(px, py)`` to a ``region`` edge.

    The exit edge is chosen by the dominant component of the vector from the pad
    to the centroid of that net's copper *outside* the region — that's the
    direction the feed actually arrives from. With no outside copper to aim at,
    the nearest edge wins (shortest wall breach).

    The corridor overshoots the pad centre by ``half`` on the closed end, so the
    pad sits centred in a clear ``2·half`` box rather than on the corridor's
    lip — a trace has to be able to *land* on it, not just touch it.
    """
    lo_x, lo_y, hi_x, hi_y = region
    if outside:
        cx = sum(p[0] for p in outside) / len(outside)
        cy = sum(p[1] for p in outside) / len(outside)
        dx, dy = cx - px, cy - py
        horizontal = abs(dx) >= abs(dy)
        positive = (dx >= 0) if horizontal else (dy >= 0)
    else:
        d = {"x-": px - lo_x, "x+": hi_x - px,
             "y-": py - lo_y, "y+": hi_y - py}
        pick = min(d, key=lambda k: d[k])
        horizontal = pick.startswith("x")
        positive = pick.endswith("+")
    def _clamp(v, lo, hi):
        return max(lo, min(hi, v))

    if horizontal:
        span = (px - half, hi_x) if positive else (lo_x, px + half)
        return [_clamp(min(span), lo_x, hi_x), _clamp(py - half, lo_y, hi_y),
                _clamp(max(span), lo_x, hi_x), _clamp(py + half, lo_y, hi_y)]
    span = (py - half, hi_y) if positive else (lo_y, py + half)
    return [_clamp(px - half, lo_x, hi_x), _clamp(min(span), lo_y, hi_y),
            _clamp(px + half, lo_x, hi_x), _clamp(max(span), lo_y, hi_y)]
