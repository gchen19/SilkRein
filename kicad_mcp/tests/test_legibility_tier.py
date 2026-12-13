"""Fast unit tests for the per-TIER (lexicographic) legibility floor logic — the gate
semantics chosen 2026-06-29: a net-positive trade that removes a higher-tier defect at
the cost of a lower tier is allowed; any rise not bought by a higher-tier drop regresses.

Pure logic (no fixture build), so unlike test_legibility_floor it is NOT slow-marked."""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
    tier_lex, regressions, KIND_TIER, LEGIBILITY_KINDS)


def test_every_legibility_kind_has_a_tier():
    # A kind with no tier is invisible to the floor — must never happen silently.
    assert set(LEGIBILITY_KINDS) <= set(KIND_TIER)


def test_tier_lex_buckets_by_tier():
    counts = {"wire_over_pin_stub": 3, "inter_net_wire_crossing": 1,  # lethal=4
              "wire_through_own_power_body": 2, "dense_anchor_cluster": 1,  # hard=3
              "pin_text_over_pin_text": 5}                                  # soft=5
    assert tier_lex(counts) == (4, 3, 5)


def test_lethal_for_hard_trade_is_not_a_regression():
    # tps546c25-shaped: lethal 15->4 while hard 6->8 — a net-positive un-rake trade.
    base = {"wire_over_pin_stub": 12, "inter_net_wire_crossing": 3,
            "wire_through_own_power_body": 3, "dense_anchor_cluster": 2,
            "annotation_over_foreign_body": 1}
    cur = {"wire_over_pin_stub": 3, "inter_net_wire_crossing": 1,
           "wire_through_own_power_body": 4, "dense_anchor_cluster": 3,
           "annotation_over_foreign_body": 1}
    assert tier_lex(base) == (15, 6, 0)
    assert tier_lex(cur) == (4, 8, 0)
    assert regressions(base, cur) == {}        # lethal drop dominates → allowed


def test_lethal_rise_is_a_regression():
    base = {"wire_through_own_power_body": 4}            # (0, 4, 0)
    cur = {"wire_through_own_power_body": 4, "inter_net_wire_crossing": 1}  # (1, 4, 0)
    assert regressions(base, cur) == {"lethal": (0, 1)}


def test_hard_rise_with_flat_lethal_is_a_regression():
    base = {"wire_over_pin_stub": 2}                     # (2, 0, 0)
    cur = {"wire_over_pin_stub": 2, "dense_anchor_cluster": 1}   # (2, 1, 0)
    assert regressions(base, cur) == {"hard": (0, 1)}


def test_flat_is_not_a_regression():
    c = {"wire_over_pin_stub": 2, "dense_anchor_cluster": 1}
    assert regressions(c, dict(c)) == {}
