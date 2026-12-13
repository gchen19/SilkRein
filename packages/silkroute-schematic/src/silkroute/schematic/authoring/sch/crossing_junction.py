"""SR-1699 — the READER rule for a different-net wire crossing: the junction decides.

A dot is what makes a crossing a connection; with none the two nets cross and are
NOT connected — in KiCad (ERC is clean), in every schematic convention, and to
both blind judges. Measured on the 42 hand references (SR-1639): 69 such crossings,
zero on a junction. The scorer's ``detect_wire_body_lethal`` still prices every
crossing LETHAL, because the sch_gd selection / emission frames use it to AVOID
crossings; this post-pass is for callers that read a sheet rather than emit one
(``score_schematic(crossing_needs_junction=True)``, the hand-reference ledger).

It is a post-pass on the result, not a change to the WIRE x WIRE verdict, because
the emission frames re-parse their own serialized output: with the rule in the
verdict, lmr33630's SHIPPED sheet traded a divider for a junction-free crossing
and fell through the legibility floor.
"""
from __future__ import annotations

import dataclasses

from .boundary_score import Tier, ViolationKind


def demote_junction_free_crossings(score, pool) -> int:
    """SR-1699 — re-tier every LETHAL ``inter_net_wire_crossing`` with no junction
    dot at its crossing point to SOFT, in place; return how many moved. A crossing
    ON a junction stays LETHAL: the dot bonds the nets, sch_gd never emits one
    there, and ``net_merge`` (which bonds at wire endpoints) cannot see it."""
    keep, moved = [], []
    for v in score.lethal:
        if (v.kind == ViolationKind.INTER_NET_WIRE_CROSSING
                and not pool.has_junction_at(v.location)):
            moved.append(dataclasses.replace(v, tier=Tier.SOFT, description=(
                f"wires cross at {v.location} (different nets, no junction — "
                "not connected; visually busy)")))
        else:
            keep.append(v)
    score.lethal[:] = keep
    score.soft.extend(moved)
    return len(moved)
