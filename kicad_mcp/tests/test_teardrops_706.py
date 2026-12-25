"""#706 — teardrops on a finished board, whichever router drew it.

``autoroute`` gives none and only the pair, length and plane tools took ``add_teardrops``,
through KiCadRoutingTools. The step here needs no router: settings on the pads and vias,
and KiCad draws the copper on its refill.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.cli import CliResult
from silkrein.route.autorouter import teardrops as td

REPO = Path(__file__).resolve().parents[2]
BUCK = REPO / "evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_pcb"

BOARD = '''(kicad_pcb (version 20241229) (generator "t")
 (net 0 "") (net 1 "GND") (net 2 "RF_IN")
 (gr_text "see (via 3) and (pad 1)" (at 0 0) (layer "F.SilkS"))
 (footprint "X" (layer "F.Cu") (at 0 0)
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "GND"))
  (pad "2" smd rect (at 2 0) (size 1 1) (layers "F.Cu") (net 2 "RF_IN")
   (teardrops (enabled no) (max_length 7)))
  (pad "" np_thru_hole circle (at 4 0) (size 1 1) (drill 1) (layers "*.Cu")))
 (via (at 1 1) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))
 (via (at 3 1) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "RF_IN")))
'''


def _items(text: str) -> dict:
    doc = sexpr.loads(text)
    pads = sexpr.find_all(sexpr.first(doc, "footprint"), "pad")
    return {**{f"pad{p[1]}": p for p in pads},
            **{f"via{i}": v for i, v in enumerate(sexpr.find_all(doc, "via"))}}


def _on(node: list) -> bool:
    got = sexpr.find_all(node, "teardrops")
    assert len(got) <= 1
    return bool(got) and str(sexpr._sym(sexpr.first(got[0], "enabled")[1])) == "yes"


def test_settings_go_on_every_pad_and_via_that_has_a_net():
    text, n = td.enable_teardrops(BOARD)
    assert {k for k, v in _items(text).items() if _on(v)} == {"pad1", "pad2", "via0", "via1"}
    assert n == {"pads": 2, "vias": 2, "skipped": 0}
    assert "max_length 7" not in text and "see (via 3) and (pad 1)" in text
    assert td.enable_teardrops(text)[0] == text


def test_vias_and_nets_can_be_left_out():
    text, n = td.enable_teardrops(BOARD, vias=False, skip_nets=["RF_*"])
    assert {k for k, v in _items(text).items() if _on(v)} == {"pad1"}
    assert "(max_length 7)" in text and n == {"pads": 1, "vias": 0, "skipped": 1}


class _Cli:
    """KiCad with a given DRC before and after, drawing ``drawn`` teardrops."""

    def __init__(self, before: dict, after: dict, drawn: int = 1):
        self.reports, self.drawn = {"before": before, "after": after}, drawn

    def refill_zones(self, board, *, rules_from):
        if Path(board).stem.startswith("after"):
            text = Path(board).read_text().rstrip()[:-1]
            Path(board).write_text(text + "(zone (attr (teardrop (type padvia))))" * self.drawn
                                   + ")")
        return CliResult(returncode=0, stdout="", stderr="")

    def drc(self, board, **_kw):
        res = CliResult(returncode=0, stdout="", stderr="")
        res.report = self.reports[Path(board).stem.split(".")[0]]
        return res


def _rep(errors: int = 0, unconnected: int = 0) -> dict:
    return {"violations": [{"type": "clearance", "severity": "error", "items": []}] * errors,
            "unconnected_items": [{"type": "unconnected_items", "severity": "error",
                                   "items": []}] * unconnected}


@pytest.fixture
def pcb(tmp_path):
    p = tmp_path / "b.kicad_pcb"
    p.write_text(BOARD)
    p.with_suffix(".kicad_pro").write_text("{}")
    return p


@pytest.mark.parametrize(("after", "ok"), [
    (_rep(1), True), (_rep(0), True), (_rep(2), False), (_rep(1, 1), False)])
def test_a_board_that_got_worse_is_not_ok(pcb, after, ok):
    res = td.add_teardrops(pcb, cli=_Cli(_rep(1), after))
    assert res["ok"] is ok and ("DRC is worse" in res.get("reason", "")) is not ok
    assert Path(res["pcb_out"]).name == "b.teardrops.kicad_pcb"
    assert Path(res["pro_out"]).is_file() and pcb.read_text() == BOARD


def test_a_board_kicad_draws_none_on_is_said_and_not_written(pcb):
    res = td.add_teardrops(pcb, cli=_Cli(_rep(), _rep(), drawn=0))
    assert res["ok"] is False and "no teardrop" in res["reason"]
    assert not list(pcb.parent.glob("*.teardrops.*"))


def test_the_input_is_never_the_output(pcb):
    assert td.add_teardrops(pcb, out_pcb=pcb, cli=_Cli(_rep(), _rep()))["ok"] is False
    assert td.add_teardrops(pcb.with_name("no.kicad_pcb"))["ok"] is False
    assert pcb.read_text() == BOARD


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_kicad_draws_them_on_a_routed_board_and_drc_stays_clean(tmp_path):
    src = tmp_path / BUCK.name
    for ext in (".kicad_pcb", ".kicad_pro"):
        shutil.copy(BUCK.with_suffix(ext), src.with_suffix(ext))
    first = td.add_teardrops(src)
    assert first["ok"], first.get("reason")
    drawn = first["teardrops"]["drawn"]
    assert drawn >= 15 and first["teardrops"]["drawn_before"] == 0
    assert not first["drc_after"]["unconnected_items"]
    assert not [v for v in first["drc_after"]["violations"] if v["severity"] == "error"]
    # a second run draws them again, not twice
    again = td.add_teardrops(first["pcb_out"], out_pcb=tmp_path / "again.kicad_pcb")
    assert again["ok"] and again["teardrops"]["drawn"] == drawn
    assert again["teardrops"]["drawn_before"] == drawn
