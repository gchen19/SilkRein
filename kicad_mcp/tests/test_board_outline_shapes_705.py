"""#705: a screw head's keep-out, and outlines with arcs, rounded corners and cutouts.

The board's own files are read back with KiCad (DRC, the DSN its exporter writes)
where one is needed; where a part or a via lies is measured against the shapes as
written here, not by the code under test.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.authoring.board_spec import parse_board_spec
from silkrein.core.authoring.outline_dxf import DxfOutlineError, dxf_board_outline
from silkrein.core.authoring.outline_shape import (
    CHORD_ERROR_MM,
    distance_to_polygon,
    flatten,
    round_corners,
)
from silkrein.core.board_outline import board_outline_bbox
from silkrein.fab.authoring.panelize import panelize
from silkrein.fab.enclosure import enclosure_to_board_outline
from silkrein.layout.authoring.pcb import footprint_geom as geom
from silkrein.layout.authoring.pcb.board_placer import place_board
from silkrein.layout.authoring.pcb.dft import plan_test_points
from silkrein.layout.authoring.pcb.outline_fit import check_outline_fit
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.layout.authoring.pcb.placement_check import check_placement

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec

KICAD = shutil.which("kicad-cli")
needs_kicad = pytest.mark.skipif(KICAD is None, reason="kicad-cli not installed")


def _spec(n: int, board: dict, **parts) -> dict:
    refs = [f"R{i}" for i in range(1, n + 1)]
    return {"parts": [{"ref": r, "value": "10k", "symbol": "Device:R",
                       "footprint": "Resistor_SMD:R_0805_2012Metric", **parts.get(r, {})}
                      for r in refs],
            "nets": [{"name": "GND", "nodes": [[r, "1"] for r in refs]},
                     {"name": "B", "nodes": [[r, "2"] for r in refs]}],
            "board": board}


def _build(spec: dict, path: Path, **kw) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_pcb(spec, path, **kw)


def _boxes(spec: dict) -> dict:
    c = parse_spec(spec)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        placed = place_board(c)
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)
    return {p.ref: geom.courtyard_rect_world(
        p, at=placed.positions[p.ref], rot_deg=placed.rotations.get(p.ref, 0.0)) for p in c.parts}


def _gap(box, at) -> float:
    return math.hypot(max(box[0] - at[0], 0, at[0] - box[2]),
                      max(box[1] - at[1], 0, at[1] - box[3]))


def _drc(pcb: Path) -> list[dict]:
    out = pcb.with_suffix(".drc.json")
    subprocess.run([KICAD, "pcb", "drc", "--refill-zones", "--format", "json", "--severity-error",
                    "-o", str(out), str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    return json.loads(out.read_text())["violations"]


# --- the screw head ---------------------------------------------------------------

HEAD = {"at_mm": [12, 10], "diameter_mm": 3.2, "keepout_diameter_mm": 7.0}


def test_the_placer_keeps_parts_out_from_under_the_head():
    board = {"size_mm": [30, 24], "mounting_holes": [HEAD]}
    assert min(_gap(b, (12, 10)) for b in _boxes(_spec(16, board)).values()) >= 3.5 - 1e-6
    # the same board without it does put a part there: the test has something to see
    bare = {k: v for k, v in HEAD.items() if k != "keepout_diameter_mm"}
    board["mounting_holes"] = [bare]
    assert min(_gap(b, (12, 10)) for b in _boxes(_spec(16, board)).values()) < 3.5


@needs_kicad
@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_kicad_reports_a_part_under_the_head_on_either_side(tmp_path, layer):
    board = {"size_mm": [30, 24], "mounting_holes": [HEAD]}
    pcb = tmp_path / "b.kicad_pcb"
    res = _build(_spec(3, board, R1={"pcb_at_mm": [12, 13.2], "layer": layer}), pcb,
                 place_board=True)
    assert res["placement"]["legal"] is False
    hit = [v for v in _drc(pcb) if v["type"] == "items_not_allowed"]
    assert [i["description"] for v in hit for i in v["items"]] == ["Footprint R1"]


@needs_kicad
@pytest.mark.parametrize("plated", [False, True])
def test_the_holes_own_pad_is_clean_and_pours_and_stitching_stay_out(tmp_path, plated):
    hole = {**HEAD, **({"plated": True, "pad_diameter_mm": 6.0} if plated else {})}
    pcb = tmp_path / "b.kicad_pcb"
    spec = _spec(4, {"size_mm": [30, 24], "layers": 4, "mounting_holes": [hole]})
    _build(spec, pcb, place_board=True, generate_pours=True, generate_stitching=True,
           stitch_pitch_mm=1.5)
    assert _drc(pcb) == []
    vias = _vias(pcb)
    assert len(vias) > 20
    assert min(math.dist(v, (12, 10)) for v in vias) >= 3.5 + 0.3


def test_the_area_is_on_every_copper_layer_and_reads_as_the_boards_own(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(2, {"size_mm": [30, 24], "layers": 4, "mounting_holes": [HEAD]}), pcb,
           place_board=True)
    (area,) = read_placed_board(pcb).keepouts
    assert (area.name, area.owner) == ("MH1 keepout", "")
    assert set(area.layers) == {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"}
    assert area.bars == {"tracks", "vias", "copperpour", "footprints"}
    assert min(math.dist(p, (12, 10)) for p in area.outline) >= 3.5


@pytest.mark.parametrize("value", [3.2, None])
def test_a_keepout_no_wider_than_the_hole_changes_nothing(tmp_path, value):
    bare = {k: v for k, v in HEAD.items() if k != "keepout_diameter_mm"}
    texts = []
    for i, hole in enumerate((bare, {**bare, "keepout_diameter_mm": value})):
        pcb = tmp_path / f"{i}.kicad_pcb"
        _build(_spec(6, {"size_mm": [30, 24], "mounting_holes": [hole]}), pcb, place_board=True)
        texts.append(pcb.read_text())
    assert texts[0] == texts[1]


@pytest.mark.parametrize("hole", [
    {"keepout_diameter_mm": 3.0}, {"keepout_diameter_mm": float("nan")},
    {"keepout_diameter_mm": 5.0, "plated": True, "pad_diameter_mm": 6.0}])
def test_a_keepout_smaller_than_the_hole_is_refused(hole):
    with pytest.raises(ValueError, match=r"mounting_holes\[0\]\.keepout_diameter_mm"):
        parse_board_spec({"mounting_holes": [{"at_mm": [5, 5], "diameter_mm": 3.2, **hole}]})


def test_an_enclosures_bosses_reach_the_board_the_right_way_up():
    out = enclosure_to_board_outline({
        "internal_size_mm": [40, 30, 10], "boss_positions": [
            {"name": "low", "at_mm": [5, 4], "hole_diameter_mm": 3.2, "keepout_diameter_mm": 7},
            {"name": "plain", "at_mm": [35, 25]},
            {"name": "off", "at_mm": [39.8, 5]}]})
    # 38 x 28 board; the boss near the cavity's floor (y up) is near the board's bottom edge
    assert out["board"] == {"size_mm": [38.0, 28.0], "mounting_holes": [
        {"at_mm": [4.0, 25.0], "diameter_mm": 3.2, "ref": "low", "keepout_diameter_mm": 7.0},
        {"at_mm": [34.0, 4.0], "diameter_mm": 2.7, "ref": "plain"}]}
    low, plain = parse_board_spec(out["board"]).mounting_holes
    assert low.has_keepout and not plain.has_keepout


# --- arcs, corners, cutouts ---------------------------------------------------------

ROUND = [[20, 40], {"mid": [0, 20], "end": [20, 0]}, {"mid": [40, 20], "end": [20, 40]}]
SHAPED = {
    "size_mm": [40, 30], "corner_radius_mm": 5,
    "cutouts": [{"rect_mm": [14, 8, 24, 16], "corner_radius_mm": 1.5},
                {"name": "wire", "at_mm": [31, 20], "diameter_mm": 5},
                {"polygon": [[6, 20], [12, 20], [9, 25]]}]}


def _vias(pcb: Path) -> list[tuple[float, float]]:
    return [(float(v[1]), float(v[2])) for via in sexpr.find_all(sexpr.load(pcb), "via")
            if (v := sexpr.first(via, "at"))]


def _edge_tags(pcb: Path) -> list[str]:
    return [sexpr.tag_of(n) for n in sexpr.load(pcb) if isinstance(n, list)
            and str(sexpr.value_of(n, "layer", "")) == "Edge.Cuts"]


def _in_a_cutout(x, y) -> bool:
    """Written out for ``SHAPED`` (the 1.5 mm corners left out: conservative)."""
    return (14 < x < 24 and 9.5 < y < 14.5) or (15.5 < x < 22.5 and 8 < y < 16) \
        or math.dist((x, y), (31, 20)) < 2.5 or (20 < y < 25 and abs(x - 9) < (25 - y) * 0.6)


def _past_a_corner(x, y) -> bool:
    dx, dy = max(5 - x, x - 35, 0), max(5 - y, y - 25, 0)
    return math.hypot(dx, dy) > 5 or not (0 <= x <= 40 and 0 <= y <= 30)


def test_the_outline_is_drawn_as_lines_and_arcs(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(2, SHAPED), pcb, place_board=True)
    tags = _edge_tags(pcb)
    assert {t: tags.count(t) for t in set(tags)} == {
        "gr_line": 8, "gr_arc": 8, "gr_circle": 1, "gr_poly": 1}
    assert board_outline_bbox(pcb) == pytest.approx((0, 0, 40, 30))
    arcs = [n for n in sexpr.load(pcb) if sexpr.tag_of(n) == "gr_arc"]
    mids = [tuple(map(float, sexpr.first(a, "mid")[1:3])) for a in arcs]
    d = 5 - 5 * math.sqrt(0.5)
    assert min(math.dist(m, (d, d)) for m in mids) < 2e-4


def test_parts_and_vias_stay_on_the_laminate(tmp_path):
    for box in _boxes(_spec(24, SHAPED)).values():
        x0, y0, x1, y1 = box
        for i in range(9):
            for j in range(9):
                at = (x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * j / 8)
                assert not _in_a_cutout(*at) and not _past_a_corner(*at)
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(4, SHAPED), pcb, place_board=True, generate_pours=True, generate_stitching=True,
           stitch_pitch_mm=1.0)
    vias = _vias(pcb)
    assert len(vias) > 200
    rim = [(0.3 * math.cos(math.tau * k / 12), 0.3 * math.sin(math.tau * k / 12))
           for k in range(12)]
    assert not [v for v in vias for dx, dy in rim
                if _in_a_cutout(v[0] + dx, v[1] + dy) or _past_a_corner(v[0] + dx, v[1] + dy)]


@needs_kicad
@pytest.mark.parametrize("board", [
    SHAPED, {"outline_polygon": ROUND, "cutouts": [{"at_mm": [20, 20], "diameter_mm": 8}]},
    {"outline_polygon": [[0, 0], [40, 0], [40, 34], [18, 34], [18, 16], [0, 16]],
     "corner_radius_mm": 3}], ids=["rounded", "round", "L"])
def test_kicad_takes_the_board_with_no_error(tmp_path, board):
    pcb = tmp_path / "b.kicad_pcb"
    res = _build(_spec(10, board), pcb, place_board=True, generate_pours=True,
                 generate_stitching=True, stitch_pitch_mm=3)
    assert res["placement"]["legal"] is True and res["outline_fit"]["ok"] is True
    assert _drc(pcb) == []


def test_kicads_dsn_carries_the_head_and_the_cutouts_to_the_router(tmp_path):
    """What the routers are handed: a keep-out per cutout, one per layer for the head."""
    python = "/usr/bin/python3"
    probe = [python, "-c", "import pcbnew"]
    if not Path(python).exists() or subprocess.run(
            probe, capture_output=True, stdin=subprocess.DEVNULL, check=False).returncode:
        pytest.skip("no pcbnew")
    pcb, dsn = tmp_path / "b.kicad_pcb", tmp_path / "b.dsn"
    _build(_spec(2, {**SHAPED, "mounting_holes": [{**HEAD, "at_mm": [6, 6]}]}), pcb,
           place_board=True)
    export = ("import pcbnew, sys; "
              "pcbnew.ExportSpecctraDSN(pcbnew.LoadBoard(sys.argv[1]), sys.argv[2])")
    subprocess.run([python, "-c", export, str(pcb), str(dsn)],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL)
    kept = re.findall(r'\(keepout "" \(polygon (\S+) 0\s+([-\d.\s]+)\)', dsn.read_text())
    assert sorted(layer for layer, _pts in kept) == ["B.Cu", "F.Cu", "signal", "signal", "signal"]
    for layer, pts in kept:
        if layer != "signal":
            v = [float(p) / 1000.0 for p in pts.split()]
            assert min(math.dist((x, -y), (6, 6))
                       for x, y in zip(v[::2], v[1::2], strict=True)) >= 3.5 - 1e-3


def test_a_part_over_a_cutout_is_off_the_board(tmp_path):
    spec = _spec(2, SHAPED, R1={"pcb_at_mm": [19, 12]}, R2={"pcb_at_mm": [30, 5]})
    pcb = tmp_path / "b.kicad_pcb"
    res = _build(spec, pcb, place_board=True)
    assert res["ok"] is False if "ok" in res else res["outline_fit"]["severity"] == "error"
    assert res["outline_fit"]["refs_pads_off_board"] == ["R1"]
    assert res["placement"]["legal"] is False
    # and off the file, where the shape is read back from the graphics
    board = read_placed_board(pcb)
    assert len(board.cutouts) == 3 and len(board.outline_polygon) > 20
    rows = check_placement(pcb, run_drc=False)["outside_outline"]
    assert [(r["ref"], r["finding"]) for r in rows] == [("R1", "pad_off_board")]


def test_a_part_that_holds_a_whole_cutout_between_its_pads_is_seen():
    """Every corner of the box is on the board and every pad too."""
    c = parse_spec(_spec(1, {"size_mm": [20, 20], "cutouts": [
        {"at_mm": [10, 10], "diameter_mm": 0.4}]}, R1={"pcb_at_mm": [10, 10]}))
    fit = check_outline_fit(c.parts, (0, 0, 20, 20), None, [c.board.cutouts[0].polygon])
    assert [r["finding"] for r in fit["parts"]] == ["courtyard_over_edge"]


def test_inserted_test_points_stay_off_the_cutouts(tmp_path):
    board = {"size_mm": [30, 20], "cutouts": [{"rect_mm": [4, 2, 26, 9]}]}
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(2, board, R1={"pcb_at_mm": [9, 11.5]}, R2={"pcb_at_mm": [21, 11.5]}), pcb)
    plan = plan_test_points(pcb, nets=["GND", "B"], side="B")
    assert len(plan["proposals"]) == 2
    for p in plan["proposals"]:
        (x, y), r = p["at_mm"], p["diameter_mm"] / 2
        assert not (4 - r < x < 26 + r and 2 - r < y < 9 + r)


def test_inserted_test_points_stay_out_from_under_the_head(tmp_path):
    board = {"size_mm": [30, 20], "mounting_holes": [
        {"at_mm": [15, 7], "diameter_mm": 3.2, "keepout_diameter_mm": 11}]}
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(2, board, R1={"pcb_at_mm": [12, 10.5]}, R2={"pcb_at_mm": [18, 10.5]}), pcb)
    plan = plan_test_points(pcb, nets=["GND", "B"], side="B")
    assert len(plan["proposals"]) == 2
    for p in plan["proposals"]:
        assert math.dist(p["at_mm"], (15, 7)) >= 5.5 + p["diameter_mm"] / 2


def test_a_panel_keeps_the_cutouts_and_says_the_corners_are_square(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(2, SHAPED), pcb, place_board=True)
    res = panelize(pcb, tmp_path / "p.kicad_pcb", {"rows": 1, "cols": 2})
    tags = _edge_tags(tmp_path / "p.kicad_pcb")
    assert tags.count("gr_circle") == 2 and tags.count("gr_arc") == 8     # 4 per rounded slot
    assert any("not a rectangle" in w for w in res["warnings"])


def test_an_outline_of_points_is_emitted_as_it_was(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    outline = [[0, 0], [30, 0], [30, 20], [15, 24], [0, 20]]
    _build(_spec(2, {"outline_polygon": outline}), pcb, place_board=True)
    assert _edge_tags(pcb) == ["gr_poly"]
    board = parse_board_spec({"outline_polygon": outline, "corner_radius_mm": 0})
    assert board.outline_edges is None and board.outline_polygon == [tuple(p) for p in outline]


# --- the geometry ---------------------------------------------------------------------

@pytest.mark.parametrize("points", [
    [(0, 0), (20, 0), (20, 20), (0, 20)], [(0, 20), (20, 20), (20, 0), (0, 0)],
    [(0, 0), (40, 0), (40, 34), (18, 34), (18, 16), (0, 16)], [(0, 0), (30, 4), (12, 25)]],
    ids=["square", "other-way-round", "L", "triangle"])
def test_a_rounded_corner_is_tangent_to_both_sides(points):
    edges = round_corners(points, 3.0, "r")
    assert sum(e.mid is not None for e in edges) == len(points)
    for a, b in zip(edges, edges[1:] + edges[:1], strict=True):
        assert a.end == b.start
        arc, line = (a, b) if a.mid else (b, a)
        # the centre is one radius from the side: tangent
        (x1, y1), (x2, y2) = line.start, line.end
        cx, cy = _centre(arc)
        off = abs((cx - x1) * (y2 - y1) - (cy - y1) * (x2 - x1)) / math.dist(line.start, line.end)
        assert off == pytest.approx(3.0, abs=1e-9)


def _centre(arc):
    (ax, ay), (bx, by), (cx, cy) = arc.start, arc.mid, arc.end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    return ((a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d,
            (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d)


def test_a_radius_that_uses_up_the_side_makes_a_stadium():
    edges = round_corners([(0, 0), (30, 0), (30, 10), (0, 10)], 5.0, "r")
    assert [e.mid is None for e in edges].count(True) == 2
    assert all(a.end == b.start for a, b in zip(edges, edges[1:] + edges[:1], strict=True))


def test_the_polygon_is_within_its_chord_error_and_has_the_shapes_box():
    polygon = parse_board_spec({"outline_polygon": ROUND}).outline_polygon
    xs, ys = [p[0] for p in polygon], [p[1] for p in polygon]
    assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx((0, 0, 40, 40))
    for k in range(720):
        at = (20 + 20 * math.cos(math.tau * k / 720), 20 + 20 * math.sin(math.tau * k / 720))
        assert distance_to_polygon(at, polygon) <= CHORD_ERROR_MM + 1e-9
    assert flatten(parse_board_spec({"outline_polygon": ROUND}).outline_edges) == polygon


@pytest.mark.parametrize(("board", "said"), [
    ({"corner_radius_mm": 3}, "needs board.size_mm"),
    ({"size_mm": [20, 5], "corner_radius_mm": 3}, "does not fit the 5 mm side"),
    ({"size_mm": [20, 5], "corner_radius_mm": -1}, "must be > 0"),
    ({"outline_polygon": ROUND, "corner_radius_mm": 1}, "has arcs of its own"),
    ({"outline_polygon": [[0, 0], {"mid": [5, 0], "end": [9, 0]}, [9, 9]]}, "on one line"),
    ({"outline_polygon": [[0, 0], {"via": [5, 0], "end": [9, 0]}, [9, 9]]}, "or an arc"),
    ({"outline_polygon": [{"mid": [5, 0], "end": [9, 0]}, [9, 9]]}, "starts with"),
    ({"outline_polygon": [[0, 0], [10, 0], {"mid": [4, 5], "end": [10, 9]}, [5, 9], [5, 4]]},
     "crosses or touches itself"),
    ({"cutouts": [{"rect_mm": [1, 1, 2, 2]}]}, "needs board.size_mm"),
    ({"size_mm": [20, 20], "cutouts": [{"rect_mm": [15, 5, 25, 9]}]}, "not inside the board"),
    ({"size_mm": [20, 20], "cutouts": [{"rect_mm": [0, 5, 4, 9]}]}, "not inside the board"),
    ({"size_mm": [20, 20], "corner_radius_mm": 8, "cutouts": [
        {"rect_mm": [0.5, 0.5, 2, 2]}]}, "not inside the board"),
    ({"size_mm": [20, 20], "cutouts": [{"rect_mm": [2, 2, 9, 9]},
                                       {"at_mm": [5, 5], "diameter_mm": 1}]}, "overlaps 'cutout1'"),
    ({"size_mm": [20, 20], "cutouts": [{"rect_mm": [2, 2, 9, 9], "diameter_mm": 1}]}, "one of"),
    ({"size_mm": [20, 20], "cutouts": [{"diameter_mm": 1}]}, "at_mm must be"),
    ({"size_mm": [20, 20], "cutouts": [{"rect_mm": [2, 2, 2, 9]}]}, "encloses no area"),
    ({"size_mm": [20, 20], "cutouts": [{"rekt_mm": [2, 2, 5, 9]}]}, "did you mean 'rect_mm'"),
    ({"size_mm": [20, 20], "corner_radius": 2}, "did you mean 'corner_radius_mm'"),
])
def test_a_shape_that_cannot_be_built_is_refused_by_name(board, said):
    with pytest.raises(ValueError, match=said):
        parse_board_spec(board)


# --- the DXF -------------------------------------------------------------------------------

def _dxf(*entities, units: int | None = 4) -> str:
    head = [] if units is None else [0, "SECTION", 2, "HEADER", 9, "$INSUNITS", 70, units,
                                     0, "ENDSEC"]
    body = [0, "SECTION", 2, "ENTITIES", *(v for e in entities for v in e), 0, "ENDSEC", 0, "EOF"]
    return "\n".join(str(v) for v in head + body) + "\n"


def _line(x1, y1, x2, y2, layer="EDGE"):
    return [0, "LINE", 8, layer, 10, x1, 20, y1, 30, 0, 11, x2, 21, y2, 31, 0]


def _circle(x, y, r, layer="EDGE"):
    return [0, "CIRCLE", 8, layer, 10, x, 20, y, 40, r]


def _read(tmp_path, text, **kw):
    path = tmp_path / "b.dxf"
    path.write_text(text)
    return dxf_board_outline(path, **kw)


#: 40 x 30 with its lower-left corner at (100, 50) and a 10 mm radius lower right.
OUTLINE = [_line(100, 50, 130, 50), [0, "ARC", 8, "EDGE", 10, 130, 20, 60, 40, 10, 50, 270, 51, 0],
           _line(140, 80, 140, 60), _line(140, 80, 100, 80), _line(100, 80, 100, 50)]


def test_a_dxf_outline_lands_on_the_board_the_right_way_up(tmp_path):
    out = _read(tmp_path, _dxf(*OUTLINE, _circle(110, 55, 2), [0, "TEXT", 8, "0", 1, "REV A"]))
    assert out["size_mm"] == [40.0, 30.0]
    assert (out["units"], out["ignored"]) == ("mm", {"TEXT": 1})
    board = parse_board_spec(out["board"])
    (hole,) = board.cutouts
    assert hole.circle == ((10.0, 25.0), 4.0)            # 5 mm over the bottom edge
    (arc,) = [e for e in board.outline_edges if e.mid]
    # the round corner is the lower right one: y = 30 is the bottom of a board
    assert {arc.start, arc.end} == {(30.0, 30.0), (40.0, 20.0)}
    assert arc.mid == pytest.approx((30 + 10 * math.sqrt(.5), 20 + 10 * math.sqrt(.5)), abs=1e-4)
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(4, out["board"]), pcb, place_board=True)
    assert board_outline_bbox(pcb) == pytest.approx((0, 0, 40, 30))


@pytest.mark.parametrize("kind", ["LWPOLYLINE", "POLYLINE"])
def test_a_bulged_polyline_is_an_arc_on_the_right_side(tmp_path, kind):
    """A D shape: the closing side bulges out to the right by its half turn."""
    pts = [(0, 0, 0), (20, 0, 1.0), (20, 10, 0), (0, 10, 0)]
    if kind == "LWPOLYLINE":
        ent = [0, kind, 8, "0", 90, 4, 70, 1]
        for x, y, b in pts:
            ent += [10, x, 20, y, 42, b]
    else:
        ent = [0, kind, 8, "0", 66, 1, 10, 0, 20, 0, 70, 1]
        for x, y, b in pts:
            ent += [0, "VERTEX", 8, "0", 10, x, 20, y, 42, b]
        ent += [0, "SEQEND"]
    out = _read(tmp_path, _dxf(ent))
    assert out["size_mm"] == [25.0, 10.0] and out["ignored"] == {}


def test_units_layers_and_a_mirrored_entity(tmp_path):
    inch = _read(tmp_path, _dxf(_circle(0, 0, 0.5), units=1))
    assert inch["size_mm"] == [25.4, 25.4]
    parse_board_spec(inch["board"])
    text = _dxf(*OUTLINE, _circle(500, 500, 9, layer="FRAME"), units=None)
    with pytest.raises(DxfOutlineError, match="does not say its unit"):
        _read(tmp_path, text)
    with pytest.raises(DxfOutlineError, match=r"side by side.*'EDGE', 'FRAME'"):
        _read(tmp_path, text, units="mm")
    out = _read(tmp_path, text, units="mm", layer="edge")
    assert out["layers"] == {"EDGE": 5, "FRAME": 1} and out["size_mm"] == [40.0, 30.0]
    # drawn from below, its x is mirrored: at -110 it is at 110
    flipped = [*_circle(-110, 55, 2), 230, -1.0]
    assert _read(tmp_path, _dxf(*OUTLINE, flipped))["board"]["cutouts"][0]["at_mm"] == [10, 25]


@pytest.mark.parametrize(("entities", "said"), [
    (OUTLINE[:-1], r"does not close at"),
    ([*OUTLINE, _line(100, 50, 90, 40)], "does not close at"),
    ([*OUTLINE[:3], _line(140, 80, 120, 95), *OUTLINE[3:]], "3 lines meet at"),
    ([*OUTLINE, [0, "SPLINE", 8, "EDGE"]], "SPLINE on layer 'EDGE'"),
    ([*OUTLINE, [0, "INSERT", 8, "EDGE", 2, "LOGO"]], "INSERT"),
    ([*OUTLINE, _circle(110, 60, 5), _circle(110, 60, 2)], "overlaps"),
    ([], "no ENTITIES"),
])
def test_a_drawing_that_is_not_one_outline_is_refused(tmp_path, entities, said):
    with pytest.raises(ValueError, match=said):
        _read(tmp_path, _dxf(*entities))


def test_a_side_drawn_twice_and_a_micron_gap_are_taken(tmp_path):
    twice = [*OUTLINE, _line(100, 50, 100, 80)]
    twice[0] = _line(100.002, 50, 130, 50.001)
    assert _read(tmp_path, _dxf(*twice))["size_mm"] == pytest.approx([40, 30], abs=0.003)


def test_a_file_that_is_no_dxf_says_so(tmp_path):
    with pytest.raises(DxfOutlineError, match="not an ASCII DXF"):
        _read(tmp_path, "AutoCAD Binary DXF\r\n\x1a")
