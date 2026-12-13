"""SR-1530 item 3 — the router bench as a nightly lane.

Pins the parts of ``scripts/router_bench_lane.py`` and
``pcb_bench.py --ratchet-bench`` that make a night's run self-driving:

* which boards a scope runs (nightly = fast golds + bq25622; weekly adds the
  frontier boards; ``auto`` picks weekly on one ISO weekday only);
* the record naming (``<date>-<scope>.{md,jsonl}``), so "the latest record" is
  an ``ls``;
* the ratchet over router_bench rows — red on an engine floor rising, on a
  rule canary, and on a board that failed to build; silent on an engine that
  did not run; a board with no ledger row is a candidate, not a failure.

No router is invoked here; the solver/route arms are the lane's own proof.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import pcb_bench  # noqa: E402
import router_bench_lane as lane  # noqa: E402

from kicad_mcp.authoring.pcb.toys import compare_routers, router_improvements  # noqa: E402

# --- scope → boards ---------------------------------------------------------


def test_nightly_is_the_fast_golds_plus_bq25622():
    assert "bq25622" in lane.NIGHTLY_BOARDS
    assert not set(lane.WEEKLY_BOARDS) & set(lane.NIGHTLY_BOARDS)
    assert lane.boards_for("nightly") == lane.NIGHTLY_BOARDS


def test_weekly_adds_the_frontier_boards_after_the_nightly_set():
    assert lane.boards_for("weekly") == lane.NIGHTLY_BOARDS + lane.WEEKLY_BOARDS
    assert {"tps546c23", "adp5052", "tps65263"} <= set(lane.WEEKLY_BOARDS)


def test_auto_scope_is_weekly_on_exactly_one_weekday():
    week = [dt.date(2026, 9, 14) + dt.timedelta(days=i) for i in range(7)]  # Mon..Sun
    scopes = [lane.resolve_scope("auto", d) for d in week]
    assert scopes.count("weekly") == 1
    assert scopes[lane.WEEKLY_ISOWEEKDAY - 1] == "weekly"


def test_explicit_scope_ignores_the_calendar():
    sunday = dt.date(2026, 9, 13)
    assert sunday.isoweekday() == lane.WEEKLY_ISOWEEKDAY
    assert lane.resolve_scope("nightly", sunday) == "nightly"
    assert lane.resolve_scope("weekly", dt.date(2026, 9, 14)) == "weekly"


def test_unknown_scope_is_an_error():
    with pytest.raises(ValueError):
        lane.resolve_scope("hourly", dt.date(2026, 9, 13))
    with pytest.raises(ValueError):
        lane.boards_for("auto")


def test_record_paths_are_date_prefixed_and_scoped(tmp_path):
    md, jsonl = lane.record_paths(tmp_path, dt.date(2026, 9, 13), "weekly")
    assert md == tmp_path / "2026-09-13-weekly.md"
    assert jsonl == tmp_path / "2026-09-13-weekly.jsonl"


# --- the ratchet over router_bench rows --------------------------------------


def _rows(board="ams1117", engine="fr", *, floor=0, vias=4, ok=True, **extra):
    r = {"board": board, "engine": engine, "rep": 0, "ok": ok, "floor": floor,
         "vias": vias, "route_secs": 1.0}
    r.update(extra)
    return [{"board": board, "event": "built", "pre_sha": "abc", "build_secs": 1.0}, r]


def _ledger(**boards):
    return {"schema": 2, "boards": boards}


def test_no_ledger_row_is_a_candidate_not_a_failure():
    rc, lines = pcb_bench.ratchet_bench_rows(_rows(), _ledger())
    assert rc == 0
    assert any("candidate" in ln for ln in lines)


def test_engine_floor_rising_is_red():
    ledger = _ledger(ams1117={"routers": {"fr": {"floor": 0, "vias": 4}}})
    rc, lines = pcb_bench.ratchet_bench_rows(_rows(floor=2), ledger)
    assert rc == 1
    assert any("REGRESSION" in ln and "fr floor 0 -> 2" in ln for ln in lines)


def test_engine_floor_dropping_is_a_raise_candidate_not_a_bless():
    ledger = _ledger(ams1117={"routers": {"fr": {"floor": 3, "vias": 4}}})
    rc, lines = pcb_bench.ratchet_bench_rows(_rows(floor=1), ledger)
    assert rc == 0
    assert any("improved (raise candidate)" in ln for ln in lines)
    # the ledger object is untouched: blessing is --merge-bench, a commit
    assert ledger["boards"]["ams1117"]["routers"]["fr"]["floor"] == 3


def test_an_engine_not_run_tonight_is_silent():
    """Frontier boards run weekly; a ledgered krt_pin floor with no fresh
    row must not read as a regression (the lane would cry wolf nightly)."""
    ledger = _ledger(ams1117={"routers": {"fr": {"floor": 0, "vias": 4},
                                          "krt_pin": {"floor": 0, "vias": 2}}})
    rc, lines = pcb_bench.ratchet_bench_rows(_rows(engine="fr"), ledger)
    assert rc == 0
    assert any(ln.strip() == "ams1117: ok" for ln in lines)


def test_legacy_schema1_fr_floor_still_ratchets_bench_rows():
    ledger = _ledger(ams1117={"fr": {"floor": 0, "vias": 4}})
    rc, _ = pcb_bench.ratchet_bench_rows(_rows(floor=1), ledger)
    assert rc == 1


def test_rule_canary_is_a_lane_failure_even_with_a_clean_floor():
    ledger = _ledger(ams1117={"routers": {"fr": {"floor": 0, "vias": 4}}})
    rows = _rows(floor=0, rule_canary="router said failed=0, DRC: 3 net-new")
    rc, lines = pcb_bench.ratchet_bench_rows(rows, ledger)
    assert rc == 1
    assert any("RULE CANARY" in ln for ln in lines)


def test_a_board_that_failed_to_build_is_red_not_not_run():
    rows = [{"board": "tps546c23", "build_error": "RuntimeError: boom"}]
    rc, lines = pcb_bench.ratchet_bench_rows(rows, _ledger())
    assert rc == 1
    assert any("BUILD FAILED" in ln for ln in lines)


def test_an_engine_that_ran_and_failed_every_rep_against_a_numeric_floor_is_red():
    """``floor: None`` ("ran and failed") is skipped by the per-engine
    comparison (that rule keeps an engine NOT run tonight silent), so the
    lane's ratchet adds the case the samples prove: it ran, and a floor it
    used to hold is gone. A crash is worse than a floor rising."""
    ledger = _ledger(ams1117={"routers": {"fr": {"floor": 0, "vias": 4}}})
    rc, lines = pcb_bench.ratchet_bench_rows(_rows(ok=False, floor=None, vias=None), ledger)
    assert rc == 1
    assert any("no successful rep" in ln for ln in lines)
    assert compare_routers({"fr": {"floor": None}}, {"fr": {"floor": 0}}) == []
    assert router_improvements({"fr": {"floor": None}}, {"fr": {"floor": 0}}) == []


def test_an_engine_that_failed_on_an_unledgered_board_is_a_candidate():
    rc, lines = pcb_bench.ratchet_bench_rows(_rows(ok=False, floor=None, vias=None), _ledger())
    assert rc == 0
    assert any("candidate" in ln for ln in lines)


def test_ratchet_bench_cli_exit_code(tmp_path, monkeypatch):
    rows_path = tmp_path / "rows.jsonl"
    import json
    rows_path.write_text("\n".join(json.dumps(r) for r in _rows(floor=5)) + "\n")
    monkeypatch.setattr(pcb_bench, "load_ledger",
                        lambda: _ledger(ams1117={"routers": {"fr": {"floor": 0}}}))
    assert pcb_bench.main(["--ratchet-bench", str(rows_path)]) == 1
    monkeypatch.setattr(pcb_bench, "load_ledger", _ledger)
    assert pcb_bench.main(["--ratchet-bench", str(rows_path)]) == 0
