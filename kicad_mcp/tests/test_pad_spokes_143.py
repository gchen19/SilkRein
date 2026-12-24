"""#143: a short track for a pad that hangs on its pour by too few spokes."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.route import pad_spokes as ps
from silkrein.route.intent_route import route_with_intent


def _pad(ref: str, x: float, rot: int = 0) -> str:
    return (f'\n (footprint "x:R" (layer "F.Cu") (at {x} 10 {rot}) (property "Reference" "{ref}")'
            f' (pad "1" smd rect (at 0 0 {rot}) (size 2 1) (layers "F.Cu") (net 1 "D{{slash}}0")'
            f' (uuid "pad-{ref}")))')


BOARD = ('(kicad_pcb (version 20241229) (generator "t")\n'
         ' (layers (0 "F.Cu" signal "Front") (31 "B.Cu" signal))\n'
         ' (net 0 "") (net 1 "D{slash}0")' + _pad("R1", 10) + _pad("R2", 30, 90) + "\n)\n")
PRO = json.dumps({"board": {"design_settings": {"rules": {"min_track_width": 0.15}}},
                  "net_settings": {"classes": [{"name": "Default", "track_width": 1.5}]}})


class Kicad:
    """Names a pad starved until a track leaves it in the direction (degrees) that ``free``
    gives for it; ``broken`` tracks also break a clearance."""

    def __init__(self, free: dict[str, int], broken=()):
        self.free, self.broken, self.runs = free, broken, 0

    def drc(self, pcb, **_kw):
        self.runs += 1
        ways = {}
        for m in re.finditer(r"start ([\d.]+) ([\d.]+)\) \(end ([\d.]+) ([\d.]+)\).*"
                             r'uuid "([^"]+)"', Path(pcb).read_text()):
            x, y, u, v = map(float, m.groups()[:4])
            way = round(math.degrees(math.atan2(v - y, u - x))) % 360
            ways[{10.0: "R1", 30.0: "R2"}[x], way] = m[5]
        rows = [{"type": "starved_thermal", "severity": "error",
                 "description": "Thermal relief connection to zone incomplete (layer Front; zone "
                 "min spoke count 2; actual 1)", "items": [
                     {"description": "Zone [D/0] on Front, priority 0", "uuid": "z",
                      "pos": {"x": 0, "y": 0}},
                     {"description": f"Pad 1 [D/0] of {ref} on Front", "uuid": f"pad-{ref}",
                      "pos": {"x": x, "y": 10.0}}]}
                for ref, x in (("R1", 10.0), ("R2", 30.0)) if (ref, self.free[ref]) not in ways]
        rows += [{"type": "clearance", "severity": "error", "description": "", "items": [
            {"description": "Track [D/0] on Front", "uuid": uid, "pos": {"x": 0, "y": 0}}]}
            for way, uid in ways.items() if way in self.broken]
        return SimpleNamespace(report={"violations": rows, "unconnected_items": []})


@pytest.fixture
def board(tmp_path) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    pcb.with_suffix(".kicad_pro").write_text(PRO)
    return pcb


def test_each_starved_pad_gets_the_track_that_works_for_it(board):
    out = ps.add_pad_spokes(board, rules_from=board, cli=(cli := Kicad({"R1": 0, "R2": 90})))
    assert (out["checked"], out["starved"], out["left"]) == (True, 2, [])
    # R1 is 2 x 1 mm: 1 mm to its short side + 0.6; no wider than the pad, whatever the class says
    assert {j["pad"]: (j["layer"], j["width_mm"], j["length_mm"]) for j in out["joined"]} == {
        "R1.1": ("F.Cu", 1.0, 1.6), "R2.1": ("F.Cu", 1.0, 1.6)}
    text = board.read_text()
    assert text.count("(segment ") == 2 and text.count("(net 1)") == 2
    assert text.count("(") == text.count(")") and cli.runs <= 7
    again = ps.add_pad_spokes(board, rules_from=board, cli=cli)
    assert again["starved"] == 0 and board.read_text() == text


def test_a_track_that_breaks_a_rule_is_not_kept(board):
    out = ps.add_pad_spokes(board, rules_from=board,
                            cli=Kicad({"R1": 0, "R2": 180}, broken=[("R2", 180)]))
    assert [j["pad"] for j in out["joined"]] == ["R1.1"] and out["left"] == ["R2.1"]


def test_nothing_starved_and_no_report_leave_the_board_alone(board):
    cli = SimpleNamespace(drc=lambda *_a, **_k: SimpleNamespace(report=None, stderr="cannot load"))
    out = ps.add_pad_spokes(board, rules_from=board, cli=cli)
    assert not out["checked"] and "cannot load" in out["reason"]
    assert board.read_text() == BOARD


@pytest.mark.parametrize("graded", [True, False])
def test_the_dial_runs_after_the_route_and_the_verdict_is_taken_again(
        board, monkeypatch, graded):
    seen = []
    cli = Kicad({"R1": 0, "R2": 90})
    cli.refill_zones = lambda pcb, **_kw: seen.append(Path(pcb).name)
    monkeypatch.setattr("silkrein.core.cli.KiCadCli", lambda: cli)
    monkeypatch.setattr("silkrein.route.autorouter.engines.grade_routed",
                        lambda _pre, pcb, _cli, **_kw: {"unconnected_after": 0,
                                                        "tracks": pcb.read_text().count("(segment ")})

    def route(_pcb, *, out_pcb, **kw):
        assert "pad_spokes" not in kw
        Path(out_pcb).write_text(BOARD)
        return {"ok": True, "engine": "krt", **({"drc_after": {}} if graded else {})}
    res = route_with_intent(str(board), {"dials": {"pad_spokes": True}}, route_fn=route,
                            out_pcb=str(board.with_name("r.kicad_pcb")))
    (row,) = res["dials_used"]
    assert row["set"] == "dials.pad_spokes" and row["confirmed"]["starved"] == 2
    assert res["intent_ignored"] == []
    assert (res.get("tracks"), seen) == ((2, []) if graded else (None, ["r.kicad_pcb"]))
