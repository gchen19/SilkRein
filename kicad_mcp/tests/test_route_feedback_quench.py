"""SR-1452 — the accept gate and the lock derivation for router-in-the-loop
placement repair. Hermetic: DRC and the grader are faked; what is under test
is the ORDER of the gate (floor before grade), the tolerance, the exit codes
the upstream loop reads, and which parts get locked.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.pcb import route_feedback_accept as acc
from kicad_mcp.authoring.pcb import route_feedback_quench as q


def _fp(ref: str, x: float, y: float, pads: int, rot: float | None = None) -> str:
    at = f"(at {x} {y}{' ' + str(rot) if rot is not None else ''})"
    pad_lines = "".join(f'\n\t\t(pad "{i + 1}" smd rect\n\t\t\t(at 0 0)\n\t\t)'
                        for i in range(pads))
    return (f'\t(footprint "lib:{ref}"\n\t\t(layer "F.Cu")\n\t\t{at}\n'
            f'\t\t(property "Reference" "{ref}"\n\t\t\t(at 0 0)\n\t\t)'
            f'{pad_lines}\n\t)\n')


def _board(tmp_path: Path, with_copper: bool = False) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    pcb = tmp_path / "b.kicad_pcb"
    body = (_fp("U1", 150, 105, 24, 0) + _fp("L1", 152.1625, 102.0875, 2, 270)
            + _fp("C4", 153.9, 106, 2))
    if with_copper:
        body += "\t(segment\n\t\t(start 1 1)\n\t\t(end 2 2)\n\t)\n"
    pcb.write_text("(kicad_pcb\n" + body + ")\n")
    return pcb


def test_a_krt_without_the_loop_says_so_and_runs_nothing(tmp_path, monkeypatch):
    """#908: KRT 0.25 has no place_route_loop.py. The tool must answer
    ``available`` False, name the KRT it looked at and say what is missing, and
    must not start a route or write a board."""
    from silkrein.server.tools import placement
    monkeypatch.setattr(q, "_run_loop", lambda *a, **k: pytest.fail("the loop ran"))
    monkeypatch.setattr(q, "_baseline", lambda *a, **k: pytest.fail("a baseline was routed"))
    krt = SimpleNamespace(dir=Path("krt"), version="0.25.0", available=lambda: (True, None),
                          script=lambda _name: None)
    monkeypatch.setattr(q, "KiCadRoutingToolsBackend", lambda: krt)
    pcb = _board(tmp_path)
    got = placement.route_feedback(str(pcb), {}, strategy="quench", recipe="bq25622")
    assert got["ok"] is False and got["available"] is False
    assert "krt (KRT 0.25.0) has no py_placer/place_route_loop.py" in got["reason"]
    assert "removed it after 0.23.1" in got["reason"] and "'nudge'" in got["reason"]
    assert "0.22.0" not in got["reason"]            # it named a pin that is not this one
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.kicad_pcb"]


def test_lock_set_locks_ics_by_pad_count_and_named_refs(tmp_path):
    pcb = _board(tmp_path)
    assert q.pad_counts(pcb) == {"U1": 24, "L1": 2, "C4": 2}
    assert q.lock_set(pcb, lock_min_pads=12, extra=None) == ["U1"]
    assert q.lock_set(pcb, lock_min_pads=12, extra=["L1", "R99"]) == ["L1", "U1"]  # R99: unknown
    assert q.lock_set(pcb, lock_min_pads=2, extra=None) == ["C4", "L1", "U1"]


def test_footprint_poses_and_copper_detection(tmp_path):
    pcb = _board(tmp_path)
    poses = q.footprint_poses(pcb)
    assert poses["L1"] == (152.1625, 102.0875, 270.0) and poses["C4"] == (153.9, 106.0, 0.0)
    assert not q._has_copper(pcb) and q._has_copper(_board(tmp_path / "c", with_copper=True))


def _gate(monkeypatch, *, floor, mean, iterations=1000):
    monkeypatch.setattr(acc, "census", lambda routed, rules_from, cli=None:
                        {"unconnected": floor, "drc_errors": 0, "drc_kinds": {}, "floor": floor})
    monkeypatch.setattr(acc, "grade", lambda placed, spec, recipe: mean)
    monkeypatch.setattr(acc, "route_iterations", lambda p: iterations)


def _verdict(**kw):
    return acc.verdict(Path("p.kicad_pcb"), Path("r.kicad_pcb"), None, spec={}, recipe="x",
                       rules_from=Path("orig.kicad_pcb"), **kw)


def test_gate_rejects_a_rising_floor_before_it_even_grades(monkeypatch):
    calls = []
    monkeypatch.setattr(acc, "census", lambda *a, **k: {"unconnected": 2, "drc_errors": 0,
                                                        "drc_kinds": {}, "floor": 2})
    monkeypatch.setattr(acc, "grade", lambda *a, **k: calls.append("graded") or 1.0)
    v = _verdict(baseline_floor=1, baseline_mean=1.0, grade_tolerance=0.005)
    assert v["accept"] is False and v["exit_code"] == acc.REJECT_FLOOR
    assert "floor 2 > baseline 1" in v["why"]
    assert calls == []                                  # the grader was never consulted


def test_gate_rejects_the_e3_trade_a_closed_net_bought_with_a_worse_grade(monkeypatch):
    # bq25622, 2026-09-06: SDA closed (floor 1 → 0) while placement_mean 1.000 → 0.968
    _gate(monkeypatch, floor=0, mean=0.968)
    v = _verdict(baseline_floor=1, baseline_mean=1.0, grade_tolerance=0.005)
    assert v["accept"] is False and v["exit_code"] == acc.REJECT_GRADE
    assert "0.9680 < baseline 1.0000" in v["why"]


def test_gate_accepts_within_tolerance_and_ranks_by_floor_then_iterations(monkeypatch):
    _gate(monkeypatch, floor=0, mean=0.997, iterations=35_377)
    v = _verdict(baseline_floor=1, baseline_mean=1.0, grade_tolerance=0.005)
    assert v["accept"] and v["exit_code"] == 0
    assert abs(v["score"] - (0 + 1e-9 * 35_377)) < 1e-12
    _gate(monkeypatch, floor=1, mean=1.0, iterations=10)
    worse = _verdict(baseline_floor=1, baseline_mean=1.0, grade_tolerance=0.005)
    assert worse["accept"] and worse["score"] > v["score"]   # an open net outranks iterations


def test_gate_without_baselines_never_rejects_on_them(monkeypatch):
    _gate(monkeypatch, floor=5, mean=0.2)
    v = _verdict(baseline_floor=None, baseline_mean=None, grade_tolerance=0.005)
    assert v["accept"] and v["floor"] == 5 and v["mean"] == 0.2


def test_cli_prints_score_only_on_accept_and_logs_every_verdict(tmp_path, monkeypatch, capsys):
    _gate(monkeypatch, floor=0, mean=1.0)
    spec = tmp_path / "spec.json"
    spec.write_text("{}")
    log = tmp_path / "v.jsonl"
    rc = acc.main([str(tmp_path / "p.kicad_pcb"), str(tmp_path / "r.kicad_pcb"),
                   "--spec", str(spec), "--recipe", "bq25622",
                   "--rules-from", str(tmp_path / "o.kicad_pcb"),
                   "--baseline-floor", "1", "--baseline-mean", "1.0", "--log", str(log)])
    out = capsys.readouterr().out
    assert rc == 0 and "ACCEPT_VERDICT" in out
    score_line = next(line for line in out.splitlines() if line.startswith("SCORE="))
    assert 0 <= float(score_line.split("=", 1)[1]) < 1e-3   # floor 0 + a tiny iteration tie-break
    _gate(monkeypatch, floor=0, mean=0.9)
    rc = acc.main([str(tmp_path / "p.kicad_pcb"), str(tmp_path / "r.kicad_pcb"),
                   "--spec", str(spec), "--recipe", "bq25622",
                   "--rules-from", str(tmp_path / "o.kicad_pcb"),
                   "--baseline-floor", "1", "--baseline-mean", "1.0", "--log", str(log)])
    out = capsys.readouterr().out
    assert rc == acc.REJECT_GRADE and "SCORE=" not in out
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert [r["accept"] for r in rows] == [True, False]


def test_cli_turns_a_crash_into_a_reject_not_a_traceback(tmp_path, capsys):
    rc = acc.main([str(tmp_path / "p.kicad_pcb"), str(tmp_path / "r.kicad_pcb"),
                   "--spec", str(tmp_path / "missing.json"), "--recipe", "x",
                   "--rules-from", str(tmp_path / "o.kicad_pcb")])
    assert rc == acc.REJECT_ERROR and "SCORE=" not in capsys.readouterr().out


def test_read_summary_names_a_board_the_router_already_closes(tmp_path):
    res = q.QuenchRepairResult(ok=False)
    log = ('Round 0: routing initial placement...\n'
           'JSON_SUMMARY: {"failed_nets_before": [], "failed_nets_after": [], '
           '"failures_before": 0, "iterations_before": 61122}\n')
    vlog = tmp_path / "v.jsonl"
    vlog.write_text(json.dumps({"accept": True, "floor": 3, "mean": 1.0,
                                "census": {"unconnected": 0}}) + "\n")
    q._read_summary(res, log, vlog, rc=0)
    assert res.stopped_because == "nothing_to_repair" and res.rounds_run == 1
    res2 = q.QuenchRepairResult(ok=False)
    log2 = 'JSON_SUMMARY: {"failed_nets_before": ["SDA"], "failed_nets_after": ["SDA"]}\n'
    q._read_summary(res2, log2, vlog, rc=0)
    assert res2.stopped_because == "converged"          # the accepted round's DRC, not KRT's list


def _round(rounds: Path, n: int, *, gate: bool, kept: bool | None, floor: int = 2) -> dict:
    """One accept-cmd verdict on ``loop_round{n}``, plus KRT's own sidecar for it
    (``kept=None`` writes none)."""
    placed = rounds / f"loop_round{n}.kicad_pcb"
    if kept is not None:
        (rounds / f"loop_round{n}.json").write_text(json.dumps({"round": n, "accepted": kept}))
    return {"accept": gate, "floor": floor, "mean": 0.98 if gate else None,
            "census": {"unconnected": 1}, "placed": str(placed)}


def test_read_summary_counts_the_rounds_krt_kept_not_the_gate_passes(tmp_path):
    """SR-2162, the measured bq25622 log: the gate passes round 0 (the incumbent's
    own score) and round 1, but KRT reverts round 1 for not beating that score;
    rounds 2-3 fail the gate. KRT kept nothing, so nothing was accepted."""
    rounds = tmp_path / "rounds"
    rounds.mkdir()
    vlog = tmp_path / "v.jsonl"
    vlog.write_text("".join(json.dumps(v) + "\n" for v in (
        _round(rounds, 0, gate=True, kept=True),
        _round(rounds, 1, gate=True, kept=False),
        _round(rounds, 2, gate=False, kept=False, floor=4),
        _round(rounds, 3, gate=False, kept=False, floor=4))))
    log = ('JSON_SUMMARY: {"failed_nets_before": ["SCL"], "failed_nets_after": ["SCL"], '
           '"rounds_accepted": 0}\n')
    res = q.QuenchRepairResult(ok=False)
    q._read_summary(res, log, vlog, rc=0)
    assert [v["round"] for v in res.verdicts] == [0, 1, 2, 3]
    assert [v["kept"] for v in res.verdicts] == [False, False, False, False]
    assert res.stopped_because == "no_round_accepted"
    # a round KRT kept is accepted, and the final floor is that round's
    vlog.write_text("".join(json.dumps(v) + "\n" for v in (
        _round(rounds, 0, gate=True, kept=True),
        _round(rounds, 1, gate=True, kept=True, floor=1))))
    res2 = q.QuenchRepairResult(ok=False)
    q._read_summary(res2, log, vlog, rc=0)
    assert [v["kept"] for v in res2.verdicts] == [False, True]
    assert res2.stopped_because == "rounds_exhausted"
    assert q._kept(res2.verdicts)[-1]["floor"] == 1


def test_read_summary_falls_back_to_the_gate_without_a_krt_sidecar(tmp_path):
    rounds = tmp_path / "rounds"
    rounds.mkdir()
    vlog = tmp_path / "v.jsonl"
    vlog.write_text("".join(json.dumps(v) + "\n" for v in (
        _round(rounds, 0, gate=True, kept=None),
        _round(rounds, 1, gate=True, kept=None))))
    res = q.QuenchRepairResult(ok=False)
    q._read_summary(res, 'JSON_SUMMARY: {"failed_nets_before": ["SDA"]}\n', vlog, rc=0)
    assert [v["kept"] for v in res.verdicts] == [False, True]   # round 0 is never a kept round
    assert res.stopped_because == "rounds_exhausted"


def test_a_loop_error_names_the_error_line_not_just_the_echoed_command(tmp_path):
    res = q.QuenchRepairResult(ok=False)
    log = ("usage: place_route_loop.py [-h] --route-args ROUTE_ARGS\n"
           "place_route_loop.py: error: unrecognized arguments: --accept-cmd "
           + "x" * 900 + "\n")
    q._read_summary(res, log, tmp_path / "none.jsonl", rc=2)
    assert res.stopped_because == "loop_error"
    assert res.reason.startswith("place_route_loop.py: error: unrecognized arguments")
