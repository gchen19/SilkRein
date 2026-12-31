"""The committed 2.4 GHz antenna drawn again with ``construct_antenna`` (#1085).

The solves are recorded in design/antenna_redraw_1085/; nothing here runs a solver."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "antenna_redraw_bench.py"
_spec = importlib.util.spec_from_file_location("antenna_redraw_bench", SCRIPT)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


@pytest.mark.parametrize("which", list(bench.RIMS))
def test_the_kit_writes_the_committed_boards_copper(tmp_path: Path, which: str) -> None:
    rim = bench.RIMS[which]
    pcb, port = bench.board("committed", tmp_path)
    first = bench.copper(pcb, port)
    pcb, at = bench.board(which, tmp_path)
    again = bench.copper(pcb, at, rim)
    assert set(first) == set(again) == {"F.Cu", "B.Cu"}
    assert sum(len(v) for v in first.values()) == 8
    for layer in first:
        assert bench.apart(first[layer], again[layer]) < 0.01
    assert at["at"] == pytest.approx([v + rim for v in port["at"]])
    assert at["width_mm"] == port["width_mm"]


def test_the_boards_have_one_laminate_and_one_via(tmp_path: Path) -> None:
    got = {}
    for which in bench.BOARDS:
        rim = bench.RIMS.get(which, 0.0)
        pcb, port = bench.board(which, tmp_path)
        model = bench.board_model(pcb, port, f0_hz=bench.F0_HZ)
        (slab,), (via,) = model["dielectrics"], model["vias"]
        got[which] = [slab["eps_r"], slab["tan_delta"], *slab["z_mm"], via["r_mm"], *via["z_mm"],
                      *(v - rim for v in via["at"])]
    assert got["flush"] == pytest.approx(got["committed"])
    assert got["rim"] == pytest.approx(got["committed"])


def test_apart_is_the_area_only_one_covers() -> None:
    whole, halves = [(0, 0, 4, 2)], [(0, 0, 2, 2), (1, 0, 4, 2)]
    assert bench.apart(whole, halves) == 0
    assert bench.apart(whole, [(0, 0, 4, 1.5)]) == 2
    assert bench.apart(whole, [(1, 0, 5, 2)]) == 4


def test_the_rule_allows_the_estimates_own_error() -> None:
    first = {"dip_hz": 2.47e9, "worst_db": -14.0, "efficiency": 0.93}
    off = bench.misses(first, {"dip_hz": 2.47e9 * 0.985, "worst_db": -12.5, "efficiency": 0.95})
    assert [(round(a, 2), bar) for a, bar in off.values()] == [(-1.5, 1.2), (1.5, 1.8), (2.0, 3.5)]
    assert len(bench.misses(first, {"dip_hz": 2.47e9, "worst_db": -14.0})) == 2


def test_the_report_says_what_fails(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    rows = tmp_path / "rows.jsonl"
    rows.write_text("".join(json.dumps(r) + "\n" for r in (
        {"board": "committed", "engine": "emerge", "ok": True, "dip_hz": 2.47e9, "worst_db": -14.0},
        {"board": "rim", "engine": "emerge", "ok": True, "dip_hz": 2.40e9, "worst_db": -13.0},
        {"board": "flush", "engine": "openems", "ok": False, "error": "no port"})))
    assert bench.main(["--rows", str(rows), "report"]) == 0
    out = capsys.readouterr().out
    assert "dip, %: -2.83, allowed 1.2: FAILS" in out
    assert "dB: +1.00, allowed 1.8: holds" in out
    assert "openems flush: REFUSED: no port" in out


def test_the_recorded_rows_hold_the_rule() -> None:
    rows = [json.loads(line) for line in (bench.HOME / "rows.jsonl").read_text().splitlines()]
    for engine, figures in (("emerge", 3), ("openems", 2)):
        mine = {r["board"]: r for r in rows if r["engine"] == engine}
        for which in bench.RIMS:
            off = bench.misses(mine["committed"], mine[which])
            assert len(off) == figures
            assert all(abs(a) <= bar for a, bar in off.values()), (engine, which, off)
    gate = [r for r in rows if r["engine"] == "openems"]
    assert len(gate) == 3
    assert all(r["passed"] and r["health"]["verdict"] == "decayed" for r in gate)
    # What the page calls EMerge's scatter: the committed board, changed in nothing that matters.
    same = [r for r in rows if r["engine"] == "emerge" and r["board"].startswith("committed")]
    assert len(same) == 4
    dips, worst = [r["dip_hz"] for r in same], [r["worst_db"] for r in same]
    assert 100 * (max(dips) / min(dips) - 1) == pytest.approx(0.2, abs=0.02)
    assert max(worst) - min(worst) == pytest.approx(0.42, abs=0.005)
    (tuned,) = [r for r in rows if r["board"] == "tuned"]
    assert tuned["met"]
    assert tuned["bands"][0]["worst_db"] <= mine_rim(rows) + 1.8


def mine_rim(rows: list[dict]) -> float:
    return next(r["worst_db"] for r in rows if (r["board"], r["engine"]) == ("rim", "emerge"))
