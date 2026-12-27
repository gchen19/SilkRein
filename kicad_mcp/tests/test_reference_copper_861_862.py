"""#861 / #862: a net graded on all of its copper, over a plane that is there.

Each board is the planted fault of a review finding (AN-08 … AN-11) or the clean
twin that must stay clean. The fills are written out, so no KiCad is needed.
"""
from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest
from silkrein.server import design_review

from kicad_mcp.analysis.impedance import analyze_impedance
from kicad_mcp.analysis.pdn import (
    analyze_reference_plane_continuity,
    find_reference_plane_crossings,
)
from kicad_mcp.analysis.rf_rules import check_rf_structure_layout

BUCK = (Path(__file__).resolve().parents[2]
        / "evals/fixtures/planted_defects/buck_5v_2a/project")

NETS = {"SIG": 1, "GND": 2, "VCC": 3, "SIG_N": 4}
_STACK = ('(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.035)) '
          '(layer "dielectric 1" (type "core") (thickness 0.2) (material "FR4") '
          '(epsilon_r 4.4) (loss_tangent 0.02)) '
          '(layer "B.Cu" (type "copper") (thickness 0.035))))')


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


FULL = box(1, 1, 59, 39)


def seg(x0, y0, x1, y1, w=0.375, net="SIG", layer="F.Cu"):
    return (f'(segment (start {x0} {y0}) (end {x1} {y1}) (width {w}) (layer "{layer}") '
            f'(net {NETS[net]}))')


def zone(net, *fills, outline=None, layer="B.Cu"):
    """A pour whose fill is ``fills``; each ``(outline, hole)`` pair is joined by a
    slit, as KiCad writes a hole."""
    def pts(poly):
        return " ".join(f"(xy {x} {y})" for x, y in poly)
    return (f'(zone (net {NETS[net]}) (net_name "{net}") (layer "{layer}") '
            f'(connect_pads yes (clearance 0.2)) (polygon (pts {pts(outline or fills[0])})) '
            + " ".join(f'(filled_polygon (layer "{layer}") (pts {pts(f)}))' for f in fills) + ")")


def holed(hole, outer=FULL):
    """``outer`` with ``hole`` cut out of it, joined to the left edge by a slit."""
    x, y = hole[0]
    left = outer[0][0]
    return [outer[0], outer[1], outer[2], outer[3], (left, y), (x, y),
            *reversed(hole[1:]), (x, y), (left, y)]


def ring(cx, cy, r, n=48):
    return [(cx - r * math.cos(2 * math.pi * k / n), cy - r * math.sin(2 * math.pi * k / n))
            for k in range(n)]


def board(tmp_path, *items, name="b"):
    path = tmp_path / f"{name}.kicad_pcb"
    nets = " ".join(f'(net {i} "{n}")' for n, i in NETS.items())
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) '
        f'(paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) '
        f'{_STACK} (net 0 "") {nets}\n' + "\n".join(items) + "\n)\n")
    return path


def grade(pcb, **kw):
    rep = analyze_impedance(pcb, targets={"SIG": 50}, **kw)
    return rep, next(n for n in rep["nets"] if n["net"] == "SIG")


def review_row(pcb, name):
    return design_review.CHECKS[name][1](design_review.Review(
        cli=None, sch=None, pcb=pcb, impedance_targets={"SIG": 50}))


LINE = seg(5, 20, 55, 20)
NECKED = (seg(5, 20, 31, 20), seg(31, 20, 55, 20, w=0.1))


# --- #861: every width of the net ------------------------------------------------

def test_a_net_half_drawn_at_another_width_fails_and_names_it(tmp_path):
    """AN-08: 24 of 50 mm read 86 ohm and the net passed on the other 26."""
    pcb = board(tmp_path, *NECKED, zone("GND", FULL))
    rep, net = grade(pcb)
    assert rep["all_within_tolerance"] is False and net["within_tolerance"] is False
    assert net["width_mm"] == 0.375 and net["z0_ohm"] == pytest.approx(48.3, abs=0.1)
    neck = next(s for s in net["sections"] if s["width_mm"] == 0.1)
    assert neck["length_mm"] == 24 and neck["z0_ohm"] == pytest.approx(86.24, abs=0.1)
    assert neck["graded"] and neck["within_tolerance"] is False
    assert {tuple(neck["start"]), tuple(neck["end"])} == {(31, 20), (55, 20)}
    assert "24 mm at 0.1 mm on F.Cu is 86.24 ohm" in net["reason"]
    assert any("24 mm at 0.1 mm" in w for w in rep["warnings"])
    assert rep["worst"]["width_mm"] == 0.1 and rep["worst"]["z0_ohm"] == neck["z0_ohm"]


def test_a_short_escape_neck_passes_and_is_listed(tmp_path):
    pcb = board(tmp_path, seg(5, 20, 6.5, 20, w=0.1), seg(6.5, 20, 55, 20), zone("GND", FULL))
    rep, net = grade(pcb)
    assert rep["all_within_tolerance"] is True and "reason" not in net
    neck = next(s for s in net["sections"] if s["width_mm"] == 0.1)
    assert neck["graded"] is False and neck["length_mm"] == 1.5
    assert rep["grading_floor"]["run_mm"] == 2.0


def test_many_short_necks_are_not_escapes(tmp_path):
    """1.5 mm necks, ten of them: none over the floor, 15 mm together."""
    parts = [s for k in range(10) for s in (
        seg(5 + 5 * k, 20, 6.5 + 5 * k, 20, w=0.1), seg(6.5 + 5 * k, 20, 10 + 5 * k, 20))]
    rep, net = grade(board(tmp_path, *parts, zone("GND", FULL)))
    assert rep["all_within_tolerance"] is False and "15.00 mm of runs" in net["reason"]


def test_a_neck_drawn_as_an_arc_is_measured_along_it(tmp_path):
    arc = '(arc (start 31 20) (mid 32 21) (end 33 20) (width 0.1) (layer "F.Cu") (net 1))'
    pcb = board(tmp_path, seg(5, 20, 31, 20), arc, zone("GND", FULL))
    neck = next(s for s in grade(pcb)[1]["sections"] if s["width_mm"] == 0.1)
    assert neck["length_mm"] == pytest.approx(math.pi, abs=0.01)


def test_the_review_and_the_rf_rule_agree(tmp_path):
    for name, items, within, row, rule in (
            ("neck", (*NECKED, zone("GND", FULL)), False, "findings", "fail"),
            ("ok", (LINE, zone("GND", FULL)), True, "pass", "pass"),
            ("bare", (LINE,), None, "not_assessed", "skipped")):
        pcb = board(tmp_path, *items, name=name)
        assert grade(pcb)[0]["all_within_tolerance"] is within, name
        assert review_row(pcb, "impedance")["status"] == row, name
        got = check_rf_structure_layout(pcb, f_max_hz=2.4e9, nets=["SIG"],
                                        rules=("controlled_impedance_feed",))
        assert got["rules"]["controlled_impedance_feed"]["status"] == rule, name
        if name == "neck":
            worst = review_row(pcb, "impedance")["worst"][0]
            assert worst["width_mm"] == 0.1 and worst["length_mm"] == 24
            assert "24 mm at 0.1 mm" in got["findings"][0]["message"]


# --- #861: the plane under it ------------------------------------------------------

def test_a_line_with_no_pour_under_it_is_not_graded(tmp_path):
    """AN-09: the height to the next copper LAYER was used, copper or not."""
    rep, net = grade(board(tmp_path, LINE))
    assert rep["all_within_tolerance"] is None and rep["worst"] is None
    assert net["within_tolerance"] is None and net["reference_coverage"] == 0
    assert net["status"] == "reference_plane_missing"
    (row,) = rep["not_checked"]
    assert row["net"] == "SIG" and "no pour on B.Cu" in row["why"]


def test_a_line_over_a_full_pour_reads_as_before(tmp_path):
    rep, net = grade(board(tmp_path, LINE, zone("GND", FULL)))
    assert rep["all_within_tolerance"] is True and rep["warnings"] == []
    assert rep["not_checked"] == [] and net["reference_coverage"] == 1.0
    assert not net.keys() & {"sections", "reason", "reference_note"}


def test_a_line_partly_off_the_pour(tmp_path):
    """A gap under the floor is said; a longer one takes the verdict."""
    small = board(tmp_path, LINE, zone("GND", box(1, 1, 30, 39), box(30.5, 1, 59, 39)))
    rep, net = grade(small)
    assert rep["all_within_tolerance"] is True and net["reference_coverage"] == 0.99
    assert "0.50 mm" in net["reference_note"] and any("0.50 mm" in w for w in rep["warnings"])
    rep, net = grade(board(tmp_path, LINE, zone("GND", box(1, 1, 30, 39))))
    assert rep["all_within_tolerance"] is None and net["reference_coverage"] == 0.5


def test_a_reference_that_changes_net_is_said(tmp_path):
    pcb = board(tmp_path, LINE, zone("GND", box(1, 1, 29, 39)), zone("VCC", box(29.3, 1, 59, 39)))
    rep, net = grade(pcb)
    assert net["reference_nets"] == {"VCC": 0.514, "GND": 0.48}
    assert any("changes plane" in w for w in rep["warnings"])


def test_a_pair_with_no_plane_under_it_is_not_graded(tmp_path):
    """The recorded pair's Zdiff needs the plane too, and every width of its legs."""
    from silkrein.analysis.analysis.impedance_pairs import PairTarget, hold_pair
    target = PairTarget(("SIG", "SIG_N"), "D", 90.0, 0.2, 5.0)
    entry = {"within_tolerance": True, "z0_diff_ohm": 90.0, "uncoupled_length_mm": 3.0,
             "measured_gap_mm": 0.2}
    leg = {"net": "SIG", "layer": "F.Cu", "width_mm": 0.3, "status": "ok"}
    bare = {**leg, "status": "reference_plane_missing", "reason": "no pour"}
    got = dict(entry)
    hold_pair(got, target, 10.0, (leg, bare), None)
    assert got["within_tolerance"] is None and "no pour" in got["reason"]
    neck = {"layer": "F.Cu", "width_mm": 0.1, "length_mm": 9.0, "graded": True,
            "start": [0, 0], "end": [9, 0]}
    for length, z, want in ((9.0, 130.0, None), (9.0, 92.0, True), (2.5, 130.0, True)):
        got = dict(entry)
        hold_pair(got, target, 10.0, (leg, {**leg, "sections": [{**neck, "length_mm": length}]}),
                  lambda _ly, _w, _g, z=z: {"z0_diff_ohm": z})
        assert got["within_tolerance"] is want, (length, z)


# --- #862: the plane is cut exactly ----------------------------------------------

@pytest.mark.parametrize(("x", "gap"), [(30.1, 0.3), (30.02, 0.45), (30.1, 0.05)])
def test_a_narrow_split_is_found_at_the_default_step(tmp_path, x, gap):
    """AN-10: a gap narrower than the 0.5 mm step fell between two samples."""
    pcb = board(tmp_path, LINE, zone("GND", box(1, 1, x, 39), box(x + gap, 1, 59, 39)))
    for step in (0.5, 1e6):
        got = analyze_reference_plane_continuity(pcb, ["SIG"], sample_step_mm=step)
        assert got["all_continuous"] is False
        (run,) = got["nets"][0]["gap_runs"]
        assert run["start"] == [x, 20] and run["end"] == [pytest.approx(x + gap), 20]
        assert run["length_mm"] == pytest.approx(gap)
    assert got["nets"][0]["coverage"] == pytest.approx(1 - gap / 50, abs=1e-4)


def test_an_arc_off_the_plane_is_seen_on_the_arc(tmp_path):
    """Its chord is over the pour; its bulge is 6 mm past the edge."""
    arc = '(arc (start 20 20) (mid 30 30) (end 40 20) (width 0.36) (layer "F.Cu") (net 1))'
    got = analyze_reference_plane_continuity(
        board(tmp_path, arc, zone("GND", box(1, 1, 59, 24))), ["SIG"])
    net = got["nets"][0]
    assert got["all_continuous"] is False
    # y > 24 on a circle of 10 mm round (30, 20)
    assert net["coverage"] == pytest.approx(2 * math.asin(0.4) / math.pi, abs=1e-3)
    assert len(net["gap_runs"]) == 1


def test_a_gap_round_a_corner_of_the_track_is_one_gap(tmp_path):
    pcb = board(tmp_path, seg(5, 20, 30, 20), seg(30, 30, 30, 20),
                zone("GND", holed(box(28, 18, 32, 22))))
    (run,) = analyze_reference_plane_continuity(pcb, ["SIG"])["nets"][0]["gap_runs"]
    assert {tuple(run["start"]), tuple(run["end"])} == {(28, 20), (30, 22)}
    assert run["length_mm"] == 4


@pytest.mark.parametrize("step", [0, -1, math.nan, math.inf])
def test_a_step_that_is_no_length_is_refused(tmp_path, step):
    with pytest.raises(ValueError, match="sample_step_mm"):
        analyze_reference_plane_continuity(
            board(tmp_path, LINE, zone("GND", FULL)), ["SIG"], sample_step_mm=step)


# --- #862: a split is a crossing -----------------------------------------------------

ISLAND = box(25.3, 5.3, 34.7, 34.7)
SPLITS = {
    "two pours": ((zone("GND", box(1, 1, 29, 39)), zone("GND", box(31, 1, 59, 39))),
                  "gap", None, 2.0),
    "a VCC half": ((zone("GND", box(1, 1, 29, 39)), zone("VCC", box(29.3, 1, 59, 39))),
                   "pour", "VCC", 26.0),
    "a VCC island": ((zone("GND", holed(box(25, 5, 35, 35)), outline=FULL), zone("VCC", ISLAND)),
                     "pour", "VCC", 10.0),
    "a slot": ((zone("GND", holed(box(29, 5, 31, 35)), outline=FULL),), "gap", None, 2.0),
}


@pytest.mark.parametrize("name", SPLITS)
def test_a_split_plane_is_a_crossing(tmp_path, name):
    """AN-11: only a foreign TRACK on the plane's layer was looked for."""
    zones, kind, offender, width = SPLITS[name]
    pcb = board(tmp_path, LINE, *zones)
    got = find_reference_plane_crossings(pcb)
    assert got["no_crossings"] is False
    (row,) = got["crossings"]
    assert (row["net"], row["kind"], row["offender_net"]) == ("SIG", kind, offender)
    assert row["slot_width_mm"] == width and row["severity"] == "high"
    if name in ("a slot", "a VCC island"):         # half the way round it
        assert row["detour_mm"] == pytest.approx(15 + width / 2, abs=0.1)
    review = review_row(pcb, "reference_plane_crossings")
    assert review["status"] == "findings" and review["worst"][0]["kind"] == kind


def test_the_hole_round_a_via_is_no_split(tmp_path):
    """The net's own via and one it passes close by: the plane goes round both."""
    via = '(via (at {} 20) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net {}))'
    hole = [*holed(ring(30, 20, 0.5))]
    end = ring(55, 20, 0.5)
    outer = [(1, 1), (59, 1), (59, 20), (55.5, 20),
             *[end[k % 48] for k in range(24, 72)], (55.5, 20), (59, 20), (59, 39), (1, 39)]
    pcb = board(tmp_path, LINE, via.format(30, 3), via.format(55, 1),
                zone("GND", [*outer, *hole[4:]], outline=FULL))
    got = find_reference_plane_crossings(pcb)
    assert got["crossings"] == [] and got["no_crossings"] is True
    assert len(analyze_reference_plane_continuity(pcb, ["SIG"])["nets"][0]["gap_runs"]) == 2


def test_a_split_beside_a_via_is_still_one(tmp_path):
    via = '(via (at 30 20.4) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 3))'
    pcb = board(tmp_path, LINE, via,
                zone("GND", box(1, 1, 29.8, 39), box(30.2, 1, 59, 39)))
    (row,) = find_reference_plane_crossings(pcb)["crossings"]
    assert row["kind"] == "gap" and row["detour_mm"] is None


def test_a_slot_cut_by_a_track_is_reported_once(tmp_path):
    pcb = board(tmp_path, LINE, seg(30, 3, 30, 37, w=0.3, net="VCC", layer="B.Cu"),
                zone("GND", holed(box(29.65, 2.65, 30.35, 37.35)), outline=FULL))
    (row,) = find_reference_plane_crossings(pcb, ["SIG"])["crossings"]
    assert row["kind"] == "track" and row["offender_net"] == "VCC"


def test_track_past_the_planes_edge_is_not_a_clean_scan(tmp_path):
    got = find_reference_plane_crossings(board(tmp_path, LINE, zone("GND", box(1, 1, 40, 39))))
    assert got["crossings"] == [] and got["no_crossings"] is None
    assert "15.00 mm" in got["not_checked"][0]["why"]


def test_the_clean_buck_board_stays_clean(tmp_path):
    shutil.copytree(BUCK, tmp_path / "buck")
    pcb = tmp_path / "buck" / "buck_5v.kicad_pcb"
    assert find_reference_plane_crossings(pcb)["no_crossings"] is True
    assert review_row(pcb, "reference_plane_crossings")["status"] == "pass"
