"""SR-2987 — ``ensure_project_file(fab_profile=<jlc>)`` writes the SR-2956 via-only
``via_hole_clearance`` rule into the ``.kicad_dru`` beside a detached board, as
``build_project`` does, so a board graded through it holds via holes at JLC's
0.20 mm and not the board-wide 0.25. A ``.kicad_dru`` the user already has is
never clobbered: their rules stay byte for byte, ours is appended only when no
rule of that name is there. ``kicad-cli pcb drc`` is the oracle.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.board_spec import parse_board_spec
from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.via_hole_rule import (
    VIA_HOLE_CONDITION,
    merge_via_hole_rule,
    read_via_hole_clearance,
)
from kicad_mcp.cli import KiCadCli
from kicad_mcp.project_file import ensure_project_file
from tests.test_bga_escape_2550 import _LFBGA100, _coupon_spec, _seg, _stock, _via
from tests.test_via_hole_rule_2956 import _hole_errors

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/phase_4a/voltage_divider.kicad_pcb"
_USER_DRU = ('(version 1)\n'
             '(rule "my_keepout"\n'
             '\t(constraint clearance (min 0.5mm))\n'
             '\t(condition "A.NetClass == \'HV\'"))\n')


@pytest.fixture
def bare(tmp_path):
    b = tmp_path / "bare" / "in.kicad_pcb"
    b.parent.mkdir()
    shutil.copy(EXAMPLE, b)
    return b


def test_a_jlc_profile_writes_the_via_rule(bare):
    # the fixture is 2-layer; the HDI profile is covered by the coupon below
    r = ensure_project_file(bare, fab_profile="jlcpcb_2layer")
    dru = bare.with_suffix(".kicad_dru")
    assert r["ok"] and str(dru) in r["written"]
    assert r["via_hole_rule"]["action"] == "created"
    assert read_via_hole_clearance(dru) == 0.2
    assert VIA_HOLE_CONDITION in dru.read_text()
    # the board-wide rule did not move: PTH holes stay at 0.25
    pro = json.loads(bare.with_suffix(".kicad_pro").read_text())
    assert pro["board"]["design_settings"]["rules"]["min_hole_clearance"] == 0.25


def test_the_generic_profile_writes_no_dru(bare):
    r = ensure_project_file(bare, fab_profile="generic_2layer")
    assert r["ok"] and r["via_hole_rule"] is None
    assert r["written"] == [str(bare.with_suffix(".kicad_pro"))]
    assert not bare.with_suffix(".kicad_dru").exists()


@pytest.mark.parametrize("profile", ["generic_2layer", "pcbway_hdi_multilayer"])
def test_merge_writes_nothing_for_a_fab_with_no_via_floor(tmp_path, profile):
    board = parse_board_spec({"layers": 2 if profile == "generic_2layer" else 6,
                              "fab_profile": profile})
    dru = tmp_path / "b.kicad_dru"
    assert merge_via_hole_rule(dru, board) is None and not dru.exists()
    dru.write_text(_USER_DRU)
    assert merge_via_hole_rule(dru, board) is None and dru.read_text() == _USER_DRU


def test_merge_onto_an_empty_user_dru_adds_the_header(tmp_path):
    board = parse_board_spec({"layers": 6, "fab_profile": "jlcpcb_hdi_6layer"})
    dru = tmp_path / "b.kicad_dru"
    dru.write_text("")
    assert merge_via_hole_rule(dru, board)["action"] == "appended"
    assert dru.read_text().startswith("(version 1)\n")
    assert read_via_hole_clearance(dru) == 0.2


def test_a_user_dru_is_kept_and_our_rule_appended(bare):
    dru = bare.with_suffix(".kicad_dru")
    dru.write_text(_USER_DRU)
    r = ensure_project_file(bare, fab_profile="jlcpcb_2layer")
    assert r["ok"] and r["written"] == [str(bare.with_suffix(".kicad_pro"))]
    assert r["via_hole_rule"] == {"clearance_mm": 0.2, "dru": str(dru),
                                  "action": "appended"}
    text = dru.read_text()
    assert text.startswith(_USER_DRU), "the user's rules were rewritten"
    assert text.count("(version 1)") == 1
    assert read_via_hole_clearance(dru) == 0.2


def test_a_user_rule_of_our_name_is_left_alone(bare):
    dru = bare.with_suffix(".kicad_dru")
    mine = ('(version 1)\n(rule "via_hole_clearance"\n'
            '\t(constraint hole_clearance (min 0.3mm))\n'
            '\t(condition "A.Type == \'Via\'"))\n')
    dru.write_text(mine)
    r = ensure_project_file(bare, fab_profile="jlcpcb_2layer")
    assert r["via_hole_rule"] == {"clearance_mm": 0.3, "dru": str(dru),
                                  "action": "kept_existing"}
    text = dru.read_text()       # the component-hole rules (#832) go after it
    assert text.startswith(mine) and text.count('"via_hole_clearance"') == 1


def test_an_existing_project_still_writes_nothing(bare):
    bare.with_suffix(".kicad_pro").write_text('{"mine": true}\n')
    r = ensure_project_file(bare, fab_profile="jlcpcb_2layer")
    assert r["source"] == "existing" and r["written"] == []
    assert not bare.with_suffix(".kicad_dru").exists()


def _detached_coupon(tmp_path):
    """The SR-2956 HDI LFBGA-100 coupon, built, then stripped of its project."""
    spec, balls = _coupon_spec(_LFBGA100, "jlcpcb_hdi_6layer", 6, None)   # no opt-in
    res = pb.build_project(spec, tmp_path / "build", project_name="coupon",
                           schematic=False, place_board=True)
    assert res["ok"], res.get("error")
    built = Path(res["files"]["pcb"])
    rep = report_bga_escape(built, spec=spec)
    (part,) = rep["parts"]
    rules = part["nominal"]["Default"]["rules"]
    dog = {r["pad"]: r for r in part["rows"]}[balls["N0"]]
    assert dog["dogbone"]["fits"]
    pcb = tmp_path / "detached" / "coupon.kicad_pcb"
    pcb.parent.mkdir()
    shutil.copy(built, pcb)                       # the board alone: no .kicad_pro/.kicad_dru
    return pcb, rules, dog


def _add_probe_copper(pcb, rules, dog):
    """The SR-2956 probes: the dogbone, a via hole 0.22 from a track, and a PTH
    hole 0.22 from a track. Returns the gap."""
    board = read_placed_board(pcb)
    pth = {p.num: p for p in board.parts["J1"].pads}["4"]
    (px, py), hole_r, w, gap = pth.at, 0.5, 0.1, 0.22
    via_x, via_y = 137.0, 112.5
    copper = (
        _seg(dog["at"], dog["dogbone"]["site"], rules["track"], "N0")
        + _via(dog["dogbone"]["site"], rules["via"], rules["drill"], "N0")
        + _seg((px + hole_r + gap + w / 2, py - 0.3), (px + hole_r + gap + w / 2, py + 0.3),
               w, "N1")
        + _via((via_x, via_y), 0.3, 0.15, "N2")
        + _seg((via_x + 0.075 + gap + w / 2, via_y - 0.5),
               (via_x + 0.075 + gap + w / 2, via_y + 0.5), w, "N1"))
    text = pcb.read_text()
    i = text.index('(pad "4" thru_hole circle')
    j = text.index("(size 1.7 1.7)", i)
    text = text[:j] + "(size 1.05 1.05)" + text[j + len("(size 1.7 1.7)"):]
    pcb.write_text(text[:text.rstrip().rfind(")")] + copper + ")\n")
    return gap


def _drc_hole_errors(pcb, tmp_path):
    drc = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                         schematic_parity=False).report
    return _hole_errors(drc)


def _assert_verdict(errors, gap):
    assert not [e for e in errors if any(i.startswith(("Via [N0]", "Track [N0]", "Via [N2]"))
                                         for i in e["items"])], errors
    pth = [e for e in errors if any(i.startswith("Track [N1]") for i in e["items"])
           and any(i.startswith("PTH pad 4") for i in e["items"])]
    assert pth, errors
    for e in pth:
        assert e["actual"] == pytest.approx(gap, abs=2e-4)
        assert "board setup constraints hole clearance 0.2500 mm" in e["rule"]


@pytest.mark.skipif(not _stock(), reason="KiCad stock libraries / kicad-cli not installed")
def test_detached_hdi_lfbga100_grades_like_the_build(tmp_path):
    pcb, rules, dog = _detached_coupon(tmp_path)
    assert (rules["via"], rules["drill"]) == (0.3, 0.15)
    r = ensure_project_file(pcb, fab_profile="jlcpcb_hdi_6layer")
    assert r["ok"] and r["via_hole_rule"]["action"] == "created", r
    gap = _add_probe_copper(pcb, rules, dog)
    _assert_verdict(_drc_hole_errors(pcb, tmp_path), gap)


@pytest.mark.skipif(not _stock(), reason="KiCad stock libraries / kicad-cli not installed")
def test_detached_board_with_a_user_dru_keeps_it_and_still_grades(tmp_path):
    pcb, rules, dog = _detached_coupon(tmp_path)
    dru = pcb.with_suffix(".kicad_dru")
    dru.write_text(_USER_DRU)
    r = ensure_project_file(pcb, fab_profile="jlcpcb_hdi_6layer")
    assert r["ok"] and r["via_hole_rule"]["action"] == "appended", r
    assert dru.read_text().startswith(_USER_DRU)
    gap = _add_probe_copper(pcb, rules, dog)
    _assert_verdict(_drc_hole_errors(pcb, tmp_path), gap)
