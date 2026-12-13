"""SR-1813 — the calibration constants for the two ink-priced ANNOTATION rules.

They live here rather than in :mod:`.boundary_score`, which is oversized and may
not grow (SR-1663's size ratchet), and are read by exactly one module —
:mod:`.pair_classify`, where the two rules are. Both quantities are measured on
the same drawn-ink evidence: SR-1802's ``kicad-cli sch export svg`` oracle over the
101 routine goldens, recorded in ``design/data/sch_gd_1802/``.

The common idea is that a caption's registered ``bbox`` is a KEEPOUT — "may
something be placed here" — padded out past the stroke font's side bearings and
cap/descender band, while ``label_geometry.glyph_ink_bbox`` measures the band the
glyphs actually ink. A rule that asks "is this text damaged" has to read the
second (SR-1705's lesson, that a keep-out box is not ink). Both constants are
applied ONLY where a band is known: a symbol field. A plain ``(text …)`` block,
whose baseline this repo has not measured, keeps its keepout box and the
historical :data:`~.boundary_score.DEFAULT_COSMETIC_AREA_THRESHOLD_MM2`.
"""
from __future__ import annotations

from .boundary_score import DEFAULT_COSMETIC_AREA_THRESHOLD_MM2

#: SR-1813 — ``annotation_over_foreign_body`` priced by INK (behind
#: ``detect_ink_overlaps``, and only for a symbol FIELD, whose drawn band
#: ``label_geometry.glyph_ink_bbox`` measures; a plain ``(text …)`` keeps the
#: keepout box and :data:`DEFAULT_COSMETIC_AREA_THRESHOLD_MM2`).
#:
#: The quantity is the area of the caption's DRAWN GLYPH BAND that falls inside
#: the part's footprint — "how much of the text is inside the part", not "do the
#: two keepouts touch". The two rulers disagree by ~12× on the corpus's worst
#: case, and in opposite directions from what the area gate concluded: SR-1802's
#: ``kicad-cli sch export svg`` ink oracle measured the five sub-threshold
#: body × caption grazes on the 101 routine goldens (``design/data/sch_gd_1802/
#: nearmiss_body_x_caption.csv``) and this band against the body box reproduces
#: the oracle's VERDICTS exactly, while the bbox area inverts two of them:
#:
#:   fixture            pair                      bbox    band    svg ink
#:   crystal_lse_32k    [Reference] Cl1 × Device:C 0.4458  0.0387  0.10154
#:   crystal_damping_r  [Reference] Cl1 × Device:C 0.4458  0.0387  0.10154
#:   diff_pair_mirror   [Reference] R2  × Device:R 0.2176  0.0000  0.02402
#:   tps61235           [Value] 2.2uH   × Device:R 0.0608  0.0000  0.00530
#:   max38641           [Value] 2.2uH   × Device:R 0.0304  0.0000  0.00246
#:
#: The two ``Cl1`` cases are the only ones a human reader calls UNREADABLE
#: (the capacitor's two 0.508 mm plates run through the bottom of "Cl1" and
#: amputate the tails: Cl1 / C11 / Cll are indistinguishable). The other three
#: read perfectly — the body grazes the caption's PADDING, its side bearing or
#: its descender band, and the glyph band it measures is not touched at all.
#: So the ruler's own output is 0.0387 against three exact zeros, and the cut
#: can sit anywhere in (0, 0.0387]; the corpus does not pin it.
#:
#: It is therefore pinned by the stroke font instead: ``0.1524²`` is the ink one
#: 0.1524 mm stroke makes where another crosses it — the quantum SR-1802's
#: positive control measured directly (a wire through "HELLO" = 0.06818 mm² ≈ 3
#: crossings). Below one crossing's worth of band inside the part there is no
#: claim to make; at or above it, a full stroke-crossing of drawn text sits in
#: the part's footprint.
#:
#: Deliberately STRICT rather than generous, because the measure under-reads:
#: the pool's body bbox clips the body's graphics at their CENTRELINE, so a
#: Device:C plate inks 0.254 mm outside the box it is measured against (the
#: per-element-pen correction logged in ``design/data/sch_gd_1802/COLUMNS.txt``
#: — honouring only the group style read these 3.3× thin). That is why the
#: crystal band penetration is 0.0282 mm deep yet the real shared ink is
#: 0.10154 mm². The error direction of a strict threshold is to MISS a defect,
#: never to invent one — the only acceptable direction for a kind that sits in
#: ``legibility_floor.LEGIBILITY_KINDS`` ratcheted at zero.
_STROKE_FONT_PEN_MM = 0.1524
_CAPTION_GLYPH_IN_BODY_HARD_MM2 = _STROKE_FONT_PEN_MM ** 2

#: SR-1813 — ``annotation_over_annotation`` priced by the two captions' drawn
#: GLYPH BANDS (``_annotation_ink_zone`` on both sides), behind
#: ``detect_ink_overlaps``. SR-1802 already moved this rule off the raw bbox onto
#: the ``text_box`` FRAME ink, which killed 5 phantoms (a caption inside a
#: subsystem banner, 3.5-65.9 mm from its title glyphs); the frame is still a
#: KEEPOUT for a symbol field, so the remaining 9 were priced 1.04-4.17 mm²
#: against 0.021-0.429 mm² of real glyph-on-glyph ink — a 20× severity range
#: inside ONE kind, which the frame ruler does not resolve.
#:
#: The band ruler does. Measured on the 101 routine goldens against SR-1802's SVG
#: ink (``design/data/sch_gd_1802/soft_annotation_over_annotation.csv``), the 22
#: bbox-overlapping caption pairs separate into three populations with no
#: straddlers:
#:
#:   band mm²       n   svg ink mm²      what the reader sees
#:   1.456-2.236    4   0.214-0.429      two captions merged into one token
#:   0.075-0.239    5   0.021-0.103      two captions overlapping at an edge
#:   0.000         13   0.000 (5 meas.)  padding only — no glyph contact at all
#:
#: and the band's ordering agrees with the oracle's on the severe half exactly
#: (its top four ARE the four highest inks). So the cut sits in the 6× gap
#: between 0.239 and 1.456, and :data:`DEFAULT_COSMETIC_AREA_THRESHOLD_MM2`
#: (0.5 mm², ~half a character cell of 1.27 mm text) already lies inside it —
#: the HARD line is the threshold this rule has always carried, now applied to
#: ink instead of keepout, which is why there is no new number here.
#:
#: The SOFT floor below it is the same one-stroke-crossing quantum
#: :data:`_CAPTION_GLYPH_IN_BODY_HARD_MM2` uses, derived there from the stroke
#: font and not from this corpus: it keeps the 5 edge overlaps (all with real
#: measured ink) SOFT and drops one 0.006 mm² sliver — a second instance of a
#: tps7h4012 pair whose other instance carries the contact — to cosmetic.
#:
#: Net effect of the whole rule change on the 101 goldens, eyeball lens:
#: 9 SOFT -> 4 HARD + 5 SOFT, cosmetic count UNCHANGED.
_ANNOTATION_STACK_ILLEGIBLE_MM2 = DEFAULT_COSMETIC_AREA_THRESHOLD_MM2
