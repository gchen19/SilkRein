"""Silkscreen body lines and the diode bracket of a generated footprint (#573).

Both keep the clearance of :mod:`.klc_marks` to every pad: the body outline is cut
where a pad comes near it, and the bracket runs around the cathode pad, so either
is still visible once the part is soldered.
"""
from __future__ import annotations

from collections.abc import Sequence

Box = tuple[float, float, float, float]
Segment = tuple[tuple[float, float], tuple[float, float]]

STROKE_MM = 0.12
PAD_CLEARANCE_MM = 0.2
#: From the body edge to the line's centre: half the fab line and half the silk.
BODY_OFFSET_MM = 0.11
#: Shorter pieces are dropped; they read as dirt.
MIN_PIECE_MM = 0.2


def _cut(lo: float, hi: float, gaps: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """``[lo, hi]`` without ``gaps``, long enough pieces only."""
    out, at = [], lo
    for a, b in sorted(gaps):
        if a > at:
            out.append((at, min(a, hi)))
        at = max(at, b)
        if at >= hi:
            break
    if at < hi:
        out.append((at, hi))
    return [(a, b) for a, b in out if b - a >= MIN_PIECE_MM]


def body_outline(body: Box, keep_off: Sequence[Box], *,
                 clearance: float = PAD_CLEARANCE_MM) -> list[Segment]:
    """The body box as silk lines, cut ``clearance`` away from every ``keep_off``."""
    x0, y0, x1, y1 = (body[0] - BODY_OFFSET_MM, body[1] - BODY_OFFSET_MM,
                      body[2] + BODY_OFFSET_MM, body[3] + BODY_OFFSET_MM)
    grow = clearance + STROKE_MM / 2 + 0.001
    grown = [(b[0] - grow, b[1] - grow, b[2] + grow, b[3] + grow) for b in keep_off]
    out: list[Segment] = []
    for y in (y0, y1):
        gaps = [(b[0], b[2]) for b in grown if b[1] < y < b[3]]
        out += [((a, y), (b, y)) for a, b in _cut(x0, x1, gaps)]
    for x in (x0, x1):
        gaps = [(b[1], b[3]) for b in grown if b[0] < x < b[2]]
        out += [((x, a), (x, b)) for a, b in _cut(y0, y1, gaps)]
    return [((round(a[0], 3), round(a[1], 3)), (round(b[0], 3), round(b[1], 3))) for a, b in out]


def cathode_bracket(body: Box, cathode: Box, anode: Box) -> list[Segment]:
    """Three lines around the cathode pad (on -X): a bar beyond its outer edge and
    two arms back to the anode pad's inner edge, outside the pads and the body."""
    off = PAD_CLEARANCE_MM + STROKE_MM / 2
    x = round(min(cathode[0] - off, body[0] - BODY_OFFSET_MM), 3)
    top = round(min(cathode[1] - off, body[1] - BODY_OFFSET_MM), 3)
    bottom = round(max(cathode[3] + off, body[3] + BODY_OFFSET_MM), 3)
    end = round(max(anode[0], cathode[2]), 3)
    # an anode pad wider than the cathode's must not be reached
    if top > anode[1] - off or bottom < anode[3] + off:
        end = round(min(end, anode[0] - off), 3)
    return [((x, top), (x, bottom)), ((x, top), (end, top)), ((x, bottom), (end, bottom))]


def draw_silk(fp, segments: Sequence[Segment]) -> None:
    from silkroute.parts.footprints.writer import Line
    for a, b in segments:
        fp.append(Line(start=list(a), end=list(b), layer="F.SilkS", width=STROKE_MM))


__all__ = ["STROKE_MM", "body_outline", "cathode_bracket", "draw_silk"]
