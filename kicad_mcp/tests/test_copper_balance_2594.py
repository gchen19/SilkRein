"""Copper balance report (SR-2594): per-layer copper %, mirrored-pair imbalance, grid map.

The synthetic boards carry copper whose area is known in closed form, so the numbers
asserted here are derived by hand, not read back from the implementation. The
solar_charger tests are the real-board half: the report must agree with an
independent rasterisation of kicad-cli's own gerber plot.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import math
import shutil
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.copper_balance import (
    CROSS_CHECK_TOL_PCT_POINTS,
    DEFAULT_THRESHOLDS,
    copper_balance_report,
)
from kicad_mcp.copper_geometry import read_board_copper
from kicad_mcp.copper_raster import Raster, arc_points, cell_sums, shoelace

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
needs_gerbonara = pytest.mark.skipif(importlib.util.find_spec("gerbonara") is None,
                                     reason="gerbonara not installed")
SOLAR = Path(__file__).resolve().parents[2] / "solar_charger"

_HEAD = """(kicad_pcb (version 20241229) (generator "test") (generator_version "9.0")
  (general (thickness 1.6))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    {inner}
    (2 "B.Cu" signal)
    (25 "Edge.Cuts" user)
    (5 "F.SilkS" user "F.Silkscreen")
  )
  (net 0 "")
  (net 1 "GND")
"""


def _board(tmp_path: Path, body: str, *, inner: bool = True, name: str = "syn",
           outline: str | None = None) -> Path:
    inner_layers = '(4 "In1.Cu" signal)\n    (6 "In2.Cu" signal)' if inner else ""
    edge = outline if outline is not None else (
        '(gr_rect (start 100 100) (end 120 120) (stroke (width 0.1) (type default)) '
        '(fill no) (layer "Edge.Cuts"))')
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(_HEAD.format(inner=inner_layers) + edge + "\n" + body + "\n)\n")
    return p


def _rect(layer: str, x0, y0, x1, y1) -> str:
    return (f'(gr_rect (start {x0} {y0}) (end {x1} {y1}) (stroke (width 0) (type default)) '
            f'(fill yes) (layer "{layer}"))')


def _report(pcb, **kw):
    kw.setdefault("zone_fill", "stored")
    kw.setdefault("cross_check", False)
    return copper_balance_report(pcb, **kw)


# --- the rasteriser ---------------------------------------------------------------
def test_raster_rectangle_on_the_pixel_grid_is_exact():
    r = Raster(0, 0, 20, 20, 0.02)
    m = r.new()
    r.polygon(m, [(5, 5), (15, 5), (15, 15), (5, 15)])
    assert int(m.sum()) * r.pixel_area == pytest.approx(100.0, abs=1e-9)


def test_raster_circle_and_capsule_converge_on_the_closed_form():
    r = Raster(0, 0, 20, 20, 0.01)
    m = r.new()
    r.circle(m, 10, 10, 3)
    assert int(m.sum()) * r.pixel_area == pytest.approx(math.pi * 9, rel=2e-4)
    m = r.new()
    r.capsule(m, (5, 10), (15, 10), 2.0)
    assert int(m.sum()) * r.pixel_area == pytest.approx(20.0 + math.pi, rel=2e-4)


def test_raster_union_does_not_double_count_overlap():
    r = Raster(0, 0, 20, 20, 0.02)
    m = r.new()
    r.polygon(m, [(2, 2), (12, 2), (12, 12), (2, 12)])
    r.polygon(m, [(8, 8), (18, 8), (18, 18), (8, 18)])
    assert int(m.sum()) * r.pixel_area == pytest.approx(100 + 100 - 16, abs=1e-9)


def test_raster_even_odd_makes_the_inner_loop_a_hole():
    r = Raster(0, 0, 20, 20, 0.02)
    m = r.new()
    r.polygons_even_odd(m, [[(0, 0), (20, 0), (20, 20), (0, 20)],
                            [(5, 5), (10, 5), (10, 10), (5, 10)]])
    assert int(m.sum()) * r.pixel_area == pytest.approx(400 - 25, abs=1e-9)
    assert not m[int(7 / 0.02), int(7 / 0.02)]


def test_raster_rotated_round_rect_keeps_its_area():
    r = Raster(0, 0, 20, 20, 0.01)
    want = 4 * 2 - (4 - math.pi) * 0.5 ** 2
    for angle in (0, 30, 90, 137):
        m = r.new()
        r.round_rect(m, 10, 10, 4, 2, 0.5, angle)
        assert int(m.sum()) * r.pixel_area == pytest.approx(want, rel=5e-4), angle
    # 90° really turns it: tall, not wide
    ys, xs = np.nonzero(m)
    m90 = r.new()
    r.round_rect(m90, 10, 10, 4, 2, 0.5, 90)
    ys, xs = np.nonzero(m90)
    assert (ys.max() - ys.min()) > (xs.max() - xs.min())


def test_arc_points_goes_through_the_mid_point():
    pts = arc_points((1, 0), (0, 1), (-1, 0), 0.001)
    assert all(abs(math.hypot(x, y) - 1) < 1e-9 for x, y in pts)
    assert min(y for _, y in pts) >= -1e-9 and max(y for _, y in pts) == pytest.approx(1, abs=1e-3)
    other = arc_points((1, 0), (0, -1), (-1, 0), 0.001)
    assert max(y for _, y in other) <= 1e-9


def test_cell_sums_and_shoelace():
    m = np.ones((5, 7), dtype=bool)
    cs = cell_sums(m, 3)
    assert cs.tolist() == [[9, 9, 3], [6, 6, 2]]
    assert shoelace([(0, 0), (4, 0), (4, 3), (0, 3)]) == 12


# --- synthetic boards: the fraction is known exactly -------------------------------
def test_known_rectangle_gives_the_exact_fraction(tmp_path):
    """A 10 × 10 mm rectangle on a 20 × 20 mm board is 25 %, to the last digit."""
    pcb = _board(tmp_path, "\n".join([
        _rect("F.Cu", 105, 105, 115, 115),         # 100 mm²  → 25 %
        _rect("In1.Cu", 100, 100, 120, 110),       # 200 mm²  → 50 %
        _rect("In2.Cu", 100, 100, 110, 120),       # 200 mm²  → 50 %
        _rect("B.Cu", 105, 105, 115, 110),         #  50 mm²  → 12.5 %
    ]))
    r = _report(pcb)
    assert r["ok"], r
    assert r["copper_layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert r["board"]["area_mm2"] == 400.0 and r["board"]["outline_area_mm2"] == 400.0
    got = {k: (v["copper_mm2"], v["copper_fraction"]) for k, v in r["layers"].items()}
    assert got == {"F.Cu": (100.0, 0.25), "In1.Cu": (200.0, 0.5),
                   "In2.Cu": (200.0, 0.5), "B.Cu": (50.0, 0.125)}
    assert r["layers"]["F.Cu"]["by_kind_mm2"]["graphics"] == 100.0


def test_symmetric_pairs_are_the_mirrored_layers_and_flag_against_the_threshold(tmp_path):
    pcb = _board(tmp_path, "\n".join([
        _rect("F.Cu", 105, 105, 115, 115), _rect("In1.Cu", 100, 100, 120, 110),
        _rect("In2.Cu", 100, 100, 110, 120), _rect("B.Cu", 105, 105, 115, 110)]))
    r = _report(pcb)
    outer, inner = r["symmetric_pairs"]
    assert outer["layers"] == ["F.Cu", "B.Cu"] and outer["position"] == "L1/L4"
    assert inner["layers"] == ["In1.Cu", "In2.Cu"] and inner["position"] == "L2/L3"
    assert outer["delta_pct_points"] == 12.5 and outer["heavier"] == "F.Cu"
    assert outer["copper_ratio"] == 0.5
    assert inner["delta_pct_points"] == 0.0 and inner["heavier"] is None
    # In1 fills the top half, In2 the left half: equal totals, opposite corners.
    assert abs(inner["worst_cell"]["delta_pct_points"]) == 100.0
    # 12.5 points is under the stated default (15) …
    assert r["thresholds"]["pair_delta_pct_points"] == DEFAULT_THRESHOLDS["pair_delta_pct_points"]
    assert not outer["flagged"]
    assert not [f for f in r["flags"] if f["kind"] == "pair_imbalance"]
    # … and over a fab's tighter one. It is a flag, never an error.
    tight = _report(pcb, thresholds={"pair_delta_pct_points": 10})
    assert tight["ok"] and tight["symmetric_pairs"][0]["flagged"]
    flag = next(f for f in tight["flags"] if f["kind"] == "pair_imbalance")
    assert flag["layers"] == ["F.Cu", "B.Cu"] and flag["threshold_pct_points"] == 10
    assert "not a fab rule" in r["thresholds"]["source"]


def test_grid_map_names_the_sparse_cells(tmp_path):
    pcb = _board(tmp_path, _rect("F.Cu", 100, 100, 110, 120), inner=False)   # left half
    r = _report(pcb, cell_mm=5)
    grid = r["layers"]["F.Cu"]["grid"]
    assert grid["pct"] == [[100.0, 100.0, 0.0, 0.0]] * 4
    assert grid["cells_ranked"] == 16 and grid["cells_below_sparse_threshold"] == 8
    first = grid["sparsest"][0]
    assert first["copper_pct"] == 0.0 and first["x_mm"][0] >= 110.0
    assert any(f["kind"] == "sparse_cells" and f["layer"] == "F.Cu" and f["cells"] == 8
               for f in r["flags"])
    assert r["layers"]["B.Cu"]["copper_pct"] == 0.0
    # 2 layers: one pair, nothing unpaired
    assert [p["layers"] for p in r["symmetric_pairs"]] == [["F.Cu", "B.Cu"]]
    assert r["unpaired_layers"] == []


def test_tracks_pads_vias_are_a_union_and_pads_follow_the_footprint_rotation(tmp_path):
    body = """
    (segment (start 102 110) (end 118 110) (width 1.0) (layer "F.Cu") (net 1))
    (via (at 110 110) (size 2.0) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1))
    (footprint "t:p" (layer "B.Cu") (at 110 105 90)
      (pad "1" smd rect (at 2 0 90) (size 4 1) (layers "B.Cu")))
    """
    r = _report(_board(tmp_path, body, inner=True), resolution_mm=0.01)
    f = r["layers"]["F.Cu"]
    track = 16 * 1.0 + math.pi * 0.25
    assert f["by_kind_mm2"]["tracks"] == pytest.approx(track, rel=1e-3)
    assert f["by_kind_mm2"]["vias"] == pytest.approx(math.pi, rel=1e-3)
    # the via overlaps the track: union < sum
    # … by the two circular segments of the r = 1 via beyond the 1 mm strip:
    # 2 · r²(θ − sin θ)/2 with θ = 2·acos(0.5)
    theta = 2 * math.acos(0.5)
    assert f["copper_mm2"] == pytest.approx(track + theta - math.sin(theta), rel=1e-3)
    # the through via lands on every layer it spans
    assert r["layers"]["In1.Cu"]["copper_mm2"] == pytest.approx(math.pi, rel=1e-3)
    # footprint at 90°: local (2, 0) → board (110, 103); the 4 × 1 pad stands upright
    bc = read_board_copper(_board(tmp_path, body, inner=True))
    (pad,) = bc.shapes["B.Cu"]["pads"]
    assert pad.op == "rrect"
    cx, cy, w, h, _radius, angle = pad.args
    assert (round(cx, 6), round(cy, 6), w, h, angle) == (110.0, 103.0, 4, 1, 90)
    assert r["layers"]["B.Cu"]["by_kind_mm2"]["pads"] == pytest.approx(4.0, rel=1e-3)


def test_cutout_and_a_line_drawn_outline(tmp_path):
    """An outline drawn as four separate lines plus a circular cut-out."""
    lines = "\n".join(
        f'(gr_line (start {a}) (end {b}) (stroke (width 0.1) (type default)) (layer "Edge.Cuts"))'
        for a, b in (("100 100", "120 100"), ("120 120", "120 100"),
                     ("120 120", "100 120"), ("100 120", "100 100")))
    hole = ('(gr_circle (center 110 110) (end 112 110) (stroke (width 0.1) (type default)) '
            '(fill no) (layer "Edge.Cuts"))')
    pcb = _board(tmp_path, _rect("F.Cu", 100, 100, 120, 120), inner=False,
                 outline=lines + "\n" + hole)
    r = _report(pcb, resolution_mm=0.01)
    want = 400 - math.pi * 4
    assert r["board"]["outline"] == "edge_cuts"
    assert r["board"]["outline_area_mm2"] == pytest.approx(want, rel=1e-4)
    assert r["board"]["area_mm2"] == pytest.approx(want, rel=2e-4)
    # copper is clipped to the board: full pour over a board with a hole is 100 %
    assert r["layers"]["F.Cu"]["copper_pct"] == 100.0
    assert r["layers"]["F.Cu"]["outside_outline_mm2"] == pytest.approx(math.pi * 4, rel=2e-3)


def test_open_outline_falls_back_to_the_bounding_box_and_says_so(tmp_path):
    lines = "\n".join(
        f'(gr_line (start {a}) (end {b}) (stroke (width 0.1) (type default)) (layer "Edge.Cuts"))'
        for a, b in (("100 100", "120 100"), ("120 100", "120 120"), ("120 120", "100 120")))
    r = _report(_board(tmp_path, _rect("F.Cu", 100, 100, 110, 120), inner=False, outline=lines))
    assert r["ok"] and r["board"]["outline"] == "bounding_box"
    assert r["board"]["outline_area_mm2"] is None
    assert r["layers"]["F.Cu"]["copper_pct"] == 50.0
    assert any("does not close" in w for w in r["warnings"])


def test_refusals_are_structured(tmp_path):
    assert _report(tmp_path / "nope.kicad_pcb")["error"] == "pcb_not_found"
    no_edge = _board(tmp_path, _rect("F.Cu", 100, 100, 110, 110), outline="")
    assert _report(no_edge)["error"] == "no_board_outline"
    pcb = _board(tmp_path, "", name="b")
    assert _report(pcb, thresholds={"max_delta": 3})["error"] == "unknown_threshold"
    assert _report(pcb, zone_fill="maybe")["error"] == "bad_zone_fill"
    assert _report(pcb, cell_mm=0)["error"] == "bad_cell_mm"


_ZONE = """
  (zone (net 1) (net_name "GND") (layer "F.Cu") (hatch edge 0.5)
    (connect_pads (clearance 0.2)) (min_thickness 0.2) (filled_areas_thickness no)
    (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3))
    (polygon (pts (xy 100 100) (xy 120 100) (xy 120 120) (xy 100 120)))
    {fill})
"""


def test_an_unfilled_zone_is_never_silently_empty(tmp_path):
    pcb = _board(tmp_path, _ZONE.format(fill=""), inner=False)
    r = _report(pcb, zone_fill="stored")
    assert r["layers"]["F.Cu"]["copper_pct"] == 0.0
    assert r["fills"]["measured"] == "stored" and r["fills"]["current"] is None
    assert r["fills"]["zones"] == 1 and r["fills"]["zones_with_stored_fill"] == 0
    assert r["fills"]["layers"]["F.Cu"]["zones_without_stored_fill"] == ["GND"]
    assert any("NO stored fill" in w and "understate" in w for w in r["warnings"])


def test_a_stored_fill_is_counted_and_matches_its_shoelace_area(tmp_path):
    fill = ('(filled_polygon (layer "F.Cu") (pts (xy 101 101) (xy 119 101) '
            '(xy 119 119) (xy 101 119)))')
    r = _report(_board(tmp_path, _ZONE.format(fill=fill), inner=False))
    assert r["layers"]["F.Cu"]["by_kind_mm2"]["zones"] == 324.0
    assert r["fills"]["layers"]["F.Cu"]["stored_fill_mm2"] == 324.0
    assert not [w for w in r["warnings"] if "stored fill" in w]


def test_copper_text_is_named_as_not_counted(tmp_path):
    text = '(gr_text "REV A" (at 110 110) (layer "F.Cu") (effects (font (size 1 1))))'
    r = _report(_board(tmp_path, text, inner=False))
    assert r["not_counted"] == {"copper_text": 1}
    assert any("not_counted" in w for w in r["warnings"])


# --- kicad-cli: the refill and the independent route -------------------------------
@needs_cli
def test_refill_measures_the_refilled_copy_and_leaves_the_board_alone(tmp_path):
    pcb = _board(tmp_path, _ZONE.format(fill=""), inner=False)
    (tmp_path / "syn.kicad_pro").write_text("{}\n")
    before = hashlib.sha256(pcb.read_bytes()).hexdigest()
    r = copper_balance_report(pcb, zone_fill="refill", cross_check=False)
    assert hashlib.sha256(pcb.read_bytes()).hexdigest() == before, "the board was written"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["syn.kicad_pcb", "syn.kicad_pro"]
    assert r["fills"]["refilled"] and r["fills"]["measured"] == "refilled"
    assert r["fills"]["current"] is False            # stored: nothing; refilled: a pour
    assert r["fills"]["layers"]["F.Cu"]["delta_mm2"] > 300
    assert r["layers"]["F.Cu"]["copper_pct"] > 80
    assert any("NOT current" in w for w in r["warnings"])


@needs_cli
def test_no_project_means_no_refill_and_a_warning_not_builtin_rules(tmp_path):
    pcb = _board(tmp_path, _ZONE.format(fill=""), inner=False)
    r = copper_balance_report(pcb, zone_fill="refill", cross_check=False)
    assert r["ok"] and r["fills"]["refilled"] is False and r["fills"]["measured"] == "stored"
    assert any("could not be refilled" in w for w in r["warnings"])
    assert any("NO stored fill" in w for w in r["warnings"])


def _solar_copy(tmp_path: Path) -> Path:
    for ext in (".kicad_pcb", ".kicad_pro"):
        shutil.copyfile(SOLAR / f"solar_charger{ext}", tmp_path / f"solar_charger{ext}")
    return tmp_path / "solar_charger.kicad_pcb"


@needs_cli
@needs_gerbonara
def test_solar_charger_agrees_with_the_gerber_route(tmp_path):
    """Acceptance: 4 layers, each within tolerance of an independent rasterisation of
    kicad-cli's gerber plot; the mirrored pairs are reported."""
    pcb = _solar_copy(tmp_path)
    before = hashlib.sha256(pcb.read_bytes()).hexdigest()
    r = copper_balance_report(pcb)
    assert hashlib.sha256(pcb.read_bytes()).hexdigest() == before
    assert r["ok"] and r["copper_layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert r["board"]["area_mm2"] == pytest.approx(1960.0, abs=0.01)     # 70 × 28 mm
    g = r["cross_check"]["gerber"]
    assert g["checked"] and g["agrees"], g
    assert g["max_abs_delta_pct_points"] <= CROSS_CHECK_TOL_PCT_POINTS
    # measured 2026-11-10: every layer within 0.03 points — hold it to 0.1
    assert g["max_abs_delta_pct_points"] <= 0.1, g
    pct = {k: v["copper_pct"] for k, v in r["layers"].items()}
    assert pct == pytest.approx({"F.Cu": 79.29, "In1.Cu": 81.52, "In2.Cu": 82.66,
                                 "B.Cu": 79.70}, abs=0.3)
    assert [p["layers"] for p in r["symmetric_pairs"]] == [["F.Cu", "B.Cu"],
                                                         ["In1.Cu", "In2.Cu"]]
    for pair in r["symmetric_pairs"]:
        a, b = pair["copper_pct"]
        assert pair["delta_pct_points"] == pytest.approx(a - b, abs=0.011)
        assert not pair["flagged"]
    # Whether the checked-in fill matches THIS platform's zone filler is a property of
    # the fixture, not of the tool (SR-2650: the macOS runner's filler differs). Assert the
    # refill ran, that currency is decided, and that a stale layer is named in a warning.
    fills = r["fills"]
    assert fills["refilled"] is True
    assert isinstance(fills["current"], bool)
    stale = sorted(k for k, v in fills["layers"].items() if v.get("current") is False)
    assert (fills["current"] is False) == bool(stale)
    if stale:
        warned = [w for w in r["warnings"] if "NOT current" in w]
        assert len(warned) == 1 and all(layer in warned[0] for layer in stale), r["warnings"]
    # KiCad's own stats figure is a sum, not a union: an upper bound only
    s = r["cross_check"]["kicad_stats"]
    assert s["checked"] and s["within_bound"]
    assert s["layers"]["F.Cu"]["kicad_stats_mm2"] > s["layers"]["F.Cu"]["report_union_mm2"]
    for layer in r["layers"].values():
        assert len(layer["grid"]["pct"]) == 6 and len(layer["grid"]["pct"][0]) == 14
        assert len(layer["grid"]["sparsest"]) == 5


def test_registered_tool_through_the_server(tmp_path):
    from kicad_mcp import server

    pcb = _board(tmp_path, _rect("F.Cu", 105, 105, 115, 115), inner=False)
    out = asyncio.run(server.mcp._tool_manager.call_tool(
        "copper_balance_report",
        {"pcb": str(pcb), "zone_fill": "stored", "cross_check": False,
         "thresholds": {"pair_delta_pct_points": 20}}))
    assert out["ok"] and out["layers"]["F.Cu"]["copper_fraction"] == 0.25
    assert out["symmetric_pairs"][0]["delta_pct_points"] == 25.0
    assert out["symmetric_pairs"][0]["flagged"]


def test_a_stale_stored_fill_is_named_per_layer():
    """SR-2650: the stale branch, driven directly so every box covers it (the solar
    fixture is current on Linux and stale on the macOS runner's filler)."""
    from types import SimpleNamespace

    from kicad_mcp.copper_balance import _fills_record

    layers = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    common = {"copper_layers": layers, "zones": 4, "zones_filled": 4, "keepout_zones": 0,
              "zones_unfilled": {}}
    stored = SimpleNamespace(zone_fill_area={"F.Cu": 1000.0, "In1.Cu": 1500.0,
                                             "In2.Cu": 1500.0, "B.Cu": 900.0}, **common)
    # In1.Cu moves by less than the tolerance; B.Cu by far more than it
    measured = SimpleNamespace(zone_fill_area={"F.Cu": 1000.0, "In1.Cu": 1500.04,
                                               "In2.Cu": 1500.0, "B.Cu": 960.0}, **common)
    rec = _fills_record(stored, measured, refilled=True)
    assert rec["current"] is False
    assert [k for k, v in rec["layers"].items() if v["current"] is False] == ["B.Cu"]
    assert rec["layers"]["B.Cu"]["delta_mm2"] == pytest.approx(60.0)
    assert _fills_record(stored, stored, refilled=True)["current"] is True
    assert _fills_record(stored, measured, refilled=False)["current"] is None


# --- SR-3307: the gerber route on the degenerate strokes KiCad plots ----------------
def _area(r: Raster, m: np.ndarray) -> float:
    return int(m.sum()) * r.pixel_area


@pytest.mark.parametrize("sign", [1.0, -1.0])
def test_raster_arc_stroke_converges_on_the_closed_forms(sign):
    """The pen swept along an arc, whatever the pen is against the radius."""
    r = Raster(0, 0, 20, 20, 0.01)
    tau = 2 * math.pi
    # a whole circle: an annulus while the pen is narrower than the diameter …
    m = r.new()
    r.arc_stroke(m, 10, 10, 3, 0.3, sign * tau, 0.2)
    assert _area(r, m) == pytest.approx(math.pi * (3.1 ** 2 - 2.9 ** 2), rel=3e-3)
    assert not m[1000, 1000]                                   # the hole is open
    # … and a disc of radius r + w/2 once it is not: equal (the form KiCad plots a
    # filled circle in — radius d/4, pen d/2) and wider
    for radius, width in ((1.5, 3.0), (2.0, 5.0)):
        m = r.new()
        r.arc_stroke(m, 10, 10, radius, 0.3, sign * tau, width)
        assert _area(r, m) == pytest.approx(math.pi * (radius + width / 2) ** 2, rel=5e-4)
        assert m[1000, 1000]
    # a quarter turn keeps both round ends: the ring sector plus one pen disc
    m = r.new()
    r.arc_stroke(m, 10, 10, 2, 0.0, sign * tau / 4, 3.0)
    assert _area(r, m) == pytest.approx(math.pi * (3.5 ** 2 - 0.5 ** 2) / 4 + math.pi * 1.5 ** 2,
                                        rel=5e-4)
    # … and it turns the way the sign says (y grows downwards in the bitmap's rows)
    ys, _ = np.nonzero(m)
    centroid_row = ys.mean() * r.px
    assert (centroid_row > 10.5) if sign > 0 else (centroid_row < 9.5)
    # no radius: the pen put down once; no pen: nothing
    m = r.new()
    r.arc_stroke(m, 10, 10, 0.0, 0.0, sign * 1.0, 2.0)
    assert _area(r, m) == pytest.approx(math.pi, rel=5e-4)
    m = r.new()
    r.arc_stroke(m, 10, 10, 3, 0.0, sign * 1.0, 0.0)
    assert not m.any()


def test_raster_arc_stroke_two_half_turns_are_the_disc():
    """KiCad plots a filled circle as two half-turns, not one whole turn."""
    r = Raster(0, 0, 20, 20, 0.01)
    m = r.new()
    r.arc_stroke(m, 10, 10, 1.5, 0.0, math.pi, 3.0)
    r.arc_stroke(m, 10, 10, 1.5, math.pi, math.pi, 3.0)
    assert _area(r, m) == pytest.approx(math.pi * 9, rel=5e-4)


_GERBER = """%FSLAX46Y46*%
%MOMM*%
%LPD*%
G01*
%ADD10C,{aperture:.6f}*%
D10*
{body}
M02*
"""
#: A filled circle of diameter 6 at (110, 110), as KiCad 10.0.0 plots it: a pen of 3 mm
#: taken twice round half of a circle of radius 1.5.
_KICAD_DISC = """X111500000Y-110000000D02*
G75*
G02*
X108500000Y-110000000I-1500000J0D01*
G01*
X108500000Y-110000000D02*
G75*
G02*
X111500000Y-110000000I1500000J0D01*
G01*"""


def _gerber_area(tmp_path: Path, aperture: float, body: str, px: float = 0.01):
    from kicad_mcp.copper_balance import _gerber_layer_mask

    path = tmp_path / "syn-F_Cu.gtl"
    path.write_text(_GERBER.format(aperture=aperture, body=body))
    r = Raster(100, 100, 20, 20, px)
    m = _gerber_layer_mask(path, r)
    return _area(r, m), m, r


@needs_gerbonara
def test_gerber_reader_counts_the_disc_kicad_plots_for_a_filled_circle(tmp_path):
    """The SR-3307 reproduction without kicad-cli: this file raised ZeroDivisionError."""
    area, m, r = _gerber_area(tmp_path, 3.0, _KICAD_DISC)
    assert area == pytest.approx(math.pi * 6.0 ** 2 / 4, rel=5e-4)
    ys, xs = np.nonzero(m)
    assert (xs.mean() + 0.5) * r.px + 100 == pytest.approx(110, abs=0.02)
    assert (ys.mean() + 0.5) * r.px + 100 == pytest.approx(110, abs=0.02)


@needs_gerbonara
@pytest.mark.parametrize(("aperture", "body", "want", "centroid"), [
    # a zero-length draw is the pen put down once — a round dot
    (2.0, "X105000000Y-107000000D02*\nX105000000Y-107000000D01*", math.pi, (105, 107)),
    # a quarter turn under a pen wider than the radius (inner edge 0.5 mm): the polygon
    # route lost both round ends. Clockwise in the gerber's y-up frame from (112, -110)
    # to (110, -112) is the quadrant BELOW-RIGHT of the centre on the board.
    (3.0, "X112000000Y-110000000D02*\nG75*\nG02*\nX110000000Y-112000000I-2000000J0D01*\nG01*",
     math.pi * (3.5 ** 2 - 0.5 ** 2) / 4 + math.pi * 1.5 ** 2, None),
    # a half turn under a pen wider than the diameter: the inner edge is past the centre
    (5.0, "X112000000Y-110000000D02*\nG75*\nG03*\nX108000000Y-110000000I-2000000J0D01*\nG01*",
     None, None),
    # a whole turn in one draw (start == end), pen narrower than the diameter: annulus
    (0.2, "X113000000Y-110000000D02*\nG75*\nG03*\nX113000000Y-110000000I-3000000J0D01*\nG01*",
     math.pi * (3.1 ** 2 - 2.9 ** 2), (110, 110)),
], ids=["zero_length_draw", "quarter_turn_wide_pen", "half_turn_pen_over_diameter",
        "whole_turn_one_draw"])
def test_gerber_reader_on_the_neighbouring_degenerate_strokes(tmp_path, aperture, body, want,
                                                              centroid):
    area, m, r = _gerber_area(tmp_path, aperture, body)
    if want is None:
        # half disc of the outer radius on the arc's side + the two pen discs' halves on
        # the other side, which a 5 mm pen at ±2 mm overlaps: take it from capsules
        # along the arc, the construction the geometry route uses
        ref = r.new()
        r.polyline(ref, [(110 + 2 * math.cos(math.pi * k / 720),
                          110 - 2 * math.sin(math.pi * k / 720)) for k in range(721)], 5.0)
        assert area == pytest.approx(_area(r, ref), rel=5e-4)
        assert int((m ^ ref).sum()) * r.pixel_area < 0.02
        return
    assert area == pytest.approx(want, rel=3e-3)
    ys, xs = np.nonzero(m)
    cx, cy = (xs.mean() + 0.5) * r.px + 100, (ys.mean() + 0.5) * r.px + 100
    if centroid is None:
        assert cx > 110.5 and cy > 110.5
    else:
        assert (cx, cy) == pytest.approx(centroid, abs=0.02)


@needs_gerbonara
def test_a_primitive_that_cannot_be_rasterised_is_named(tmp_path, monkeypatch):
    """SR-3307: ``ZeroDivisionError: float division by zero`` named nothing to act on."""
    from kicad_mcp import copper_balance as cb

    def boom(*_a, **_k):
        return 1.0 / 0.0

    monkeypatch.setattr(cb, "_gerber_arc", boom)
    with pytest.raises(cb.GerberPrimitiveError) as err:
        _gerber_area(tmp_path, 3.0, _KICAD_DISC)
    msg = str(err.value)
    assert "syn-F_Cu.gtl" in msg and "object 0" in msg and "Arc(" in msg
    assert "ZeroDivisionError" in msg and "raised in boom" in msg


def _circle(r, width, fill, *, tag="gr", centre=(110, 110), layer="F.Cu") -> str:
    return (f'({tag}_circle (center {centre[0]} {centre[1]}) '
            f'(end {centre[0] + r} {centre[1]}) (stroke (width {width}) (type solid)) '
            f'(fill {"yes" if fill else "no"}) (layer "{layer}"))')


def _footprint(body: str, angle: float = 0) -> str:
    return f'(footprint "t:t" (layer "F.Cu") (at 110 110 {angle})\n  {body}\n)'


_HALF_TURN = "(start 112 110) (mid 110 112) (end 108 110)"
#: A pen of 0.2 once round a circle of radius 3 …
_RING = math.pi * (3.1 ** 2 - 2.9 ** 2)
#: … and a ⌀0.5 anchor at the footprint's origin with that pen put down once, 3 mm away.
_ANCHOR_AND_DOT = math.pi * (0.25 ** 2 + 0.1 ** 2)
_PRIMITIVE_PAD = ('(pad "1" smd custom (at 0 0) (size 0.5 0.5) (layers "F.Cu") '
                  '(options (clearance outline) (anchor circle)) (primitives '
                  '(gr_arc (start 3 0) (mid -3 0) (end 3 0) (width 0.2))))')


def _whole_turn(tag: str, x0, x1, y, width=0.2, layer="F.Cu") -> str:
    return (f'({tag} (start {x0} {y}) (mid {x1} {y}) (end {x0} {y}) '
            f'(stroke (width {width}) (type solid)) (layer "{layer}"))')


#: board body → copper area in closed form (None: the two routes are compared only).
_DEGENERATE_BOARDS = {
    # the reproduction: KiCad plots it as an arc whose pen is its diameter
    "filled_gr_circle": (_circle(3, 0, True), math.pi * 9),
    "filled_gr_circle_with_a_stroke": (_circle(3, 0.2, True), math.pi * 3.1 ** 2),
    "filled_fp_circle_in_a_turned_footprint":
        (_footprint(_circle(3, 0, True, tag="fp", centre=(2, 1)), 30), math.pi * 9),
    "ring_thin_stroke": (_circle(3, 0.2, False), math.pi * (3.1 ** 2 - 2.9 ** 2)),
    "ring_stroke_below_the_diameter": (_circle(2, 3, False), math.pi * (3.5 ** 2 - 0.5 ** 2)),
    "ring_stroke_equal_to_the_diameter": (_circle(2, 4, False), math.pi * 16),
    "ring_stroke_above_the_diameter": (_circle(2, 5, False), math.pi * 4.5 ** 2),
    "arc_track_as_wide_as_its_diameter":
        (f'(arc {_HALF_TURN} (width 4) (layer "F.Cu") (net 1))', None),
    "gr_arc_wider_than_its_diameter":
        (f'(gr_arc {_HALF_TURN} (stroke (width 5) (type solid)) (layer "F.Cu"))', None),
    "round_smd_pad":
        (_footprint('(pad "1" smd circle (at 0 0) (size 4 4) (layers "F.Cu"))'), math.pi * 4),
    "round_through_pad":
        (_footprint('(pad "1" thru_hole circle (at 0 0) (size 4 4) (drill 1) (layers "*.Cu"))'),
         math.pi * 4),
    # SR-3325: start == end. KiCad plots the whole circle on the diameter start–mid …
    "whole_turn_gr_arc": (_whole_turn("gr_arc", 113, 107, 110), _RING),
    "whole_turn_arc_track":
        ('(arc (start 113 110) (mid 107 110) (end 113 110) (width 0.2) (layer "F.Cu") (net 1))',
         _RING),
    "whole_turn_fp_arc_in_a_turned_footprint":
        (_footprint(_whole_turn("fp_arc", 3, -3, 0), 30), _RING),
    "whole_turn_arc_in_a_gr_poly":
        (('(gr_poly (pts (arc (start 113 110) (mid 107 110) (end 113 110))) '
          '(stroke (width 0) (type solid)) (fill yes) (layer "F.Cu"))'), math.pi * 9),
    # … except in a pad primitive, which it polygonises: no sweep, the pen put down once
    "whole_turn_arc_in_a_pad_primitive": (_footprint(_PRIMITIVE_PAD), _ANCHOR_AND_DOT),
}


@needs_cli
@needs_gerbonara
@pytest.mark.parametrize("case", sorted(_DEGENERATE_BOARDS))
def test_gerber_route_runs_and_agrees_on_degenerate_strokes(tmp_path, case):
    """Product path: every one of these is on a 20 × 20 mm board with nothing else on
    F.Cu, so the gerber route's percentage IS the shape's area. Before SR-3307 five of
    them answered ``checked: False`` and two lost area without saying so."""
    body, want = _DEGENERATE_BOARDS[case]
    pcb = _board(tmp_path, body, inner=False, name=case)
    r = copper_balance_report(pcb, zone_fill="stored", resolution_mm=0.02)
    g = r["cross_check"]["gerber"]
    assert g["checked"], g
    f_cu = g["layers"]["F.Cu"]
    gerber_mm2 = f_cu["gerber_copper_pct"] * 400.0 / 100.0
    report_mm2 = r["layers"]["F.Cu"]["copper_mm2"]
    # the board-side figure the check compares with: 0.4 % of the shape, plus the
    # 0.004 mm² a percentage rounded to three places is worth on this board
    assert gerber_mm2 == pytest.approx(report_mm2, rel=4e-3, abs=0.01), (f_cu, report_mm2)
    assert g["agrees"] and abs(f_cu["delta_pct_points"]) <= 0.05, g
    if want is not None:
        assert gerber_mm2 == pytest.approx(want, rel=4e-3, abs=0.01)
        assert report_mm2 == pytest.approx(want, rel=4e-3, abs=0.01)


@needs_cli
@needs_gerbonara
def test_registered_tool_cross_checks_a_filled_circle(tmp_path):
    from kicad_mcp import server

    pcb = _board(tmp_path, _circle(3, 0, True), inner=False)
    out = asyncio.run(server.mcp._tool_manager.call_tool(
        "copper_balance_report",
        {"pcb": str(pcb), "zone_fill": "stored", "resolution_mm": 0.02}))
    g = out["cross_check"]["gerber"]
    assert g["checked"] and g["agrees"], g
    assert not any("did NOT run" in w for w in out["warnings"])
    assert g["layers"]["F.Cu"]["gerber_copper_pct"] * 4.0 == pytest.approx(math.pi * 9, rel=4e-3)


@needs_cli
@needs_gerbonara
def test_a_gerber_that_cannot_be_read_names_its_layer(tmp_path, monkeypatch):
    """The check still answers ``checked: False`` rather than taking the report down,
    but the reason says which layer, which file and which primitive."""
    from kicad_mcp import copper_balance as cb

    def boom(*_a, **_k):
        return 1.0 / 0.0

    monkeypatch.setattr(cb, "_gerber_arc", boom)
    pcb = _board(tmp_path, _circle(3, 0, True), inner=False)
    r = copper_balance_report(pcb, zone_fill="stored")
    g = r["cross_check"]["gerber"]
    assert r["ok"] and g["checked"] is False
    assert g["layer"] == "F.Cu" and g["file"].endswith(".gtl")
    for part in ("F.Cu", g["file"], "Arc(", "ZeroDivisionError", "raised in boom"):
        assert part in g["reason"], g["reason"]
    # … and it is not left for the caller to find in a nested record
    assert any("did NOT run" in w and "F.Cu" in w for w in r["warnings"]), r["warnings"]


# --- SR-3325: an arc whose start is its end -----------------------------------------
def test_arc_points_start_equal_end_is_the_whole_circle():
    """KiCad's convention: the circle whose diameter is start–mid. On main the three
    collinear points returned ``[start, end]`` — a dot."""
    pts = arc_points((7.0, 2.0), (1.0, -6.0), (7.0, 2.0), 0.001)
    radii = [math.hypot(x - 4.0, y + 2.0) for x, y in pts]
    assert radii == pytest.approx([5.0] * len(pts), rel=1e-12)
    assert pts[0] == pytest.approx((7.0, 2.0), rel=1e-12)
    assert pts[-1] == pytest.approx((7.0, 2.0), rel=1e-12)
    # once round, in order: the chords add up to the circumference of a polygon whose
    # sagitta is the 0.001 asked for (1 − sin x / x at x = half a step: under 7e-5)
    assert sum(math.dist(a, b) for a, b in pairwise(pts)) == \
        pytest.approx(2 * math.pi * 5.0, rel=1e-4)
    assert shoelace(pts) == pytest.approx(math.pi * 25.0, rel=3e-4)
    # all three the same point is no circle at all
    assert arc_points((1.0, 1.0), (1.0, 1.0), (1.0, 1.0), 0.001) == [(1.0, 1.0), (1.0, 1.0)]


@pytest.mark.parametrize("case", ["whole_turn_gr_arc", "whole_turn_arc_track",
                                  "whole_turn_fp_arc_in_a_turned_footprint",
                                  "whole_turn_arc_in_a_gr_poly",
                                  "whole_turn_arc_in_a_pad_primitive"])
def test_whole_turn_arc_is_counted_as_kicad_plots_it(tmp_path, case):
    """The geometry route alone (no kicad-cli): the areas KiCad 10.0.0's gerbers carry
    for these boards, which ``test_gerber_route_runs_and_agrees_on_degenerate_strokes``
    measures where kicad-cli is installed. On main the first three read 0.03 mm² and
    the polygon 0."""
    body, want = _DEGENERATE_BOARDS[case]
    r = _report(_board(tmp_path, body, inner=False, name=case), resolution_mm=0.01)
    # 0.01 mm pixels under a 0.2 mm pen: 20 pixels across the stroke, and the pen put
    # down once is a disc of some 314 of them (0.002 mm² is 20)
    assert r["layers"]["F.Cu"]["copper_mm2"] == pytest.approx(want, rel=5e-3, abs=2e-3)


def test_whole_turn_arc_on_edge_cuts_is_a_closed_outline(tmp_path):
    """KiCad's stats call this board 314.107 mm² with ``has_outline``; on main the arc
    was a two-point run that "does not close" and the bounding box stood in."""
    pcb = _board(tmp_path, _rect("F.Cu", 105, 105, 115, 115), inner=False,
                 outline=_whole_turn("gr_arc", 120, 100, 110, width=0.1, layer="Edge.Cuts"))
    r = _report(pcb)
    assert r["board"]["outline"] == "edge_cuts"
    # the loop is the flattened arc, a polygon inscribed in the circle (1.3e-4 short)
    assert r["board"]["outline_area_mm2"] == pytest.approx(math.pi * 100, rel=3e-4)
    assert not any("does not close" in w for w in r["warnings"])


# --- SR-3327: KiCad's stats figure is of polygons -----------------------------------
def test_curved_edge_length_is_per_item_not_per_chord(tmp_path):
    body = "\n".join([
        '(via (at 104 104) (size 3) (drill 1) (layers "F.Cu" "B.Cu") (net 1))',
        '(segment (start 102 116) (end 118 116) (width 0.5) (layer "B.Cu") (net 1))',
        _circle(3, 0.2, False, centre=(113, 108)),
        # a stored zone fill is KiCad's own polygon: nothing to polygonise
        ('(zone (net 1) (net_name "GND") (layer "B.Cu") (filled_polygon (layer "B.Cu") '
         '(pts (xy 101 101) (xy 119 101) (xy 119 110) (xy 101 110))))'),
    ])
    bc = read_board_copper(_board(tmp_path, body, inner=False))
    # F.Cu: the via's rim, and the ring's two sides (a pen's ends once, not once per
    # chord — the ring is some 120 chords at the reader's 0.001 mm chord error, which
    # also makes its flattened length 3e-5 short of the circle's)
    assert bc.curved_edge_mm["F.Cu"] == pytest.approx(
        2 * math.pi * 1.5 + 2 * (2 * math.pi * 3) + math.pi * 0.2, rel=1e-4)
    assert bc.curved_edge_mm["B.Cu"] == pytest.approx(2 * math.pi * 1.5 + math.pi * 0.5,
                                                      rel=1e-12)


_ROUND_ONLY_BOARDS = {
    "filled_gr_circle": (_circle(3, 0, True), math.pi * 9),
    "round_smd_pad":
        (_footprint('(pad "1" smd circle (at 0 0) (size 4 4) (layers "F.Cu"))'), math.pi * 4),
    "via": ('(via (at 110 110) (size 3) (drill 1) (layers "F.Cu" "B.Cu") (net 1))',
            math.pi * 2.25),
    "ring_thin_stroke": (_circle(3, 0.2, False), _RING),
    "roundrect_pad":
        (_footprint('(pad "1" smd roundrect (at 0 0) (size 4 2) (layers "F.Cu") '
                    '(roundrect_rratio 0.25))'), 8 - (4 - math.pi) * 0.25),
}


@needs_cli
@pytest.mark.parametrize("case", sorted(_ROUND_ONLY_BOARDS))
def test_kicad_stats_bound_allows_for_polygonised_round_shapes(tmp_path, case):
    """One round shape and nothing over it: the report is right, KiCad's figure is of
    an inscribed polygon and so below it, and ``within_bound`` was False on main."""
    body, want = _ROUND_ONLY_BOARDS[case]
    r = copper_balance_report(_board(tmp_path, body, inner=False, name=case),
                              zone_fill="stored", resolution_mm=0.01)
    s = r["cross_check"]["kicad_stats"]
    f_cu = s["layers"]["F.Cu"]
    assert s["checked"] and s["within_bound"] and f_cu["within_bound"], s
    short = want - f_cu["kicad_stats_mm2"]
    # KiCad really is below the closed form (by more than its 3 printed decimals) …
    assert short > 0.002, f_cu
    # … by less than the allowance, which is itself small against the shape
    assert short < f_cu["polygonisation_allowance_mm2"] < 0.25 * want, f_cu
    assert "polygonis" in s["route"]


@needs_cli
def test_kicad_stats_bound_still_catches_a_report_above_it(tmp_path):
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.copper_balance import _stats_cross_check

    pcb = _board(tmp_path, _circle(3, 0, True), inner=False)
    curved = read_board_copper(pcb).curved_edge_mm
    area = math.pi * 9

    def check(union):
        return _stats_cross_check(KiCadCli(), pcb, tmp_path, {"F.Cu": union, "B.Cu": 0.0},
                                  {"F.Cu": union, "B.Cu": 0.0}, curved)

    assert check(area)["within_bound"] is True
    # 3 % over: the allowance on this disc is 0.38 mm² of 28.27, not a blank cheque
    over = check(area * 1.03)
    assert over["within_bound"] is False and over["layers"]["B.Cu"]["within_bound"] is True
