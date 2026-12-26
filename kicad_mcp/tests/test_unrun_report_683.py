"""#683 — a DRC / ERC run that gave no report is not a clean board or sheet.

kicad-cli exits 3 and writes nothing for a file it cannot load. Every surface
here is fed that, once with nothing beside the file and once with a stale,
perfectly clean report from an earlier run, and must say "not graded"."""
from __future__ import annotations

import ast
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core.cli import CliResult, KiCadCli
from silkrein.core.erc_severity import erc_completeness
from silkrein.core.run_report import (
    NoReportError,
    no_report_reason,
    read_report,
    require_report,
)
from silkrein.core.unrun_check import TOOL_FAILURES
from silkrein.route.autorouter import cooperative, engines, finish_adoption, neck_repair
from silkrein.route.autorouter import orchestrator as orch
from silkrein.route.autorouter._verify import drc_before_after
from silkrein.route.autorouter.isolation_dsn import check_routed_isolation
from silkrein.route.autorouter.route_verdict import graded_result, stamp_clean_verdict
from silkrein.route.autorouter.tools import list_unrouted_nets

from tests.util.product_tree import product_files

REPO = Path(__file__).resolve().parents[2]
CLEAN_DRC = {"violations": [], "unconnected_items": [], "schematic_parity": []}
OK = CliResult(0, "", "", report=CLEAN_DRC)
DEAD = CliResult(3, "", "Failed to load board")


@pytest.fixture(params=["stub", "kicad"])
def cli(request, tmp_path):
    """A kicad-cli that rejects every file: a stub, and the real one."""
    if request.param == "kicad":
        if shutil.which("kicad-cli") is None:
            pytest.skip("needs kicad-cli")
        return KiCadCli()
    if sys.platform == "win32":
        pytest.skip("the stub is a shell script")
    stub = tmp_path / "kicad-cli-stub"
    stub.write_text("#!/bin/sh\necho 'Failed to load board' >&2\nexit 3\n")
    stub.chmod(0o755)
    return KiCadCli(binary=str(stub))


@pytest.fixture(params=[False, True], ids=["no_report", "stale_report"])
def project(request, tmp_path):
    """``p.kicad_pcb`` / ``p.kicad_sch`` kicad-cli rejects, and ``routed`` beside it."""
    d = tmp_path / "proj"
    (d / "work").mkdir(parents=True)
    for stem in ("p", "routed"):
        (d / f"{stem}.kicad_pcb").write_text("(kicad_pcb (version 20241229) (garbage\n")
        (d / f"{stem}.kicad_pro").write_text("{}")
    (d / "p.kicad_sch").write_text("(kicad_sch (garbage\n")
    (d / "p.kicad_dru").write_text(
        '(version 1)\n(rule "iso_creepage_A_B"\n\t(constraint creepage (min 8mm)))\n')
    if request.param:
        stale = [d / "p.drc.json", d / "routed.drc.json", d / "p.isolation.json",
                 d / "work" / "before.drc.json", d / "work" / "after.drc.json"]
        for f in stale:
            f.write_text(json.dumps(CLEAN_DRC))
        (d / "p.erc.json").write_text(json.dumps({"sheets": []}))
    return d


# --- the runs themselves ---------------------------------------------------------

def test_a_failed_run_does_not_return_the_last_runs_report(cli, project):
    pcb, sch = project / "p.kicad_pcb", project / "p.kicad_sch"
    for res in (cli.drc(pcb, rules_from=pcb), cli.erc(sch)):
        assert res.returncode != 0
        assert res.report is None
        assert not res.artifacts
    assert not (project / "p.drc.json").exists()
    assert not (project / "p.erc.json").exists()


def test_a_report_written_by_a_run_that_then_failed_is_not_read(tmp_path, monkeypatch):
    cli = KiCadCli(binary="unused")

    def half_written(*args):
        Path(args[args.index("-o") + 1]).write_text('{"violations": [')
        return CliResult(124, "", "timed out")
    monkeypatch.setattr(cli, "_run", half_written)
    assert cli.erc(tmp_path / "a.kicad_sch").report is None
    assert cli._drc_raw(tmp_path / "a.kicad_pcb").report is None


def test_the_readers():
    assert read_report(OK) is CLEAN_DRC
    assert require_report(OK) is CLEAN_DRC
    assert no_report_reason(OK) is None
    failed_with_leftover = CliResult(3, "", "boom", report=CLEAN_DRC)
    for res in (DEAD, failed_with_leftover, None, CliResult(0, "", "")):
        assert read_report(res) is None
        with pytest.raises(NoReportError, match="gave no ERC report"):
            require_report(res, "ERC")
    assert issubclass(NoReportError, TOOL_FAILURES)      # an expected "could not run"


# --- the verdicts ----------------------------------------------------------------

def _ungraded(out: dict) -> None:
    assert out["drc_clean"] is None
    assert out["unconnected_after"] is None
    assert out["drc_errors_by_type"] is None
    assert out["drc_errors_added_by_type"] is None
    assert out["drc_delta"]["checked"] is False
    assert out["drc_after"] is None
    assert "gave no DRC report" in out["not_clean_reasons"][0]
    again = stamp_clean_verdict({"ok": True, **out})
    assert again["drc_clean"] is None
    assert "gave no DRC report" in again["not_clean_reasons"][0]


def test_grade_routed(cli, project):
    out = engines.grade_routed(project / "p.kicad_pcb", project / "routed.kicad_pcb", cli,
                               workdir=project / "work")
    _ungraded(out)
    assert engines.m5_key({"ok": True, **out}) is None


def test_autoroute_verify(cli, project):
    p = SimpleNamespace(pcb=project / "p.kicad_pcb", verify=True, cli=cli,
                        workdir=project / "work", pcb_out_tmp=project / "routed.kicad_pcb",
                        cooperative_summary=None, result={"ok": True})
    orch._AutoroutePass.verify_drc(p)
    _ungraded(p.result)
    assert any("not graded" in w for w in p.result["warnings"])


def test_drc_before_after(cli, project):
    out = drc_before_after(project / "p.kicad_pcb", project / "routed.kicad_pcb", cli,
                           project / "work")
    assert out["drc_delta"]["checked"] is False
    assert out["drc_after"] is None
    assert "gave no DRC report" in out["drc_unrun"]


def test_isolation_gate_refuses(cli, project):
    out = check_routed_isolation(project / "p.kicad_pcb", cli=cli,
                                 report_path=project / "p.isolation.json")
    assert out["ok"] is False
    assert out["checked"] is False
    assert "not checked" in out["reason"]


def test_list_unrouted_nets(cli, project):
    assert list_unrouted_nets(project / "p.kicad_pcb", cli=cli)["ok"] is False


def test_design_review(cli, project):
    from silkrein.server import design_review as dr
    out = dr.run(dr.Review(sch=project / "p.kicad_sch", pcb=project / "p.kicad_pcb", cli=cli))
    for row in ("erc", "drc"):
        assert out["checks"][row]["status"] == dr.FAILED
        assert "report" in out["checks"][row]["error"]
        assert row not in out["passed"]
    assert out["verdict"] != dr.PASS


def test_verify(cli, project, monkeypatch):
    from silkrein.server.tools import core
    monkeypatch.setattr(core, "_cli", cli)
    out = getattr(core.verify, "fn", core.verify)(str(project / "p.kicad_pro"))
    assert out["erc_completeness"]["clean"] is False
    assert out["erc_completeness"]["errors"] is None
    assert out["erc_completeness"]["checked"] is False
    for side in ("erc", "drc"):
        assert out[side]["ok"] is False
        assert out[side]["report"] is None


def test_erc_completeness_still_grades_a_real_report():
    assert erc_completeness({"sheets": [{"violations": []}]})["clean"] is True


def test_placement_legality_and_probe(cli, project):
    from silkrein.layout.authoring.pcb import placement_portfolio as pp
    pcb = project / "p.kicad_pcb"
    legal, info = pp.legality(cli, pcb, pcb, {})
    assert legal is False
    assert info["added"]
    krt = SimpleNamespace(route_pcb=lambda a, b, **_kw: SimpleNamespace(
        ok=bool(shutil.copy(a, b)), stats={}, reason=None))
    assert pp.probe_route(krt, cli, pcb, pcb, route_nets=None, timeout_s=1)["ok"] is False


# --- one side only ---------------------------------------------------------------

def test_a_missing_before_report_leaves_the_after_verdict():
    keys, verdict = graded_result(DEAD, OK)
    assert keys["drc_clean"] is True
    assert keys["unconnected_after"] == 0
    assert keys["drc_errors_added_by_type"] is None
    assert keys["drc_delta"]["checked"] is False
    assert "unknown" in verdict["warning"]
    assert "drc_unrun" not in keys


def test_a_later_grade_clears_the_unrun_reason():
    result = {"ok": True, **graded_result(OK, DEAD)[0]}
    result.update(graded_result(OK, OK)[0])
    assert stamp_clean_verdict(result)["drc_clean"] is True
    assert "drc_unrun" not in result


# --- best ------------------------------------------------------------------------

def _arm(after: CliResult, **kw) -> dict:
    return {"ok": True, "vias": 9, "track_mm": 90.0, **graded_result(OK, after)[0], **kw}


def test_best_excludes_an_ungraded_arm_and_says_so(tmp_path, monkeypatch):
    one_open = CliResult(0, "", "", report={**CLEAN_DRC, "unconnected_items": [{"items": []}]})
    arms = {"freerouting": _arm(DEAD, vias=0, track_mm=0.0), "krt": _arm(one_open)}

    def run(_pcb, arm, _results, *, out_pcb, **_kw):
        out_pcb.write_text("(kicad_pcb)")
        return {**arms[arm], "pcb_out": str(out_pcb)}
    monkeypatch.setattr(engines, "_route_arm", run)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")

    def best(*names):
        return engines.route_with_engine(pcb, "best", out_pcb=tmp_path / "o.kicad_pcb",
                                         fr_route=None, best_arms=names, cli=object())
    out = best("freerouting", "krt")
    assert out["engine_chosen"] == "krt"
    row = out["engines"]["freerouting"]
    assert row["drc_clean"] is None
    assert "gave no DRC report" in row["ungraded"]
    assert any("freerouting" in w and "not in the comparison" in w for w in out["warnings"])
    assert out["engines"]["krt"]["ungraded"] is None
    alone = best("freerouting")
    assert alone["ok"] is False
    assert "gave no DRC report" in alone["reason"]


# --- the loops that adopt a board on its DRC ---------------------------------------

def test_an_ungraded_finish_is_never_adopted():
    open_board = {**CLEAN_DRC, "unconnected_items": [{"items": []}]}
    assert finish_adoption.adoption_verdict(open_board, CLEAN_DRC)["adopt"] is True
    for fr, fin in ((open_board, None), (None, CLEAN_DRC)):
        got = finish_adoption.adoption_verdict(fr, fin)
        assert got["adopt"] is False
        assert "not graded" in got["reason"]


def test_neck_repair_keeps_the_routed_board_when_the_drc_dies(tmp_path):
    routed = tmp_path / "r.kicad_pcb"
    routed.write_text('(kicad_pcb\n\t(segment (start 0 0) (end 5 0) (width 0.1) '
                      '(layer "F.Cu") (net 1) (uuid "a"))\n)\n')
    given = tmp_path / "g.kicad_pcb"
    given.write_text("(kicad_pcb\n)\n")
    text = routed.read_text()
    for reports in ([None], [CLEAN_DRC, None]):
        left = iter(reports)
        info = neck_repair.repair_sub_min_tracks(given, routed, 0.2, lambda _b, it=left: next(it),
                                                 tmp_path)
        assert info["found"] == 1
        assert info["adopted"] is False
        assert "no report" in info["reason"]
        assert routed.read_text() == text


def test_krt_finish_does_not_read_an_ungraded_board_as_complete(cli, project):
    out = cooperative.krt_finish_residual(project / "p.kicad_pcb", cli=cli)
    assert out["ok"] is False
    assert out["finished"] is False
    assert out["stage"] == "not_graded"
    assert out["final_residual"] is None


def test_a_pipeline_stops_at_a_first_stage_nobody_could_grade(cli, project, monkeypatch):
    from silkrein.route.autorouter import hybrid
    monkeypatch.setattr(hybrid, "_unavailable", lambda *_a: None)
    pcb, first = project / "p.kicad_pcb", project / "routed.kicad_pcb"
    out = hybrid.route_hybrid(pcb, "fr_then_trouting", out_pcb=project / "out.kicad_pcb",
                              fr_route=None, cli=cli, timeout_s=60,
                              first_result={"ok": True, "pcb_out": str(first)})
    assert out["stage"] == "first_not_graded"
    assert out["drc_clean"] is None
    assert any("not graded" in w for w in out["warnings"])


# --- no new `report or {}` -----------------------------------------------------------

def _or_empty_reports(source: str) -> list[int]:
    """Lines that turn a missing report into an empty one: ``x.report or {}``,
    ``getattr(x, "report", …) or {}``, ``read_report(x) or {}``."""
    def is_report(n: ast.AST) -> bool:
        if isinstance(n, ast.IfExp):
            return is_report(n.body)
        if isinstance(n, ast.Attribute):
            return n.attr == "report"
        if not isinstance(n, ast.Call):
            return False
        name = getattr(n.func, "id", getattr(n.func, "attr", None))
        return name == "read_report" or (name == "getattr" and len(n.args) > 1
                                         and getattr(n.args[1], "value", None) == "report")

    def is_empty_dict(n: ast.AST) -> bool:
        return (isinstance(n, ast.Dict) and not n.keys) or (
            isinstance(n, ast.Call) and getattr(n.func, "id", None) == "dict" and not n.args)
    return [n.lineno for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or)
            and is_report(n.values[0]) and is_empty_dict(n.values[-1])]


@pytest.mark.parametrize("line", [
    "cli.drc(b).report or {}", "(res.report or {}).get('x')", "getattr(r, 'report', None) or {}",
    "(r.report if r else None) or {}", "read_report(r) or {}", "r.report or dict()"])
def test_the_scan_sees_the_pattern(line):
    assert _or_empty_reports(line) == [1]


def test_no_site_reads_a_missing_report_as_an_empty_one():
    scripts = [REPO / "kicad_mcp" / "scripts", REPO / "scripts"]
    files = [*product_files().values(), *(f for d in scripts for f in d.rglob("*.py"))]
    assert len(files) > 500
    found = [f"{f.relative_to(REPO)}:{n}" for f in files
             if "report" in (text := f.read_text(encoding="utf-8", errors="replace"))
             for n in _or_empty_reports(text)]
    assert not found, ("a run that gave no report would read as zero errors; use "
                       f"silkrein.core.run_report instead: {found}")
