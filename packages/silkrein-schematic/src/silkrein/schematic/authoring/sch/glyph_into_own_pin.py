"""SR-2015 / SR-2059 — a power glyph drawn back along the pin it sits on.

A power symbol anchored on a part's pin tip with its body on the pin-ROOT side
of the anchor is drawn over the pin line and the pin number, pointing into the
part: the triangle (or a PWR_FLAG's stem and diamond) reads as something inside
the symbol, not a rail leaving it. Reported on the round-5 arm-E ``rs485_node``
sheet (J3.5's GND, rot 270 on a pin facing +X) and, from a different cause, on
the op-amp V± flags of eleven goldens (SR-2314).

No other kind prices it, and SR-2059 says why: the glyph is compared to the part's
BODY box, which ends where the pin starts (0.19 mm of overlap on the reported
sheet, far under ``power_symbol_inside_body``'s 3.0 mm²); the pin line is an
obstacle for wires only; and a hidden pin name is not modelled.

The rule, per power symbol:

* its anchor coincides (``COINCIDENCE_TOL_MM``) with the tip of a part pin LINE
  the pool can recover — a ``PIN_STUB`` for a ≥3-pin symbol, or the line
  ``label_struck_by_own_wire._pin_lines`` infers from the owning body's edge for
  a 2-pin passive or a mirrored single-unit part (J3 on the reported sheet has
  no stub obstacle at all). A glyph on a stub leaves the pin tip and is not this
  rule's business;
* the pin's outward direction is ``tip − root``;
* the glyph's drawn box (the pool's lib-aware box at the file's rotation — the
  PWR_FLAG lag of SR-1632 is not in it) reaches more than ``INTO_PIN_MIN_MM``
  past the anchor along −outward, and further that way than along +outward.

A glyph turned sideways (perpendicular to the pin) is not reported: it sits
beside the pin line, not on it.

One HARD ``power_glyph_into_own_pin`` per glyph, located at the anchor. HARD,
the ``label_struck_by_own_wire`` rung: the pin number under the glyph cannot be
read and the glyph points the wrong way; not LETHAL because the netlist is what
the drawing says.

REPORTER-ONLY, the ``label_struck_by_own_wire`` shape:
``score_schematic(detect_glyph_into_own_pin=True)`` runs it, which the eyeball
lens does (``schematic_inspect.EYEBALL_SCORE_KWARGS`` and
``corpus_render.diagnose``'s default ink frame). It is OFF in
``score_schematic``'s own default and in every ``diagnose(...,
ink_overlaps=False)`` call, so selection, the rescue, the ship guard, the floors
and every emit-time gate (``refine_glyph_pierce``, ``_relocate_pierced_glyphs``)
are untouched — SR-2059's constraint. The emit-time passes that TURN a glyph ask
``sch_gd.glyph_reface.faces_into_own_pin`` instead, the same test on the
in-memory model.
"""
from __future__ import annotations

from .boundary_score_model import Tier, Violation, ViolationKind
from .connection_points import COINCIDENCE_TOL_MM
from .obstacle_pool import Kind, ObstaclePool

#: How far past the anchor, along −outward, the glyph's box must reach. A GND
#: triangle is 2.5 mm deep with its Value box past it, a PWR_FLAG 2.4 mm; a box
#: that only rounds past the anchor (a sideways glyph's half-width is 0.76–1.3 mm
#: across the pin axis, never along it) stays under this.
INTO_PIN_MIN_MM = 1.5

#: #318 — how much further the box must reach along −outward than along +outward.
#: A glyph turned sideways has a box symmetric about the anchor along the pin axis,
#: and the two reaches differ only by float noise (2.159 mm each way for a +3V3
#: across C5's pin on usb_hs_si, one of them 3e-14 larger): a strict ``>`` reported
#: it. A glyph really drawn back along its pin reaches 1.5+ mm one way and ~0 the
#: other, so a 0.01 mm margin moves nothing else.
_TIE_TOL_MM = 0.01


def _unit(dx: float, dy: float) -> tuple[float, float] | None:
    if abs(dx) >= abs(dy) and abs(dx) > 1e-6:
        return (1.0 if dx > 0 else -1.0, 0.0)
    if abs(dy) > 1e-6:
        return (0.0, 1.0 if dy > 0 else -1.0)
    return None


def _reach(bbox, anchor, d) -> float:
    """How far ``bbox`` extends past ``anchor`` along unit axis ``d``."""
    x0, y0, x1, y1 = bbox
    ax, ay = anchor
    if d[0] > 0:
        return x1 - ax
    if d[0] < 0:
        return ax - x0
    if d[1] > 0:
        return y1 - ay
    return ay - y0


def detect_glyphs_into_own_pin(pool: ObstaclePool) -> list[Violation]:
    """HARD ``power_glyph_into_own_pin`` per power symbol drawn back along the
    pin it is anchored on (see the module docstring). Pure function of the pool;
    deterministic order (pool insertion order of the glyphs)."""
    from .label_struck_by_own_wire import _pin_lines

    glyphs = list(pool.iter_kind(Kind.POWER_SYMBOL))
    if not glyphs:
        return []
    by_tip: dict[tuple[float, float], list] = {}
    for tip, root, u in _pin_lines(pool):
        by_tip.setdefault((round(tip[0], 2), round(tip[1], 2)), []).append((tip, root, u))
    out: list[Violation] = []
    for g in glyphs:
        ax, ay = g.anchor
        lines = [ln for ln in by_tip.get((round(ax, 2), round(ay, 2)), ())
                 if abs(ln[0][0] - ax) <= COINCIDENCE_TOL_MM
                 and abs(ln[0][1] - ay) <= COINCIDENCE_TOL_MM]
        for tip, root, u in lines:
            outward = _unit(tip[0] - root[0], tip[1] - root[1])
            if outward is None:
                continue
            inward = (-outward[0], -outward[1])
            far_in = _reach(g.bbox, g.anchor, inward)
            far_out = _reach(g.bbox, g.anchor, outward)
            if far_in < INTO_PIN_MIN_MM or far_in <= far_out + _TIE_TOL_MM:
                continue
            out.append(Violation(
                tier=Tier.HARD,
                kind=ViolationKind.POWER_GLYPH_INTO_OWN_PIN,
                items=(g.uuid, u),
                overlap_area_mm2=0.0,
                location=(ax, ay),
                description=(
                    f"power symbol '{g.name}' ({g.lib_id or 'power'}) at "
                    f"({ax:.2f}, {ay:.2f}) rot {int(g.rotation_deg)} drawn "
                    f"{far_in:.2f} mm back along its own pin "
                    f"(outward {outward[0]:+.0f},{outward[1]:+.0f}), over the "
                    f"pin line and number"),
            ))
            break
    return out
