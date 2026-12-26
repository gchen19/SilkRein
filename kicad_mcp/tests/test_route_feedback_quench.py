"""SR-1452, #908 — the accept gate, the lock derivation and the rounds of the
router-in-the-loop placement repair. Hermetic: the router, DRC and the grader are
faked; what is under test is the ORDER of the gate (floor before grade), the
tolerance, the exit codes, which parts get locked, and which rounds are kept.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from silkrein.core import sexpr
from silkrein.layout.authoring.pcb import quench_board as qb

from kicad_mcp.authoring.pcb import route_feedback_accept as acc
from kicad_mcp.authoring.pcb import route_feedback_quench as q
from tests._quench_boards import board, part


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
    with_copper = _board(tmp_path / "c", with_copper=True)
    assert [len(qb._tracks(sexpr.load(p), {}, {})) for p in (pcb, with_copper)] == [0, 1]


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


# --- the rounds (#908: the loop is SilkRein's own; these claims were made on the log and
# the sidecar files of KRT's script before) -----------------------------------------------

def _summary(*failed, iterations=1000, blockers=()):
    return {"failed_single": list(failed), "total_iterations": iterations,
            "blockers": [{"net": n, "blocked_by": [{"net": b} for b in blockers]} for n in failed]}


class _Router:
    """Routes nothing: hands out one scripted answer per call, the last one again after
    that, and keeps what it was asked to route."""
    version = "0.0"

    def __init__(self, *answers):
        self.answers, self.boards, self.options = list(answers), [], []

    def available(self):
        return True, None

    def route_pcb(self, placed, routed, *, options, timeout_s):
        self.boards.append(Path(placed).read_text())
        self.options.append((options, timeout_s))
        got = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        Path(routed).write_text(self.boards[-1])
        if isinstance(got, Exception):
            raise got
        if isinstance(got, str):
            return SimpleNamespace(ok=False, reason=got, stats={}, log="the log")
        return SimpleNamespace(ok=True, reason=None, stats={"summary": got}, log="the log")


def _repair(tmp_path, monkeypatch, router, floors, *, means=(1.0,), unconnected=None, **kw):
    """The loop on a board whose nets A and B cross because R1 is the wrong way round, and
    whose R1 has a way to go, so that each wider cap gives a new placement.
    ``floors``: what DRC finds on each routed board, in order (an exception: it fails)."""
    pcb = board(tmp_path, part("U1", 10, 5, ("A", "B")), part("R1", 10, 18, ("B", "A")),
                part("U2", 16, 5, ("C", "D")), part("R2", 16, 14, ("C", "D"), name="lib:C"))
    todo = list(floors)

    def census(_routed, _rules_from, cli=None):
        floor = todo.pop(0) if len(todo) > 1 else todo[0]
        if isinstance(floor, Exception):
            raise floor
        return {"unconnected": floor if unconnected is None else unconnected, "drc_errors": 0,
                "drc_kinds": {}, "floor": floor}

    monkeypatch.setattr(acc, "census", census)
    grades = list(means)
    monkeypatch.setattr(acc, "grade", lambda *_a: grades.pop(0) if len(grades) > 1 else grades[0])
    before = pcb.read_bytes()
    out = tmp_path / "out.kicad_pcb"
    res = q.repair_placement_quench(pcb, {}, "x", out_pcb=out, krt_backend=router, cli=object(),
                                    lock_refs=kw.pop("lock_refs", ["U1", "U2"]), **kw)
    assert pcb.read_bytes() == before                   # the board handed in never changes
    return res, before, out


def test_a_board_the_router_already_closes_is_left_alone(tmp_path, monkeypatch):
    router = _Router(_summary(iterations=61122))
    res, before, out = _repair(tmp_path, monkeypatch, router, [3], unconnected=0)
    assert res.ok and res.stopped_because == "nothing_to_repair" and res.rounds_run == 1
    assert len(router.boards) == 1 and out.read_bytes() == before and not res.moved
    assert res.iterations_before == res.iterations_after == 61122


def test_a_round_that_closes_the_board_is_kept_and_ends_the_loop(tmp_path, monkeypatch):
    # KiCad's DRC says connected while the router still lists a net: DRC is the verdict
    router = _Router(_summary("A"), _summary("A", iterations=10))
    res, before, out = _repair(tmp_path, monkeypatch, router, [1, 0], rounds=1)
    assert res.ok and res.stopped_because == "converged" and res.rounds_run == 2
    assert [v["kept"] for v in res.verdicts] == [False, True]
    assert set(res.moved) == {"R1"} and out.read_bytes() != before
    assert q.footprint_poses(out)["R1"] == res.moved["R1"]["to"]
    assert res.baseline["floor"] == 1 and res.final["floor"] == 0
    assert res.failed_before == ["A"] and res.iterations_after == 10


def test_only_a_round_that_beats_the_best_is_kept_not_every_gate_pass(tmp_path, monkeypatch):
    """SR-2162, the measured bq25622 log: the gate passes round 0 (the input's own score)
    and round 1, but round 1 does not beat that score; rounds 2-3 fail the gate. Nothing
    was kept, so nothing was accepted and the input comes back."""
    router = _Router(_summary("A"))
    res, before, out = _repair(tmp_path, monkeypatch, router, [2, 2, 4], rounds=3)
    assert [v["round"] for v in res.verdicts] == [0, 1, 2, 3]
    assert [v["accept"] for v in res.verdicts] == [True, True, False, False]
    assert not any(v["kept"] for v in res.verdicts)
    assert res.stopped_because == "no_round_accepted" and res.final["floor"] == 2
    assert res.ok and not res.moved and out.read_bytes() == before
    # a round that beats the score is kept, and the final floor is that round's
    router = _Router(_summary("A"))
    res2, _before, _out = _repair(tmp_path, monkeypatch, router, [2, 1, 1], rounds=2)
    assert [v["kept"] for v in res2.verdicts] == [False, True, False]
    assert res2.stopped_because == "rounds_exhausted"
    assert q._kept(res2.verdicts)[-1]["floor"] == res2.final["floor"] == 1


def test_a_refused_round_is_undone_and_the_cap_widens_until_the_placement_is_new(
        tmp_path, monkeypatch):
    router = _Router(_summary("A"))
    res, _before, _out = _repair(tmp_path, monkeypatch, router, [1, 1, 5, 0, 1], rounds=4,
                                 max_displacement_mm=1.0)
    caps = [v.get("cap_mm") for v in res.verdicts]
    assert [v["kept"] for v in res.verdicts] == [False, False, False, True, False]
    assert caps[1] < caps[2] < caps[3]
    assert len(set(router.boards)) == len(router.boards)     # no placement is routed twice
    # each try starts from the best board so far, so it stays within its own cap of it
    start = q.footprint_poses(tmp_path / "b.kicad_pcb")["R1"]
    for v in res.verdicts[1:4]:
        x, y, _rot = q.footprint_poses(Path(v["placed"]))["R1"]
        assert abs(x - start[0]) <= v["cap_mm"] and abs(y - start[1]) <= v["cap_mm"]


def test_a_grade_that_drops_refuses_the_round(tmp_path, monkeypatch):
    res, before, out = _repair(tmp_path, monkeypatch, _Router(_summary("A")), [1, 0], rounds=1,
                               means=[1.0, 0.9, 1.0])
    assert res.verdicts[1]["exit_code"] == acc.REJECT_GRADE and not res.moved
    assert out.read_bytes() == before and res.final == {
        "placement_mean": 1.0, "floor": 1, "moved_refs": []}


def test_a_round_that_cannot_be_routed_or_graded_is_a_refused_round(tmp_path, monkeypatch):
    router = _Router(_summary("A"), ValueError("no such file"), "KRT exit 2", _summary("A"))
    res, before, out = _repair(tmp_path, monkeypatch, router, [1, RuntimeError("no report")],
                               rounds=3)
    assert [v["exit_code"] for v in res.verdicts[1:]] == [acc.REJECT_ERROR] * 3
    assert ["no such file" in res.verdicts[1]["why"], "KRT exit 2" in res.verdicts[2]["why"],
            "no report" in res.verdicts[3]["why"]] == [True] * 3
    assert res.stopped_because == "no_round_accepted" and out.read_bytes() == before


def test_an_input_the_router_cannot_route_is_a_loop_error_that_names_the_reason(
        tmp_path, monkeypatch):
    router = _Router("route.py: error: bad argument")
    res, _before, out = _repair(tmp_path, monkeypatch, router, [1])
    assert not res.ok and res.stopped_because == "loop_error" and not out.exists()
    assert res.reason == "route.py: error: bad argument" and res.log_tail == "the log"


def test_the_time_budget_keeps_the_best_round_so_far(tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(q.time, "monotonic", lambda: now[0])
    router = _Router(_summary("A"))
    plain = router.route_pcb

    def slow(*a, **k):
        now[0] += 100.0
        return plain(*a, **k)
    router.route_pcb = slow
    res, _before, _out = _repair(tmp_path, monkeypatch, router, [2, 1], rounds=5, time_budget_s=150)
    assert res.stopped_because == "time_budget" and res.ok
    assert res.rounds_run == 2 and res.final["floor"] == 1 and set(res.moved) == {"R1"}
    assert [t for _o, t in router.options] == [150, 50]      # a round gets what is left


def test_the_loop_ends_when_no_wider_cap_gives_a_new_placement(tmp_path, monkeypatch):
    # a cap of the board's size from the start: the second search finds the same place again
    router = _Router(_summary("A"))
    res, before, out = _repair(tmp_path, monkeypatch, router, [1], rounds=5,
                               max_displacement_mm=20.0)
    assert len(router.boards) == 2 and res.rounds_run == 2
    assert res.stopped_because == "no_round_accepted" and out.read_bytes() == before


def test_a_locked_part_stays_and_every_round_routes_with_the_same_options(tmp_path, monkeypatch):
    router = _Router(_summary("A"))
    res, before, out = _repair(tmp_path, monkeypatch, router, [1], lock_refs=["U1", "R1"])
    assert res.locked_refs == ["R1", "U1"] and out.read_bytes() == before
    assert len(router.boards) == 1                             # nothing may move: nothing to route
    res, _before, _out = _repair(tmp_path, monkeypatch, router, [1], rounds=2)
    # with the edge distance KiCad grades, which KRT does not find in this project (#504)
    assert all(o == {**q.ROUTE_OPTIONS, "board_edge_clearance": 0.5} for o, _t in router.options)


def test_the_loop_gives_the_same_answer_twice(tmp_path, monkeypatch):
    runs = []
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        router = _Router(_summary("A", blockers=("C",)))
        res, _before, out = _repair(tmp_path / name, monkeypatch, router, [2, 1, 1, 0], rounds=3)
        runs.append((res.moved, [v["kept"] for v in res.verdicts], out.read_bytes(), router.boards))
    assert runs[0] == runs[1] and "R2" in runs[0][0]           # a part on a blocker net moves too
