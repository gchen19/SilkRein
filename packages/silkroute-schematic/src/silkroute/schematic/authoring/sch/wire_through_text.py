"""SR-3292 — a FOREIGN wire drawn through a piece of text, priced per crossing.

``pair_classify`` prices a wire against text by shared bbox AREA against the
0.5 mm² cosmetic gate. A wire box is ~0.1 mm thick, so a wire straight through
a 1.27 mm label shares ~0.18 mm²: a ``sub_threshold_graze``, COSMETIC, however
many words it strikes. SR-2210 (collinear run) and SR-2461 (perpendicular, plain
labels) report it, but as SOFT reporters outside ``score_pool``, so no refine
frame and no selector frame could act on it. On SR-3000's round-4 ksz8081 one MDC
wire runs down U1's label column through nine labels, every one COSMETIC.

This detector reports one HARD ``wire_through_text`` per (wire segment, text)
pair whose segment runs through the text's pool box for more than
:data:`MIN_RUN_MM`, where the wire is FOREIGN to the text:

* a net name (plain / global / hierarchical label, power glyph): the wire is
  not on that net and does not end on the name's anchor;
* a pin's name / number (``PIN_TEXT``): the wire does not end on that pin
  (within :data:`PIN_END_EPS_MM` of the text anchor, which sits at the tip);
* a part's Reference / Value caption (``FREE_TEXT``): any wire.

It is a COUNT by crossing, not an area, and it is HARD because a word with a
line through it reads as being ON that line (the label reads as naming the
foreign net). Measured on 8 sheets (SR-3292): priced in every frame it takes
wire-through-label crossings 55 -> 18 and production LETHAL 13 -> 6; a larger
clearance margin (0.5 mm) bought nothing further.

Switch: :data:`IN_EVERY_FRAME`. ``score_pool`` and ``score_schematic`` read it
when their ``detect_wire_through_text`` argument is ``None`` (the default), so
the refine frames, the lever selector, the ship checks and every reader see one
rule — SR-1548 measured what a reader-only rule buys: nothing ships differently.

With the switch on, ``score_pool`` ALSO prices the LETHAL wire kinds
(``detect_overlay_short``, ``detect_wire_over_pin_stub``,
``detect_wire_body_lethal``) in every frame. Measured (SR-3292, 8 sheets, single
pass): this rule alone left production LETHAL at 6 and, combined with any further
label-clearance pricing, rose it to 19-29 — the refine bought text clearance with
inter-net wire crossings and pin-stub rakes its frame did not price. With both:
wire-through-label 55 -> 18, LETHAL 13 -> 5.

OFF by default — the blind judge (SR-3292, Opus both orders, 80 routine emit
goldens at their recorded combos, 4 clean controls): head 24, tie 16, base 40.
On main's shipped goldens the rule finds only 3 strikes (all pin numbers), yet
it moves 79 of 101: the hits it prices are in INTERMEDIATE refine frames (power
glyph stubs past pin numbers) that never reach the shipped sheet, and steering
around them costs the glyph conventions the judge reads (29 of the 40 base wins
name a sideways ground or a flag crammed onto a pin number). On dense sheets
(the 8 in SR-3292) it removes real strikes; a ship-frame-only or label-only scope
is the next thing to measure, not a re-tune of this one.
"""
from __future__ import annotations

from collections.abc import Iterator

from .boundary_score_model import Tier, Violation, ViolationKind, _wire_endpoints
from .obstacle_pool import Kind, ObstaclePool

#: Read by ``score_pool`` / ``score_schematic`` when a caller passes no explicit
#: ``detect_wire_through_text``. One switch so every frame agrees.
IN_EVERY_FRAME: bool = False

#: A run shorter than this through a text box is a corner touch, not a strike.
MIN_RUN_MM = 0.05
#: A wire ending this close to a pin's text anchor is that pin's own wire.
PIN_END_EPS_MM = 0.6
#: A wire ending this close to a net name's anchor is that name's own wire.
ANCHOR_EPS_MM = 0.05

_NAMED = frozenset({Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL, Kind.POWER_SYMBOL})
_TEXT = _NAMED | {Kind.FREE_TEXT, Kind.PIN_TEXT}


#: Round 2 scope knobs (SR-3292). The round-1 judge failed because the rule fired in
#: INTERMEDIATE refine frames on pin numbers that never reach the shipped sheet.
#: ``IN_SHIP_FRAMES``: price it where a whole serialized sheet is scored
#: (``score_schematic``: the selector's shipped lex, ship guards, readers) but not
#: in the in-memory refine frames (``score_pool`` called directly).
IN_SHIP_FRAMES: bool = False
#: Which texts count: "all" (net names, captions, pin text), "labels_captions"
#: (no pin text), or "labels" (plain / global / hierarchical net labels only).
TEXT_SCOPE: str = "all"
#: With ``IN_EVERY_FRAME``, also price the LETHAL wire kinds in ``score_pool``.
LETHAL_WIRES_IN_EVERY_FRAME: bool = True

_SCOPES = {
    "all": None,  # filled below
    "labels_captions": frozenset({Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL,
                                  Kind.POWER_SYMBOL, Kind.FREE_TEXT}),
    "labels": frozenset({Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL}),
}


def resolve(flag: bool | None) -> bool:
    """An explicit caller choice wins; ``None`` follows :data:`IN_EVERY_FRAME`."""
    return IN_EVERY_FRAME if flag is None else bool(flag)


def resolve_ship(flag: bool | None) -> bool | None:
    """``score_schematic``'s choice: explicit wins; ``None`` is on when either
    switch is, else left ``None`` for ``score_pool`` to resolve."""
    if flag is not None:
        return bool(flag)
    return True if (IN_EVERY_FRAME or IN_SHIP_FRAMES) else None


def _scope() -> frozenset:
    return _SCOPES.get(TEXT_SCOPE) or _TEXT


def _norm(b):
    x0, y0, x1, y1 = b
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def run_through_box(p, q, box) -> float:
    """Length of segment ``p``-``q`` inside axis-aligned ``box`` (Liang-Barsky)."""
    x0, y0, x1, y1 = box
    dx, dy = q[0] - p[0], q[1] - p[1]
    t0, t1 = 0.0, 1.0
    for pp, qq in ((-dx, p[0] - x0), (dx, x1 - p[0]), (-dy, p[1] - y0), (dy, y1 - p[1])):
        if pp == 0:
            if qq < 0:
                return 0.0
            continue
        t = qq / pp
        if pp < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return 0.0
    return (t1 - t0) * (dx * dx + dy * dy) ** 0.5


def _near(p, q, eps: float) -> bool:
    return abs(p[0] - q[0]) < eps and abs(p[1] - q[1]) < eps


def _own(text, ep, nets: frozenset) -> bool:
    if text.kind in _NAMED:
        return (text.name in nets or _near(ep[0], text.anchor, ANCHOR_EPS_MM)
                or _near(ep[1], text.anchor, ANCHOR_EPS_MM))
    if text.kind is Kind.PIN_TEXT:
        return (_near(ep[0], text.anchor, PIN_END_EPS_MM)
                or _near(ep[1], text.anchor, PIN_END_EPS_MM))
    return False


def detect_wire_through_text(pool: ObstaclePool,
                             wire_nets_by_uuid: dict | None) -> Iterator[Violation]:
    """HARD ``wire_through_text``, one per (foreign wire segment, text) strike."""
    wnets = wire_nets_by_uuid or {}
    wires = []
    for w in pool.iter_kind(Kind.WIRE_SEGMENT):
        ep = _wire_endpoints(w)
        if ep is not None:
            wires.append((w, ep, _norm(w.bbox)))
    if not wires:
        return
    scope = _scope()
    for text in pool.iter_obstacles():
        if text.kind not in scope:
            continue
        box = _norm(text.bbox)
        for w, ep, wb in wires:
            if wb[2] < box[0] or wb[0] > box[2] or wb[3] < box[1] or wb[1] > box[3]:
                continue
            if _own(text, ep, wnets.get(w.uuid, frozenset())):
                continue
            run = run_through_box(ep[0], ep[1], box)
            if run <= MIN_RUN_MM:
                continue
            yield Violation(
                tier=Tier.HARD,
                kind=ViolationKind.WIRE_THROUGH_TEXT,
                items=(w.uuid, text.uuid),
                overlap_area_mm2=0.0,
                location=text.anchor,
                description=(f"a foreign wire runs {run:.2f} mm through "
                             f"{text.kind.value} '{text.name}'"),
            )
