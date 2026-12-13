"""SR-2137 — the refine judged an overlap trade by COUNT and AREA, never by depth.

The hill-climb's HARD tier counts overlapping courtyard pairs, and the
overlap ceiling caps the summed overlap AREA at the seed's. Neither sees
depth: a move that clears a shallow, long graze (here 0.1 mm along a 1206's
4.75 mm courtyard, 0.475 mm²) and bites 0.4 mm into another part's corner
(0.16 mm²) keeps the count at one and lowers the area, so main accepted it.
The refine now refuses a proposal whose overlap is deeper than the going-in
state's, in total or by a deeper pair, and charges it to ``overlap_ceil``.

The proposals are injected (``_gen_board_move`` is replaced), so these tests
pin the acceptance rule, not whichever moves a random stream happens to draw.
"""
from __future__ import annotations

from collections import Counter

import pytest

from kicad_mcp.authoring.pcb import placer_refine as pr
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
from kicad_mcp.authoring.pcb_writer import parse_spec

OUTLINE = (-10.0, -10.0, 20.0, 10.0)
# R1 and R3 are 1206 (courtyard 4.75 x 2.3 mm, origin-centred). R2 is a 1206
# grazing R1 from below by 0.1 mm across the whole width.
SEED_POS = {"R1": (0.0, 0.0), "R2": (0.0, 2.2), "R3": (10.0, 0.0)}
SEED_ROT = {"R1": 0.0, "R2": 0.0, "R3": 0.0}
# R2's top-right corner 0.4 mm into R3's bottom-left corner: R3's courtyard
# starts at x = 7.625 and ends at y = 1.15. R2's pad 2 meets R3's pad 1 on the
# same net (M), so the cross-net pad-gap floor does not object.
DEEP_BITE = (7.625 + 0.4 - 2.375, 1.15 - 0.4 + 1.15)
# The same corner, only 0.05 mm in: shallower than the graze it replaces.
SHALLOW_BITE = (7.625 + 0.05 - 2.375, 1.15 - 0.05 + 1.15)
# 0.09 mm in: deeper than SHALLOW_BITE, still shallower than the seed's graze,
# and a little closer to R3 (lower HPWL) than SHALLOW_BITE.
MID_BITE = (7.625 + 0.09 - 2.375, 1.15 - 0.09 + 1.15)


def _board():
    spec = parse_spec({
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "1206"},
            {"ref": "R2", "value": "1k", "footprint": "1206"},
            {"ref": "R3", "value": "1k", "footprint": "1206"},
        ],
        "nets": [
            {"name": "M", "nodes": [["R2", "2"], ["R3", "1"]]},
            {"name": "N1", "nodes": [["R1", "1"], ["R3", "2"]]},
            {"name": "N2", "nodes": [["R1", "2"], ["R2", "1"]]},
        ],
        "board": {"layers": 2, "fab_profile": "generic_2layer"},
    })
    return spec.parts, spec.nets


def _refine_with(monkeypatch, moves):
    """Run one restart of the hill-climb whose only proposals are ``moves``
    (each moves R2), then nothing. Returns ``(positions, stats)``."""
    parts, nets = _board()
    queue = list(moves)

    def gen(rng, movable, by_ref, nets_, pos, rot, cfg, **kw):
        if queue:
            return "shift_random", {"R2": queue.pop(0)}, {}
        return "shift_random", {}, {}

    monkeypatch.setattr(pr, "_gen_board_move", gen)
    stats = Counter()
    cfg = BoardPlacerConfig(refine=True, refine_objective="hpwl",
                            refine_iters=len(moves) + 1)
    pos, _rot, _score, _acc = pr._refine_once(
        parts, SEED_POS, SEED_ROT, OUTLINE, cfg, fixed={"R1", "R3"},
        switcher_keepouts=[], nets=nets, seed=0, stats=stats)
    return pos, stats


def test_the_fixture_is_a_one_for_one_trade_the_count_and_area_allow():
    """The premise, measured with the refine's own instruments: the deep bite
    keeps the overlap count, has LESS area than the seed's graze, and is four
    times as deep."""
    parts, nets = _board()
    seed = pr._courtyard_overlap_measure(parts, SEED_POS, SEED_ROT)
    bite = pr._courtyard_overlap_measure(
        parts, {**SEED_POS, "R2": DEEP_BITE}, SEED_ROT)
    assert seed == pytest.approx((0.475, 0.1, 0.1))
    assert bite == pytest.approx((0.16, 0.4, 0.4))
    assert bite[0] < seed[0]
    from kicad_mcp.authoring.pcb.board_score import score_board
    s0 = score_board(parts, SEED_POS, SEED_ROT, OUTLINE, nets=nets)
    s1 = score_board(parts, {**SEED_POS, "R2": DEEP_BITE}, SEED_ROT, OUTLINE,
                     nets=nets)
    assert s0.lex_tuple() == s1.lex_tuple() == (0, 1, 0, 0)
    assert s1.hpwl < s0.hpwl


def test_refine_refuses_a_trade_into_a_deeper_overlap(monkeypatch):
    pos, stats = _refine_with(monkeypatch, [DEEP_BITE])
    assert pos["R2"] == SEED_POS["R2"], "the refine took a 0.1 -> 0.4 mm trade"
    assert stats["shift_random:overlap_ceil"] == 1
    assert stats["shift_random:accepted"] == 0


def test_refine_still_takes_a_trade_into_a_shallower_overlap(monkeypatch):
    """The guard is about depth, not about overlap existing: clearing the
    0.1 mm graze for a 0.05 mm bite is still an improvement it accepts."""
    pos, stats = _refine_with(monkeypatch, [SHALLOW_BITE])
    assert pos["R2"] == pytest.approx(SHALLOW_BITE)
    assert stats["shift_random:accepted"] == 1


def test_depth_is_judged_against_the_going_in_state_not_the_seed(monkeypatch):
    """After the climb has made the overlap shallower (0.1 -> 0.05 mm), a later
    move may not deepen it again (0.05 -> 0.09 mm) even though 0.09 is still
    shallower than the seed: the reference is the current best. The area
    ceiling, which IS the seed's, allows that move."""
    parts, nets = _board()
    from kicad_mcp.authoring.pcb.board_score import score_board
    a = score_board(parts, {**SEED_POS, "R2": SHALLOW_BITE}, SEED_ROT, OUTLINE,
                    nets=nets)
    b = score_board(parts, {**SEED_POS, "R2": MID_BITE}, SEED_ROT, OUTLINE,
                    nets=nets)
    assert b.acceptance_key() < a.acceptance_key()   # the objective wants it
    pos, stats = _refine_with(monkeypatch, [SHALLOW_BITE, MID_BITE])
    assert pos["R2"] == pytest.approx(SHALLOW_BITE)
    assert stats["shift_random:accepted"] == 1
    assert stats["shift_random:overlap_ceil"] == 1


def test_area_is_the_same_float_as_the_area_ceiling_used_before():
    """The guard now reads area from the same pass that measures depth; it
    must be the very float ``_total_courtyard_overlap_area`` returns, or the
    unchanged boards would not stay byte-identical."""
    from kicad_mcp.authoring.pcb.placer_global import (
        _total_courtyard_overlap_area,
    )
    parts, _nets = _board()
    for r2 in (SEED_POS["R2"], DEEP_BITE, SHALLOW_BITE, (3.1, 1.7)):
        pos = {**SEED_POS, "R2": r2}
        for rot in (SEED_ROT, {**SEED_ROT, "R2": 90.0}):
            assert pr._courtyard_overlap_measure(parts, pos, rot)[0] == \
                _total_courtyard_overlap_area(parts, pos, rot)
