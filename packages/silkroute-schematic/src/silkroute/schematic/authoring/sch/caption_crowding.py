"""SR-2165 — a part's caption crowding ANOTHER part: drawn against its body, or read
as one Reference/Value block with its caption.

What the scorer already prices for a symbol field (Reference / Value), all
through the pairwise scan, i.e. only where two boxes OVERLAP:

* caption x foreign body — ``pair_classify._free_text_x_body``: HARD
  ``annotation_over_foreign_body`` once the glyph band puts
  ``_CAPTION_GLYPH_IN_BODY_HARD_MM2`` (0.023 mm²) of ink inside the body, else a
  COSMETIC graze (SR-1813);
* caption x caption — ``_free_text_x_free_text``: SOFT/HARD
  ``annotation_over_annotation`` / ``annotation_stack_illegible`` on the shared
  glyph band, COSMETIC below that same 0.023 mm² (SR-1802/SR-1813);
* caption x wire — the caption ruler (SR-1289/SR-1802/SR-1870).

The missing pair class is the NON-overlapping (or sub-threshold) one: a caption
that clears everything by the ruler's measure and still reads wrong. Two shapes,
measured on the 101 routine goldens and the SR-2154 renders that opened this issue:

1. **Clearance.** The glyph band sits within :data:`CLEARANCE_MM` of a foreign
   body or a foreign caption's band, without overprinting it: tps65263 (SR-2154
   branch) L3 "4.7uH" 0.038 mm from R1's body — the SAME 0.038 mm that
   tps61235 and max38641 already ship on main ("2.2uH" against R1); t_filter
   L2's "1uH" 0.38 mm under "C1".
2. **A borrowed Reference/Value block.** One part's Value and another part's
   Reference set out the way a single part's pair is — stacked one line apart
   in a column, or side by side on one line — so the reader pairs them:
   i2c_pullup_pair (SR-2154) "R1" over C1's "100nF" (1.24 mm, a line gap, column
   aligned); adp5052 (SR-2154) C1's "10uF" one word-space before "C10" on the same
   line ("10uF C10"). Neither is within any clearance a corpus could afford:
   the band gap between two lines of a part's OWN stack is 1.19 mm.

One SOFT ``annotation_crowds_foreign_part`` per (caption, foreign item). Pairs
the pairwise rule already prices (>= 0.023 mm² of shared ink) are skipped, so the
two can never double-count. Glyph bands come from ``glyph_ink_bbox`` — the drawn
stroke-font band, not the padded keep-out (SR-1705: a keep-out box is not ink).

REPORTER-ONLY, the ``wire_detour`` / ``wire_across_flag`` shape:
``score_schematic(detect_caption_crowding=True)`` runs it, and only in the ink
frame. It is ON in the eyeball lens (``schematic_inspect.EYEBALL_SCORE_KWARGS``
and the default ``corpus_render.diagnose`` call) and OFF in
``score_schematic``'s own default and in every ``diagnose(...,
ink_overlaps=False)`` call — the frame each emission-deciding gate pins — so
selection, rescue and the solve are untouched. The kind is in neither
``legibility_floor.LEGIBILITY_KINDS`` nor ``RESCUE_KINDS``.
"""
from __future__ import annotations

from .obstacle_pool import Kind, Obstacle, ObstaclePool

#: Clearance between a caption's glyph band and a foreign body or foreign
#: caption band below which the two read as touching. Corpus census (the
#: routine goldens emitted at their recorded combos, base 7286c4d0, pairs the
#: pairwise rule already prices excluded): 0 mm -> 0 pairs, 0.25 mm -> 3 on 3
#: fixtures, 0.5 mm -> 7 on 6 (tps61235 and max38641 "2.2uH" 0.04 mm from R1's
#: body, diff_pair_mirror "R2" 0.18 mm over R1, tps59124 x2, led_bank4 "GREEN"
#: against D4, t_filter "1uH" under "C1") — every one renders as crowding — and
#: the next pair out is 0.556 mm.
CLEARANCE_MM = 0.5

#: A Value and a foreign Reference read as one part's pair when they are stacked
#: no further apart than one caption line ... A part's own Reference-over-Value
#: stack leaves 1.194 mm of blank band at the 2.54 mm grid; the i2c_pullup_pair
#: case is 1.242 mm. The next corpus Ref/Value column gap is 1.40 mm.
LINE_GAP_MM = 1.3

#: ... or sit on one line with no more than a word space between them
#: (adp5052's "10uF C10": 1.53 mm). No routine-golden Ref/Value pair on one line
#: lies between that and 1.6 mm.
WORD_GAP_MM = 1.6

#: Fraction of the narrower caption's extent the two must share across the
#: stacking axis to read as one block (a column) or one line (a row).
ALIGN_FRACTION = 0.5

_EPS = 1e-6


def _band(ob: Obstacle) -> tuple[float, float, float, float]:
    return ob.glyph_ink_bbox or ob.ink_bbox or ob.bbox


def _owner(ob: Obstacle) -> str:
    return ob.uuid.rsplit("/prop/", 1)[0]


def _field(ob: Obstacle) -> str:
    return ob.uuid.rsplit("/prop/", 1)[1] if "/prop/" in ob.uuid else ""


def _gaps(a, b) -> tuple[float, float]:
    """``(dx, dy)``: the blank between two boxes on each axis (0 where they overlap)."""
    return (max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0))


def _shared_fraction(a0, a1, b0, b1) -> float:
    span = min(a1 - a0, b1 - b0)
    if span <= 0.0:
        return 0.0
    return max(0.0, min(a1, b1) - max(a0, b0)) / span


def _area(a, b) -> float:
    return (max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
            * max(0.0, min(a[3], b[3]) - max(a[1], b[1])))


def _borrowed_pair(a: Obstacle, b: Obstacle) -> str | None:
    """Do a Value and a foreign Reference sit as one part's pair would? Returns how
    ("stacked" / "on one line") or None."""
    if {_field(a), _field(b)} != {"reference", "value"}:
        return None
    vertical = round(a.rotation_deg) % 180 != 0
    if vertical != (round(b.rotation_deg) % 180 != 0):
        return None
    A, B = _band(a), _band(b)
    dx, dy = _gaps(A, B)
    fx = _shared_fraction(A[0], A[2], B[0], B[2])
    fy = _shared_fraction(A[1], A[3], B[1], B[3])
    # reading axis: x for horizontal text, y for vertical; lines stack across it
    along_gap, across_gap = (dy, dx) if vertical else (dx, dy)
    along_shared, across_shared = (fy, fx) if vertical else (fx, fy)
    if along_gap <= _EPS and along_shared >= ALIGN_FRACTION and across_gap <= LINE_GAP_MM:
        return "stacked"
    if across_gap <= _EPS and across_shared >= ALIGN_FRACTION and along_gap <= WORD_GAP_MM:
        return "on one line"
    return None


def _findings(pool: ObstaclePool) -> list:
    """``(caption, other, gap_mm, how)`` per crowding pair; ``other`` is a foreign
    BODY or a foreign caption."""
    from .annotation_ink import _CAPTION_GLYPH_IN_BODY_HARD_MM2 as priced

    bodies = {b.uuid: b for b in pool.iter_kind(Kind.BODY)}
    caps = [o for o in pool.iter_kind(Kind.FREE_TEXT)
            if "/prop/" in o.uuid and _owner(o) in bodies]
    ref = {_owner(c): c.name for c in caps if _field(c) == "reference"}

    def same_part(u: str, v: str) -> bool:
        # units of one multi-unit part carry the same Reference
        return u == v or (u in ref and ref.get(u) == ref.get(v))

    out = []
    for a in caps:
        A, own = _band(a), _owner(a)
        for u, body in bodies.items():
            if same_part(own, u):
                continue
            dx, dy = _gaps(A, body.bbox)
            gap = (dx * dx + dy * dy) ** 0.5
            if gap <= CLEARANCE_MM + _EPS and _area(A, body.bbox) < priced:
                out.append((a, body, gap, "against"))
    for i, a in enumerate(caps):
        for b in caps[i + 1:]:
            if same_part(_owner(a), _owner(b)):
                continue
            A, B = _band(a), _band(b)
            if _area(A, B) >= priced:
                continue                       # annotation_over_annotation has it
            dx, dy = _gaps(A, B)
            gap = (dx * dx + dy * dy) ** 0.5
            how = "against" if gap <= CLEARANCE_MM + _EPS else _borrowed_pair(a, b)
            if how is None:
                continue
            # name the borrowed Value first
            first, second = (b, a) if how != "against" and _field(a) != "value" else (a, b)
            out.append((first, second, gap, how))
    return out


def _part_name(ob: Obstacle, refs: dict) -> str:
    return refs.get(_owner(ob) if ob.kind is Kind.FREE_TEXT else ob.uuid, ob.name)


def detect_caption_crowding(pool: ObstaclePool) -> list:
    """SOFT ``ANNOTATION_CROWDS_FOREIGN_PART`` violations, one per crowding pair."""
    from .boundary_score import Tier, Violation, ViolationKind, _overlap_area

    refs = {_owner(c): c.name.split()[-1] for c in pool.iter_kind(Kind.FREE_TEXT)
            if _field(c) == "reference"}
    out = []
    for a, b, gap, how in _findings(pool):
        A, B = _band(a), (b.bbox if b.kind is Kind.BODY else _band(b))
        what = "body" if b.kind is Kind.BODY else f"caption '{b.name}'"
        if how == "against":
            why = f"{gap:.2f} mm from {_part_name(b, refs)}'s {what}"
        else:
            why = (f"{how} with {_part_name(b, refs)}'s {what} {gap:.2f} mm away "
                   "(reads as one part's Reference/Value)")
        out.append(Violation(
            tier=Tier.SOFT,
            kind=ViolationKind.ANNOTATION_CROWDS_FOREIGN_PART,
            items=(a.uuid, b.uuid),
            overlap_area_mm2=_overlap_area(A, B),
            # the middle of the gap (or of the overlap) between the two
            location=((max(A[0], B[0]) + min(A[2], B[2])) / 2.0,
                      (max(A[1], B[1]) + min(A[3], B[3])) / 2.0),
            description=f"{_part_name(a, refs)}'s caption '{a.name}' is {why}",
        ))
    return out
