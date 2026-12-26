"""#893: a tolerance corner that fails is a warning, wherever the verdict is read.
No solver: the sweeps are made up, and no solve confirms any figure here."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.em.openems import antenna_gate as ag
from silkrein.em.openems import gate_corners
from silkrein.em.openems.match_tool import _sweep_from_board
from silkrein.fab import manufacturing
from silkrein.fab.fab_antenna_refill import antenna_regions

from tests.test_antenna_gate import BLE, F0, _parallel, _series, _sweep_result
from tests.test_antenna_gate_stackup_717 import (  # noqa: F401  (fixtures)
    JLC,
    _fab,
    _gate,
    board,
    solve,
)

THIN, NOMINAL, THICK = 0.63, 0.73, 0.83
BAD = _parallel(2.787e9, 99.0)


def _record(pcb) -> dict:
    return json.loads(ag.verdict_path_for(pcb).read_text())["antennas"]["AE1"]


def _said(row) -> list[str]:
    return [w for w in row["warnings"] if " FAILED" in w]


def test_every_failing_corner_is_named(board, solve):  # noqa: F811
    solve["by_core"].update({THIN: BAD, THICK: BAD})
    r = _gate(board, stackup=JLC, corners=True)
    assert [m.split(" FAILED")[0] for m in _said(r)] == [
        "tolerance corner thin", "tolerance corner thick"]
    assert (r["passed"], r["reasons"], r["corners"]["passed"]) == (True, [], False)
    assert _said(_record(board)) == _said(r) == _said(_fab(board)[1])


def test_a_corner_off_frequency_but_matched_is_said(board, solve):  # noqa: F811
    solve["by_core"][THIN] = _series(F0 * 1.08, 45.0, q=0.2)
    r = _gate(board, stackup=JLC, corners=True)
    (said,) = _said(r)
    assert r["passed"] is True and r["corners"]["passed"] is False
    assert r["corners"]["cases"][0]["over_limit_db"] is None
    assert "over the |S11| limit" not in said and "outside ±5 %" in said


@pytest.mark.parametrize("bad", [
    {"ok": False, "error": "no openEMS"},
    _sweep_result(_series(F0, 45.0, q=0.2), F0, healthy=False,
                  health_verdict="under_integrated")])
def test_a_corner_with_no_verdict_is_not_one_that_failed(board, solve, bad):  # noqa: F811
    solve["by_core"][THIN] = bad
    r = _gate(board, stackup=JLC, corners=True)
    assert (r["passed"], r["reasons"], r["corners"]["passed"]) == (True, [], None)
    assert _fab(board)[1]["status"] == "passed" and not _said(r)
    # ... and does not hide one that failed
    solve["by_core"][THICK] = BAD
    r = _gate(board, stackup=JLC, corners=True)
    assert r["corners"]["passed"] is False and "thick FAILED" in _said(r)[0]


def test_corners_not_run_do_not_decide(board, solve):  # noqa: F811
    r = _gate(board, stackup=JLC, corners=True, rules_only=True)
    assert r["passed"] is None and r["corners"]["status"] == "not_run"
    solve["by_core"][NOMINAL] = {"ok": False, "error": "no openEMS"}
    r = _gate(board, stackup=JLC, corners=True)
    assert r["passed"] is None and r["corners"]["status"] == "not_run"


def test_a_run_stopped_after_a_failing_corner_keeps_what_it_found(
        board, solve, monkeypatch):  # noqa: F811
    solve["by_core"][THIN] = BAD
    real = ag.GateRun.corner

    def corner(self, path, name):
        if name == "thick":
            raise KeyboardInterrupt
        return real(self, path, name)

    monkeypatch.setattr(ag.GateRun, "corner", corner)
    with pytest.raises(KeyboardInterrupt):
        _gate(board, stackup=JLC, corners=True)
    row = _fab(board)[1]
    assert row["status"] == "passed" and "thin FAILED" in _said(row)[0]
    assert any("no verdict at the tolerance corner thick" in w for w in row["warnings"])


def test_a_corner_does_not_void_the_nominal_sweep(board, solve):  # noqa: F811
    """A corner refused for its rig too must not mark the nominal sweep unusable."""
    solve["by_core"][THIN] = _sweep_result(BAD, F0, healthy=False,
                                           health_verdict="under_integrated")
    r = _gate(board, stackup=JLC, corners=True)
    assert (r["passed"], r["refused_on"], r["reasons"]) == (True, None, [])
    assert "3.46 dB over the |S11| limit" in _said(r)[0] and "under_integrated" in _said(r)[0]
    assert ag.load_zin_sweep(board, "AE1")["rig_reasons"] == []
    assert len(_sweep_from_board(board, "AE1")[0]) == 401


def test_the_refill_check_reads_the_nominal_verdict(board, solve):  # noqa: F811
    solve["by_core"][THIN] = BAD
    _gate(board, stackup=JLC, corners=True)
    assert antenna_regions(board)["regions"]["AE1"]["passed"] is True


def test_the_warning_names_the_figure_the_limit_and_the_nominal():
    case = {"name": "thin", "passed": False, "refused_on": "antenna", "over_limit_db": 0.85,
            "reasons": ["-9.15 dB, above the -10 dB bar"]}
    rec = {"passed": True, "reasons": [], "s11": {"in_band_max_db": -11.02},
           "corners": {"cases": [case]}}
    assert gate_corners.notes(rec) == [
        ("tolerance corner thin FAILED, 0.85 dB over the |S11| limit: -9.15 dB, above the "
         "-10 dB bar (part of a batch can miss the bar; `passed` is the nominal laminate's, "
         "which reads -11.02 dB)")]


def test_a_record_a_corner_refused_stays_refused_and_says_what_to_do(board, solve):  # noqa: F811
    """#830 refused such a board for a day. Its records are not re-read as passes."""
    solve["by_core"][THIN] = BAD
    _gate(board, stackup=JLC, corners=True)
    path = ag.verdict_path_for(board)
    doc = json.loads(path.read_text())
    doc["antennas"]["AE1"].update(passed=False, refused_on="antenna", passed_on=None,
                                  reasons=["tolerance corner thin FAILED"])
    path.write_text(json.dumps(doc))
    out, row = _fab(board)
    assert (out["ok"], row["status"]) == (False, "refused")
    (said,) = _said(row)
    assert "run openems_antenna_gate again" in said and "nominal laminate's, which" not in said


def test_the_fab_package_warns(board, solve, tmp_path):  # noqa: F811
    solve["by_core"][THIN] = BAD
    _gate(board, stackup=JLC, corners=True)
    pkg = manufacturing.FabPackage("ifa", tmp_path, tmp_path / "manifest.json")
    manufacturing._export_antenna_evidence(
        pkg, board, tmp_path, antennas=[{"ref": "AE1", "f0_hz": F0, "band_hz": BLE}],
        checker=ag.check_antenna_verdicts)
    assert pkg.antenna_gate["ok"] is True and pkg.errors == []
    assert any("tolerance corner thin FAILED" in w for w in pkg.warnings)


@pytest.mark.parametrize("bare", [True, False])
def test_a_failed_corner_does_not_move_the_bare_ports_verdict(monkeypatch, bare):
    """The fab row and the eval grader read the nominal laminate, on the bare port too."""
    v = {"passed": True, "match": "lumped", "bare": {"passed": bare},
         "corners": {"passed": False, "cases": [{"name": "thin", "refused_on": "antenna"}]}}
    row = {"detail": "x"}
    ag._match_row(row, v)
    assert (row["passed_on"], row["bare_passed"]) == ("lumped", bare)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "evals"))
    import grade
    got = {allowed: grade._lumped_match_status({}, {"lumped_match_allowed": allowed}, v,
                                               {"match": "lumped"}, "passed")
           for allowed in (True, False)}
    assert got == {True: "passed", False: "passed" if bare else "refused"}
