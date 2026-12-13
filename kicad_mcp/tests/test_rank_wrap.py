"""Per-channel spoke placement — rank-wrapping (item #1, 2026-06-29).

When a multi-rail QFN (tps65263) fans a whole channel onto one IC edge, the
1-D ``side_hint`` row overflows the courtyard corners. The default path relaxes
the corner window and crams the overflow PAST the corners (onto the adjacent
octant); the opt-in ``rank_wrap_overflow`` flag instead WRAPS the overflow into
deeper radial ranks (a real spoke).

These tests pin the GATE (default relaxes, flag wraps) and the SAFETY contract
(the flag is default-off, and wrapping introduces no new courtyard overlaps
among the hinted caps). The full spoke geometry + gold byte-identity is proven
at the integration level — see ``design/rank_wrapping_2026-06-29.md`` (corpus
``(at x y rot)`` hash: only the wrap-enabled board changes; all golds + every
non-overflow board byte-identical).
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.constraints import Constraint, Constraints

FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


def _overflow_circ():
    """bq25622 spec with all 5 caps hinted onto the SAME north IC pin — a row
    that can't fit between the QFN-20 corners, so it overflows (the condition
    rank-wrapping targets)."""
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    return parse_spec(spec)


def _hint_all_north():
    return Constraints(version=1, path=None, fixed={
        r: Constraint(ref=r, relative_to="U1", relative_pin="1",
                      side_hint="N", face_pad="1")
        for r in ["C1", "C2", "C3", "C4", "C5"]})


def _overflow_warnings(config, constraints=None):
    circ = _overflow_circ()
    with warnings.catch_warnings(record=True) as ws:
        warnings.simplefilter("always")
        res = place_board(circ, constraints=constraints or _hint_all_north(),
                          config=config)
    msgs = [str(w.message) for w in ws if "overflows the courtyard corners" in str(w.message)]
    return res, msgs


def test_rank_wrap_default_off():
    # The lever is opt-in; default OFF keeps every other board byte-identical.
    assert BoardPlacerConfig().rank_wrap_overflow is False


def test_default_relaxes_not_wraps():
    # Default config: an overflowing row RELAXES the corner window (legacy path).
    _res, msgs = _overflow_warnings(BoardPlacerConfig())
    assert msgs, "expected the 5-cap row to overflow the QFN-20 north edge"
    assert any("row relaxed toward the pins" in m for m in msgs)
    assert not any("wrapped into" in m for m in msgs)


def test_flag_wraps_into_ranks():
    # rank_wrap_overflow=True: the same overflow WRAPS into radial ranks instead.
    _res, msgs = _overflow_warnings(BoardPlacerConfig(rank_wrap_overflow=True))
    assert msgs, "expected the 5-cap row to overflow the QFN-20 north edge"
    assert any("wrapped into" in m and "radial ranks" in m for m in msgs)
    assert not any("row relaxed" in m for m in msgs)


def test_wrap_introduces_no_hinted_cap_overlap():
    # Safety: wrapping the overflow into ranks must not pile caps on each other —
    # different ranks sit at different radial depths, so the placed board stays
    # overlap-free among the hinted caps.
    res, _msgs = _overflow_warnings(BoardPlacerConfig(rank_wrap_overflow=True))
    hinted = {"C1", "C2", "C3", "C4", "C5"}
    bad = [v for v in res.score.courtyard_overlaps
           if hinted & set(v.refs) and len(hinted & set(v.refs)) == 2]
    assert bad == [], f"wrapped hinted caps overlap: {[v.detail for v in bad]}"


# --- SR-1372: the per-recipe opt-in ------------------------------------------


def _hint_all_north_rank_wrap():
    """The same overflowing row, but the CONSTRAINTS carry the opt-in — i.e. a
    recipe declared ``rank_wrap_overflow`` and the compiler stamped it."""
    cs = _hint_all_north()
    for c in cs.fixed.values():
        c.rank_wrap = True
    return cs


def test_per_recipe_opt_in_wraps_without_the_board_flag():
    """SR-1372 — a recipe can ask for rank-wrapping on ITS ic without the caller
    setting the board-wide flag.

    The lever already had a per-recipe opt-in, but it lived in
    ``scripts/render_nogold_wiring.py`` keyed off ``_``-prefixed JSON keys the
    recipe schema ignores, so ``build_project()`` — the product path and the MCP
    surface — could never honour it. tps56a37 is the cost of that gap: its
    side_hint row overflows, it takes the default relax, and it ships a hot loop
    24 % WORSE than building with no recipe at all (corpus census, SR-1362
    harness). With the opt-in it is +10.8 %.
    """
    cfg = BoardPlacerConfig()                      # board flag stays OFF
    assert cfg.rank_wrap_overflow is False
    _res, msgs = _overflow_warnings(cfg, _hint_all_north_rank_wrap())
    assert msgs, "expected the 5-cap row to overflow the QFN-20 north edge"
    assert any("wrapped into" in m and "radial ranks" in m for m in msgs)
    assert not any("row relaxed" in m for m in msgs)


def test_per_recipe_opt_in_is_not_a_default():
    """The opt-in must not leak: constraints that do NOT carry it keep relaxing.

    This is the half that matters, because the corpus says rank-wrapping is a
    TRADE, not a win — it takes lt8640s from +28.6 % to -2.3 % and
    mcu_decoupling_congestion from +61.3 % to +50.9 %. A leak would silently
    repack every recipe that measured better on the default path.
    """
    _res, msgs = _overflow_warnings(BoardPlacerConfig(), _hint_all_north())
    assert any("row relaxed toward the pins" in m for m in msgs)
    assert not any("wrapped into" in m for m in msgs)

