"""SR-1626 item 2 — a NAMELESS foreign wire drawn across a power glyph's ink.

``WIRE_OVER_POWER_GLYPH`` (the ``detect_overlay_short`` family) prices a foreign
wire across a rail glyph as the visual short it reads as. Under ink pricing it has
one deliberate hole (SR-1536, ``pair_classify._foreign_wire_over_glyph``): a wire no
label or glyph COLOURS has an unknown net, and "unknown is not different" — four
hand references carried a ``wire ''`` grazing a GND glyph's bbox, and calling those
LETHAL was wrong. So every wire of a net drawn purely as wires (no label, no
power symbol — 24 % of declared nets ship that way, SR-1001) is invisible to it.

led_single_source's ``{}`` sheet is the case SR-1548's two-judge baseline caught at
high confidence: the PA0 net (U1.5 to R1, wires only) runs straight through the
point where the +3V3 PWR_FLAG's stem meets its diamond, so the stem appears to tie
PA0 to the +3V3 junction below it. kicad-cli's netlist keeps them apart; both
judges read a short; the production lens priced nothing.

The net of such a wire is not unknowable when the caller has the spec: the wire's
connected component ends on pin tips, and the spec says which net each pin is on.
This module prices the hole on exactly that proof:

* the wire is UNCOLOURED (a coloured foreign wire is already WIRE_OVER_POWER_GLYPH,
  so the two can never double-count);
* its component touches at least one pin the spec places on a net, and none of
  those nets is the glyph's own (its name, or a spec net on the glyph's anchor
  component) — spec-less, nothing is proven and nothing fires;
* it does not end on the glyph's anchor (that is the glyph's connection);
* it crosses the glyph's INK, not its keep-out bbox: a PWR_FLAG on the stem and
  diamond KiCad draws (``pwr_flag_glyph_ink``), touching counting — a line through
  the stem's tip reads as joined to it; any other glyph on
  ``boundary_score._power_glyph_ink_box``, interior entry required (the rule
  WIRE_OVER_POWER_GLYPH uses, on the narrower box).

REPORTER-ONLY. ``score_schematic(detect_unnamed_glyph_short=True)`` runs it, and
only in the INK frame (``detect_ink_overlaps`` and ``detect_overlay_short`` both
on): with ink off the pairwise rule already prices an uncoloured wire, and every
emission-deciding ``diagnose`` call pins ink off — so this never reaches a
selector, rescue, ship-guard or refine gate. It is ON in the eyeball lens
(``schematic_inspect.EYEBALL_SCORE_KWARGS`` / ``corpus_render.diagnose``) and OFF in
``score_schematic``'s own default, the SR-1817 "ruler as defect reporter" shape.
The kind is not in ``OVERLAY_SHORT_KINDS`` for the same reason: the emit-block and
the selector's monotone guard count that tuple.
"""
from __future__ import annotations

import math
from collections import defaultdict

from .obstacle_pool import Kind, ObstaclePool
from .pwr_flag_glyph_ink import pwr_flag_ink_rects

#: A wire within this distance of a PWR_FLAG's drawn stem / diamond is drawn ON it
#: (KiCad strokes both at 0.1524 mm; a wire through the stem's tip vertex sits at
#: distance 0 from the stem strip's end).
_INK_TOUCH_MM = 0.1


def _key(p) -> tuple[float, float]:
    return (round(p[0], 3), round(p[1], 3))


def _seg_touches_rect(a, b, rect, tol: float) -> bool:
    """Axis-aligned segment ``a``-``b`` meets ``rect`` grown by ``tol`` (closed)."""
    x0, y0, x1, y1 = rect[0] - tol, rect[1] - tol, rect[2] + tol, rect[3] + tol
    sx0, sx1 = sorted((a[0], b[0]))
    sy0, sy1 = sorted((a[1], b[1]))
    return sx0 <= x1 and sx1 >= x0 and sy0 <= y1 and sy1 >= y0


def detect_unnamed_wire_glyph_shorts(pool: ObstaclePool, pin_nets: dict) -> list:
    """LETHAL ``UNNAMED_WIRE_OVER_POWER_GLYPH`` violations, one per (glyph, wire
    component). ``pin_nets`` is ``boundary_score._pin_nets_from_spec(spec)``;
    empty ⇒ ``[]``."""
    from .boundary_score import (
        Tier,
        Violation,
        ViolationKind,
        _build_wire_connectivity,
        _infer_wire_nets,
        _power_glyph_ink_box,
        _wire_endpoints,
        _wire_terminates_at_pin,
    )
    from .cross_cluster import segment_enters_bbox_interior

    if not pin_nets:
        return []
    conn = _build_wire_connectivity(pool)
    parent, find, wires = conn
    coloured = _infer_wire_nets(pool, conn)
    tips: dict = defaultdict(set)
    for tip in pool.iter_kind(Kind.PIN_TIP):
        net = pin_nets.get(tip.name)
        if net:
            tips[_key(tip.anchor)].add(net)
    comp_nets: dict = defaultdict(set)
    for _w, ka, kb in wires:
        for k in (ka, kb):
            comp_nets[find(k)] |= tips.get(k, set())

    out = []
    seen: set = set()
    for pwr in pool.iter_kind(Kind.POWER_SYMBOL):
        ak = _key(pwr.anchor)
        own = {pwr.name} | tips.get(ak, set())
        if ak in parent:
            own |= comp_nets[find(ak)]
        flag_ink = pwr_flag_ink_rects(pwr)
        box = _power_glyph_ink_box(pwr)
        for w, ka, _kb in wires:
            if coloured.get(w.uuid):
                continue
            root = find(ka)
            nets = comp_nets.get(root, set())
            if not nets or nets & own or (pwr.uuid, root) in seen:
                continue
            seg = _wire_endpoints(w)
            if seg is None or _wire_terminates_at_pin(w, pwr.anchor):
                continue
            a, b = seg
            if flag_ink is not None:
                hit = any(_seg_touches_rect(a, b, r, _INK_TOUCH_MM) for r in flag_ink)
            else:
                hit = (_seg_touches_rect(a, b, box, 0.0)
                       and segment_enters_bbox_interior(a, b, box))
            if not hit:
                continue
            seen.add((pwr.uuid, root))
            cx = min(max(pwr.anchor[0], min(a[0], b[0])), max(a[0], b[0]))
            cy = min(max(pwr.anchor[1], min(a[1], b[1])), max(a[1], b[1]))
            gap = math.hypot(cx - pwr.anchor[0], cy - pwr.anchor[1])
            out.append(Violation(
                tier=Tier.LETHAL,
                kind=ViolationKind.UNNAMED_WIRE_OVER_POWER_GLYPH,
                items=(pwr.uuid, w.uuid),
                overlap_area_mm2=0.0,
                location=(cx, cy),
                description=(
                    f"wire of net {'/'.join(sorted(nets))} (drawn without a label) "
                    f"crosses power symbol '{pwr.name}' glyph ink {gap:.2f} mm from "
                    f"its anchor (reads as a short — foreign net, no junction)"),
            ))
    return out
