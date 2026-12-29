"""#143 — a routed board KiCad cannot check has no verdict, and the default width of a
confirming trace is one a fab can make.

Both were found by the agent runs of the patch-loop benchmark: ``best`` kept a board with
tracks on the layer ``*.Cu`` because a missing DRC report read as 0 open and 0 errors, and
a board whose minimum track width is 0.0079 mm got 530 mm of 0.076 mm track.
"""
from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest
from silkrein.core.cli import KiCadCli

from kicad_mcp.autorouter import engines, pour_confirm, route_verdict

BOARD = """(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) (net 0 "") (net 1 "A")
 (gr_rect (start 0 0) (end 20 20) (stroke (width 0.1) (type solid)) (fill no) (layer "Edge.Cuts"))
 (segment (start 5 5) (end 9 5) (width 0.3) (layer "{layer}") (net 1)
  (uuid "00000000-0000-0000-0000-000000000001")))
"""


def _pair(tmp_path, layer="*.Cu"):
    before, after = tmp_path / "b.kicad_pcb", tmp_path / "r.kicad_pcb"
    before.write_text(BOARD.format(layer="F.Cu"))
    after.write_text(BOARD.format(layer=layer))
    for p in (before, after):
        p.with_suffix(".kicad_pro").write_text(json.dumps({"board": {}, "net_settings": {}}))
    return before, after


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli is not installed")
@pytest.mark.parametrize("layer,graded", [("F.Cu", True), ("*.Cu", False)])
def test_a_board_kicad_cannot_open_is_not_graded(tmp_path, layer, graded):
    before, after = _pair(tmp_path, layer)
    got = engines.grade_routed(before, after, KiCadCli(), workdir=tmp_path)
    if graded:
        assert got["unconnected_after"] == 0 and got["drc_errors_by_type"] is not None
        return
    assert "undefined layers" in got["drc_unrun"]
    # ``ok`` says a board was produced: a later step grades that board once more, and what it
    # finds must not meet a refusal left by the lost check
    assert not {"ok", "stage", "reason"} & set(got)
    assert got["unconnected_after"] is None and got["drc_errors_by_type"] is None


def _cli(reports):
    def drc(board, **_kw):
        rep = reports[board.name]
        return SimpleNamespace(report=rep, stderr="Failed to load board", stdout="")
    return SimpleNamespace(drc=drc)


def test_best_never_ranks_an_ungraded_board(tmp_path):
    before, after = _pair(tmp_path)
    empty = {"violations": [], "unconnected_items": []}
    routed = {"ok": True, "pcb_out": str(after), "unconnected_after": 3, "drc_errors_by_type": {}}
    assert engines.m5_key(routed) is not None
    routed.update(engines.grade_routed(before, after, _cli({"b.kicad_pcb": empty,
                                                            "r.kicad_pcb": None}),
                                       workdir=tmp_path))
    assert engines.m5_key(routed) is None
    route_verdict.stamp_clean_verdict(routed)
    assert routed["drc_clean"] is None
    assert "gave no DRC report" in routed["not_clean_reasons"][0]
    routed.update(engines.grade_routed(before, after, _cli({"b.kicad_pcb": None,
                                                            "r.kicad_pcb": empty}),
                                       workdir=tmp_path))
    assert routed["unconnected_after"] == 0      # only the routed board's report decides


@pytest.mark.parametrize("least,classes,width", [
    (0.007874, [0.5, 0.25], 0.25),        # the bench board: 0.2 mm turned into inches
    (0.1, [0.5, 0.25], 0.1), (0.075, [0.2], 0.075),
    (0.007874, [], None), (0.007874, [0.007874], None), (0.007874, None, None),
    (0, [0.25], None)])
def test_the_confirming_trace_has_a_width_a_fab_makes(tmp_path, least, classes, width):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {"min_track_width": least}}},
        "net_settings": {"classes": classes and [{"name": str(w), "track_width": w}
                                                 for w in classes]}}))
    assert pour_confirm.confirm_trace_width(pcb) == width
    board = tmp_path / "plain.kicad_pcb"
    board.write_text('(kicad_pcb (net 0 ""))')
    shutil.copy(pcb.with_suffix(".kicad_pro"), board.with_suffix(".kicad_pro"))
    assert pour_confirm.confirm_pour_nets(board, cli=object())["width_mm"] == width
