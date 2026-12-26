"""#830: a tolerance corner that fails refuses the board, wherever the verdict is read.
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


def _as_before(pcb) -> None:
    """The sidecar as it was written while a failing corner was a warning."""
    path = ag.verdict_path_for(pcb)
    doc = json.loads(path.read_text())
    doc["antennas"]["AE1"].update(passed=True, reasons=[], refused_on=None, passed_on="bare")
    path.write_text(json.dumps(doc))


def test_every_failing_corner_is_named(board, solve):  # noqa: F811
    solve["by_core"].update({THIN: BAD, THICK: BAD})
    r = _gate(board, stackup=JLC, corners=True)
    assert [m.split(" FAILED")[0] for m in r["reasons"]] == [
        "tolerance corner thin", "tolerance corner thick"]
    assert _record(board)["reasons"] == r["reasons"]


def test_a_corner_off_frequency_but_matched_refuses(board, solve):  # noqa: F811
    solve["by_core"][THIN] = _series(F0 * 1.08, 45.0, q=0.2)
    r = _gate(board, stackup=JLC, corners=True)
    (said,) = r["reasons"]
    assert r["passed"] is False and r["corners"]["cases"][0]["over_limit_db"] is None
    assert "over the |S11| limit" not in said and "outside ±5 %" in said


@pytest.mark.parametrize("bad", [
    {"ok": False, "error": "no openEMS"},
    _sweep_result(_series(F0, 45.0, q=0.2), F0, healthy=False,
                  health_verdict="under_integrated")])
def test_a_corner_with_no_verdict_neither_passes_nor_refuses(board, solve, bad):  # noqa: F811
    solve["by_core"][THIN] = bad
    r = _gate(board, stackup=JLC, corners=True)
    assert (r["passed"], r["reasons"], r["corners"]["passed"]) == (True, [], None)
    assert _fab(board)[1]["status"] == "passed"
    # ... and does not hide one that failed
    solve["by_core"][THICK] = BAD
    r = _gate(board, stackup=JLC, corners=True)
    assert r["passed"] is False and "thick FAILED" in r["reasons"][0]


def test_corners_not_run_do_not_decide(board, solve):  # noqa: F811
    r = _gate(board, stackup=JLC, corners=True, rules_only=True)
    assert r["passed"] is None and r["corners"]["status"] == "not_run"
    solve["by_core"][NOMINAL] = {"ok": False, "error": "no openEMS"}
    r = _gate(board, stackup=JLC, corners=True)
    assert r["passed"] is None and r["corners"]["status"] == "not_run"


def test_a_run_stopped_after_a_failing_corner_keeps_the_refusal(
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
    assert row["status"] == "refused" and "thin FAILED" in row["detail"]
    assert any("no verdict at the tolerance corner thick" in w for w in row["warnings"])


def test_a_corner_does_not_void_the_nominal_sweep(board, solve):  # noqa: F811
    """A corner refused for its rig too must not mark the nominal sweep unusable."""
    solve["by_core"][THIN] = _sweep_result(BAD, F0, healthy=False,
                                           health_verdict="under_integrated")
    r = _gate(board, stackup=JLC, corners=True)
    assert (r["passed"], r["refused_on"]) == (False, "antenna")
    assert "its run is in doubt as well" in r["reasons"][0]
    assert ag.void_reasons(r["reasons"]) == []
    assert ag.load_zin_sweep(board, "AE1")["rig_reasons"] == []
    assert len(_sweep_from_board(board, "AE1")[0]) == 401


def test_a_record_from_before_is_read_as_refused(board, solve):  # noqa: F811
    solve["by_core"][THIN] = BAD
    said = _gate(board, stackup=JLC, corners=True)["reasons"]
    _as_before(board)
    out, row = _fab(board)
    assert (out["ok"], row["status"], row["recorded"]["passed"]) == (False, "refused", False)
    assert row["detail"] == said[0]
    assert antenna_regions(board)["regions"]["AE1"]["passed"] is False


def test_refuse_is_safe_to_repeat():
    case = {"name": "thin", "refused_on": "antenna", "reasons": ["too high"],
            "s11": {"in_band_max_db": -9.15}}
    rec = {"passed": True, "reasons": [], "s11": {"in_band_max_db": -11.02},
           "thresholds": {"s11_max_db": -10.0}, "corners": {"cases": [case]}}
    once = json.dumps(gate_corners.refuse(rec))
    assert json.dumps(gate_corners.refuse(rec)) == once
    assert rec["reasons"] == [
        ("tolerance corner thin FAILED, 0.85 dB over the |S11| limit: "
         "too high (the nominal laminate passed at -11.02 dB)")]


def test_the_fab_package_errors(board, solve, tmp_path):  # noqa: F811
    solve["by_core"][THIN] = BAD
    _gate(board, stackup=JLC, corners=True)
    pkg = manufacturing.FabPackage("ifa", tmp_path, tmp_path / "manifest.json")
    manufacturing._export_antenna_evidence(
        pkg, board, tmp_path, antennas=[{"ref": "AE1", "f0_hz": F0, "band_hz": BLE}],
        checker=ag.check_antenna_verdicts)
    assert pkg.antenna_gate["ok"] is False
    assert any("REFUSED" in e and "tolerance corner thin" in e for e in pkg.errors)


def test_a_bare_pass_does_not_stand_in_for_a_corner_refusal(monkeypatch):
    """Neither the fab row nor the eval grader may pass the board on the bare port,
    which was graded on the nominal laminate alone."""
    v = {"passed": False, "match": "lumped", "bare": {"passed": True},
         "corners": {"passed": False, "cases": [{"name": "thin", "refused_on": "antenna"}]}}
    row = {"detail": "x"}
    ag._match_row(row, v)
    assert row["passed_on"] is None and row["detail"].endswith("passed on the nominal laminate")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "evals"))
    import grade
    out: dict = {}
    got = grade._lumped_match_status(out, {"lumped_match_allowed": False}, v,
                                     {"match": "lumped"}, "refused")
    assert got == "refused" and out["passed_on"] is None and out["bare_passed"] is True
