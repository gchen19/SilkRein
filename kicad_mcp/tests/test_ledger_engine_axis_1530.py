"""SR-1530 — the toy ledger's ratchet gets an ENGINE axis (`routers.<engine>`).

Schema 1 recorded a single ``fr`` blob per board: one Freerouting floor, no KRT
column at all. So `pcb_bench.py --ratchet` could say "this board regressed" but
never "this ENGINE regressed on this board" — which is exactly the distinction
SR-307's persistently-red freerouting lane cannot make.

Schema 2 adds ``routers.<engine>``. The legacy key still has to ratchet, because
the committed ledger is full of schema-1 rows (10 of 11 boards carry ``fr``): a
refactor that quietly stopped comparing them would turn a live gate vacuous while
every test still passed. `test_legacy_fr_row_still_ratchets` is that guard.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb.toys import compare_entry, improvements_of, routers_of


def _entry(**kw) -> dict:
    """A minimal fresh entry; `route_free` is the only always-present block."""
    e = {"route_free": {"lex": [0, 0, 0, 0], "hpwl": 10.0, "known_ok": True}}
    e.update(kw)
    return e


def _floor(**kw) -> dict:
    return _entry(**kw)


# --- routers_of: both schemas read as one mapping ---------------------------

def test_legacy_fr_blob_reads_as_the_fr_engine():
    assert routers_of({"fr": {"floor": 1}}) == {"fr": {"floor": 1}}


def test_explicit_routers_win_over_the_legacy_key():
    """A blessed schema-2 row must not be counted twice, or compared stale."""
    row = {"fr": {"floor": 9}, "routers": {"fr": {"floor": 1}}}
    assert routers_of(row) == {"fr": {"floor": 1}}


def test_engines_merge_across_both_forms():
    row = {"fr": {"floor": 1}, "routers": {"krt_pin": {"floor": 0}}}
    assert sorted(routers_of(row)) == ["fr", "krt_pin"]


def test_empty_and_missing_router_blocks_are_dropped():
    assert routers_of({}) == {}
    assert routers_of({"fr": None, "routers": {"krt_pin": None}}) == {}


# --- the ratchet actually fires ---------------------------------------------

def test_legacy_fr_row_still_ratchets():
    """🚨 The anti-vacuum guard: schema-1 rows are most of the live ledger."""
    regs = compare_entry(_entry(fr={"floor": 2}), _floor(fr={"floor": 1}))
    assert regs == ["fr floor 1 -> 2"], regs


def test_a_new_engine_regression_is_caught():
    regs = compare_entry(_entry(routers={"krt_pin": {"floor": 3}}),
                         _floor(routers={"krt_pin": {"floor": 1}}))
    assert regs == ["krt_pin floor 1 -> 3"], regs


def test_engines_are_independent():
    """The point of the axis: name the engine that moved, not the board."""
    regs = compare_entry(
        _entry(routers={"fr": {"floor": 1}, "krt_pin": {"floor": 4}}),
        _floor(routers={"fr": {"floor": 1}, "krt_pin": {"floor": 2}}))
    assert regs == ["krt_pin floor 2 -> 4"], regs


def test_vias_ratchet_per_engine():
    regs = compare_entry(_entry(routers={"krt_pin": {"floor": 0, "vias": 7}}),
                         _floor(routers={"krt_pin": {"floor": 0, "vias": 4}}))
    assert regs == ["krt_pin vias 4 -> 7"], regs


def test_an_unmeasured_engine_is_not_a_regression():
    """The nightly runs cheap engines nightly and frontier boards weekly.

    A ledgered engine with no fresh measurement must stay silent — reporting it
    red would make the lane cry wolf until someone stopped reading it.
    """
    regs = compare_entry(_entry(routers={"fr": {"floor": 1}}),
                         _floor(routers={"fr": {"floor": 1},
                                         "krt_pin": {"floor": 0}}))
    assert regs == [], regs


@pytest.mark.parametrize("floor_v,fresh_v", [(1, 1), (2, 1)])
def test_equal_or_better_is_never_a_regression(floor_v, fresh_v):
    assert compare_entry(_entry(routers={"e": {"floor": fresh_v}}),
                         _floor(routers={"e": {"floor": floor_v}})) == []


# --- improvements are reported, not gated -----------------------------------

def test_improvement_is_reported_per_engine():
    out = improvements_of(_entry(routers={"krt_pin": {"floor": 0}}),
                          _floor(routers={"krt_pin": {"floor": 2}}))
    assert out == ["krt_pin floor 2 -> 0"], out


def test_improvement_on_a_legacy_row_still_reported():
    assert improvements_of(_entry(fr={"floor": 0}),
                           _floor(fr={"floor": 1})) == ["fr floor 1 -> 0"]


# --- the WRITE path: folding router_bench rows in, without losing a column ---

def _bench_mod():
    import importlib.util
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "scripts" / "pcb_bench.py"
    spec = importlib.util.spec_from_file_location("pcb_bench", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_bench_rows_fold_into_per_engine_floors():
    """router_bench emits (board, engine, rep); the ledger wants one floor."""
    pb = _bench_mod()
    rows = [
        {"board": "bq25622", "engine": "fr", "rep": 0, "ok": True, "floor": 1, "vias": 3},
        {"board": "bq25622", "engine": "fr", "rep": 1, "ok": True, "floor": 2, "vias": 4},
        {"board": "bq25622", "engine": "krt_pin", "rep": 0, "ok": True, "floor": 0, "vias": 9},
    ]
    got = pb.bench_rows_to_routers(rows)
    # the floor is the WORST successful rep, so a lucky rep cannot lower a bar
    # the next night has to clear.
    assert got["bq25622"]["fr"]["floor"] == 2
    assert got["bq25622"]["fr"]["vias"] == 4
    assert got["bq25622"]["krt_pin"]["floor"] == 0
    assert got["bq25622"]["fr"]["n"] == 2


def test_a_failed_rep_does_not_set_the_floor():
    pb = _bench_mod()
    rows = [{"board": "b", "engine": "e", "ok": False, "floor": 99},
            {"board": "b", "engine": "e", "ok": True, "floor": 1}]
    got = pb.bench_rows_to_routers(rows)
    assert got["b"]["e"]["floor"] == 1
    assert got["b"]["e"]["n"] == 2, "the failed rep is still recorded in samples"


def test_an_all_failed_engine_records_none_not_absent():
    """"not run" and "ran and failed" must stay distinguishable."""
    pb = _bench_mod()
    got = pb.bench_rows_to_routers([{"board": "b", "engine": "e", "ok": False}])
    assert "e" in got["b"] and got["b"]["e"]["floor"] is None


def test_rows_without_a_board_or_engine_are_ignored():
    """router_bench's jsonl also carries `start`/`built` bookkeeping lines."""
    pb = _bench_mod()
    assert pb.bench_rows_to_routers(
        [{"event": "start"}, {"board": "b", "event": "built"}]) == {}


def test_partial_write_does_not_drop_another_engines_column(tmp_path, monkeypatch):
    """🚨 A `--write` that measured only `fr` must keep a ledgered `krt_pin`.

    Wholesale replacement would delete the axis the ratchet was just given, and
    nothing would go red: you cannot regress against a floor that is no longer
    in the file. This is the ledger equivalent of a vacuous gate.
    """
    import json as _json
    pb = _bench_mod()
    led = tmp_path / "pcb_ledger.json"
    monkeypatch.setattr(pb, "LEDGER", led)
    # `_write` ends with a cosmetic LEDGER.relative_to(PKG_ROOT); in
    # production the ledger is always under the package root.
    monkeypatch.setattr(pb, "PKG_ROOT", tmp_path)
    ledger = {"schema": 1, "boards": {"b": {
        "route_free": {"lex": [0, 0, 0, 0], "hpwl": 1.0, "known_ok": True},
        "routers": {"krt_pin": {"floor": 0, "vias": 2}},
    }}}
    fresh = {"b": {"route_free": {"lex": [0, 0, 0, 0], "hpwl": 1.0, "known_ok": True},
                   "routers": {"fr": {"floor": 1}}}}
    pb._write(fresh, ledger)

    got = _json.loads(led.read_text())["boards"]["b"]["routers"]
    assert sorted(got) == ["fr", "krt_pin"], got
    assert got["krt_pin"]["floor"] == 0, "the unmeasured engine's floor was lost"
    assert _json.loads(led.read_text())["schema"] == 2
