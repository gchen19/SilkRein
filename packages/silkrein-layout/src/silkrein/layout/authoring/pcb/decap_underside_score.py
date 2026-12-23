"""SR-2926 — score the board WITH the decouplers placed under an area array.

:func:`decap_underside.place_with_underside` takes the back-side caps out of
the circuit, lets the cascade place the rest, then puts them back. The
cascade's ``score`` is therefore the score of the board without them: HPWL
leaves out every net node on those caps (up to 23 on the TFBGA-216 fixture),
so two placements compared by score ignore where their decouplers went.

:func:`rescore_with_underside` re-scores the final placement over the whole
circuit and merges it into the cascade's score:

- ``hpwl`` is the whole circuit's. A back-side cap's pad is measured where it
  sits in XY, so its supply net's term is the run from the pad to the ball
  above it. The via through the board adds the same board thickness to every
  pose, so it does not change how placements compare and is not added.
- ``courtyard_overlaps`` / ``off_board_parts`` / ``keepout_violations`` gain
  the violations that involve a cap placed under an array, scored with
  ``back_refs``: a cap conflicts only with a part on its own side (another
  back-side cap, a part flipped to B.Cu), never with the BGA above it or any
  other F.Cu part. That is KiCad's same-side ``courtyards_overlap`` rule.
- The constraint tier is the cascade's: the caps are not locked or
  region-bound (they follow their IC).

The cascade's other violations are kept as they were, so a board with no cap
under an array never reaches this module and its score is unchanged.
"""
from __future__ import annotations

from dataclasses import replace

from . import two_sides
from .back_side_settle import parts_as_placed
from .board_score import BoardScore, score_board

SCORE_BLIND_SPOT_PREFIX = "placement.score"


def _touches(violations, refs) -> list:
    return [v for v in violations if any(r in refs for r in v.refs)]


def rescore_with_underside(score: BoardScore, parts, positions, rotations, outline,
                           nets, under_refs, back_refs, *, switcher_keepouts=None,
                           edge_tolerance_mm: float = 1.0) -> BoardScore:
    """``score`` (the cascade's, without the caps under arrays) with the
    whole circuit's HPWL and the violations that involve ``under_refs``."""
    under = frozenset(under_refs)
    if not under:
        return score
    full = score_board(parts, positions, rotations, outline,
                       switcher_keepouts=switcher_keepouts, nets=nets,
                       edge_tolerance_mm=edge_tolerance_mm,
                       back_refs=frozenset(back_refs) | under)
    return replace(
        score,
        courtyard_overlaps=score.courtyard_overlaps + _touches(full.courtyard_overlaps, under),
        off_board_parts=score.off_board_parts + _touches(full.off_board_parts, under),
        keepout_violations=score.keepout_violations + _touches(full.keepout_violations, under),
        footprints_in_keepout=(score.footprints_in_keepout          # SR-3528
                               + _touches(full.footprints_in_keepout, under)),
        courtyard_contacts=(score.courtyard_contacts                # #377
                            + [c for c in full.courtyard_contacts
                               if any(r in under for r in c)]),
        hpwl=full.hpwl,
    )


def annotate_rescore(placement, circuit, cfg, switcher_keepouts=None) -> None:
    """Replace ``placement.score`` with the whole-circuit score, keep the
    cascade's HPWL as ``hpwl_without_underside``, and drop the score blind
    spot from ``decouplers_under``."""
    under = placement.report.get("decouplers_under") or {}
    refs = frozenset(under.get("placed_refs") or ())
    if not refs:
        return
    inner = placement.score
    placement.score = rescore_with_underside(
        inner, parts_as_placed(placement, circuit.parts),   # SR-3513
        placement.positions, placement.rotations,
        placement.outline_bbox, circuit.nets, refs,
        placement.backside_refs | two_sides.back_refs(circuit.parts),      # #634
        switcher_keepouts=switcher_keepouts, edge_tolerance_mm=cfg.edge_tolerance_mm)
    under["hpwl_without_underside"] = round(inner.hpwl, 3)
    under["blind_spots"] = [b for b in under.get("blind_spots") or ()
                            if not b.startswith(SCORE_BLIND_SPOT_PREFIX)]
