"""#143 — no DRC report is no verdict, wherever a board is judged.

KiCad gives none for a board it cannot open, or when it times out. Read as an empty report it
is 0 open and 0 errors, the best score there is. ``test_ungraded_board_143`` covers the routers
and ``best``; this file covers the other judges.
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core import drc_report
from silkrein.layout.authoring.pcb import placement_portfolio, route_feedback, route_feedback_accept
from silkrein.layout.authoring.recipes import hot_loop_stitch
from silkrein.route import patch_loop, run_record
from silkrein.route.autorouter import (
    _verify,
    cooperative,
    engines,
    finish_adoption,
    isolation_dsn,
    neck_repair,
    per_net_finish,
    pour_confirm,
    route_verdict,
    waypoint_steer,
)

LOST = SimpleNamespace(report=None, stderr="Failed to load board", stdout="", returncode=3)
TEXT = """(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) (net 0 "") (net 1 "A")
 (segment (start 5 5) (end 9 5) (width 0.1) (layer "F.Cu") (net 1)
  (uuid "00000000-0000-0000-0000-000000000001")))
"""


def _report(opens=0, *errors):
    return {"unconnected_items": [{"items": [{"description": f"Pad {i} [A] of U1", "uuid": str(i)}]}
                                  for i in range(opens)],
            "violations": [{"type": t, "severity": "error", "items": []} for t in errors]}


def _ok(opens=0, *errors):
    return SimpleNamespace(report=_report(opens, *errors), stderr="", stdout="", returncode=0)


def _cli(answers):
    """A kicad-cli that answers ``drc`` by board name; a name it does not know is lost."""
    return SimpleNamespace(drc=lambda pcb, **_kw: answers.get(Path(pcb).name, LOST),
                           refill_zones=lambda *_a, **_k: None)


@pytest.fixture
def boards(tmp_path):
    out = []
    for name in ("in", "out"):
        p = tmp_path / f"{name}.kicad_pcb"
        p.write_text(TEXT)
        p.with_suffix(".kicad_pro").write_text(json.dumps({"board": {}, "net_settings": {}}))
        out.append(p)
    return out


def test_the_report_of_a_lost_board():
    judged = drc_report.judged_report(LOST)
    assert finish_adoption.errors_by_type(judged) == {drc_report.NO_REPORT: 1}
    assert judged["no_report"] == "Failed to load board"
    with pytest.raises(drc_report.NoDrcReportError, match=r"b\.kicad_pcb: Failed to load"):
        drc_report.counted_report(LOST, "x/b.kicad_pcb")
    fine = _ok(2)
    assert drc_report.judged_report(fine) is fine.report is drc_report.counted_report(fine, "b")
    assert drc_report.why_no_report(SimpleNamespace(report=None)) == "no DRC report"


@pytest.mark.parametrize("fr,fin", [(_report(2), drc_report.judged_report(LOST)),
                                    (drc_report.judged_report(LOST), _report(0))])
def test_a_finish_is_adopted_only_when_both_boards_were_checked(boards, tmp_path, fr, fin):
    before, after = boards
    after.write_text(TEXT.replace("(end 9 5)", "(end 9 6)"))
    adopt, said = finish_adoption.judge_finish(before, after, fr_report=fr, grade=lambda _b: fin,
                                               workdir=tmp_path)
    assert adopt is None and "could not check" in said["rejected_reason"]
    assert said["finished_unrouted"] is None
    row = {"net": "A"}

    def route(_cur, cand, _net, _t):
        shutil.copy(after, cand)
        return True, None
    got = per_net_finish._try_net(before, before, fr, tmp_path / "c.kicad_pcb", row,
                                  lambda _b: fin, route, 1.0)
    assert got is None and row["outcome"] == "refused" and "could not check" in row["reason"]


def test_a_widened_track_ships_only_when_it_was_checked(boards, tmp_path):
    before, routed = boards
    before.write_text(TEXT.replace("0000001", "0000002").replace("(end 9 5)", "(end 9 7)"))
    lost = drc_report.judged_report(LOST)
    answers = iter([_report(0, "clearance"), lost])
    got = neck_repair.repair_sub_min_tracks(before, routed, 0.2, lambda _b: next(answers), tmp_path)
    assert got["found"] == 1 and not got["adopted"] and routed.read_text() == TEXT
    got = neck_repair.repair_sub_min_tracks(before, routed, 0.2, lambda _b: lost, tmp_path)
    assert not got["adopted"] and "could not check" in got["reason"] and routed.read_text() == TEXT
    got = neck_repair.repair_sub_min_tracks(before, routed, 0.2, lambda _b: _report(), tmp_path)
    assert got["adopted"]                       # the same change, checked


def test_the_before_and_after_check_has_no_delta(boards, tmp_path, monkeypatch):
    before, after = boards
    monkeypatch.setattr(_verify, "refill_and_drc", lambda *_a, **_k: (LOST, {}))
    got = _verify.drc_before_after(before, after, _cli({"in.kicad_pcb": _ok(3)}), tmp_path)
    assert got["ok"] is False and got["stage"] == "drc" and got["drc_delta"] is None
    assert got["drc_before"] == _report(3)


def test_the_isolation_gate_does_not_pass_it(boards):
    got = isolation_dsn.check_routed_isolation(boards[1], rule_names=["iso_a_b"], cli=_cli({}))
    assert (got["ok"], got["checked"]) == (False, False) and "Failed to load" in got["reason"]
    got = isolation_dsn.check_routed_isolation(boards[1], rule_names=["iso_a_b"],
                                               cli=_cli({"out.kicad_pcb": _ok()}))
    assert (got["ok"], got["checked"]) == (True, True)


def test_a_waypoint_route_is_not_clean(boards, tmp_path, monkeypatch):
    from silkrein.core import zone_fill_transplant
    monkeypatch.setattr(zone_fill_transplant, "refill_and_drc", lambda *_a, **_k: (LOST, {}))
    result = {"ok": True}
    waypoint_steer._grade(None, boards[1], boards[0], _ok(2), tmp_path, result)
    assert result["ok"] is False and result["unconnected"] is None is result["drc_errors"]
    assert route_verdict.stamp_clean_verdict(result)["drc_clean"] is False


def test_an_unchecked_confirming_trace_stays_off_the_board(boards, tmp_path, monkeypatch):
    board = boards[0]
    board.write_text(TEXT.rstrip()[:-1]
                     + '\n\t(zone\n\t\t(net 1)\n\t\t(net_name "A")\n\t\t(layer "F.Cu")\n\t)\n)\n')
    was = board.read_text()
    trace = tmp_path / "trace.kicad_pcb"
    trace.write_text(was.replace("(end 9 5)", "(end 9 9)"))
    monkeypatch.setattr(pour_confirm, "_route_confirm", lambda *_a: {"board": trace, "summary": {}})
    monkeypatch.setattr(pour_confirm, "stripped_drc", lambda b, _cli: {
        "ran": b != trace, "errors": [], "open": {} if b == trace else {"A": 1}})
    got = pour_confirm.confirm_pour_nets(board, ["A"], out_pcb=board, cli=object(), width_mm=0.2)
    assert not got["checked"] and got["confirmed"] == [] and got["unconfirmed"] == ["A"]
    assert board.read_text() == was and "could not check" in got["nets"]["A"]["reason"]


def _coop(monkeypatch, boards, names):
    """``cooperative_route`` where Freerouting writes a board and KRT is not installed."""
    before, out = boards

    def route(_pcb, dst, **_kw):
        shutil.copy(before, dst)
        return SimpleNamespace(ok=True, reason=None, stats={})
    monkeypatch.setattr(cooperative, "list_unrouted_nets", lambda *_a, **_k: names)
    return cooperative.cooperative_route(
        before, out_pcb=out, cli=_cli({"in.kicad_pcb": _ok(1)}),
        fr_backend=SimpleNamespace(version="2.6.0", available=lambda: (True, None),
                                   route_pcb=route),
        krt_backend=SimpleNamespace(version="x", available=lambda: (False, "not installed")))


@pytest.mark.parametrize("names", [{"ok": False, "reason": "drc failed rc=3"},
                                   {"ok": True, "nets": []}, {"ok": True, "nets": [{"name": "A"}]}])
def test_cooperative_route_does_not_call_it_clean(monkeypatch, boards, names):
    got = _coop(monkeypatch, boards, names)
    assert got["ok"] is False and got["stage"] == "drc" and got["drc_clean"] is False
    assert got["unconnected_after"] is None and got.get("final_residual") is None


def test_an_unreadable_net_list_is_not_an_empty_one(boards, monkeypatch):
    from silkrein.route.autorouter import tools
    got = tools.list_unrouted_nets(boards[1], cli=_cli({}))
    assert got["ok"] is False and "Failed to load" in got["reason"]
    assert cooperative._unrouted(boards[1], _cli({}))[0] is None
    assert cooperative._fp_unrouted(boards[1], {"A", "B"}, _cli({})) == 2
    fin = cooperative.krt_finish_residual(boards[1], cli=_cli({}), krt_backend=SimpleNamespace(
        version="x", available=lambda: (True, None)))
    assert fin["ok"] is False and fin["finished"] is False and fin["stage"] == "drc"


def test_best_does_not_start_an_arm_from_it(boards, monkeypatch):
    monkeypatch.setattr(engines, "route_with_engine", lambda *_a, **_k: pytest.fail("routed"))
    first = {"ok": False, "stage": "drc", "reason": "KiCad could not check it",
             "pcb_out": str(boards[1])}
    got = engines._route_arm(boards[0], "trouting_then_krt", {"trouting": first},
                             out_pcb=boards[1], confirm_pour=None)
    assert got == {"ok": False, "engine": "trouting_then_krt", "stage": "drc",
                   "reason": "KiCad could not check it"}


def test_the_record_says_why_an_arm_failed():
    facts = run_record._facts({"engines": {
        "krt": {"ok": False, "stage": "drc", "reason": "undefined layers (*.Cu)"},
        "trouting": {"ok": True, "unconnected": 1, "reason": None}}})
    assert [a.get("reason") for a in facts["arms"]] == ["undefined layers (*.Cu)", None]


@pytest.mark.parametrize("row,again", [
    ({"stage": "drc", "open": None}, True), ({"stage": "drc", "open": 3}, False),
    ({"stage": "input_changed", "open": None}, True), ({"open": 0}, False)])
def test_a_round_that_was_scored_has_a_verdict(row, again):
    assert patch_loop._no_verdict({"record": "r", **row}) is again


def test_placement_judges_do_not_rank_it(boards, tmp_path):
    krt = SimpleNamespace(route_pcb=lambda pcb, dst, **_k: (
        shutil.copy(pcb, dst), SimpleNamespace(ok=True, reason=None, stats={}))[1])
    for answers, ok in (({}, False), ({"in.routed.kicad_pcb": _ok(1)}, True)):
        got = placement_portfolio.probe_route(krt, _cli(answers), boards[0], boards[0],
                                              route_nets=None, timeout_s=1)
        assert got["ok"] is ok and bool(got.get("m5_key")) is ok
    with pytest.raises(drc_report.NoDrcReportError):
        route_feedback_accept.census(boards[1], boards[0], cli=_cli({}))
    assert route_feedback._hard_drc_count(_cli({}), boards[1], tmp_path, "t") is None
    assert hot_loop_stitch._measure_stitch(boards[1], _cli({})) == (math.inf, math.inf, set())


def test_the_bench_does_not_count_it(boards):
    import sys
    sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
    import router_bench
    with pytest.raises(drc_report.NoDrcReportError):
        router_bench._drc_census(_cli({}), boards[1], boards[0])


# --- a timeout loses one answer, not the work ------------------------------------------------

SLOW = SimpleNamespace(report=None, stdout="", returncode=124, stderr=(
    "kicad-cli timed out after 600s: kicad-cli pcb drc " + "/a/long/folder" * 30))


def test_a_timeout_is_named_whatever_the_path():
    why = drc_report.why_no_report(SLOW)
    assert why.startswith("kicad-cli timed out after 600s") and len(why) < 310
    assert drc_report.timed_out(why)
    assert not drc_report.timed_out(drc_report.why_no_report(LOST))
    assert not drc_report.timed_out(None)


def test_best_tries_the_next_arm_after_a_timeout(boards, monkeypatch):
    monkeypatch.setattr(engines, "route_with_engine", lambda *_a, **_k: {"ok": True, "ran": True})
    first = {"ok": False, "stage": "drc", "pcb_out": str(boards[1]),
             "reason": f"KiCad could not check it: {drc_report.why_no_report(SLOW)}"}
    got = engines._route_arm(boards[0], "trouting_then_krt", {"trouting": first},
                             out_pcb=boards[1], confirm_pour=None)
    assert got == {"ok": True, "ran": True}


@pytest.mark.parametrize("copper,stage,lost,said", [
    ("(via)", "drc", SLOW, None), ("(via)", "drc", LOST, "fanout was not used (Failed to load"),
    ("(via)", "fanout", SLOW, "fanout was not used"),
    ("", "drc", SLOW, "fanout stamped no copper")])
def test_a_fanout_kicad_had_no_time_to_check_is_still_routed(boards, monkeypatch, copper, stage,
                                                             lost, said):
    from silkrein.route.autorouter import fanout_stage

    def fan(_pcb, out, **_kw):
        Path(out).parent.mkdir(parents=True)
        shutil.copy(boards[0], out)
        return {"ok": False, "stage": stage, "reason": drc_report.why_no_report(lost),
                "pcb_out": str(out),
                "_copper": copper, "_locked_uuids": [], "warnings": []}
    monkeypatch.setattr(fanout_stage, "fanout_board", fan)
    asked = []

    def route(pcb, _target):
        asked.append(pcb)
        return {"ok": True}
    got = fanout_stage.route_fanned(route, boards[0], boards[1].with_name("t.kicad_pcb"),
                                    fanout="bga", verify=False, fr_version="2.6.0")
    assert (asked != [str(boards[0])]) is (said is None)
    assert [w for w in got["warnings"] if w.startswith(said or "fanout")] or said is None
    assert got["fanout"]["pcb_out"] is None      # a temp file, gone by now


CLOSE = SimpleNamespace(report={"violations": [{"type": "clearance", "severity": "error",
                                                "description": "rule 'iso_clearance_a'",
                                                "items": []}]})


@pytest.mark.parametrize("before,answer,stage", [
    ("drc", LOST, "drc"), (None, SLOW, "isolation_unchecked"), (None, CLOSE, "isolation_gate")])
def test_the_isolation_stage_says_what_was_checked(boards, tmp_path, before, answer, stage):
    from silkrein.route.autorouter import orchestrator
    for b in boards:
        b.with_suffix(".kicad_dru").write_text(
            '(version 1)\n(rule "iso_clearance_a" (constraint clearance (min 2mm)))\n')
    one = SimpleNamespace(pcb=boards[0], isolation_rules=["x"], isolation_certified_barriers=None,
                          cli=_cli({"in.kicad_pcb": _ok(), "out.kicad_pcb": answer}),
                          workdir=tmp_path, si_aug=None, pcb_out_tmp=boards[1],
                          result={"ok": before is None, "stage": before})
    orchestrator._AutoroutePass.isolation_gate(one)
    assert one.result["ok"] is False and one.result["stage"] == stage


def test_a_quench_without_a_baseline_says_so(boards, monkeypatch):
    from silkrein.layout.authoring.pcb import route_feedback_quench as quench
    monkeypatch.setattr(quench.accept, "grade", lambda *_a: None)
    monkeypatch.setattr(quench, "_run_loop", lambda *_a, **_k: pytest.fail("the loop ran"))
    krt = SimpleNamespace(version="x", available=lambda: (True, None), script=lambda _n: Path("x"),
                          route_pcb=lambda *_a, **_k: SimpleNamespace(ok=True, stats={}))
    got = quench.repair_placement_quench(boards[0], {}, "r", krt_backend=krt, cli=_cli({}))
    assert not got.ok and "could not check" in got.reason


def test_the_bench_keeps_a_board_whose_reference_was_lost(tmp_path, monkeypatch, capsys):
    import sys
    sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
    import router_bench as rb
    monkeypatch.setattr(rb.corpus, "resolve_board", lambda _n: (tmp_path / "s.kicad_pcb",
                                                                {"id": "s", "tier": "a"}))
    monkeypatch.setattr(rb, "_build_pre_fixture", lambda *_a, **_k: {"baseline": {}})
    (tmp_path / "s.kicad_pcb").write_text(TEXT)
    got = rb._build_pre_corpus("d3:s", tmp_path, _cli({}), reuse=False)
    assert got == {"baseline": {}, "tier": "a", "reference": None}
    assert "no reference" in capsys.readouterr().err


@pytest.mark.parametrize("ask", ["drc", "refill", "erc"])
def test_a_lost_report_is_not_the_last_runs(boards, monkeypatch, ask):
    """The report file of an earlier run is still there when the next one writes none."""
    from silkrein.core.cli import CliResult, KiCadCli
    cli = KiCadCli.__new__(KiCadCli)
    sch = boards[0].with_suffix(".kicad_sch")
    sch.write_text('(kicad_sch (uuid "u"))')
    runs = []

    def run(*args, **_kw):
        runs.append(args)
        if len(runs) == 1:
            Path(args[args.index("-o") + 1]).write_text(json.dumps(
                {"sheets": []} if ask == "erc" else _report()))
            return CliResult(0, "", "", list(args))
        return CliResult(124, "", SLOW.stderr, list(args))
    monkeypatch.setattr(cli, "_run", run)

    def go():
        if ask == "erc":
            return cli.erc(sch)
        return cli._refill_zones_raw(boards[0]) if ask == "refill" else cli._drc_raw(boards[0])
    assert go().report is not None
    assert go().report is None
