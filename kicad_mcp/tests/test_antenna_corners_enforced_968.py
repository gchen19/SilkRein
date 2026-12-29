"""#968: a project can require the antenna's tolerance corners. Off, the gate is what it was
(``test_antenna_gate_corner_warning_893.py``, unchanged, holds that). No solver: the sweeps
are made up, and no solve confirms any figure here."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.core.authoring import antenna_corners
from silkrein.core.authoring.board_spec_parse import parse_board_spec
from silkrein.core.authoring.spec_keys import SpecKeyError
from silkrein.em.openems import antenna_gate as ag
from silkrein.em.openems import gate_corners
from silkrein.em.openems.match_tool import _sweep_from_board
from silkrein.fab import manufacturing
from silkrein.fab.fab_antenna_refill import antenna_regions
from silkrein.server import design_record_writers as writers
from silkrein.server.command.verdict import judge

from tests import test_antenna_gate_bands_924 as bands
from tests.test_antenna_gate import BLE, F0, _parallel, _series, _sweep_result
from tests.test_antenna_gate_stackup_717 import (  # noqa: F401  (fixtures)
    JLC,
    _fab,
    _gate,
    board,
    solve,
)
from tests.test_design_record_writers_471 import _index, _own_index

solve_bands = bands.solve

THIN, NOMINAL, THICK = 0.63, 0.73, 0.83
BAD = _parallel(2.787e9, 99.0)
UNHEALTHY = {"healthy": False, "health_verdict": "under_integrated"}
ENTRY = {"ref": "AE1", "f0_hz": F0, "band_hz": BLE}


@pytest.fixture
def production(board) -> Path:  # noqa: F811
    """The board of a project whose spec asked for the corners."""
    _ask(board)
    return board


def _ask(pcb: Path, said: str = "required") -> None:
    pcb.with_suffix(".kicad_pro").write_text(
        json.dumps({"text_variables": {antenna_corners.CORNERS_VAR: said}}))


def _package(pcb: Path, out: Path, antennas) -> manufacturing.FabPackage:
    pkg = manufacturing.FabPackage("ifa", out, out / "manifest.json")
    manufacturing._export_antenna_evidence(pkg, pcb, out, antennas=antennas,
                                           checker=ag.check_antenna_verdicts)
    return pkg


# --- a corner that fails --------------------------------------------------------------

@pytest.mark.parametrize("by", ["the call", "the project"])
def test_a_failing_corner_refuses_with_its_figure_the_limit_and_the_miss(
        board, solve, by):  # noqa: F811
    solve["by_core"][THIN] = BAD
    if by == "the project":
        _ask(board)
    r = _gate(board, stackup=JLC, corners=True, enforce_corners=by == "the call")
    assert (r["passed"], r["refused_on"], r["passed_on"]) == (False, "antenna", None)
    assert r["corners_required"] is True and r["corners"]["passed"] is False
    (said,) = r["reasons"]
    assert said.startswith("tolerance corner thin FAILED, 3.46 dB over the |S11| limit: ")
    assert "-2.54 dB" in said and "-6.0 dB bar" in said
    assert said.endswith("(the nominal laminate reads -25.55 dB)")
    assert r["s11"]["in_band_max_db"] == -25.55                  # the nominal's stays
    assert not any("FAILED" in w for w in r["warnings"])         # said once
    out, row = _fab(board)
    assert (out["ok"], row["status"]) == (False, "refused")
    assert out["errors"] == [f"antenna AE1: REFUSED — {said}"]


def test_corners_that_hold_pass(production, solve):  # noqa: F811
    r = _gate(production, stackup=JLC, corners=True)
    assert (r["passed"], r["reasons"], r["passed_on"]) == (True, [], "bare")
    out, row = _fab(production)
    assert (out["ok"], out["errors"], row["status"]) == (True, [], "passed")


def test_every_corner_without_a_pass_is_named(production, solve):  # noqa: F811
    solve["by_core"].update({THIN: BAD, THICK: {"ok": False, "error": "rig failure: x"}})
    r = _gate(production, stackup=JLC, corners=True)
    failed, void = r["reasons"]
    assert r["refused_on"] == "antenna" and "thin FAILED" in failed
    assert "the run gave no verdict at thick" in void
    assert ag.void_reasons(r["reasons"]) == []


def test_a_corner_that_misses_one_of_two_bands_names_it(production, solve_bands):
    solve_bands["by_core"][THIN] = bands._dual(high=bands.OFF)
    r = bands._gate(production, stackup=JLC, corners=True)
    (said,) = r["reasons"]
    assert "over the |S11| limit in 5.15-5.85 GHz" in said
    # the record is one antenna's: an entry for the other band alone is refused with it
    out, status = bands._fab(production, bands.MAIN, bands.OTHER)
    assert status == ["refused", "refused"] and "5.15-5.85 GHz" in out["errors"][1]


def test_the_nominal_refusal_is_the_reason_when_there_is_one(production, solve):  # noqa: F811
    solve["by_core"][NOMINAL] = BAD
    r = _gate(production, stackup=JLC, corners=True)
    assert r["passed"] is False and not any("tolerance corner" in x for x in r["reasons"])
    assert any("no verdict at the tolerance corner" in w for w in r["warnings"])


def test_a_corner_does_not_void_the_nominal_sweep(production, solve):  # noqa: F811
    solve["by_core"][THIN] = _sweep_result(BAD, F0, **UNHEALTHY)
    r = _gate(production, stackup=JLC, corners=True)
    assert r["refused_on"] == "antenna"
    assert "its run is in doubt as well" in r["reasons"][0]
    assert ag.void_reasons(r["reasons"]) == []
    assert ag.load_zin_sweep(production, "AE1")["rig_reasons"] == []
    assert len(_sweep_from_board(production, "AE1")[0]) == 401


# --- a corner that was not run --------------------------------------------------------

def test_corners_not_asked_for_are_no_pass(production, solve):  # noqa: F811
    r = _gate(production, stackup=JLC)
    assert len(solve["seen"]) == 1                               # it starts no solve itself
    assert (r["passed"], r["refused_on"], r["corners"]) == (False, "corners", None)
    (said,) = r["reasons"]
    assert "required and not run" in said and "corners=True" in said
    out, row = _fab(production)
    assert (out["ok"], row["status"]) == (False, "refused")
    word, _why, code = judge("openems_antenna_gate", r)
    assert code == 3, word                                       # no verdict, not a bad antenna


@pytest.mark.parametrize("corners", [True, False])
def test_rules_only_says_they_were_required_and_not_run(production, solve, corners):  # noqa: F811
    r = _gate(production, stackup=JLC, corners=corners, rules_only=True)
    assert r["passed"] is None and r["reasons"] == []
    assert any("required and not run" in w for w in r["warnings"])
    assert ("rules_only" in " ".join(r["warnings"])) is corners


def test_no_solver_says_they_were_required_and_not_run(production, solve):  # noqa: F811
    solve["by_core"][NOMINAL] = {"ok": False, "error": "no openEMS"}
    r = _gate(production, stackup=JLC, corners=True)
    assert (r["ok"], r["passed"]) == (False, None)
    assert any("required and not run: thin, thick" in w for w in r["warnings"])


@pytest.mark.parametrize("bad", [
    {"ok": False, "error": "no openEMS"},
    _sweep_result(_series(F0, 45.0, q=0.2), F0, **UNHEALTHY)])
def test_a_corner_whose_run_gave_no_verdict_is_no_pass(production, solve, bad):  # noqa: F811
    solve["by_core"][THIN] = bad
    r = _gate(production, stackup=JLC, corners=True)
    assert (r["passed"], r["refused_on"]) == (False, "corners")
    assert "the run gave no verdict at thin" in r["reasons"][0]
    assert ag.load_zin_sweep(production, "AE1")["rig_reasons"] == []


def test_a_run_stopped_between_corners_leaves_no_pass(
        production, solve, monkeypatch):  # noqa: F811
    real = ag.GateRun.corner

    def corner(self, path, name):
        if name == "thick":
            raise KeyboardInterrupt
        return real(self, path, name)

    monkeypatch.setattr(ag.GateRun, "corner", corner)
    with pytest.raises(KeyboardInterrupt):
        _gate(production, stackup=JLC, corners=True)
    row = _fab(production)[1]
    assert row["status"] == "refused" and "required and not run: thick" in row["detail"]


# --- who reads the verdict ------------------------------------------------------------

@pytest.mark.parametrize("corners, says", [
    (True, "thin FAILED"), (False, "required and not run")])
def test_a_pass_recorded_before_the_project_asked_is_held_to_it(
        board, solve, corners, says):  # noqa: F811
    solve["by_core"][THIN] = BAD
    assert _gate(board, stackup=JLC, corners=corners)["passed"] is True
    assert _fab(board)[0]["ok"] is True
    before = ag.verdict_path_for(board).read_bytes()
    _ask(board)
    out, row = _fab(board)
    assert (out["ok"], row["status"], row["recorded"]["passed"]) == (False, "refused", False)
    assert says in row["detail"]
    assert ag.verdict_path_for(board).read_bytes() == before     # read, not rewritten


def test_a_verdict_the_call_held_stays_refused_in_any_project(board, solve):  # noqa: F811
    solve["by_core"][THIN] = BAD
    said = _gate(board, stackup=JLC, corners=True, enforce_corners=True)["reasons"]
    row = _fab(board)[1]
    assert (row["status"], row["detail"]) == ("refused", said[0])
    assert not any("FAILED" in w for w in row["warnings"])


def test_the_export_checks_without_being_told(production, solve, tmp_path):  # noqa: F811
    solve["by_core"][THIN] = BAD
    _gate(production, stackup=JLC, corners=True)
    pkg = _package(production, tmp_path, None)
    assert pkg.antenna_gate["ok"] is False
    assert any("REFUSED" in e and "tolerance corner thin" in e for e in pkg.errors)


def test_naming_one_antenna_does_not_excuse_another(production, solve, tmp_path):  # noqa: F811
    """A recorded verdict whose corner failed is checked even when the export names only
    some other antenna."""
    solve["by_core"][THIN] = BAD
    _gate(production, stackup=JLC, corners=True)             # AE1: a corner failed
    other = {**ENTRY, "ref": "AE2", "mpn": "2450AT18A0100001E"}
    pkg = _package(production, tmp_path, [other])
    assert pkg.antenna_gate["ok"] is False
    assert any("AE1" in e and "REFUSED" in e for e in pkg.errors)
    # and in a project that does not ask, the export answers for what it was given
    _ask(production, "no")
    assert not any("AE1" in e for e in _package(production, tmp_path, [other]).errors)


def test_an_antenna_with_no_verdict_is_an_error_there(production, tmp_path):
    (missing,) = _package(production, tmp_path, [ENTRY]).errors
    assert "antenna AE1: missing" in missing and "tolerance corners" in missing
    (nobody,) = _package(production, tmp_path, None).errors
    assert "no antenna was named" in nobody
    # a chip antenna is not this gate's: a warning, as in any project
    chip = _package(production, tmp_path, [{**ENTRY, "mpn": "2450AT18A0100001E"}])
    assert chip.errors == [] and any("missing" in w for w in chip.warnings)


def test_a_project_that_does_not_ask_exports_as_before(board, tmp_path):  # noqa: F811
    pkg = _package(board, tmp_path, None)
    assert (pkg.antenna_gate, pkg.errors, pkg.warnings) == (None, [], [])
    pkg = _package(board, tmp_path, [ENTRY])
    assert pkg.errors == [] and any("missing" in w for w in pkg.warnings)


def test_no_checker_is_an_error_there(production, tmp_path):
    pkg = manufacturing.FabPackage("ifa", tmp_path, tmp_path / "manifest.json")
    manufacturing._export_antenna_evidence(pkg, production, tmp_path)
    assert "no antenna_checker" in pkg.errors[0]


@pytest.mark.parametrize("thin, passed", [(BAD, False), (None, True)])
def test_the_refill_check_reads_the_same_verdict(board, solve, thin, passed):  # noqa: F811
    solve["by_core"][THIN] = thin
    _gate(board, stackup=JLC, corners=True)
    _ask(board)
    assert antenna_regions(board)["regions"]["AE1"]["passed"] is passed


def test_a_bare_pass_does_not_stand_in(monkeypatch):
    """The bare port was graded on the nominal laminate alone."""
    v = {"passed": False, "corners_required": True, "match": "lumped", "bare": {"passed": True}}
    row = {"detail": "x"}
    ag._match_row(row, v)
    assert row["passed_on"] is None and row["detail"].endswith("passed on the nominal laminate")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "evals"))
    import grade
    for declared, rec in ((v, {}), ({**v, "corners_required": None}, {"corners_required": True})):
        out: dict = {}
        got = grade._lumped_match_status(out, {"lumped_match_allowed": False}, declared,
                                         {"match": "lumped", **rec}, "refused")
        assert (got, out["passed_on"], out["bare_passed"]) == ("refused", None, True)


def test_the_design_record_says_they_were_required(tmp_path):
    p = _own_index(tmp_path, kicad_pcb="(kicad_pcb)")
    verdict = tmp_path / "demo.antenna_verdict.json"
    verdict.write_text("{}")

    def openems_antenna_gate(pcb_path, antenna_ref):
        return {"ok": True, "passed": False, "verdict_path": str(verdict), "corners": None,
                "corners_required": True}
    writers.keeps_openems_records(openems_antenna_gate)(str(tmp_path / "demo.kicad_pcb"), "AE1")
    assert _index(p)["antenna_verdict"]["outcome"] == {
        "antenna_ref": "AE1", "passed": False, "corners_required": True}


def test_held_is_safe_to_repeat_and_leaves_its_input():
    case = {"name": "thin", "status": "solved", "passed": False, "refused_on": "antenna",
            "over_limit_db": 0.85, "reasons": ["too high"]}
    rec = {"passed": True, "reasons": [], "s11": {"in_band_max_db": -11.02},
           "corners": {"cases": [case]}}
    before = json.dumps(rec)
    assert gate_corners.held(rec, False) is rec
    once = gate_corners.held(rec, True)
    assert json.dumps(rec) == before and gate_corners.held(once, True) == once
    assert once["reasons"] == [
        ("tolerance corner thin FAILED, 0.85 dB over the |S11| limit: too high "
         "(the nominal laminate reads -11.02 dB)")]


# --- the spec key ---------------------------------------------------------------------

def test_a_misspelled_key_is_refused_and_a_value_that_is_no_bool():
    with pytest.raises(SpecKeyError, match="enforce_antenna_corners"):
        parse_board_spec({"enforce_antenna_corner": True})
    with pytest.raises(ValueError, match="must be true or false"):
        parse_board_spec({"enforce_antenna_corners": "yes"})
    assert parse_board_spec({}).enforce_antenna_corners is False


@pytest.mark.parametrize("said, asks", [
    ("required", True), ("true", True), ("requird", True), ("", False), ("No", False)])
def test_what_the_project_file_says(board, said, asks):  # noqa: F811
    _ask(board, said)
    assert antenna_corners.required_by_project(board) is asks


@pytest.mark.parametrize("text", [None, "{}", '{"text_variables": null}', '\ufeff{}'])
def test_a_project_that_says_nothing_does_not_ask(board, text):  # noqa: F811
    pro = board.with_suffix(".kicad_pro")
    pro.unlink() if text is None else pro.write_text(text, encoding="utf-8")
    assert antenna_corners.required_by_project(board) is False
    assert antenna_corners.unreadable(board) is None


# --- a project file that cannot be read (#981) ------------------------------------------

def _cut(pcb: Path) -> None:
    """The project file as an interrupted copy leaves it, after it asked for the corners."""
    _ask(pcb)
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(pro.read_text()[:-2])


@pytest.mark.parametrize("text", ["", "{", "[]", '{"text_variables": {"SILKREIN_ANT', "\xff"])
def test_a_project_that_cannot_be_read_is_not_one_that_does_not_ask(board, text):  # noqa: F811
    board.with_suffix(".kicad_pro").write_bytes(text.encode("latin-1"))
    assert antenna_corners.required_by_project(board) is True
    said = antenna_corners.unreadable(board)
    assert said.startswith("ifa.kicad_pro is") and "could not be read whether" in said


def test_a_project_that_starts_with_a_byte_order_mark_still_asks(production):
    pro = production.with_suffix(".kicad_pro")
    pro.write_bytes(b"\xef\xbb\xbf" + pro.read_bytes())
    assert antenna_corners.required_by_project(production) is True
    assert antenna_corners.unreadable(production) is None


def test_the_gate_says_so_before_any_solve(board, solve):  # noqa: F811
    _cut(board)
    r = _gate(board, stackup=JLC, corners=True)
    assert (r["ok"], r["passed"], solve["seen"]) == (False, None, [])
    assert "ifa.kicad_pro is damaged" in r["error"] and "enforce_corners=True" in r["error"]
    assert "corners_required" not in r                           # nobody knows
    assert r["corners"]["not_run_because"] == "the project file could not be read"
    assert not ag.verdict_path_for(board).exists()
    assert judge("openems_antenna_gate", r)[2] != 0
    # the call can settle it, and the static rules need no answer
    assert _gate(board, stackup=JLC, corners=True, enforce_corners=True)["passed"] is True
    r = _gate(board, stackup=JLC, rules_only=True)
    assert r["ok"] is True and any("could not be read whether" in w for w in r["warnings"])


@pytest.mark.parametrize("named", [[ENTRY], None])
@pytest.mark.parametrize("corners", [True, False])
def test_the_export_takes_no_nominal_pass_there(
        board, solve, tmp_path, corners, named):  # noqa: F811
    """The issue's case: the corner failed, or was never run, and the project is cut off."""
    solve["by_core"][THIN] = BAD
    assert _gate(board, stackup=JLC, corners=corners)["passed"] is True
    _cut(board)
    pkg = _package(board, tmp_path, named)
    assert pkg.antenna_gate["ok"] is False
    unread, refused = pkg.errors
    assert "ifa.kicad_pro is damaged" in unread and "could not be read whether" in unread
    assert "antenna AE1: REFUSED" in refused
    assert antenna_regions(board)["regions"]["AE1"]["passed"] is False


def test_a_verdict_that_holds_at_the_corners_passes_there_and_says_it(
        board, solve, tmp_path):  # noqa: F811
    """Whatever the file asks for, this verdict answers it."""
    _gate(board, stackup=JLC, corners=True)
    _cut(board)
    pkg = _package(board, tmp_path, [ENTRY])
    assert pkg.antenna_gate["ok"] is True and pkg.errors == []
    assert any("could not be read whether" in w for w in pkg.warnings)


def test_an_export_with_no_antenna_or_no_verdict_says_it_too(board, tmp_path):  # noqa: F811
    _cut(board)
    (said,) = _package(board, tmp_path, None).errors
    assert "could not be read whether" in said
    said, missing = _package(board, tmp_path, [ENTRY]).errors
    assert "could not be read whether" in said
    assert "antenna AE1: missing" in missing and "the project may require" in missing
    pkg = manufacturing.FabPackage("ifa", tmp_path, tmp_path / "manifest.json")
    manufacturing._export_antenna_evidence(pkg, board, tmp_path)
    assert len(pkg.errors) == 1 and "could not be read whether" in pkg.errors[0]


def test_the_build_carries_the_key_to_the_board_and_writes_nothing_without_it(tmp_path):
    parts = [{"ref": r, "value": "1k", "footprint": "0603", "symbol": "Device:R",
              "at_mm": [x, 50], "pcb_at_mm": [x, 50]} for r, x in (("R1", 100), ("R2", 110))]
    nets = [{"name": n, "nodes": [["R1", p], ["R2", p]]} for n, p in (("A", "1"), ("B", "2"))]
    got = {}
    for name, extra in (("off", {}), ("no", {"enforce_antenna_corners": False}),
                        ("on", {"enforce_antenna_corners": True})):
        spec = {"parts": parts, "nets": nets,
                "board": {"layers": 2, "size_mm": [40, 30], "origin_mm": [85, 35], **extra}}
        build_project(spec, tmp_path / name, project_name="demo", schematic=False)
        got[name] = tmp_path / name / "demo.kicad_pcb"
    pro = {k: p.with_suffix(".kicad_pro").read_text() for k, p in got.items()}
    assert pro["off"] == pro["no"] and antenna_corners.CORNERS_VAR not in pro["off"]
    assert got["on"].read_text() == got["off"].read_text()       # no byte of the board
    assert {k: antenna_corners.required_by_project(p) for k, p in got.items()} == {
        "off": False, "no": False, "on": True}
