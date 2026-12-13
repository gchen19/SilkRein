"""SR-1892 item 2 — ``check_placement``: legality with refs and coordinates.

Toy boards pin each finding to one line of arithmetic, in both net dialects.
The six SR-1883 agent placements and the ``place_board`` board pin it to real
data: five of the six agent boards carry a courtyard 0.005–0.205 mm past the
board edge that KiCad DRC does not report.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.placement_board import BoardUnreadable, read_placed_board
from kicad_mcp.authoring.pcb.placement_check import (
    RATSNEST_CROSSINGS_PER_PART,
    _sat_depth,
    check_placement,
)

from . import placement_1892_boards as boards
from .placement_1892_boards import chip, toy_board

DIALECTS = ("table", "kicad10")
NET_DIALECTS = Path(__file__).parent / "datasets" / "net_dialects_1885"
_KICAD_CLI = shutil.which("kicad-cli")
needs_kicad = pytest.mark.skipif(_KICAD_CLI is None, reason="kicad-cli not on PATH")

# The agents' own moves, undone: C5 pushed into U1's pad row, R6 onto J3's
# pins, SW2 slid past the right edge.
BAD_MOVES = (("C5", 30.0, 20.6, 270.0), ("R6", 14.2, 32.0, 180.0), ("SW2", 61.0, 7.0, 180.0))


def _check(tmp_path, parts, *, dialect="table", **kw):
    board_kw = {k: kw.pop(k) for k in ("outline", "zone_net") if k in kw}
    pcb = tmp_path / f"toy_{dialect}.kicad_pcb"
    pcb.write_text(toy_board(parts, dialect=dialect, **board_kw))
    return check_placement(pcb, run_drc=False, **kw)


def _strip(res: dict) -> dict:
    return {k: v for k, v in res.items() if k != "pcb"}


# --- toy boards: one finding each -----------------------------------------

@pytest.mark.parametrize("dialect", DIALECTS)
def test_clean_toy_has_no_findings(tmp_path, dialect):
    res = _check(tmp_path, [chip("C1", 10, 10), chip("C2", 20, 10)], dialect=dialect)
    assert res["ok"] is True and res["errors"] == 0 and res["warnings"] == 0
    assert res["parts"] == 2 and res["pads"] == 4 and res["outline_mm"] == [0, 0, 30, 20]
    assert res["unchecked"] == ["drc: run_drc=False"] and res["legal"] is False


@pytest.mark.parametrize("dialect", DIALECTS)
def test_overlap_and_short_are_located(tmp_path, dialect):
    res = _check(tmp_path, [chip("C1", 10, 10), chip("C2", 12, 10)], dialect=dialect)
    # courtyards +-1.48 wide, 2 mm apart: 0.96 mm of overlap centred at x = 11
    assert res["courtyard_overlaps"] == [{"refs": ["C1", "C2"], "depth_mm": 0.96,
                                          "at": [11.0, 10.0], "method": "polygon"}]
    # C1.2 spans 10.325..11.225, C2.1 spans 10.775..11.675: 0.45 mm into each other
    assert res["pad_conflicts"] == [{"kind": "short", "pads": ["C1.2", "C2.1"],
                                     "nets": ["B", "A"], "gap_mm": -0.45, "at": [11.0, 10.0]}]
    assert res["errors"] == 2 and res["legal"] is False


def test_both_dialects_give_the_same_answer(tmp_path):
    parts = [chip("C1", 10, 10), chip("C2", 12, 10), chip("C3", 0.5, 5)]
    a = _check(tmp_path, parts, dialect="table")
    b = _check(tmp_path, parts, dialect="kicad10")
    assert _strip(a) == _strip(b) and a["errors"] == 3


def test_committed_kicad10_fixture_matches_its_emitted_twin():
    """The SR-1885 pair: one board as our emitter wrote it and as KiCad 10 saved it."""
    a = check_placement(NET_DIALECTS / "boxed_pad.emitted.kicad_pcb", run_drc=False)
    b = check_placement(NET_DIALECTS / "boxed_pad.kicad10.kicad_pcb", run_drc=False)
    assert a["ok"] and b["ok"] and a["pads"] == 23 and _strip(a) == _strip(b)
    assert "(net 1" not in (NET_DIALECTS / "boxed_pad.kicad10.kicad_pcb").read_text()


def test_clearance_below_the_board_minimum(tmp_path):
    # C1.2 ends at 11.225; C2.1 starts at 12.55 - 1.225 = 11.325: a 0.1 mm gap
    res = _check(tmp_path, [chip("C1", 10, 10), chip("C2", 12.55, 10)])
    assert [(r["kind"], r["gap_mm"]) for r in res["pad_conflicts"]] == [("clearance", 0.1)]


def test_same_net_pads_touching_are_not_a_conflict(tmp_path):
    res = _check(tmp_path, [chip("C1", 10, 10, nets=("A", "B")),
                            chip("C2", 12, 10, nets=("B", "A"))])
    assert res["pad_conflicts"] == [] and len(res["courtyard_overlaps"]) == 1


def test_round_pads_use_their_real_shape(tmp_path):
    """Two 1.7 mm round pads on a diagonal: their boxes overlap, their copper
    is 0.42 mm apart. An AABB test calls this a short."""
    hole = lambda ref, x, y, net: {"ref": ref, "at": (x, y, 0), "crt": None,   # noqa: E731
                                   "pads": [("1", 0, 0, 1.7, 1.7, net, 1.0)]}
    res = _check(tmp_path, [hole("H1", 10, 10, "A"), hole("H2", 11.5, 11.5, "B")])
    assert res["pad_conflicts"] == []
    res = _check(tmp_path, [hole("H1", 10, 10, "A"), hole("H2", 11.3, 11.3, "B")])
    assert [(r["kind"], r["gap_mm"]) for r in res["pad_conflicts"]] == [("clearance", 0.138)]


def test_rotated_courtyards_are_tested_as_rectangles_not_boxes(tmp_path):
    """Two chips at 45 deg: the same centre distance overlaps along the long
    axis and clears across the short one, though the AABBs overlap in both."""
    along = _check(tmp_path, [chip("C1", 10, 10, 45), chip("C2", 11.13, 8.87, 45)])
    across = _check(tmp_path, [chip("C1", 10, 10, 45), chip("C2", 11.13, 11.13, 45)])
    assert len(along["courtyard_overlaps"]) == 1 and across["courtyard_overlaps"] == []


def test_sat_depth():
    sq = lambda x: [(x, 0), (x + 2, 0), (x + 2, 2), (x, 2)]     # noqa: E731
    assert _sat_depth(sq(0), sq(1.5)) == pytest.approx(0.5)
    assert _sat_depth(sq(0), sq(2.0)) == 0.0 and _sat_depth(sq(0), sq(5)) == 0.0


def test_pad_past_the_edge_is_an_error_and_courtyard_only_a_warning(tmp_path):
    off = _check(tmp_path, [chip("C1", 0.5, 10), chip("C2", 20, 10)])
    assert off["outside_outline"] == [{"ref": "C1", "finding": "pad_off_board",
                                       "pads_off_board": ["1"], "sides": {"left": 0.725},
                                       "at": [0.5, 10.0]}]
    assert off["errors"] == 1 and off["outline_box"] == "board"
    # pad 1 starts at 1.7 - 1.225 = 0.475 (inside); the courtyard, grown by the
    # placer's 0.275 mm, starts at 1.7 - 1.755 = -0.055
    crt = _check(tmp_path, [chip("C1", 1.7, 10), chip("C2", 20, 10)])
    assert crt["outside_outline"] == [{"ref": "C1", "finding": "courtyard_over_edge",
                                       "sides": {"left": 0.055}, "at": [1.7, 10.0]}]
    assert crt["errors"] == 0 and crt["warnings"] == 1


def test_through_hole_inside_a_courtyard(tmp_path):
    hole = {"ref": "H1", "at": (10, 10, 0), "crt": (-1.2, -1.2, 1.2, 1.2),
            "pads": [("1", 0, 0, 1.7, 1.7, "A", 1.0)]}
    res = _check(tmp_path, [hole, chip("C1", 11.6, 10, nets=("A", "B"))])
    assert res["pth_in_courtyard"] == [{"pad": "H1.1", "in_courtyard_of": "C1",
                                        "at": [10.0, 10.0], "method": "polygon"}]
    far = _check(tmp_path, [hole, chip("C1", 12.1, 10, nets=("A", "B"))])
    assert far["pth_in_courtyard"] == []          # hole edge 10.5 < courtyard 10.62


def test_no_outline_is_unchecked_not_clean(tmp_path):
    res = _check(tmp_path, [chip("C1", 10, 10), chip("C2", 20, 10)], outline=None)
    assert res["ok"] is True and res["outline_mm"] is None and res["legal"] is False
    assert any(u.startswith("outline:") for u in res["unchecked"])


# --- a board that cannot be read is never an empty success ----------------

def test_missing_file_is_not_ok(tmp_path):
    res = check_placement(tmp_path / "nope.kicad_pcb")
    assert res["ok"] is False and "no such board file" in res["reason"]
    assert "legal" not in res and "errors" not in res


@pytest.mark.parametrize("text, why", [
    ("this is not a board (", "parse"),
    ("(kicad_sch (version 1))", "not a kicad_pcb"),
    ('(kicad_pcb (version 20241229) (generator "t"))', "0 footprint"),
])
def test_unreadable_text_is_not_ok(tmp_path, text, why):
    pcb = tmp_path / "x.kicad_pcb"
    pcb.write_text(text)
    res = check_placement(pcb, run_drc=False)
    assert res["ok"] is False and res["reason"]
    assert why in res["reason"] or why == "parse"


def test_pads_with_no_readable_net_are_not_ok(tmp_path):
    pcb = tmp_path / "x.kicad_pcb"
    pcb.write_text(toy_board([chip("C1", 10, 10, nets=("", "")),
                              chip("C2", 20, 10, nets=("", ""))]))
    res = check_placement(pcb, run_drc=False)
    assert res["ok"] is False and "none resolves to a named net" in res["reason"]
    with pytest.raises(BoardUnreadable):
        read_placed_board(pcb)


# --- ratsnest: a warning, never a score -----------------------------------

def test_ratsnest_counts_crossings_and_excludes_poured_nets(tmp_path):
    # two nets drawn as an X, plus a GND pair that would cross both
    one = lambda ref, x, y, net: {"ref": ref, "at": (x, y, 0), "crt": None,   # noqa: E731
                                  "pads": [("1", 0, 0, 0.5, 0.5, net)]}
    parts = [one("A1", 5, 5, "A"), one("A2", 15, 15, "A"), one("B1", 15, 5, "B"),
             one("B2", 5, 15, "B"), one("G1", 10, 4, "GND"), one("G2", 10, 16, "GND")]
    res = _check(tmp_path, parts, zone_net="GND")
    rn = res["ratsnest"]
    assert rn["crossings"] == 1 and rn["excluded_nets"] == ["GND"]
    assert rn["length_mm"] == pytest.approx(2 * 200 ** 0.5, abs=0.05)
    assert rn["ranking_signal"] is False and rn["warning"] is False
    # no zone on the board: GND is still excluded, by name
    assert _check(tmp_path, parts)["ratsnest"]["crossings"] == 1
    # a net named like a signal is not
    renamed = [dict(p, pads=[(n, x, y, w, h, "SIG" if net == "GND" else net)
                             for n, x, y, w, h, net in p["pads"]]) for p in parts]
    assert _check(tmp_path, renamed)["ratsnest"]["crossings"] == 3


# --- the SR-1883 boards ------------------------------------------------------

EDGE_FINDINGS = {          # ref -> {side: mm past the edge}; RESULTS_ROUND3_1915.md
    "blind_1": {},
    "blind_2": {"J1": {"left": 0.155}},
    "blind_3": {"J1": {"left": 0.055}, "J3": {"right": 0.005}},
    "oracle_1": {"J1": {"left": 0.155}},
    "oracle_2": {"J1": {"left": 0.055}, "J3": {"right": 0.105}},
    "oracle_3": {"J3": {"right": 0.205}},
}


@pytest.mark.parametrize("arm", boards.ARMS)
def test_agent_boards_report_the_courtyard_past_the_edge(arm):
    res = check_placement(boards.arm_board(arm), spec=boards.spec(), run_drc=False)
    assert res["ok"] is True and res["parts"] == 40 and res["pads"] == 208
    assert res["outline_mm"] == [0.0, 0.0, 64.0, 36.0] and res["outline_box"] == "catalog"
    got = {r["ref"]: r["sides"] for r in res["outside_outline"]}
    assert got == EDGE_FINDINGS[arm]
    assert all(r["finding"] == "courtyard_over_edge" for r in res["outside_outline"])
    assert res["errors"] == 0 and res["warnings"] == len(EDGE_FINDINGS[arm])
    assert res["courtyard_overlaps"] == [] and res["pad_conflicts"] == []
    rn = res["ratsnest"]
    assert rn["excluded_nets"] == ["GND"] and rn["warning"] is False
    assert 60 <= rn["crossings"] <= 95 and rn["warn_above_crossings"] == 200


def test_five_of_the_six_agent_boards_have_an_edge_finding():
    assert sum(bool(v) for v in EDGE_FINDINGS.values()) == 5
    worst = [max(s.values()) for v in EDGE_FINDINGS.values() for s in v.values()]
    assert max(worst) == 0.205 and sorted(worst)[1] == 0.055


@needs_kicad
def test_agent_board_is_legal_under_kicad_drc():
    res = check_placement(boards.arm_board("oracle_1"), spec=boards.spec())
    assert res["drc"] == {"ran": True, "rules": "project", "errors": 0, "by_kind": {},
                          "listed_above": 0, "items": []}
    assert res["unchecked"] == [] and res["legal"] is True and res["warnings"] == 1


def test_without_a_spec_a_fresh_process_reaches_the_same_edge_findings():
    """No spec and nothing registered in the catalog: the board's own
    courtyard graphics, grown like the placer's box, give the same answer."""
    code = ("import json,sys;"
            "from kicad_mcp.authoring.pcb.placement_check import check_placement;"
            "r=check_placement(sys.argv[1], run_drc=False);"
            "print(json.dumps([r['outline_box'], r['outside_outline']]))")
    out = subprocess.run([sys.executable, "-c", code, str(boards.arm_board("oracle_2"))],
                         capture_output=True, text=True, timeout=120, check=True)
    box, rows = json.loads(out.stdout.strip().splitlines()[-1])
    assert box == "board"
    assert {r["ref"]: r["sides"] for r in rows} == EDGE_FINDINGS["oracle_2"]


def _bad_expectations(res):
    assert [r["refs"] for r in res["courtyard_overlaps"]] == [["C5", "U1"], ["J3", "R6"]]
    assert sorted((r["kind"], tuple(sorted(r["pads"]))) for r in res["pad_conflicts"]) == [
        ("clearance", ("C5.1", "U1.55")), ("clearance", ("C5.2", "U1.1")),
        ("clearance", ("J3.2", "R6.1")), ("short", ("C5.1", "U1.56")),
        ("short", ("J3.1", "R6.2"))]
    assert res["outside_outline"][0] == {"ref": "SW2", "finding": "pad_off_board",
                                         "pads_off_board": ["1", "2"],
                                         "sides": {"right": 1.0}, "at": [61.0, 7.0]}
    assert [(r["pad"], r["in_courtyard_of"]) for r in res["pth_in_courtyard"]] == [
        ("J3.1", "R6"), ("J3.2", "R6")]


def test_illegal_moves_are_each_located():
    res = check_placement(boards.moved_board("oracle_1", BAD_MOVES), spec=boards.spec(),
                          run_drc=False)
    _bad_expectations(res)
    assert res["errors"] == 10 and res["legal"] is False


@needs_kicad
def test_drc_agrees_and_is_not_repeated():
    """KiCad measures the same three clearances (0.075 / 0.041 / 0.065) and
    flags the same shorts, overlaps and holes; only what the geometric sections
    do not list — the two pads past the edge — appears under ``drc.items``."""
    res = check_placement(boards.moved_board("oracle_1", BAD_MOVES), spec=boards.spec())
    _bad_expectations(res)
    drc = res["drc"]
    assert drc["ran"] and drc["by_kind"] == {
        "clearance": 3, "copper_edge_clearance": 2, "courtyards_overlap": 2,
        "pth_inside_courtyard": 2, "shorting_items": 2}
    assert drc["listed_above"] == 9
    assert [(i["kind"], i["items"], i["need_mm"], i["actual_mm"]) for i in drc["items"]] == [
        ("copper_edge_clearance", ["edge", "SW2.1"], 0.5, 0.0),
        ("copper_edge_clearance", ["edge", "SW2.2"], 0.5, 0.0)]
    assert sorted(r["gap_mm"] for r in res["pad_conflicts"] if r["kind"] == "clearance") == [
        0.041, 0.065, 0.075]
    assert res["errors"] == 12 and res["unchecked"] == []


@needs_kicad
def test_a_kicad10_saved_rp2040_board_checks_identically(tmp_path):
    """``kicad-cli pcb upgrade --force`` re-saves in KiCad's own dialect:
    name-only pad nets, no net table."""
    src = boards.moved_board("oracle_1", BAD_MOVES)
    for suffix in (".kicad_pcb", ".kicad_pro"):
        shutil.copy(src.with_suffix(suffix), tmp_path / f"saved{suffix}")
    saved = tmp_path / "saved.kicad_pcb"
    subprocess.run([_KICAD_CLI, "pcb", "upgrade", "--force", str(saved)],
                   capture_output=True, timeout=120, check=True)
    text = saved.read_text()
    assert '(net "GND")' in text and "(net 1 " not in text
    a = check_placement(src, spec=boards.spec(), run_drc=False)
    b = check_placement(saved, spec=boards.spec(), run_drc=False)
    assert _strip(a) == _strip(b) and b["errors"] == 10


def test_place_board_s_own_board_trips_the_gross_quality_warning():
    """The tool's 64 x 36 board is legal and 7x more tangled than any agent's."""
    res = check_placement(boards.tool_board(), spec=boards.spec(), run_drc=False)
    rn = res["ratsnest"]
    assert res["errors"] == 0 and rn["warning"] is True and res["warnings"] >= 1
    assert rn["crossings"] > RATSNEST_CROSSINGS_PER_PART * 40 * 2      # 586 measured


# --- the MCP seam ----------------------------------------------------------

def _call(name, args):
    import kicad_mcp.server as server
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


def test_mcp_seam_returns_the_library_result():
    pcb = boards.moved_board("oracle_1", BAD_MOVES)
    res = _call("check_placement", {"pcb_path": str(pcb), "spec": boards.spec(),
                                    "run_drc": False})
    _bad_expectations(res)
    assert res["ok"] is True and res["legal"] is False and res["errors"] == 10
    json.dumps(res)                                # serialisable as returned


def test_mcp_seam_unreadable_board_is_not_ok(tmp_path):
    res = _call("check_placement", {"pcb_path": str(tmp_path / "nope.kicad_pcb")})
    assert res["ok"] is False and res["reason"]
    empty = tmp_path / "e.kicad_pcb"
    empty.write_text('(kicad_pcb (version 20241229) (generator "t"))')
    res = _call("check_placement", {"pcb_path": str(empty)})
    assert res["ok"] is False and "nothing to check" in res["reason"]


def test_tools_are_registered_and_grouped():
    import kicad_mcp.server as server
    names = {t.name for t in server.mcp._tool_manager.list_tools()}
    mine = {"describe_placement_context", "check_placement", "report_placement_channels"}
    assert mine <= names
    groups = json.loads((boards.REPO / "evals" / "tool_groups.json").read_text())["groups"]
    grouped = {t for g in groups.values() for t in g["tools"]}
    assert mine <= grouped
