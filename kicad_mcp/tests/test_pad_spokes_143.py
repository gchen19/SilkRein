"""#143: a short track for a pad that hangs on its pour by too few spokes."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.route import pad_spokes as ps
from silkrein.route.explain import explain_route
from silkrein.route.intent_route import route_with_intent


def _pad(ref: str, x: float, number: str = "1", dy: float = 0.0) -> str:
    return (f'\n (footprint "x:R" (layer "F.Cu") (at {x} 10) (property "Reference" "{ref}")'
            f' (pad "{number}" smd rect (at 0 0) (size 2 1) (layers "F.Cu") (net 1 "D{{slash}}0")'
            f' (uuid "pad-{ref}"))'
            f' (pad "{number}" smd rect (at 0 {9 + dy}) (size 2 1) (layers "F.Cu") (net 0 "")))')


def _ring(*points: tuple[float, float]) -> str:
    pts = " ".join(f"(xy {x} {y})" for x, y in points)
    return f'\t\t(filled_polygon\n\t\t\t(layer "F.Cu")\n\t\t\t(pts {pts})\n\t\t)\n'


def _pour(x: float) -> str:
    """Copper to the left and right of a pad at ``x``, 0.3 mm off; a spoke joins the left."""
    return (_ring((x - 5, 5), (x - 1.3, 5), (x - 1.3, 9.75), (x - 0.5, 9.75), (x - 0.5, 10.25),
                  (x - 1.3, 10.25), (x - 1.3, 15), (x - 5, 15))
            + _ring((x + 1.3, 5), (x + 5, 5), (x + 5, 15), (x + 1.3, 15)))


BOARD = ('(kicad_pcb (version 20241229) (generator "t")\n'
         ' (layers (0 "F.Cu" signal "Top (hot)") (31 "B.Cu" signal))\n'
         ' (net 0 "") (net 1 "D{slash}0") (net 2 "S")' + _pad("R1", 10) + _pad("R2", 30)
         + '\n\t(zone\n\t\t(net 1)\n\t\t(net_name "D{slash}0")\n\t\t(layer "F.Cu")\n'
         + _pour(10) + _pour(30) + "\t)\n)\n")
PRO = json.dumps({"board": {"design_settings": {"rules": {"min_track_width": 0.15}}},
                  "net_settings": {"classes": [
                      {"name": "Default", "track_width": 1.5, "clearance": 0.2}]}})
SPOT = {"R1": 10.0, "R2": 30.0}
_TRACK = re.compile(r"start ([\d.]+) ([\d.]+)\) \(end ([\d.]+) ([\d.]+)\).*uuid \"([^\"]+)\"")


class Kicad:
    """Counts any track out of a pad as a spoke, as KiCad does. ``breaks`` pads: a track there
    breaks a clearance; ``opens`` pads: it leaves one more connection open."""

    def __init__(self, *, breaks=(), opens=()):
        self.breaks, self.opens, self.runs, self.rules, self.filled = breaks, opens, 0, set(), []
        self.no_fill = ""                      # the board whose refill fails

    def refill_zones(self, pcb, *, rules_from):
        self.filled.append(Path(pcb).name)
        self.rules.add(Path(rules_from))
        if self.no_fill and Path(pcb).name.startswith(self.no_fill):
            return SimpleNamespace(report=None, returncode=124, stderr="kicad-cli timed out")
        return SimpleNamespace(report={}, returncode=0)

    def drc(self, _pcb, *, refill_zones, rules_from, **_kw):
        assert refill_zones, "an old fill says nothing about a new track"
        self.runs += 1
        self.rules.add(Path(rules_from))
        ways = {ref: m[5] for m in _TRACK.finditer(Path(_pcb).read_text())
                for ref, x in SPOT.items() if float(m[1]) == x}
        rows = [{"type": "starved_thermal", "severity": "error",
                 "description": "Thermal relief connection to zone incomplete (layer Top (hot); "
                 "zone min spoke count 2; actual 1)", "items": [
                     {"description": "Zone [D/0] on Top (hot), priority 0", "uuid": "z",
                      "pos": {"x": 0, "y": 0}},
                     {"description": f"Pad 1 [D/0] of {ref} on Top (hot)", "uuid": f"pad-{ref}",
                      "pos": {"x": x, "y": 10.0}}]} for ref, x in SPOT.items() if ref not in ways]
        rows += [{"type": "clearance", "severity": "error", "description": "", "items": [
            {"description": "Track [D/0] on Top (hot)", "uuid": ways[r], "pos": {"x": 0, "y": 0}}]}
            for r in self.breaks if r in ways]
        # a bridge KiCad names on some runs only
        rows += [{"type": "solder_mask_bridge", "severity": "error", "description": "", "items": [
            {"description": "Segment on F.Mask", "uuid": "m", "pos": {"x": 1, "y": 1}},
            {"description": "Track [S] on B.Cu", "uuid": "s", "pos": {"x": 1, "y": 1}}]}
            ] * (self.runs % 2 == 0)
        opens = [{"items": []}] * sum(r in ways for r in self.opens)
        return SimpleNamespace(report={"violations": rows, "unconnected_items": opens})


def _board(tmp_path, text=BOARD) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(text)
    pcb.with_suffix(".kicad_pro").write_text(PRO)
    return pcb


@pytest.fixture
def board(tmp_path) -> Path:
    return _board(tmp_path)


def test_a_track_crosses_the_gap_where_there_is_no_spoke(board):
    """KiCad would take one along the spoke on the left as well; that adds nothing."""
    out = ps.add_pad_spokes(board, rules_from=board, cli=(cli := Kicad()))
    assert (out["checked"], out["starved"], out["left"]) == (True, 2, [])
    # 1 mm to the side, 0.3 of gap, 0.1 into the pour; no wider than the pad, whatever its class
    assert {j["pad"]: (j["layer"], j["width_mm"]) for j in out["joined"]} == {
        "R1.1": ("F.Cu", 1.0), "R2.1": ("F.Cu", 1.0)}
    assert all(1.4 <= j["length_mm"] <= 1.5 for j in out["joined"])
    text = board.read_text()
    ends = [tuple(map(float, m.groups()[:4])) for m in _TRACK.finditer(text)]
    assert sorted((x, y, v) for x, y, _u, v in ends) == [(10, 10, 10), (30, 10, 10)]
    assert all(u > x for x, _y, u, _v in ends), "to the right, where the gap is"
    assert text.count("(net 1)") == 3 and text.count("(") == text.count(")")
    assert cli.runs == 2 and cli.rules == {board}
    again = ps.add_pad_spokes(board, rules_from=board, cli=cli)
    assert again["starved"] == 0 and board.read_text() == text


def test_no_track_where_every_way_is_a_spoke_or_shut(tmp_path):
    """Another net runs in the gaps to the right and to the left, but for the spoke there."""
    wall = "".join(f'\n (segment (start {x} {a}) (end {x} {b}) (width 0.1) (layer "F.Cu") (net 2))'
                   for x, a, b in ((11.15, 5, 15), (8.85, 5, 9.6), (8.85, 10.4, 15)))
    board = _board(tmp_path, BOARD.replace("\n\t(zone", wall + "\n\t(zone"))
    out = ps.add_pad_spokes(board, rules_from=board, cli=(cli := Kicad()))
    assert out["left"] == ["R1.1"] and [j["pad"] for j in out["joined"]] == ["R2.1"]
    assert cli.runs == 2, "R1 costs no run"


@pytest.mark.parametrize("bad", [{"breaks": ["R2"]}, {"opens": ["R1", "R2"]}])
def test_a_track_that_makes_the_board_worse_is_not_kept(board, bad):
    out = ps.add_pad_spokes(board, rules_from=board, cli=Kicad(**bad))
    assert [j["pad"] for j in out["joined"]] == (["R1.1"] if "breaks" in bad else [])
    assert out["left"] == (["R2.1"] if "breaks" in bad else ["R1.1", "R2.1"])


def test_a_starved_pad_that_is_not_in_the_file_is_left_not_forgotten(tmp_path):
    board = _board(tmp_path, BOARD.replace("(at 30 10)", "(at 31 10)"))
    out = ps.add_pad_spokes(board, rules_from=board, cli=Kicad())
    assert out["starved"] == 2 and out["left"] == ["Pad 1 [D/0] of R2 on Top (hot)"]


def test_a_step_out_of_time_does_not_say_nothing_fits(board, monkeypatch):
    """The refill and the first check can take all of it, and then no way was tried."""
    out = ps.add_pad_spokes(board, rules_from=board, cli=Kicad(), timeout_s=0)
    assert out["checked"] is False and out["joined"] == [] and out["left"]
    assert "not every way was tried" in out["reason"]
    # a track found before the time was up is kept
    clock = iter([0.0, 1.0])
    monkeypatch.setattr(ps, "time", SimpleNamespace(monotonic=lambda: next(clock, 99.0)))
    out = ps.add_pad_spokes(board, rules_from=board, cli=Kicad(), timeout_s=10)
    assert out["checked"] is True and out["joined"]


def test_a_board_kicad_cannot_read_is_left_alone(board):
    cli = Kicad()
    cli.drc = lambda *_a, **_k: SimpleNamespace(report=None, stderr="cannot load")
    out = ps.add_pad_spokes(board, rules_from=board, cli=cli)
    assert not out["checked"] and "cannot load" in out["reason"]
    assert board.read_text() == BOARD


def _route(board, monkeypatch, *, answer: dict, writes=True, cli=None) -> tuple[dict, list]:
    graded, cli = [], cli or Kicad()

    def grade(pre, pcb, _cli, **_kw):
        graded.append((Path(pre), pcb.read_text().count("(segment ")))
        return {"drc_after": {}, "drc_errors_added_by_type": {}}
    monkeypatch.setattr("silkrein.core.cli.KiCadCli", lambda: cli)
    monkeypatch.setattr("silkrein.route.autorouter.engines.grade_routed", grade)

    def route(_pcb, *, out_pcb, **kw):
        assert "pad_spokes" not in kw
        if writes:
            Path(out_pcb).write_text(BOARD)
        return answer
    return route_with_intent(str(board), {"dials": {"pad_spokes": True}}, route_fn=route,
                             out_pcb=str(board.with_name("r.kicad_pcb"))), graded


def test_the_verdict_is_taken_again_and_the_old_warning_goes(board, monkeypatch):
    starved = {"violations": [{"type": "starved_thermal", "severity": "error", "items": [
        {"description": "Pad 1 [D/0] of R1 on F.Cu"}]}]}
    cli = Kicad()
    # ok False, as the isolation gate says it of a board it wrote
    res, graded = _route(board, monkeypatch, cli=cli, answer={
        "ok": False, "stage": "isolation_gate", "engine": "krt", "drc_before": {},
        "drc_after": starved, "warnings": [
            "route added DRC errors {'starved_thermal': 1} — see drc_errors_added_by_type", "x"]})
    staged = Path(res["intent_staged_pcb"])
    assert graded == [(staged, 2)] and cli.rules == {staged}
    assert res["warnings"] == ["x"] and not res["ok"]
    (row,) = res["dials_used"]
    assert row["set"] == "dials.pad_spokes" and row["confirmed"]["starved"] == 2
    assert res["intent_ignored"] == []


def test_an_ungraded_route_gets_its_pours_filled(board, monkeypatch):
    cli = Kicad()
    res, graded = _route(board, monkeypatch, cli=cli, answer={"ok": True, "engine": "krt"})
    assert graded == [] and cli.filled[-1] == "r.kicad_pcb"
    assert len(res["pad_spokes"]["joined"]) == 2


def test_pours_that_were_not_filled_are_not_read_as_pads_nothing_can_join(board):
    cli = Kicad()
    cli.no_fill = "filled."
    out = ps.add_pad_spokes(board, rules_from=board, cli=cli)
    assert not out["checked"] and "timed out" in out["reason"] and out["left"] == []
    assert cli.runs == 0 and board.read_text() == BOARD


def test_an_ungraded_route_says_when_its_pours_stay_stale(board, monkeypatch):
    cli = Kicad()
    cli.no_fill = "r."
    res, _ = _route(board, monkeypatch, cli=cli, answer={"ok": True, "engine": "krt"})
    assert len(res["pad_spokes"]["joined"]) == 2
    (said,) = [w for w in res["warnings"] if "pad_spokes" in w]
    assert "not filled again" in said and "timed out" in said


def test_a_route_with_no_board_says_why_the_step_did_not_run(board, monkeypatch):
    board.with_name("r.kicad_pcb").write_text(BOARD)         # of an earlier route
    res, _ = _route(board, monkeypatch, writes=False, answer={"ok": False, "engine": "krt"})
    assert res["dials_used"][0]["confirmed"] == {
        "checked": False, "reason": "the route wrote no board"}
    assert "segment" not in board.with_name("r.kicad_pcb").read_text()


@pytest.mark.parametrize("dials,args,kinds,patch", [
    ({}, {}, "open", {"confirm_pour": True, "pad_spokes": True}),
    ({}, {}, "starved", {"pad_spokes": True}),
    ({"confirm_pour": 0.3}, {}, "open", None),                # its width is not thrown away
    ({}, {"confirm_pour": True}, "open", None),
    ({"pad_spokes": True}, {"confirm_pour": True}, "both", None),
    ({"pad_spokes": True}, {}, "both", {"confirm_pour": True}),
])
def test_the_pour_patch_holds_only_what_the_route_did_not_have(dials, args, kinds, patch):
    from silkrein.route.explain import _treatments
    rows = [{"cause": "pour_gap", "kind": k, "count": 1, "nets": ["A"]} for k, on in (
        ("open", ("open", "both")), ("starved_thermal", ("starved", "both"))) if kinds in on]
    record = {"intent": {"dials": dials} if dials else {}, "route_args": args, "engine_ran": "krt"}
    (t,) = _treatments(rows, {"record": record, "engine": "krt"})
    assert t["patch"] == (patch and {"dials": patch})


def test_explain_route_survives_a_project_only_kicad_can_read(board, monkeypatch):
    routed = board.with_name("b.routed.kicad_pcb")
    routed.write_text(BOARD)
    board.with_suffix(".kicad_pro").write_text("{ broken")
    monkeypatch.setattr("silkrein.route.autorouter.routability_diagnose.diagnose_routability",
                        lambda *_a, **_k: {"ok": False, "reason": "no krt"})
    row = {"items": [{"description": f"Pad 1 [S] of {r} on F.Cu", "uuid": r,
                      "pos": {"x": x, "y": 10.0}} for r, x in SPOT.items()]}
    cli = SimpleNamespace(drc=lambda *_a, **_k: SimpleNamespace(
        report={"violations": [], "unconnected_items": [row]}))
    out = explain_route(str(routed), str(board), cli=cli)
    assert out["ok"] and out["probes"][0]["reason"] == "no krt"
