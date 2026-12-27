"""SR-1452, #908 — the accept gate, the lock derivation and the rounds of the
router-in-the-loop placement repair. Hermetic: the router, DRC and the grader are
faked; what is under test is the ORDER of the gate (floor before grade), the
tolerance, the exit codes, which parts get locked, and which rounds are kept.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from silkrein.analysis.analysis.layout_rules import board_keepout_dru_rules
from silkrein.core import sexpr
from silkrein.core.escape_plan import BoardUnreadable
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


def _kinds(own):
    own = own if isinstance(own, dict) else {"shorting_items": own}
    return {kind: {"R1 / U1": n} for kind, n in own.items()}


def _repair(tmp_path, monkeypatch, router, floors, *, means=(1.0,), unconnected=None,
            open_nets=(), own_errors=None, kicad=None, relaid=str, **kw):
    """The loop on a board whose nets A and B cross because R1 is the wrong way round, and
    whose R1 has a way to go, so that each wider cap gives a new placement.
    ``floors``: what DRC finds on each routed board, in order (an exception: it fails), and
    ``open_nets`` the nets it names where any are open; ``own_errors``: how many errors of
    each the placement makes itself, shorts or ``{kind: count}``; ``kicad``: its errors on a
    board before the route, from the poses; ``relaid``: rewrites the board's text."""
    pcb = board(tmp_path, part("U1", 10, 5, ("A", "B")), part("R1", 10, 18, ("B", "A")),
                part("U2", 16, 5, ("C", "D")), part("R2", 16, 14, ("C", "D"), name="lib:C"))
    pcb.write_text(relaid(pcb.read_text()))
    todo, own = list(floors), list(own_errors or [])

    def census(_routed, _rules_from, cli=None):
        floor = todo.pop(0) if len(todo) > 1 else todo[0]
        if isinstance(floor, Exception):
            raise floor
        n = floor if unconnected is None else unconnected
        return {"unconnected": n, "open_nets": sorted(open_nets) if n else [], "drc_errors": 0,
                "drc_kinds": {}, "floor": floor,
                **({"placement_errors": _kinds(own.pop(0))} if own else {})}

    def placed_census(placed, _rules_from, cli=None):
        errors = kicad(q.footprint_poses(placed)) if kicad else []
        return acc.placement_errors(errors, placed, routed=False)

    monkeypatch.setattr(acc, "census", census)
    monkeypatch.setattr(acc, "placed_census", placed_census)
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


# --- what is open is KiCad's to say ------------------------------------------------------

def test_nets_only_kicad_finds_open_are_repaired(tmp_path, monkeypatch):
    """The router calls every net done, KiCad finds A and B in pieces: a round moves their
    parts, and once nothing is open the loop ends."""
    router = _Router(_summary())
    res, _before, _out = _repair(tmp_path, monkeypatch, router, [2, 0], open_nets=("A", "B"))
    assert res.stopped_because == "converged" and res.rounds_run == 2 and set(res.moved) == {"R1"}
    assert res.failed_before == []                             # the router's own list, as it was
    assert res.baseline["census"]["open_nets"] == ["A", "B"]


def test_the_loop_goes_on_when_the_router_stops_naming_nets(tmp_path, monkeypatch):
    router = _Router(_summary("A"), _summary())
    res, _before, _out = _repair(tmp_path, monkeypatch, router, [3, 2, 2, 0], rounds=5,
                                 open_nets=("C",), max_displacement_mm=1.0)
    assert res.stopped_because == "converged" and res.rounds_run == 4
    assert [v["kept"] for v in res.verdicts] == [False, True, False, True]
    assert set(res.verdicts[1]["moved"]) == {"R1"} and "R2" in res.verdicts[2]["moved"]


def test_open_nets_with_no_part_to_move_are_not_called_repaired(tmp_path, monkeypatch):
    locked = ["U1", "U2", "R1", "R2"]
    for name, kw in {"named": {"open_nets": ("A",)}, "unnamed": {}}.items():
        (tmp_path / name).mkdir()
        res, before, out = _repair(tmp_path / name, monkeypatch, _Router(_summary()), [3],
                                   lock_refs=locked, **kw)
        assert res.ok and res.stopped_because == "no_movable_target" and res.rounds_run == 1
        assert ("A" if kw else "3 open") in res.reason and out.read_bytes() == before
    # the same for a net the router names itself
    res, _before, _out = _repair(tmp_path, monkeypatch, _Router(_summary("A")), [3],
                                 lock_refs=locked)
    assert res.stopped_because == "no_movable_target"


def test_nothing_to_repair_is_said_only_when_kicad_finds_nothing_open(tmp_path, monkeypatch):
    res, _before, _out = _repair(tmp_path, monkeypatch, _Router(_summary()), [4], unconnected=0,
                                 open_nets=("A",))
    assert res.stopped_because == "nothing_to_repair" and res.reason is None


# --- errors the placement makes itself ------------------------------------------------------

def test_closed_nets_do_not_pay_for_a_short_the_placement_makes(tmp_path, monkeypatch):
    # floor 3 -> 1: three nets closed, one short of two parts gained
    res, before, out = _repair(tmp_path, monkeypatch, _Router(_summary("A")), [3, 1],
                               own_errors=[0, 1], rounds=1)
    assert res.verdicts[1]["exit_code"] == acc.REJECT_PLACEMENT and not res.verdicts[1]["kept"]
    assert "shorting_items 0 -> 1" in res.verdicts[1]["why"]
    assert res.stopped_because == "no_round_accepted" and out.read_bytes() == before


def test_the_best_board_so_far_is_what_counts_not_the_input(tmp_path, monkeypatch):
    # the input has two such errors, the first round leaves none: from there one is too many
    res, _before, _out = _repair(tmp_path, monkeypatch, _Router(_summary("A")), [5, 3, 1, 2],
                                 own_errors=[2, 0, 1, 0], rounds=3)
    assert [v["kept"] for v in res.verdicts] == [False, True, False, True]
    assert res.verdicts[2]["exit_code"] == acc.REJECT_PLACEMENT and res.final["floor"] == 2


def _violation(kind, *items):
    return {"type": kind, "severity": "error",
            "items": [{"description": d, "uuid": u} for d, u in items]}


def _total(errors):
    """By kind alone, whoever is in them."""
    return {kind: sum(row.values()) for kind, row in errors.items()}


def test_an_error_is_the_placements_when_the_router_laid_nothing_of_it(tmp_path):
    board_file = tmp_path / "in.kicad_pcb"
    board_file.write_text('(kicad_pcb (segment (uuid "old-track")) (zone (uuid "z")))')
    pad, hole = ("Pad 1 [A] of R1 on F.Cu", "p1"), ("PTH pad 2 [GND] of J2", "p2")
    peg, old = ("NPTH pad of H1", "h"), ("Track [B] on F.Cu, length 3 mm", "old-track")
    new, via = ("Track [B] on F.Cu, length 3 mm", "new"), ("Via [B] on F.Cu - B.Cu", "v")
    mine = [_violation("shorting_items", pad, hole), _violation("clearance", pad, old),
            _violation("hole_clearance", peg, pad), _violation("hole_to_hole", hole, peg),
            _violation("courtyards_overlap", ("Footprint R1", "f1"), ("Footprint U1", "f2")),
            _violation("copper_edge_clearance", ("Segment on Edge.Cuts", "e"), pad)]
    routers = [_violation("clearance", pad, new), _violation("shorting_items", new, old),
               _violation("hole_clearance", via, pad), _violation("clearance", old, old),
               _violation("clearance", pad, ("Zone [B] on F.Cu", "z")),
               _violation("copper_edge_clearance", ("Segment on Edge.Cuts", "e"), new),
               _violation("solder_mask_bridge", via, pad)]
    # no kind is left out: neither one for a part alone, nor one nobody has thought of
    text = ("Reference field of R1", "r")
    mine += [_violation("solder_mask_bridge", pad, hole), _violation("items_not_allowed", pad),
             _violation("items_not_allowed", ("Footprint R1", "f1")),
             _violation("silk_overlap", text, pad), _violation("a_kind_of_kicad_11", pad)]
    assert [_total(acc.placement_errors([v], board_file)) for v in mine] == [
        {v["type"]: 1} for v in mine]
    assert [acc.placement_errors([v], board_file) for v in routers] == [{}] * len(routers)
    assert sum(_total(acc.placement_errors(mine + routers, board_file)).values()) == len(mine)
    gone = tmp_path / "gone.kicad_pcb"
    assert sum(_total(acc.placement_errors(mine, gone)).values()) == len(mine) - 1
    # before the route the fill of a zone is the placement's too
    starved = _violation("starved_thermal", ("Zone [A] on F.Cu", "z"), pad)
    assert acc.placement_errors([starved], board_file) == {}
    assert acc.placement_errors([starved], board_file, routed=False) == {
        "starved_thermal": {"R1 / Zone [A] on F.Cu": 1}}
    assert not acc.placement_errors([_violation("clearance", old, old)], board_file, routed=False)


def test_the_census_counts_what_kicads_own_words_say(tmp_path):
    """R1 and R2 are set on each other, and R3 on a track that was there before."""
    import shutil

    import pytest
    if shutil.which("kicad-cli") is None:
        pytest.skip("needs kicad-cli")
    track = ('\t(segment (start 3 15) (end 17 15) (width 0.2) (layer "F.Cu") (net "Z")'
             ' (uuid "%s"))\n')
    old, new = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    ends = [part(f"Z{x}", x, 15, ("Z",), pads=[(0, 0)], body=(0.3, 0.3)) for x in (3, 17)]
    pcb = board(tmp_path, part("R1", 8, 5, ("A", "B")), part("R2", 9, 5, ("C", "D")),
                part("R3", 10, 15, ("E", "Z")), *ends, extra=track % old)
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({"board": {"design_settings": {
        "rules": {"min_clearance": 0.1}}}, "meta": {"version": 1}}))
    kinds = acc.census(pcb, pcb)
    assert kinds["drc_kinds"]["shorting_items"] >= 2
    laid = tmp_path / "routed.kicad_pcb"
    laid.write_text(pcb.read_text().replace(old, new))
    # as the router's own the same track is no fault of the placement
    then, now = (sum(_total(c["placement_errors"]).values())
                 for c in (kinds, acc.census(laid, pcb)))
    assert 1 <= now < then
    assert acc.placed_census(pcb, pcb) == kinds["placement_errors"]
    assert "R1 / R2" in kinds["placement_errors"]["shorting_items"]


def test_one_kind_of_error_does_not_pay_for_another(tmp_path, monkeypatch):
    # a courtyard overlap less and a pad in a rule area more: as many as before
    res, before, out = _repair(
        tmp_path, monkeypatch, _Router(_summary("A")), [5, 1], rounds=1,
        own_errors=[{"courtyards_overlap": 2}, {"courtyards_overlap": 1, "items_not_allowed": 1}])
    assert res.verdicts[1]["exit_code"] == acc.REJECT_PLACEMENT
    assert "items_not_allowed 0 -> 1" in res.verdicts[1]["why"]
    assert "courtyards" not in res.verdicts[1]["why"] and out.read_bytes() == before


def test_a_short_may_become_a_clearance_error_and_not_the_other_way_round():
    short, near = {"shorting_items": {"R1 / R2": 1}}, {"clearance": {"R1 / R2": 1}}
    assert not acc.more_errors(near, short) and acc.more_errors(short, near)
    assert acc.more_errors({"clearance": {"R1 / R2": 2}}, short) == {
        ("clearance", "R1 / R2"): (0, 2)}
    assert not acc.more_errors({}, short) and not acc.more_errors(short, short)
    # and only between the same two
    assert acc.more_errors({"clearance": {"R1 / R3": 1}}, short)


# KiCad's words for what belongs to a part called REF
_WORDS = ["Footprint REF", "Pad 1 [A] of REF on F.Cu", "PTH pad 2 [GND] of REF", "NPTH pad of REF",
          "Reference field of REF", "Segment of REF on F.Silkscreen",
          "Pad 1 [N of X] of REF on B.Cu", "Pad 1 [D[0]] of REF on F.Cu",
          "Pad 5' [A'] of REF on In1.Cu"]


def test_a_part_is_known_by_its_reference_whatever_that_holds():
    for ref in ("R1", "TP 1", "R[1]", "J 2 of 4", "", "<no reference>"):
        assert [acc._part_of(w.replace("REF", ref)) for w in _WORDS] == [ref] * len(_WORDS), ref
    for words in ("Track [B of C] on F.Cu, length 3 mm", "Via [B] on F.Cu - B.Cu",
                  "Segment on Edge.Cuts", "PCB text 'bill of R1' on F.Cu", "Zone [B] on F.Cu",
                  "Rule Area 'north of J1' on F.Cu", ""):
        assert acc._part_of(words) is None, words


def test_a_text_of_a_part_is_that_part():
    for words in ("Value field of TP 1 (10k)", "Footprint text of TP 1 (CE (2) of 3)",
                  "Reference field of TP 1", "Mfr (old) field of TP 1 (ACME)"):
        assert acc._part_of(words) == "TP 1", words


def test_a_list_that_kicad_cuts_off_is_held_to_its_total(tmp_path):
    """DRC names 199 errors of a kind and not always the same ones. Some are not the
    placement's, and those must not hide that the list was cut off."""
    def bridges(u1, u2, drawn=0):
        found = [_violation("solder_mask_bridge", (f"Pad {n} [A] of {ref} on F.Cu", f"{ref}{n}"))
                 for ref, count in (("U1", u1), ("U2", u2)) for n in range(count)]
        found += [_violation("solder_mask_bridge", ("Rectangle on F.Mask", f"d{n}"))
                  for n in range(drawn)]
        return acc.placement_errors(found, tmp_path / "none.kicad_pcb", routed=False)

    one, two = bridges(150, 48, drawn=1), bridges(48, 150, drawn=1)
    assert one == two == {"solder_mask_bridge": {"any parts": 199}}
    assert not acc.more_errors(one, two)
    assert acc.more_errors(one, bridges(150, 0)) == {
        ("solder_mask_bridge", "any parts"): (150, 199)}
    assert not acc.more_errors(bridges(150, 0), one)
    # one less is a whole list, and other kinds are held to theirs
    whole = bridges(149, 48, drawn=1)
    assert whole == {"solder_mask_bridge": {"U1": 149, "U2": 48}}
    assert acc.more_errors(whole, bridges(150, 47, drawn=1))
    short = {"shorting_items": {"R1 / R2": 1}}
    assert set(acc.more_errors({**one, **short}, two)) == {("shorting_items", "R1 / R2")}


def test_an_error_that_drc_names_twice_is_one(tmp_path):
    via = _violation("hole_clearance", ("NPTH pad of H1", "h"), ("Via [B] on F.Cu - B.Cu", "v"))
    pad = _violation("items_not_allowed", ("Pad 1 [A] of R1 on F.Cu", "p"))
    got = acc.placement_errors([via, via, pad, pad], tmp_path / "none.kicad_pcb", routed=False)
    assert _total(got) == {"hole_clearance": 1, "items_not_allowed": 2}    # two areas, one pad


def test_an_error_that_goes_away_does_not_pay_for_one_between_others(tmp_path):
    pad = ("Pad 1 [A] of %s on F.Cu", "p")

    def barred(ref):
        return acc.placement_errors([_violation("items_not_allowed", (pad[0] % ref, "p"))],
                                    tmp_path / "none.kicad_pcb", routed=False)
    assert acc.at_fault(barred("TP 1"), barred("R1"), ["TP 1", "R1"]) == (
        {"TP 1"}, "KiCad finds more errors on the placed board: items_not_allowed 0 -> 1 (TP 1)")
    # a track that was cut up is the same neighbour, and so is any piece of the outline
    old, new = (acc.placement_errors(
        [_violation("clearance", (pad[0] % "R1", "p"), (f"Track [B] on F.Cu, length {n} mm", "t")),
         _violation("copper_edge_clearance", (pad[0] % "R1", "p"), (f"{edge} on Edge.Cuts", "e"))],
        tmp_path / "none.kicad_pcb", routed=False) for n, edge in ((3, "Segment"), (1, "Arc")))
    assert old == new and set(old) == {"clearance", "copper_edge_clearance"}


# --- KiCad grades a placement before it is routed ------------------------------------------------

def _overlap(a, b):
    return _violation("courtyards_overlap", (f"Footprint {a}", a), (f"Footprint {b}", b))


def test_only_the_parts_kicad_names_go_back_and_the_round_goes_on(tmp_path, monkeypatch):
    """The search moves R1 and R2, and KiCad finds R2 at fault wherever it goes."""
    start = {}

    def kicad(poses):
        start.setdefault("R2", poses["R2"])
        return [_overlap("U2", "U1")] + [_overlap("U2", "R2")] * (poses["R2"] != start["R2"])
    router = _Router(_summary("A", "C"), _summary())
    res, _before, _out = _repair(tmp_path, monkeypatch, router, [2, 0], rounds=3, kicad=kicad)
    assert set(res.moved) == {"R1"} and res.verdicts[1]["undone"] == ["R2"]
    assert res.verdicts[1]["moved"] == ["R1"] and res.verdicts[1]["kept"]
    assert len(router.boards) == 2                          # only what KiCad let through


def test_a_placement_kicad_turns_down_is_not_routed(tmp_path, monkeypatch):
    start = {}

    def anywhere_else(poses):
        start.setdefault("R1", poses["R1"])
        return [_violation("a_new_kind", ("Pad 1 [B] of R1 on F.Cu", "p"))] * (
            poses["R1"] != start["R1"])
    router = _Router(_summary("A"))
    res, before, out = _repair(tmp_path, monkeypatch, router, [2, 0], kicad=anywhere_else)
    assert len(router.boards) == 1 and res.rounds_run == 1 and out.read_bytes() == before
    assert res.stopped_because == "no_round_accepted" and "a_new_kind 0 -> 1" in res.reason


def test_an_error_that_names_no_moved_part_refuses_the_whole_placement(tmp_path, monkeypatch):
    start = {}

    def starved(poses):
        start.setdefault("R1", poses["R1"])
        return [_violation("starved_thermal", ("Zone [G] on F.Cu", "z"),
                           ("Pad 1 [G] of U2 on F.Cu", "p"))] * (poses["R1"] != start["R1"])
    router = _Router(_summary("A"))
    res, _before, _out = _repair(tmp_path, monkeypatch, router, [2, 0], kicad=starved)
    assert len(router.boards) == 1 and "starved_thermal" in res.reason and not res.moved


def test_a_placement_kicad_cannot_grade_is_not_routed(tmp_path, monkeypatch):
    answers = iter([[], *[RuntimeError("no report")] * 50])

    def kicad(_poses):
        if isinstance(got := next(answers), Exception):
            raise got
        return got
    router = _Router(_summary("A"))
    res, _before, _out = _repair(tmp_path, monkeypatch, router, [2, 0], kicad=kicad)
    assert len(router.boards) == 1 and res.reason == "no report" and not res.moved


def test_the_part_at_fault_is_the_one_that_moved():
    def count(*errors):
        return acc.placement_errors(list(errors), Path("none.kicad_pcb"), routed=False)
    new = count(_overlap("R1", "R10"), _overlap("R2", "U1"))
    best = count(_overlap("R2", "U1"))
    assert acc.at_fault(new, best, ["R1", "R2"])[0] == {"R1"}
    assert acc.at_fault(new, best, ["R10", "R2"])[0] == {"R10"}
    assert acc.at_fault(best, new, ["R1"]) == (set(), "") == acc.at_fault(new, new, ["R1"])
    pad = _violation("clearance", ("Pad 1 [N of R3] of R4 on B.Cu", "p"),
                     ("PTH pad 2 of J1", "q"))
    slash = count(_overlap("A / B", "U1"))
    assert acc.at_fault(slash, {}, ["A / B", "R1"])[0] == {"A / B"}
    got = acc.at_fault(count(pad), {}, ["R3", "R4", "J1"])
    assert got[0] == {"R4", "J1"} and "clearance 0 -> 1" in got[1]


def test_the_census_names_the_open_nets_as_drc_prints_them(tmp_path):
    def item(text):
        return {"items": [{"description": text}, {"description": text}]}
    routed = tmp_path / "r.kicad_pcb"
    routed.write_text("(kicad_pcb)")
    report = {"violations": [], "unconnected_items": [
        item("Pad 1 [D[0]] of R1 on F.Cu"), item("Track [/A/B] on F.Cu, length 1 mm"),
        item("Pad 2 [D[0]] of R2 on F.Cu")]}
    cli = SimpleNamespace(drc=lambda *_a, **_k: SimpleNamespace(report=report))
    got = acc.census(routed, routed, cli=cli)
    assert got["unconnected"] == 3 and got["open_nets"] == ["/A/B", "D[0]"]


def test_a_net_that_drc_spells_otherwise_still_finds_its_parts(tmp_path):
    pcb = board(tmp_path, part("R1", 5, 5, ("/A{slash}B", "C")), part("R2", 9, 9, ("C", "D")))
    read = qb.read_repair_board(pcb)
    best = q._Routed(pcb, open_nets=("/A/B",))
    assert q._aim(best, read, []) == (["R1"], {"/A{slash}B"})


def test_a_moved_part_leaves_no_old_fill_behind(tmp_path, monkeypatch):
    zone = ('\t(zone (net "A") (layer "F.Cu") (uuid "z")\n\t\t(polygon (pts %s))\n'
            '\t\t(filled_polygon (layer "F.Cu") (pts %s))\n\t)\n')
    zone %= ("(xy 1 1) (xy 9 1) (xy 9 9)",) * 2
    after = {}
    for name, floors in {"moved": [1, 0], "kept": [1, 1]}.items():
        (tmp_path / name).mkdir()
        res, before, out = _repair(
            tmp_path / name, monkeypatch, _Router(_summary("A")), floors, rounds=1,
            relaid=lambda s: s.rstrip()[:-1] + zone + zone.replace('"z"', '"y"') + ")\n")
        after[name] = out.read_text()
        assert bool(res.moved) == (name == "moved")
    assert before.decode() == after["kept"]                    # nothing moved: the file as it was
    assert "filled_polygon" not in after["moved"] and after["moved"].count("(polygon") == 2
    assert qb.without_fills(before.decode())[1] == 2


def test_an_area_open_to_some_nets_is_shut_for_the_search_alone(tmp_path, monkeypatch):
    """#897: such a zone stands open and a rule bars the other nets. The router's own call
    shuts it; the search has to see it shut, and the boards of the loop stay as KiCad grades
    them."""
    area = ('\t(zone (net 0) (net_name "") (layers "F.Cu") (uuid "z") (name "ANT")\n'
            '\t\t(keepout (tracks allowed) (vias allowed) (pads allowed) '
            '(copperpour not_allowed) (footprints allowed))\n'
            '\t\t(polygon (pts (xy 1 1) (xy 3 1) (xy 3 3)))\n\t)\n')
    rules = board_keepout_dru_rules([{"name": "ANT", "allow_nets": ["RF"], "tracks": "not_allowed",
                                      "vias": "not_allowed", "pads": "not_allowed"}])
    searched, read = [], q.read_repair_board

    def spy(pcb):
        got = read(pcb)
        searched.append(got.placed.keepouts[0].bars)
        return got
    monkeypatch.setattr(q, "read_repair_board", spy)

    def relaid(text):
        (tmp_path / "b.kicad_dru").write_text("(version 1)\n" + "\n".join(rules) + "\n")
        return text.rstrip()[:-1] + area + ")\n"
    router = _Router(_summary("A"))
    res, _before, out = _repair(tmp_path, monkeypatch, router, [2, 1], rounds=1, relaid=relaid)
    assert res.moved and len(searched) == 2
    assert all({"tracks", "vias", "pads"} <= set(flags) for flags in searched)
    assert all("(tracks allowed)" in text for text in (*router.boards, out.read_text()))


# --- a board KiCad did not lay out ---------------------------------------------------------

def test_a_board_without_tabs_is_repaired_and_its_ics_are_locked(tmp_path, monkeypatch):
    runs = {}
    for name, relaid in {"tabs": str, "spaces": lambda s: s.replace("\t", "  "),
                         "none": lambda s: s.replace("\t", "")}.items():
        (tmp_path / name).mkdir()
        res, _before, _out = _repair(
            tmp_path / name, monkeypatch, _Router(_summary("A")), [1, 0], rounds=1, relaid=relaid,
            lock_refs=None, lock_min_pads=2)
        assert res.locked_refs == ["R1", "R2", "U1", "U2"], name
        (tmp_path / name / "b").mkdir()
        res, _before, _out = _repair(tmp_path / name / "b", monkeypatch, _Router(_summary("A")),
                                     [1, 0], rounds=1, relaid=relaid)
        assert res.stopped_because == "converged", name
        runs[name] = res.moved
    assert runs["tabs"] and runs["tabs"] == runs["spaces"] == runs["none"]


def test_a_kept_round_is_not_lost_when_its_board_cannot_be_read_again(tmp_path, monkeypatch):
    read, reads = q.read_repair_board, []

    def once(pcb):
        reads.append(pcb)
        if len(reads) > 1:
            raise BoardUnreadable("unclosed")
        return read(pcb)
    monkeypatch.setattr(q, "read_repair_board", once)
    res, before, out = _repair(tmp_path, monkeypatch, _Router(_summary("A")), [3, 2, 1])
    assert res.stopped_because == "loop_error" and "round 1" in res.reason
    assert res.moved and out.read_bytes() != before and res.final["floor"] == 2


def test_a_move_that_cannot_be_written_is_a_result_with_a_reason(tmp_path, monkeypatch):
    def broken(_text, poses):
        raise KeyError(", ".join(poses))
    monkeypatch.setattr(q, "write_poses", broken)
    res, before, out = _repair(tmp_path, monkeypatch, _Router(_summary("A")), [1])
    assert not res.ok and res.stopped_because == "loop_error" and "R1" in res.reason
    assert out.read_bytes() == before
