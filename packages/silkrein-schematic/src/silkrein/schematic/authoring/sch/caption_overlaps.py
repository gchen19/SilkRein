"""SR-1956 — what a part's Reference/Value caption collides with, read off the
scorer's OWN pair verdicts, not a private overlap scan.

``legibility_refine``'s caption term used to count caption × caption bbox pairs
and nothing else. Under ``cap_caption_decrowd`` that count is the PRIMARY
descent objective, so a nudge that took a caption off another caption and put
it on a foreign body, a wire or a label reported ``capt→0`` and was accepted as
an improvement — the pass measured a proxy while the shipped sheet got worse
(tps546c23 on main 56e65498: ``C6 clearance_y`` accepted with capt 2→1 while
adding a HARD ``label_over_annotation``, a wire drawn through the caption,
5.36 mm² of ink; reversed by a later nudge, so a transient, but the gate had
read it as a win).

The scorer already classifies every caption × foreign pair the pool contains —
``pair_classify._free_text_x_body`` (HARD ``annotation_over_foreign_body`` or a
graze), ``_free_text_x_label_power_wire`` (HARD ``label_over_annotation`` or a
graze), the caption ruler — and records the pair's two obstacle UUIDs on the
:class:`Violation`. :func:`caption_overlap_counts` reads those verdicts, so the
term sees exactly what the lens that scores the sheet sees, at the tier it
gives, and SR-2230's "ten private obstacle sets" does not gain an eleventh. The
one pair class the refine frame leaves unpriced — caption × caption, which the
scorer prices only behind ``detect_annotation_stack`` — keeps its keep-out bbox
count, now through :func:`bbox_touch.overlap_area` so a float-noise TOUCH is not
an overlap (SR-2369/SR-2400 — the one overlap definition; on the two decrowd goldens
the strict and the tolerant count agree, tps546c23 2 and dual_ldo 0 at the start
of the pass, so this moves nothing measured).

Measured on main 56e65498 (PYTHONHASHSEED=0, ``cap_caption_decrowd=True``):
tps546c23 starts at ``(4, 2)`` and the old descent ended at lex (0, 0, 39, 28)
after 24 nudges, two cosmetics WORSE than the default arm's (0, 0, 39, 26);
with the first slot refusing the wire-through-caption trade it ends at
(0, 0, 39, 26) after 18. dual_ldo starts at ``(1, 0)`` and ends where it did,
(0, 0, 7, 7).
"""
from __future__ import annotations

from .bbox_touch import overlap_area
from .boundary_score_model import BoundaryScore, Tier
from .obstacle_pool import Kind, Obstacle, ObstaclePool

#: Verdicts at this tier or better are DEFECTS the scorer names (lethal / HARD /
#: SOFT); below it is ``sub_threshold_graze``, the cosmetic residue every refine
#: gate already lets rise. A graze is not what the issue is about: the trade it
#: names is a caption that ends up DRAWN on a wire, a body or a label.
DEFECT_TIER_MAX = Tier.SOFT


def is_caption(ob: Obstacle | None) -> bool:
    """A symbol FIELD's text — ``[Reference] C7`` / ``[Value] 100n`` — registered
    as FREE_TEXT with uuid ``{sym_uuid}/prop/{kind}``. Subsystem titles and
    user ``(text …)`` blocks are FREE_TEXT too and are not captions."""
    return (ob is not None and ob.kind is Kind.FREE_TEXT and "/prop/" in ob.uuid
            and (ob.name.startswith("[Reference]") or ob.name.startswith("[Value]")))


#: The per-symbol obstacle uuids the pool registers under a symbol's own uuid:
#: ``{sym}/prop/{field}`` (captions), ``{sym}/pin/…`` / ``pinnum`` / ``pintip`` /
#: ``pinstub`` (pin geometry) and ``{sym}/pwrpin/…``. A symbol uuid can itself
#: carry a slash (the geometry builder's are ``sym/<n>``), so the owner is what
#: precedes the FIRST of these markers, never the first slash.
_SYMBOL_PART_SUFFIXES = ("/prop/", "/pinstub/", "/pintip/", "/pinnum/", "/pin/", "/pwrpin/")


def owner(uuid: str) -> str:
    """The symbol a pool uuid belongs to: a body IS its symbol uuid, a caption is
    ``{sym}/prop/…``, a pin stub ``{sym}/pinstub/…``; wires and labels are their
    own owner."""
    cut = len(uuid)
    for sfx in _SYMBOL_PART_SUFFIXES:
        i = uuid.find(sfx)
        if 0 <= i < cut:
            cut = i
    return uuid[:cut]


def caption_overlap_counts(pool: ObstaclePool, score: BoundaryScore) -> tuple[int, int]:
    """``(caption × foreign defects, caption × caption)`` for one scored frame.

    * **caption × foreign** — the scorer's verdicts at :data:`DEFECT_TIER_MAX`
      or worse whose two items are one caption and one obstacle of ANOTHER
      symbol (its body, a wire, a net label, a power glyph …). The pair set, the
      area and the tier are all the scorer's; a caption on its own part's body
      is not in ``score`` because the classifier returns None for it.
    * **caption × caption** — pairs of DISTINCT parts' captions whose keep-out
      boxes overlap by more than the shared touch tolerance. A part's own
      Reference-on-Value stack is the final-emit de-stack's to split and is not
      counted, as before.

    The refine pass holds the first slot as a veto (it may never rise) and
    descends on the second: a frame may not put a caption on foreign ink to
    take it off another caption.
    """
    caps = [ob for ob in pool.iter_kind(Kind.FREE_TEXT) if is_caption(ob)]
    foreign = 0
    for v in score.all():
        if v.tier > DEFECT_TIER_MAX or len(v.items) != 2:
            continue
        a, b = pool.get(v.items[0]), pool.get(v.items[1])
        ca, cb = is_caption(a), is_caption(b)
        if ca == cb:           # neither, or two captions (counted below, by bbox)
            continue
        cap, other = (a, b) if ca else (b, a)
        if other is None or owner(other.uuid) == owner(cap.uuid):
            continue
        foreign += 1
    cc = 0
    boxes = [(owner(c.uuid), c.bbox) for c in caps]
    for i, (ui, ai) in enumerate(boxes):
        for uj, aj in boxes[i + 1:]:
            if ui != uj and overlap_area(ai, aj) > 0.0:
                cc += 1
    return foreign, cc
