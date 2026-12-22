"""SR-2761 — a candidate route that leaves a pin tip back INTO the pin.

The reporter ``sch.wire_along_own_pin`` (SR-2755) prices a wire drawn from a pin's
tip back along the pin line towards the body, with the net turning away at the
inner end: electrically fine, but the net reads as leaving the part's body.

The emitter made that shape at its corner choices. An L between a pin tip and
some point off the pin's axis has two corners; one of them lies ON the pin line
whenever the far point is "behind" the tip (nearer the body along the pin axis).
The candidate fans (``routing._candidates``) list HV before VH, and every
consumer broke the tie by that order, so half the time the corner landed on the
pin line. The common trigger is a part nudge that drags a wire end with the pin
(``legibility_refine._translate_cap`` / ``glue_occupancy._translate``): the drag
leaves a diagonal from the new tip to the old corner, and ``orthogonalize_wires``
then rebuilt the L through the OLD tip — now inside the moved pin.

:func:`retrace_count` is the key term: how many of a polyline's two ends sit on a
pin tip and leave it heading back towards that pin's body. ``orthogonalize_wires``
ranks it after ``body_cut`` and ``diff_overlap`` and before crossings, so a
retrace-free corner that cuts a body or doubles a foreign net is never preferred
for it.

Measured and left out (SR-2822): telling the power-rail router, the wire-net hop
router, the comb rail or the floating-pin repair router, holding retraces to the
end of the shared hygiene fans, or refusing them in the uncross pass. Each
cleared a site and cost more elsewhere — SOFT on four op-amp sheets (rail),
LETHALs on adp5052 / lm2662 (hops), a comb rail on lm2662's N_CAPM row the blind
judge preferred less (comb), lmr33630's generic-fallback HARD 1 -> 3 on the
legibility floor even as the LAST tie-break (repair), a tps56a37 HARD (fans), and
a power-glyph pierce on tps65263 under the ``label_outward_justify`` lever
(uncross: the crossing it kept).

A consumer that is not told the pins gets 0 everywhere and is byte-identical.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

_XY = tuple[float, float]

#: Coordinate key precision of an ``outward`` map (the ``_pin_outward_at`` shape).
_KEY_DIGITS = 3

#: Shortest inward leg that counts. The reporter wants at least half the pin line
#: covered (``wire_along_own_pin.ALONG_MIN_FRACTION``); on the 2.54-3.81 mm pins of
#: the passives it fires on, every golden site was a 2.54 mm leg. A one-grid
#: (1.27 mm) step inside the tip is under the reporter's bar, and steering away
#: from it only re-shaped clean sheets (max38641 grew a parallel same-net run,
#: judged worse) — so it is not counted.
MIN_INWARD_MM = 1.5


def _key(p: _XY) -> tuple[float, float]:
    return (round(p[0], _KEY_DIGITS), round(p[1], _KEY_DIGITS))


def leaves_inward(end: _XY, nxt: _XY, outward: _XY | None) -> bool:
    """Does the segment ``end → nxt`` leave ``end`` against ``outward`` — back
    towards the body of the pin whose tip ``end`` is — by at least
    :data:`MIN_INWARD_MM`?"""
    if outward is None:
        return False
    dx, dy = nxt[0] - end[0], nxt[1] - end[1]
    return dx * outward[0] + dy * outward[1] <= -MIN_INWARD_MM


def retrace_count(points: Sequence[_XY], outward_at: Mapping | None = None, *,
                  esc_a: _XY | None = None, esc_b: _XY | None = None) -> int:
    """Ends of ``points`` that leave their pin tip inward (0, 1 or 2).

    The pin at an end is named either by ``esc_a`` / ``esc_b`` (the body→tip unit
    vector, the ``MazeRouter`` convention) or looked up in ``outward_at`` (tip
    coordinate rounded to 3 dp → body→tip unit vector). A zero-length first or
    last segment is skipped to the next distinct vertex."""
    pts = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
    if len(pts) < 2:
        return 0
    om = outward_at or {}
    oa = esc_a if esc_a is not None else om.get(_key(pts[0]))
    ob = esc_b if esc_b is not None else om.get(_key(pts[-1]))
    return int(leaves_inward(pts[0], pts[1], oa)) + int(leaves_inward(pts[-1], pts[-2], ob))


def live_pin_outward_at(circuit, pin_xy, pin_outward) -> dict:
    """``{tip rounded to 3 dp: body→tip unit vector}`` for every netted pin, read
    from the LIVE part poses (``pin_xy`` / ``pin_outward`` close over ``parts``),
    so a pin a nudge moved is keyed at its new tip — the one the dragged wire
    end now sits on. A pin either callable cannot place is left out."""
    out: dict = {}
    for net in circuit.nets:
        for r, pad in net.nodes:
            try:
                xy, ow = pin_xy(r, pad), pin_outward(r, pad)
            except Exception:
                continue
            if xy is not None and ow is not None:
                out[_key(xy)] = ow
    return out

