"""SR-2907: the polish re-tunes the coarse best at the coarse best's OWN height.

Round 8 C (LTE mid, ``tune_height=True``, 10 mm): the SR-2776 coverage step
went 10 → 12.5 mm, coverage FELL (90.8 → 85.2 %), ``grade_height_step`` broke
the law and the search kept the 10 mm solve. ``_advance_search`` had already
written ``kw["height_mm"] = 12.5``, and ``_polish_on_verdict_mesh`` built its
solve kwargs from ``dict(kw)`` — so the polish solved the 10 mm arm at
12.5 mm while its history row said 10 mm. The emitted board was neither the
kept solve nor a tuned 12.5 mm one.

Stand-in simulator only (no openEMS): the board records what each solve was
called with, so the test reads the geometry that was actually solved.
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems import ifa_tune as _IFA
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.test_openems_2776_height_coverage import KW, _CBoard
from tests.util.rebind import rebind_everywhere

POLISH = {"polish_res_bg_mm": 3.0}


def _narrows(h):
    """90.8 % at 10 mm, 85.2 % at 12.5 mm: the climb makes it worse."""
    return 0.852 if h >= 12.5 - 1e-9 else 0.908


def _widens(h):
    return 1.0 if h >= 12.5 - 1e-9 else 0.908


def _drive(monkeypatch, board, **kw):
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", board)
    return tune_ifa(**{**KW, **POLISH, **kw})


def _polish_rows(t):
    return [r for r in t["history"] if r.get("rig") == "polish"]


def test_a_broken_coverage_step_polishes_at_the_kept_height(monkeypatch):
    board = _CBoard(_narrows)
    t = _drive(monkeypatch, board, max_iter=8, tune_height=True,
               height_max_mm=14.0)
    assert t["ok"], t.get("error")
    (hs,) = t["height_steps"]
    assert hs["driver"] == "coverage" and hs.get("law_broke") is True
    assert t["polish"]["ok"] is True
    rows = _polish_rows(t)
    assert rows
    # What the stand-in simulator was CALLED with for the polish solves.
    solved = [s["height_mm"] for s in board.served[-len(rows):]]
    assert solved == [10.0] * len(rows), solved
    # The rows and the result say what was solved.
    assert [r["height_mm"] for r in rows] == solved
    assert t["dims"]["height_mm"] == pytest.approx(10.0)
    assert t["best"]["dims"]["height_mm"] == pytest.approx(10.0)
    # The polish warm-starts from the kept solve's arm (20 mm at 10 mm),
    # not from the arm the search carried to 12.5 mm.
    assert board.served[-len(rows)]["arm_mm"] == pytest.approx(20.0)


def test_a_converged_coverage_step_still_polishes_at_the_stepped_height(
        monkeypatch):
    board = _CBoard(_widens)
    t = _drive(monkeypatch, board, max_iter=8, tune_height=True,
               height_max_mm=13.0)
    assert t["ok"], t.get("error")
    rows = _polish_rows(t)
    assert rows
    solved = [s["height_mm"] for s in board.served[-len(rows):]]
    assert solved == [12.5] * len(rows)
    assert [r["height_mm"] for r in rows] == solved
    assert t["dims"]["height_mm"] == pytest.approx(12.5)
