"""#143: what a failed, refused or stale route may not turn into: a clean board, the best
round, or a cause that sends the next round the wrong way."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core import zone_fill_transplant as zft
from silkrein.route import explain as ex
from silkrein.route import patch_loop as pl
from silkrein.route import run_record
from silkrein.route.autorouter import derived_rules_stage, engines, hybrid
from silkrein.route.autorouter.route_verdict import stamp_clean_verdict
from silkrein.route.intent import intent_from_dict

from tests.test_explain_route_143 import (
    STUCK,
    FakeCli,
    Loop,
    _board,
    _diagnoser,
    _drawn,
    _error,
    _files,
    _item,
    _open,
    _pro,
    _seg,
)
from tests.test_hybrid_routers_3389 import BOARD, _with
from tests.test_hybrid_routers_3389 import _seg as _seg3389


def _one_open(net: str = "A") -> dict:
    return {"unconnected_items": [_open(net, (1, 1), (4, 5))]}


# --- a route that brought no board back ------------------------------------------------------

def test_the_copy_krt_makes_of_its_input_is_not_a_round(tmp_path):
    """KRT copies the input to ``out_pcb`` before it starts. Unrouted, it has no new error."""
    loop = Loop(tmp_path, {})
    loop.cli.reports |= {"r": _one_open() | {"violations": [
        _error("clearance", _item("Track [A] on F.Cu"))]}, "r_round1": {
        "unconnected_items": [_open("A", (1, 1), (4, 5))] * 40}}
    loop.start()

    def cut(pcb, *, out_pcb, **_kw):
        shutil.copy(pcb, out_pcb)
        return {"ok": False, "stage": "krt_timed_out", "reason": "no board written",
                "timed_out": True, "pcb_out": out_pcb}
    loop.route = cut
    out = loop.patch("r.kicad_pcb", {"dials": {"engine": "krt"}})
    assert (out["ok"], out["open"], out["pcb_out"], out["better"]) == (False, None, None, False)
    assert out["best"]["round"] == 0
    said = ex.explain_route(str(tmp_path / "r.round1.kicad_pcb"), cli=loop.cli)
    assert said["open"] is None and "no board came back" in said["notes"][-1]


def test_a_failed_route_does_not_get_the_verdict_of_the_board_before_it(tmp_path, monkeypatch):
    """The derived-rules step restores and grades what the route wrote, not what lies there."""
    pcb, out = tmp_path / "b.kicad_pcb", tmp_path / "r.kicad_pcb"
    pcb.write_text(_board())
    pcb.with_suffix(".kicad_pro").write_text(_pro(min_via_annular_width=0.25))
    graded: list = []
    monkeypatch.setattr(engines, "grade_routed", lambda *a, **_k: graded.append(a) or {
        "unconnected_after": 0, "drc_errors_by_type": {}})
    out.write_text("an earlier route's board")

    def stage(result, write=None):
        def route(_staged, target):
            if write:
                Path(target).write_text(write)
            return dict(result)
        return stamp_clean_verdict(derived_rules_stage.route_with_derived_rules(
            route, str(pcb), str(out), cli=object()))
    failed = stage({"ok": False, "stage": "route", "timed_out": True})
    assert not graded and failed["drc_clean"] is False and "unconnected_after" not in failed
    assert out.read_text() == "an earlier route's board"
    copy = stage({"ok": False, "stage": "krt_timed_out"}, write=_board())
    assert not graded and "unconnected_after" not in copy
    assert stage({"ok": True}, write=_board())["drc_clean"] is True and len(graded) == 1
    assert stage({"ok": False, "stage": "isolation_gate"}, write=_board())["drc_clean"] is False
    assert len(graded) == 2, "a refused board is graded too"


def test_the_record_says_why_freerouting_failed(tmp_path):
    loop = Loop(tmp_path, {"r": 1})
    loop.route = lambda _pcb, **_kw: {"ok": False, "stage": "route", "backend_result": {
        "reason": "java.lang.OutOfMemoryError"}}
    loop.start()
    said = ex.explain_route(str(tmp_path / "r.kicad_pcb"), cli=loop.cli)
    assert "OutOfMemoryError" in said["notes"][-1]
    assert "OutOfMemoryError" in loop.patch("r.kicad_pcb", {"net_order": ["A"]})["reason"]


# --- a refusal -------------------------------------------------------------------------------

@pytest.mark.parametrize("stage,clean", [("isolation_unchecked", None), ("isolation_gate", False)])
def test_a_refused_round_is_not_drc_clean(tmp_path, stage, clean):
    loop = Loop(tmp_path, {"r": 1})
    loop.start()
    good = loop.route
    loop.route = lambda pcb, **kw: good(pcb, **kw) | {"ok": False, "stage": stage, "reason": "why"}
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert out["open"] == 0 and out["drc_clean"] is clean and "why" in out["not_clean_reasons"][0]


def test_best_prefers_a_board_that_was_not_refused():
    row = {"unconnected_after": 0, "drc_errors_by_type": {}, "drc_after": {"violations": []},
           "track_mm": 9.0}
    refused = {**row, "ok": False, "stage": "isolation_unchecked", "vias": 3}
    good = {**row, "ok": True, "vias": 5}
    assert engines.select_best({"freerouting": refused, "trouting": good})[0] == "trouting"
    assert engines.select_best({"freerouting": refused})[0] == "freerouting"


def test_a_failed_krt_finish_leaves_none_of_our_locks(tmp_path, monkeypatch):
    first, out = tmp_path / "a.kicad_pcb", tmp_path / "o.kicad_pcb"
    first.write_text(_with(BOARD, _seg3389("t1", 2, 3)))

    def krt(pcb, *, out_pcb, **_kw):
        assert "(locked yes)" in Path(pcb).read_text()
        shutil.copy(pcb, out_pcb)
        return {"ok": False, "stage": "krt_timed_out"}
    monkeypatch.setattr(engines, "route_krt", krt)
    assert hybrid._run_second("krt", first, out, tmp_path, residual=[], fr_route=None,
                              krt_backend=None, krt_options=None, timeout_s=9, cli=None,
                              allow_plane_layer_routing=False, base={"stages": {}}) is None
    assert "(locked yes)" not in out.read_text()


# --- the grade -------------------------------------------------------------------------------

def test_a_bridge_the_route_made_is_not_hidden_by_a_pours_outline(tmp_path):
    """A pour's outline takes in the opening; its copper, cut back by another pour, does not."""
    drawn = _drawn(tmp_path, _seg(3, 10))
    for name in ("b.kicad_pcb", "b.routed.kicad_pcb"):
        board = tmp_path / name
        board.write_text(board.read_text().replace('(layer "B.Cu")\n  (polygon',
                                                   '(layer "F.Cu")\n  (polygon'))
    run_record.record_path(tmp_path / "b.routed.kicad_pcb").unlink()
    assert drawn("Track [GND] on F.Cu", had=()) == ["GND"], "KiCad saw no bridge there before"
    assert drawn("Track [GND] on F.Cu") == [], "it did, and the pour is taken to be there"


def test_a_new_bridge_at_an_opening_that_cannot_be_read_is_still_new(tmp_path):
    def bridge(uuid):
        return {"violations": [_error("solder_mask_bridge", _item(
            "Dimension on F.Mask", 30, 5, uuid=uuid), _item("Pad 1 [A] of U4 on F.Cu"))]}
    routed = _files(tmp_path)
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(b_routed=bridge("dim")))
    assert out["new_errors"] == 1 and not out["clean"]
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(
        b=bridge("dim"), b_routed=bridge("dim")))
    assert out["new_errors"] == 0, "it was there before the route"


def test_an_open_the_user_excluded_is_not_for_the_router(tmp_path):
    waived = _open("B", (1, 1), (4, 5)) | {"excluded": True}
    out = ex.explain_route(str(_files(tmp_path)), cli=FakeCli(
        b_routed={"unconnected_items": [waived]}))
    assert out["clean"] and out["open"] == 0


def test_pours_a_refill_did_not_fill_are_not_trusted(tmp_path):
    class Cli:
        def refill_zones(self, *_a, **_k):
            return SimpleNamespace(ok=False, returncode=124, stderr="")

        def drc(self, *_a, **_k):
            return SimpleNamespace(report={"violations": [], "unconnected_items": []})
    _after, extra = zft.refill_and_drc(
        Cli(), tmp_path / "b.kicad_pcb", baseline=None, rules_from=None,
        report_path=tmp_path / "r.json", before_report=None)
    assert "124" in extra["refill_failed"]
    routed = _files(tmp_path, facts={"unconnected_after": 1})
    assert run_record.fill_is_current(routed, run_record.read(routed)[0])
    routed = _files(tmp_path, facts={"unconnected_after": 1, **extra})
    assert not run_record.fill_is_current(routed, run_record.read(routed)[0])


def test_a_component_class_is_a_rule(tmp_path):
    board, was = tmp_path / "b.kicad_pcb", []
    board.write_text(_board())
    empty = {"assignments": [], "meta": {"version": 0}, "sheet_component_classes": {
        "enabled": False}}
    for block in (None, empty, empty | {"assignments": [{"component_class": "HV"}]}):
        pro = json.loads(_pro()) | ({"component_class_settings": block} if block else {})
        board.with_suffix(".kicad_pro").write_text(json.dumps(pro))
        was.append(run_record.fingerprint(board)["input_rules_sha256"])
    assert was[0] == was[1] != was[2]


# --- the loop --------------------------------------------------------------------------------

def test_a_round_whose_input_goes_away_is_closed(tmp_path):
    loop = Loop(tmp_path, {"r": 2})
    loop.start()
    good, text = loop.route, loop.src.read_text()

    def lose_it(pcb, **kw):
        loop.src.unlink()
        return good(pcb, **kw)
    loop.route = lose_it
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert out["stage"] == "input_changed" and not out["clean"]
    loop.src.write_text(text)
    loop.route = good
    assert loop.patch("r.kicad_pcb", {"net_order": ["A"]})["ok"], "and may be tried again"


def test_the_same_failure_twice_is_two_loops(tmp_path):
    loop = Loop(tmp_path, {})
    loop.write = False
    loop.start()
    assert not loop.patch("r.kicad_pcb", {"net_order": ["A"]}, max_rounds=1)["ok"]
    assert loop.patch("r.kicad_pcb", {"net_order": ["B"]})["error"] == "loop_over"
    loop.start()
    assert loop.patch("r.kicad_pcb", {"net_order": ["B"]})["round"] == 1


def test_a_deleted_rounds_file_gives_no_loop_number_out_again(tmp_path):
    loop = Loop(tmp_path, {f"r{x}_round1": 2 for x in ("", "_loop2", "_loop3")} | {"r": 2})
    made = []
    for _ in range(3):
        loop.start()
        made.append(Path(loop.patch("r.kicad_pcb", {"net_order": ["A"]})["pcb_out"]).name)
    assert made == ["r.round1.kicad_pcb", "r.loop2.round1.kicad_pcb", "r.loop3.round1.kicad_pcb"]
    second = (tmp_path / "r.kicad_mcp.rounds.2.json").read_text()
    (tmp_path / "r.kicad_mcp.rounds.1.json").unlink()
    loop.start()
    out = loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    assert Path(out["pcb_out"]).name == "r.loop4.round1.kicad_pcb"
    assert (tmp_path / "r.kicad_mcp.rounds.2.json").read_text() == second
    assert json.loads((tmp_path / "r.kicad_mcp.rounds.3.json").read_text())["loop"] == 3
    # the file of the running loop: its boards alone keep the number taken
    (tmp_path / "r.kicad_mcp.rounds.json").unlink()
    loop.start()
    assert "loop5" in loop.patch("r.kicad_pcb", {"net_order": ["A"]})["pcb_out"]


def test_a_broken_rounds_file_is_not_put_over_a_good_one(tmp_path):
    loop = Loop(tmp_path, {"r": 2, "r_round1": 2, "r_loop2_round1": 2})
    for _ in range(2):
        loop.start()
        loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    loop.start()
    loop.write = False
    loop.patch("r.kicad_pcb", {"net_order": ["A"]})
    second = (tmp_path / "r.kicad_mcp.rounds.2.json").read_text()
    (tmp_path / "r.kicad_mcp.rounds.json").write_text("not json")
    loop.write = True
    loop.start()
    assert "loop4" in loop.patch("r.kicad_pcb", {"net_order": ["A"]})["pcb_out"]
    assert (tmp_path / "r.kicad_mcp.rounds.2.json").read_text() == second
    assert (tmp_path / "r.kicad_mcp.rounds.3.json").read_text() == "not json"


def test_a_loop_does_not_go_on_from_another_input(tmp_path):
    """Saved while round 0 was graded: round 1 was routed from the new board."""
    loop = Loop(tmp_path, {"r": 3, "r_round1": 2, "r_round2": 1})
    loop.start()
    grade = loop.cli.drc

    def edit(pcb, **kw):
        loop.src.write_text(_board() + "\n")
        loop.cli.drc = grade
        return grade(pcb, **kw)
    loop.cli.drc = edit
    assert loop.patch("r.kicad_pcb", {"net_order": ["A"]})["stage"] == "input_changed"
    assert loop.patch("r.round1.kicad_pcb", {"net_order": ["B"]})["error"] == "input_changed"
    assert len(loop.calls) == 2


# --- causes and their patches ----------------------------------------------------------------

def _size(kind: str, need: float, actual: float) -> str:
    return f"{kind} (board setup constraints {need:.4f} mm; actual {actual:.4f} mm)"


FINE = {"name": "fine", "nets": ["A", "B"], "clearance_mm": 0.05, "track_width_mm": 0.1,
        "via_diameter_mm": 0.45, "via_drill_mm": 0.3}


@pytest.mark.parametrize("kind,need,actual,patch", [
    ("clearance", 0.1, 0.05, {"clearance_mm": 0.1}),
    ("track_width", 0.2, 0.1, {"track_width_mm": 0.2}),
    ("annular_width", 0.1, 0.075, {"via_diameter_mm": 0.5}),
    ("clearance", 0.1, 0.02, None), ("track_width", 0.2, 0.05, None)])
def test_a_rule_the_intent_itself_lowered_is_no_router_defect(tmp_path, kind, need, actual, patch):
    items = [_item("Track [A] on F.Cu"), _item("Track [B] on F.Cu", 2)]
    rep = {"violations": [_error(kind, *items[:1 + (kind == "clearance")],
                                 text=_size(kind, need, actual))]}
    routed = _files(tmp_path, intent={"net_classes": [FINE]}, engine="trouting")
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(b_routed=rep))
    (row,), (treat,) = out["rows"], out["treatments"]
    if patch is None:
        assert row["cause"] == "router_defect", "the router went below what it was given too"
        return
    assert row["cause"] == "rule_gap" and "the intent's class fine" in row["evidence"]
    assert treat["patch"] == {"net_classes": [{"name": "fine", **patch}]}
    after = pl.patch_intent({"net_classes": [FINE]}, treat["patch"])
    assert len(after["net_classes"]) == 1 and intent_from_dict(after)


def test_a_class_that_sets_no_via_is_not_blamed_for_a_thin_ring(tmp_path):
    routed = _files(tmp_path, intent={"net_classes": [
        {"name": "fine", "nets": ["A"], "clearance_mm": 0.15}]})
    pro = json.loads(_pro())
    pro["net_settings"]["classes"][0]["via_diameter"] = 0.45
    for name in ("b.kicad_pro", "b.routed.kicad_pro"):
        (tmp_path / name).write_text(json.dumps(pro))
    rep = {"violations": [_error("annular_width", _item("Via [A] on F.Cu - B.Cu"),
                                 text=_size("annular_width", 0.1, 0.075))]}
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(b_routed=rep))
    assert "net-class via ring" in out["rows"][0]["evidence"]
    assert out["treatments"][0]["patch"] == {"net_classes": [
        {"name": "fine", "via_diameter_mm": 0.5, "via_drill_mm": 0.3}]}


def test_a_net_with_the_boards_own_class_holds_the_pair_to_it(tmp_path):
    """A is in a finer class of the intent, B is not: the router was to keep B's 0.1 mm."""
    rep = {"violations": [_error("clearance", _item("Track [A] on F.Cu"), _item(
        "Track [B] on F.Cu", 2), text=_size("clearance", 0.1, 0.05))]}
    routed = _files(tmp_path, intent={"net_classes": [FINE | {"nets": ["A"]}]})
    out = ex.explain_route(str(routed), probe=False, cli=FakeCli(b_routed=rep))
    assert out["rows"][0]["cause"] == "router_defect"


def test_no_plane_patch_for_a_router_nothing_keeps_off_the_planes(tmp_path, monkeypatch):
    _diagnoser(monkeypatch, {(False, 0): ([], STUCK), (False, 8): ([], STUCK),
                             (True, 8): (["A"], {})})
    for engine, offered in (("gridless", False), ("trouting", True)):
        routed = _files(tmp_path, engine=engine, facts={"plane_layers": {
            "layers": ["In1.Cu"], "allow_plane_layer_routing": False}})
        (treat,) = ex.explain_route(str(routed), cli=FakeCli(b_routed=_one_open()))["treatments"]
        assert treat["cause"] == "plane_layer" and bool(treat["patch"]) is offered


def test_an_arm_that_already_lost_is_not_the_next_try(tmp_path, monkeypatch):
    _diagnoser(monkeypatch, {(False, 0): (["A"], {})})
    for unconnected, patch in ((3, None), (None, {"dials": {"engine": "trouting_then_krt"}})):
        routed = _files(tmp_path, engine="best", facts={"engine_chosen": "trouting", "engines": {
            "trouting": {"ok": True, "unconnected": 1},
            "trouting_then_krt": {"ok": unconnected is not None, "unconnected": unconnected}}})
        (treat,) = ex.explain_route(str(routed), cli=FakeCli(b_routed=_one_open()))["treatments"]
        assert (treat["cause"], treat["patch"]) == ("unfinished", patch)


def test_the_clearance_of_one_net_of_a_pair_is_given_to_both(tmp_path):
    rep = {"violations": [_error("solder_mask_bridge", _item("Track [A] on F.Cu"),
                                 _item("Pad 1 [<no net>] of U1 on F.Cu"))]}
    pair = {"diff_pairs": [{"p": "A", "n": "B", "name": "usb", "width_mm": 0.3, "gap_mm": 0.15}]}
    extra = '(segment (start 1 1) (end 2 1) (width 0.2) (layer "F.Cu") (net 2))'
    out = ex.explain_route(str(_files(tmp_path, intent=pair, routed_extra=extra)), probe=False,
                           cli=FakeCli(b_routed=rep))
    (change,) = out["treatments"][0]["patch"]["net_classes"]
    assert change["nets"] == ["A", "B"]


def test_a_board_without_a_record_is_probed_on_its_planes(tmp_path, monkeypatch):
    monkeypatch.setattr("silkrein.route.autorouter.plane_layers.detect_plane_layers",
                        lambda _pcb: {"layers": ["In1.Cu"]})
    _diagnoser(monkeypatch, {(False, 0): ([], STUCK), (False, 8): ([], {"A": "placement"}),
                             (True, 8): (["A"], {})})
    out = ex.explain_route(str(_files(tmp_path, record=False)), cli=FakeCli(b_routed=_one_open()))
    assert out["rows"][0]["cause"] == "plane_layer"


@pytest.mark.parametrize("net,asked", [
    ("-VDC", "[-]VDC"), ("-5V", "[-]5V"), ("A-B", "A-B"), ("D[0]*", "D[[]0][*]")])
def test_a_net_name_is_no_option_and_no_pattern(net, asked):
    assert ex._literal(net) == asked
