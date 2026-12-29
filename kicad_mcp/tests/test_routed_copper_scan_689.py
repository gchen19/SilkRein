"""#689 — ``validate_against_fab`` on a board file: via diameter, via ring and arc
width against the fab's floors, and the floors it does not grade named with the
tool that does. Before, only ``segment`` width, via drill and pad holes were read.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.core.authoring.board_spec_fabs import FAB_PROFILES, get_fab_profile
from silkrein.core.authoring.board_spec_validate import scan_routed_board
from silkrein.server.tools.fab import validate_against_fab

import kicad_mcp  # noqa: F401  (puts the workspace packages on the path)

REPO = Path(__file__).resolve().parents[2]
VIA = '(via {kind} (at 10 10) (size {size}) (drill {drill}) (layers "F.Cu" "B.Cu") (net 1))'
ARC = '(arc (start 0 0) (mid 1 0.4) (end 2 0) (width {w}) (layer "F.Cu") (net 1))'
CLOSE_TRACKS = ('(segment (start 0 5) (end 5 5) (width 0.2) (layer "F.Cu") (net 1))'
                '(segment (start 0 5.25) (end 5 5.25) (width 0.2) (layer "F.Cu") (net 2))')


def _board(tmp_path: Path, *items: str) -> str:
    f = tmp_path / "b.kicad_pcb"
    f.write_text('(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
                 '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
                 '(net 0 "") (net 1 "A") (net 2 "B")\n' + "\n".join(items) + "\n)\n")
    return str(f)


def _via(size, drill, kind="") -> str:
    return VIA.format(size=size, drill=drill, kind=kind)


def _scan(tmp_path, profile, *items):
    return scan_routed_board(_board(tmp_path, *items), get_fab_profile(profile))


def _rows(scan) -> list[tuple]:
    return [(v["rule"], v["requested"], v["minimum"]) for v in scan["violations"]]


def test_the_issue_board_fails_and_the_clearance_is_named(tmp_path):
    pcb = _board(tmp_path, _via(0.32, 0.3), ARC.format(w=0.05), CLOSE_TRACKS)
    r = validate_against_fab(routed_pcb=pcb, fab_profile="jlcpcb_2layer")
    assert r["ok"] is False
    assert _rows(r) == [("routed arc", 0.05, 0.1), ("routed via diameter", 0.32, 0.45),
                        ("routed via annular ring", 0.01, 0.05)]
    assert r["violations"][1]["at"] == [10.0, 10.0]
    clearance = r["not_checked"][0]
    assert (clearance["rule"], clearance["minimum"], clearance["tool"]) == (
        "clearance", 0.127, "verify")
    # the same board beside a spec is graded the same
    s = validate_against_fab({"board": {"layers": 2, "fab_profile": "jlcpcb_2layer"}},
                             routed_pcb=pcb)
    assert (s["ok"], _rows(s), s["not_checked"]) == (False, _rows(r), r["not_checked"])
    assert "not_checked" not in validate_against_fab(
        {"board": {"layers": 2, "fab_profile": "jlcpcb_2layer"}})


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_the_named_tool_finds_the_clearance(tmp_path):
    from silkrein.server.tools.core import ensure_project_file, verify
    pcb = _board(tmp_path, CLOSE_TRACKS)
    ensure_project_file(pcb, fab_profile="jlcpcb_2layer")
    found = verify(pcb)["drc"]["report"]["violations"]
    assert [v["type"] for v in found].count("clearance") == 1


def test_each_floor_alone_and_at_its_edge(tmp_path):
    def rows(*items):
        return _rows(_scan(tmp_path, "oshpark_2layer", *items))
    # OSH Park 2-layer: 0.508 via, 0.254 drill, 0.127 ring, 0.1524 track
    assert rows(_via(0.508, 0.254), ARC.format(w=0.1524)) == []
    assert rows(_via(0.507, 0.25)) == [("routed via diameter", 0.507, 0.508),
                                       ("routed via drill", 0.25, 0.254)]
    assert rows(_via(0.6, 0.4)) == [("routed via annular ring", 0.1, 0.127)]
    assert rows(ARC.format(w=0.15)) == [("routed arc", 0.15, 0.1524)]


def test_a_thin_track_is_one_item_with_a_count_and_every_bad_via_is_one(tmp_path):
    thin = '(segment (start {0} 0) (end {0} 1) (width 0.09) (layer "F.Cu") (net 1))'
    scan = _scan(tmp_path, "jlcpcb_2layer", thin.format(1), thin.format(2),
                 _via(0.4, 0.2), _via(0.4, 0.2))
    assert _rows(scan) == [("routed trace", 0.09, 0.1)] + 2 * [
        ("routed via diameter", 0.4, 0.45)]
    assert scan["violations"][0]["count"] == 2


def test_a_track_the_fab_makes_and_drc_refuses_is_a_warning_that_says_so(tmp_path):
    thin = '(segment (start {0} 0) (end {0} 1) (width {1}) (layer "F.Cu") (net 1))'
    scan = _scan(tmp_path, "jlcpcb_2layer", thin.format(1, 0.11), thin.format(2, 0.12),
                 ARC.format(w=0.127))
    assert scan["violations"] == []
    [w] = scan["warnings"]
    assert (w["rule"], w["requested"], w["minimum"], w["count"]) == (
        "routed trace under DRC rule", 0.11, 0.127, 2)


def test_a_via_the_fab_makes_and_drc_refuses_is_a_warning_that_says_so(tmp_path):
    scan = _scan(tmp_path, "jlcpcb_2layer", _via(0.45, 0.2), _via(0.45, 0.2), _via(0.6, 0.3))
    assert scan["violations"] == []
    [w] = scan["warnings"]
    assert (w["requested"], w["count"], w["severity"]) == ("0.45/0.2", 2, "warning")
    assert w["minimum"] == ["min_via_diameter 0.56", "min_through_hole_diameter 0.3",
                            "min_via_annular_width 0.13"]


def test_the_published_ring_moves_no_emitted_rule():
    from silkrein.core.authoring.board_spec import BoardSpec, board_design_rules
    p = FAB_PROFILES["jlcpcb_2layer"]
    assert (p.min_via_annular_ring_floor_mm, p.min_annular_ring_mm) == (0.05, 0.13)
    rules = board_design_rules(BoardSpec(layers=2, fab_profile="jlcpcb_2layer"))
    assert rules["min_via_annular_width"] == 0.13


def test_a_microvia_is_held_to_the_microvia_floors_where_the_profile_has_them(tmp_path):
    # #748: JLCPCB asks for a pad 0.15 mm over a laser hole of 0.075 mm or more
    micro = _via(0.2, 0.1, "micro")
    assert _rows(_scan(tmp_path, "jlcpcb_4layer", _via(0.25, 0.1, "micro"))) == []
    assert _rows(_scan(tmp_path, "jlcpcb_4layer", micro)) == [
        ("routed via diameter", 0.2, 0.225), ("routed via annular ring", 0.05, 0.075)]
    assert ("routed via drill", 0.1, 0.3) in _rows(_scan(tmp_path, "generic_2layer", micro))
    # the same geometry drilled through is no microvia
    assert ("routed via drill", 0.1, 0.2) in _rows(
        _scan(tmp_path, "jlcpcb_4layer", _via(0.2, 0.1)))


def test_a_padstack_is_read_at_its_smallest_layer(tmp_path):
    via = ('(via (at 1 1) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (padstack '
           '(mode front_inner_back) (layer "Inner" (size 0.35)) (layer "B.Cu" (size 0.6)))'
           ' (net 1))')
    assert _rows(_scan(tmp_path, "jlcpcb_4layer", via)) == [
        ("routed via diameter", 0.35, 0.45), ("routed via annular ring", 0.025, 0.05)]


def test_an_item_with_no_size_is_not_passed_silently(tmp_path):
    scan = _scan(tmp_path, "jlcpcb_2layer", '(via (at 1 1) (size 0.6) (net 1))')
    assert scan["violations"] == []
    assert [n["count"] for n in scan["not_checked"] if n["rule"] == "track and via sizes"] == [1]
    sized = _scan(tmp_path, "jlcpcb_2layer", _via(0.6, 0.3))["not_checked"]
    assert [n["rule"] for n in sized] == ["clearance", "hole to hole", "hole clearance",
                                          "pad annular ring", "silkscreen line width"]


def test_the_testbed_board_still_passes_the_fab_it_was_made_for():
    """263 of its vias are 0.45 / 0.30: a 0.075 mm ring, over JLCPCB's 0.05."""
    scan = scan_routed_board(REPO / "solar_charger" / "solar_charger.kicad_pcb",
                             get_fab_profile("jlcpcb_4layer"))
    assert scan["violations"] == []
