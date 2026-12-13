"""SR-1528 — the refine's per-proposal verdict histogram.

``refine_seed`` accepted ZERO moves on tps61235 across 12 restarts and nothing
said why. ``_refine_once`` now tallies every proposal it judges into a
``Counter`` keyed ``"<move kind>:<verdict>"`` (see ``REFINE_VERDICTS``) and the
placement report carries the fold as ``refine.reject_reasons`` (summed over
kinds), ``refine.verdicts`` (per kind) and ``refine.proposed``. These tests pin
the instrument — its shape, its bookkeeping identities, and that reading it
changes nothing about the placement.
"""
from __future__ import annotations

from collections import Counter

import pytest

from kicad_mcp.authoring.pcb.board_placer import (
    REFINE_VERDICTS,
    BoardPlacerConfig,
    place_board,
    refine_verdict_histogram,
)
from kicad_mcp.authoring.pcb_writer import parse_spec


def _fixture():
    """A comfortable two-cluster board the hpwl refine can compact — so the
    histogram has accepted rows AND rejected rows to account for.

    SR-2657: 0805 resistors (were 0603). With the SOIC-8 courtyard covering its
    body, the 0603 variant seeds with R1-U1 as its tightest cross-net pair and
    the refine's seed-relative gap floor refuses every move: 0 accepted, no
    accepted row to account for."""
    return parse_spec({
        "parts": [
            {"ref": "J1", "value": "PWR", "footprint": "0805", "role": "connector"},
            {"ref": "U1", "value": "U1", "footprint": "SOIC-8", "subsystem": "a"},
            {"ref": "C1", "value": "100n", "footprint": "0402", "subsystem": "a",
             "decouples": "U1.8"},
            {"ref": "R1", "value": "1k", "footprint": "0805", "subsystem": "a"},
            {"ref": "U2", "value": "U2", "footprint": "SOIC-8", "subsystem": "b"},
            {"ref": "C2", "value": "100n", "footprint": "0402", "subsystem": "b",
             "decouples": "U2.8"},
            {"ref": "R2", "value": "1k", "footprint": "0805", "subsystem": "b"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["J1", "1"], ["U1", "1"], ["U2", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"], ["C1", "2"],
                                      ["U2", "5"], ["C2", "2"]]},
            {"name": "VDD1", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "VDD2", "nodes": [["U2", "8"], ["C2", "1"]]},
            {"name": "SIG", "direction": "out", "driver": "U1/3",
             "nodes": [["U1", "3"], ["U2", "2"]]},
            {"name": "O1", "nodes": [["U1", "4"], ["R1", "1"]]},
            {"name": "O2", "nodes": [["U2", "4"], ["R2", "1"]]},
        ],
        "board": {"layers": 2, "fab_profile": "generic_2layer"},
    })


# --- the shaping helper ------------------------------------------------------

def test_histogram_shape_is_total_by_verdict_and_by_kind():
    stats = Counter({"shift_toward:lex_worse": 3, "shift_toward:accepted": 1,
                     "swap:gap_floor": 2, "rotate:obj_not_lower": 4})
    h = refine_verdict_histogram(stats)
    assert h["proposed"] == 10
    # every verdict is present (zero when unseen) so histograms diff cleanly
    assert tuple(h["reject_reasons"]) == REFINE_VERDICTS
    assert h["reject_reasons"] == {
        "empty": 0, "lex_worse": 3, "obj_not_lower": 4, "gap_floor": 2,
        "overlap_ceil": 0, "loop_ceil": 0, "accepted": 1}
    assert set(h["verdicts"]) == {"shift_toward", "swap", "rotate"}
    assert tuple(h["verdicts"]["swap"]) == REFINE_VERDICTS
    assert h["verdicts"]["swap"]["gap_floor"] == 2
    assert h["verdicts"]["shift_toward"]["accepted"] == 1


def test_histogram_of_nothing_is_all_zero():
    h = refine_verdict_histogram(Counter())
    assert h["proposed"] == 0
    assert all(v == 0 for v in h["reject_reasons"].values())
    assert h["verdicts"] == {}


# --- the instrument on a real refine ----------------------------------------

@pytest.fixture(scope="module")
def refined():
    return place_board(_fixture(), config=BoardPlacerConfig(
        refine=True, refine_objective="hpwl"))


def test_report_carries_the_histogram(refined):
    r = refined.report["refine"]
    assert r["enabled"] is True
    for key in ("proposed", "reject_reasons", "verdicts", "movable"):
        assert key in r, key
    # the connector is pinned; everything else is movable
    assert r["movable"] == ["C1", "C2", "R1", "R2", "U1", "U2"]
    assert tuple(r["reject_reasons"]) == REFINE_VERDICTS


def test_histogram_accounts_for_every_proposal(refined):
    """Bookkeeping identities: the accepted row IS ``accepted_moves``; the
    per-kind table sums to the by-verdict table; and every proposal the
    restarts judged is in exactly one bucket."""
    r = refined.report["refine"]
    reasons = r["reject_reasons"]
    assert reasons["accepted"] == r["accepted_moves"] > 0, r
    assert sum(reasons.values()) == r["proposed"]
    by_kind_total = Counter()
    for row in r["verdicts"].values():
        for verdict, n in row.items():
            by_kind_total[verdict] += n
    assert all(by_kind_total[v] == reasons[v] for v in REFINE_VERDICTS)
    # a compacting hpwl refine rejects far more than it accepts — the histogram
    # is only useful if it names those rejections
    assert reasons["lex_worse"] + reasons["obj_not_lower"] > reasons["accepted"]


def test_the_instrument_is_read_only(refined):
    """Reading the histogram must not move a part: the placement with the
    instrument in the report equals a fresh solve (the tally is outside the
    RNG stream and the acceptance rule)."""
    again = place_board(_fixture(), config=BoardPlacerConfig(
        refine=True, refine_objective="hpwl"))
    assert again.positions == refined.positions
    assert again.rotations == refined.rotations
    assert again.report["refine"]["reject_reasons"] == \
        refined.report["refine"]["reject_reasons"]


def test_refine_off_reports_no_histogram():
    pl = place_board(_fixture(), config=BoardPlacerConfig())
    assert pl.report["refine"] == {"enabled": False}
