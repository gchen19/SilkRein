"""The copper-balance report follows KiCad's gerber plot on degenerate items (SR-3326).

A copper stroke whose start is its end is a round dot to KiCad's DRC, its SVG plot and
``pcb export stats`` — and to this reader, until SR-3326. KiCad's GERBER plot draws
nothing for it: it selects the pen, swaps in a zero-size aperture and traces a ~1 nm
outline. The gerber is what is manufactured, so the report leaves such an item out and
lists it in ``not_plotted``.

Which items those are is not a rule to reason out — a graphic arc that is just as
degenerate IS plotted as the dot — so ``_TRUTH`` below is a table of what KiCad 10.0.0
plots, and ``test_kicad_gerber_plot_agrees_with_the_truth_table`` re-measures every
row against a live ``kicad-cli`` plot.

The plot is the installed KiCad's (#132): by 10.0.4 it draws a zero-length stroke as
its pen's dot and a polygon on one line as its pen's stroke, as the DRC does.
``_PLOTTED_SINCE`` lists those rows by the first measured KiCad that plots them; the
reader takes the matching ``PLOT_RULES`` row, and both halves are asserted for every
row of that table whatever KiCad is installed. Every board is 20 × 20 mm with the one item on
F.Cu, so the gerber's percentage is the item's area. The expected areas are closed
forms of a 2 mm pen: put down once it is π mm², along 4 mm it is 8 + π.
"""
from __future__ import annotations

import asyncio
import importlib.util
import math
import shutil
from pathlib import Path

import pytest
from silkroute.core import sexpr

from kicad_mcp.cli import KiCadCli
from kicad_mcp.copper_balance import copper_balance_report
from kicad_mcp.copper_geometry import (
    NOT_PLOTTED_KINDS,
    PLOT_RULES,
    PlotRules,
    _Reader,
    plot_rules_for,
    read_board_copper,
)

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
needs_gerbonara = pytest.mark.skipif(importlib.util.find_spec("gerbonara") is None,
                                     reason="gerbonara not installed")

_HEAD = """(kicad_pcb (version 20241229) (generator "test") (generator_version "9.0")
  (general (thickness 1.6))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (2 "B.Cu" signal)
    (25 "Edge.Cuts" user)
  )
  (net 0 "")
  (net 1 "GND")
  (gr_rect (start 100 100) (end 120 120) (stroke (width 0.1) (type default))
    (fill no) (layer "Edge.Cuts"))
"""
_PEN = '(stroke (width 2) (type solid))'
_P = "110 110"
_DOT = math.pi
_LINE = 8.0 + math.pi


def _board(tmp_path: Path, body: str, name: str = "syn") -> Path:
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(_HEAD + body + "\n)\n")
    return p


def _fp(body: str, angle: float = 0, ref: str = "R7") -> str:
    return (f'(footprint "t:t" (layer "F.Cu") (at 110 110 {angle})\n'
            f'  (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS"))\n  {body}\n)')


def _seg(end: str) -> str:
    return f'(segment (start {_P}) (end {end}) (width 2) (layer "F.Cu") (net 1))'


def _arc_track(mid: str) -> str:
    return f'(arc (start {_P}) (mid {mid}) (end {_P}) (width 2) (layer "F.Cu") (net 1))'


def _poly(tag: str, pts: str) -> str:
    return f'({tag} (pts {pts}) {_PEN} (fill yes) (layer "F.Cu"))'


#: case → (board body, the ``not_counted`` kind it is left out under — ``None`` when
#: KiCad's gerber plots it — and the copper area the gerber carries, mm²).
_TRUTH: dict[str, tuple[str, str | None, float]] = {
    # --- KiCad's gerber plot draws NOTHING ---------------------------------------
    "segment_zero_length": (_seg(_P), "track_zero_length", 0.0),
    # equal is equal in nm: 0.4 nm rounds to the same point
    "segment_0.4nm": (_seg("110.0000004 110"), "track_zero_length", 0.0),
    "arc_track_start_mid_end_equal": (_arc_track(_P), "arc_track_zero_length", 0.0),
    # a track arc back on its start whose mid is under 10 nm away is plotted as the
    # segment start → end, which has no length
    "arc_track_closed_mid_9nm": (_arc_track("110.000009 110"), "arc_track_zero_length", 0.0),
    "gr_line_zero_length":
        (f'(gr_line (start {_P}) (end {_P}) {_PEN} (layer "F.Cu"))',
         "copper_line_zero_length", 0.0),
    "fp_line_zero_length_turned_footprint":
        (_fp(f'(fp_line (start 1.3 0.7) (end 1.3 0.7) {_PEN} (layer "F.Cu"))', 31),
         "copper_line_zero_length", 0.0),
    "gr_rect_zero_size":
        (f'(gr_rect (start {_P}) (end {_P}) {_PEN} (fill yes) (layer "F.Cu"))',
         "copper_rect_zero_size", 0.0),
    "fp_rect_zero_size_turned_footprint":
        (_fp(f'(fp_rect (start 1 1) (end 1 1) {_PEN} (fill no) (layer "F.Cu"))', 30),
         "copper_rect_zero_size", 0.0),
    # every point on one line: no fill, and no pen round it either
    "gr_poly_on_one_line":
        (_poly("gr_poly", "(xy 108 110) (xy 112 110) (xy 110 110)"),
         "copper_poly_zero_area", 0.0),
    "gr_poly_one_point":
        (_poly("gr_poly", f"(xy {_P}) (xy {_P}) (xy {_P})"), "copper_poly_zero_area", 0.0),
    "fp_poly_on_one_line_turned_footprint":
        (_fp(_poly("fp_poly", "(xy -2.3 0.7) (xy 2.1 0.7) (xy 1.3 0.7) (xy 0.1 0.7)"), 31),
         "copper_poly_zero_area", 0.0),
    # --- KiCad's gerber plot draws it --------------------------------------------
    "segment_1nm": (_seg("110.000001 110"), None, _DOT),
    "arc_track_closed_mid_10nm": (_arc_track("110.00001 110"), None, _DOT),
    "gr_line_1nm":
        (f'(gr_line (start {_P}) (end 110.000001 110) {_PEN} (layer "F.Cu"))', None, _DOT),
    # the row the issue is named for: as degenerate as the lines, and plotted
    "gr_arc_start_mid_end_equal":
        (f'(gr_arc (start {_P}) (mid {_P}) (end {_P}) {_PEN} (layer "F.Cu"))', None, _DOT),
    "fp_arc_start_mid_end_equal":
        (_fp(f'(fp_arc (start 0 0) (mid 0 0) (end 0 0) {_PEN} (layer "F.Cu"))'), None, _DOT),
    "gr_circle_radius_zero":
        (f'(gr_circle (center {_P}) (end {_P}) {_PEN} (fill no) (layer "F.Cu"))', None, _DOT),
    "gr_curve_four_equal_points":
        (f'(gr_curve (pts (xy {_P}) (xy {_P}) (xy {_P}) (xy {_P})) {_PEN} (layer "F.Cu"))',
         None, _DOT),
    "gr_rect_1nm":
        ((f'(gr_rect (start {_P}) (end 110.000001 110.000001) {_PEN} (fill no) '
          f'(layer "F.Cu"))'), None, _DOT),
    "gr_rect_zero_height":
        (f'(gr_rect (start 108 110) (end 112 110) {_PEN} (fill no) (layer "F.Cu"))',
         None, _LINE),
    "gr_poly_1nm_thin":
        (_poly("gr_poly", "(xy 108 110) (xy 112 110) (xy 110 110.000001)"), None, _LINE),
    # a pad primitive is polygonised with its pad: the zero-length line is the dot
    # (the ⌀0.5 anchor is inside it)
    "pad_primitive_line_zero_length":
        (_fp('(pad "1" smd custom (at 0 0) (size 0.5 0.5) (layers "F.Cu") '
             '(options (clearance outline) (anchor circle)) (primitives '
             '(gr_line (start 0 0) (end 0 0) (width 2))))'), None, _DOT),
}
_LEFT_OUT = sorted(k for k, v in _TRUTH.items() if v[1])

#: The rows a later KiCad's gerber DOES plot (#132), by the first measured KiCad that
#: plots them: ``case`` → (``not_counted`` kind, area). A zero-size rectangle and a
#: polygon whose points all coincide still plot nothing on 10.0.9.
_PLOTTED_SINCE: dict[str, dict[str, tuple[str | None, float]]] = {
    "10.0.4": {  # and 10.0.8, measured the same
        "segment_zero_length": (None, _DOT),
        "segment_0.4nm": (None, _DOT),
        "arc_track_start_mid_end_equal": (None, _DOT),
        "arc_track_closed_mid_9nm": (None, _DOT),
        "gr_line_zero_length": (None, _DOT),
        "fp_line_zero_length_turned_footprint": (None, _DOT),
        "gr_poly_on_one_line": (None, _LINE),
        # the pen along -2.3 .. 2.1: 4.4 mm
        "fp_poly_on_one_line_turned_footprint": (None, 2 * 4.4 + math.pi),
    },
}


def _expected(case: str, rules: PlotRules) -> tuple[str | None, float]:
    _body, kind, want = _TRUTH[case]
    for row in PLOT_RULES[:PLOT_RULES.index(rules) + 1]:
        kind, want = _PLOTTED_SINCE.get(row.kicad, {}).get(case, (kind, want))
    return kind, want


def _installed_rules() -> PlotRules:
    """The rules the report picks on this box (the 10.0.0 row without kicad-cli)."""
    try:
        return plot_rules_for(KiCadCli().version())
    except OSError:
        return PLOT_RULES[0]


def test_the_table_has_both_halves_and_every_kind():
    assert {v[1] for v in _TRUTH.values() if v[1]} == set(NOT_PLOTTED_KINDS)
    assert len(_LEFT_OUT) == 11 and len(_TRUTH) - len(_LEFT_OUT) == 11
    assert set(_PLOTTED_SINCE) <= {r.kicad for r in PLOT_RULES}
    assert all(set(rows) <= set(_LEFT_OUT) for rows in _PLOTTED_SINCE.values())
    newest = {c: _expected(c, PLOT_RULES[-1])[0] for c in _LEFT_OUT}
    assert {k for k in newest.values() if k} == {"copper_rect_zero_size",
                                                 "copper_poly_zero_area"}
    assert sum(1 for k in newest.values() if k) == 3


def test_plot_rules_follow_the_kicad_version():
    assert plot_rules_for("10.0.0").kicad == "10.0.0"
    assert plot_rules_for("10.0.3").kicad == "10.0.0"        # not measured: the old row
    assert plot_rules_for("10.0.4").kicad == "10.0.4"
    assert plot_rules_for("10.0.8").kicad == "10.0.4"        # measured: plots as 10.0.4
    assert plot_rules_for("10.0.9").kicad == "10.0.9"
    assert plot_rules_for("10.0.12-1.fc43").kicad == "10.0.9"
    assert plot_rules_for("10.99.0-123-gabcdef").kicad == "10.0.9"
    for old in (None, "", "9.0.8", "not a version"):
        assert plot_rules_for(old) is PLOT_RULES[0]


@pytest.mark.parametrize("rules", PLOT_RULES, ids=lambda r: r.kicad)
@pytest.mark.parametrize("case", sorted(_TRUTH))
def test_reader_follows_the_truth_table(tmp_path, case, rules):
    """The geometry route alone, for every KiCad in the table, so each reading is
    pinned whatever kicad-cli is installed (or none)."""
    body = _TRUTH[case][0]
    kind, want = _expected(case, rules)
    r = copper_balance_report(_board(tmp_path, body, case), zone_fill="stored",
                              cross_check=False, resolution_mm=0.01, kicad_version=rules.kicad)
    assert r["method"]["plot_rules"] == {"kicad": rules.kicad, "rules_measured_on": rules.kicad}
    assert r["ok"], r
    assert r["layers"]["F.Cu"]["copper_mm2"] == pytest.approx(want, rel=5e-3, abs=1e-9)
    assert r["not_counted"] == ({kind: 1} if kind else {})
    assert [n["kind"] for n in r["not_plotted"]] == ([kind] if kind else [])


@needs_cli
@needs_gerbonara
@pytest.mark.filterwarnings("ignore:.*zero-size aperture:SyntaxWarning")
@pytest.mark.parametrize("case", sorted(_TRUTH))
def test_kicad_gerber_plot_agrees_with_the_truth_table(tmp_path, case):
    """The table against the tool it describes: kicad-cli plots the board, the plot is
    rasterised, and its copper must be the table's — nothing for the left-out rows.
    Before SR-3326 every left-out row read π (or 8 + π) here against a gerber of 0, and
    the cross-check said DISAGREE (0.79 percentage points for the dot, tolerance 0.5).
    The row is the installed KiCad's (#132)."""
    rules = _installed_rules()
    body = _TRUTH[case][0]
    kind, want = _expected(case, rules)
    r = copper_balance_report(_board(tmp_path, body, case), zone_fill="stored",
                              resolution_mm=0.02)
    assert r["method"]["plot_rules"]["rules_measured_on"] == rules.kicad
    g = r["cross_check"]["gerber"]
    assert g["checked"], g
    f_cu = g["layers"]["F.Cu"]
    gerber_mm2 = f_cu["gerber_copper_pct"] * 400.0 / 100.0
    report_mm2 = r["layers"]["F.Cu"]["copper_mm2"]
    if kind:
        # the ~1 nm outline a zero-size aperture traces is not one pixel
        assert gerber_mm2 == 0.0, f_cu
        assert report_mm2 == 0.0
        assert f_cu["delta_pct_points"] == 0.0
    else:
        # KiCad's polygon for a pad is inscribed: 0.6 % short of the round dot
        assert gerber_mm2 == pytest.approx(want, rel=8e-3)
        assert report_mm2 == pytest.approx(want, rel=5e-3)
    assert g["agrees"], g
    assert not any("DISAGREE" in w for w in r["warnings"])


def test_a_left_out_item_is_listed_with_enough_to_find_it(tmp_path):
    body = "\n".join([
        ('(segment (start 104 106) (end 104 106) (width 0.2) (layer "B.Cu") (net 1) '
         '(uuid "11111111-2222-3333-4444-555555555555"))'),
        '(arc (start 105 105) (mid 105 105) (end 105 105) (width 0.3) (layer "F.Cu") (net 0))',
        # footprint at (110, 110) turned 90°: local (3, 0) is board (110, 107)
        _fp(f'(fp_line (start 3 0) (end 3 0) {_PEN} (layer "F.Cu"))', 90, ref="J3"),
        f'(gr_rect (start 115 116) (end 115 116) {_PEN} (fill no) (layer "F.Cu"))',
        _poly("gr_poly", "(xy 112 103) (xy 114 103) (xy 113 103)"),
        # real copper beside them, untouched
        '(segment (start 102 118) (end 118 118) (width 1) (layer "F.Cu") (net 1))',
    ])
    pcb = _board(tmp_path, body)
    bc = read_board_copper(pcb)
    assert bc.not_counted == {"track_zero_length": 1, "arc_track_zero_length": 1,
                              "copper_line_zero_length": 1, "copper_rect_zero_size": 1,
                              "copper_poly_zero_area": 1}
    by_kind = {n["kind"]: n for n in bc.not_plotted}
    assert len(bc.not_plotted) == 5
    assert by_kind["track_zero_length"] == {
        "kind": "track_zero_length", "item": "segment", "layers": ["B.Cu"],
        "at_mm": [104.0, 106.0], "width_mm": 0.2, "net": "GND",
        "uuid": "11111111-2222-3333-4444-555555555555"}
    assert by_kind["arc_track_zero_length"] == {
        "kind": "arc_track_zero_length", "item": "arc", "layers": ["F.Cu"],
        "at_mm": [105.0, 105.0], "width_mm": 0.3, "net": ""}
    line = by_kind["copper_line_zero_length"]
    assert line["item"] == "fp_line" and line["reference"] == "J3"
    assert line["layers"] == ["F.Cu"] and line["at_mm"] == pytest.approx([110.0, 107.0])
    assert "net" not in line and "reference" not in by_kind["copper_rect_zero_size"]
    assert by_kind["copper_rect_zero_size"]["at_mm"] == [115.0, 116.0]
    assert by_kind["copper_poly_zero_area"]["at_mm"] == [112.0, 103.0]

    r = copper_balance_report(pcb, zone_fill="stored", cross_check=False,
                              kicad_version="10.0.0")
    assert r["not_plotted"] == bc.not_plotted
    assert r["not_counted"] == bc.not_counted
    # only the real track: 16 mm of a 1 mm pen
    assert r["layers"]["F.Cu"]["copper_mm2"] == pytest.approx(16.0 + math.pi / 4, rel=5e-3)
    assert r["layers"]["B.Cu"]["copper_mm2"] == 0.0
    gone = [w for w in r["warnings"] if "not_plotted" in w]
    assert len(gone) == 1 and "5 copper item(s)" in gone[0] and "gerber" in gone[0]
    assert "track_zero_length x1" in gone[0]
    # the other warning is for what could not be drawn exactly, which is not this
    assert not any("not every copper item is drawn exactly" in w for w in r["warnings"])

    # 10.0.4 on plots the strokes and the polygon on one line (#132): the rectangle is
    # left out alone, and the rest is counted as KiCad's DRC sees it
    later = read_board_copper(pcb, plot_rules=plot_rules_for("10.0.9"))
    assert later.not_counted == {"copper_rect_zero_size": 1}
    assert [n["kind"] for n in later.not_plotted] == ["copper_rect_zero_size"]
    assert later.shapes["B.Cu"]["tracks"] == read_board_copper(
        pcb, as_plotted=False).shapes["B.Cu"]["tracks"]


def test_inexact_and_left_out_items_are_warned_about_separately(tmp_path):
    body = (_seg(_P) + '\n(gr_text "X" (at 105 105) (layer "F.Cu") '
            '(effects (font (size 1 1) (thickness 0.15))))')
    r = copper_balance_report(_board(tmp_path, body), zone_fill="stored", cross_check=False,
                              kicad_version="10.0.0")
    assert r["not_counted"] == {"copper_text": 1, "track_zero_length": 1}
    inexact = [w for w in r["warnings"] if "not every copper item is drawn exactly" in w]
    assert len(inexact) == 1 and "copper_text x1" in inexact[0]
    assert "track_zero_length" not in inexact[0]
    assert [n["kind"] for n in r["not_plotted"]] == ["track_zero_length"]


def test_a_board_without_such_items_reports_an_empty_list(tmp_path):
    r = copper_balance_report(_board(tmp_path, _seg("114 110")), zone_fill="stored",
                              cross_check=False)
    assert r["not_plotted"] == [] and r["not_counted"] == {}
    assert not any("not_plotted" in w for w in r["warnings"])


def test_registered_tool_lists_the_left_out_item(tmp_path):
    """Through the MCP tool, which reads the board as the installed KiCad plots it."""
    from kicad_mcp import server

    out = asyncio.run(server.mcp._tool_manager.call_tool(
        "copper_balance_report",
        {"pcb": str(_board(tmp_path, _seg(_P))), "zone_fill": "stored",
         "cross_check": False}))
    if not _installed_rules().drops_zero_length_strokes:     # 10.0.4 on: the dot
        assert out["not_counted"] == {} and out["not_plotted"] == []
        assert out["layers"]["F.Cu"]["copper_mm2"] == pytest.approx(_DOT, rel=5e-3)
        return
    assert out["not_counted"] == {"track_zero_length": 1}
    assert out["not_plotted"] == [{
        "kind": "track_zero_length", "item": "segment", "layers": ["F.Cu"],
        "at_mm": [110.0, 110.0], "width_mm": 2, "net": "GND"}]
    assert out["layers"]["F.Cu"]["copper_mm2"] == 0.0


@pytest.mark.parametrize("case", _LEFT_OUT)
def test_the_drc_view_still_draws_them(tmp_path, case):
    """KiCad's DRC treats these as copper, and the reader's other users — the graphic
    shorts check that mirrors DRC, the thieving planner that keeps clear of copper —
    read through ``_Reader`` with ``as_plotted`` off. Leaving a dot out there would
    hide a short or let a zone be poured over it."""
    body, _kind, _ = _TRUTH[case]
    pcb = _board(tmp_path, body, case)
    bc = read_board_copper(pcb, as_plotted=False)
    assert bc.not_plotted == [] and bc.not_counted == {}
    assert sum(len(v) for v in bc.shapes["F.Cu"].values()) >= 1
    rd = _Reader(sexpr.load(pcb), 0.001)
    assert rd.as_plotted is False
