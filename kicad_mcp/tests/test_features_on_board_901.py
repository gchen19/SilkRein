"""#901: fiducials land inside the real outline, and a check says when anything the
build puts on a board of its own accord does not. KiCad's DRC reports neither."""
from __future__ import annotations

import copy
import math
import shutil

import pytest
from silkrein.core.authoring.board_spec import get_fab_profile, parse_board_spec
from silkrein.fab.authoring.panelize import panelize
from silkrein.fab.fab_completeness import check_fab_package
from silkrein.layout.authoring.pcb import feature_outline as fo
from silkrein.layout.authoring.pcb import fiducial_search
from silkrein.layout.authoring.pcb.board_shape import on_laminate
from silkrein.layout.authoring.pcb.dft import insert_test_points
from silkrein.layout.authoring.pcb_writer import build_pcb
from silkrein.server import design_review as dr

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

L = [[0, 0], [40, 0], [40, 14], [18, 14], [18, 30], [0, 30]]
SLANT = [[0, 0], [40, 0], [22, 30], [0, 30]]
CIRCLE = [[0, 20], {"mid": [20, 0], "end": [40, 20]}, {"mid": [20, 40], "end": [0, 20]}]
PLUS = [[12, 0], [28, 0], [28, 12], [40, 12], [40, 28], [28, 28], [28, 40], [12, 40],
        [12, 28], [0, 28], [0, 12], [12, 12]]
EDGE = get_fab_profile("jlcpcb_2layer").fiducial_edge_clearance_mm


def _spec(board: dict, at=((16, 8), (16, 11))) -> dict:
    return {"parts": [{"ref": f"R{i}", "value": "10k", "footprint": "0603",
                       "pcb_at_mm": list(p)} for i, p in enumerate(at, 1)],
            "nets": [{"name": "GND", "nodes": [["R1", "1"]]},
                     {"name": "A", "nodes": [["R1", "2"], ["R2", "1"]]},
                     {"name": "B", "nodes": [["R2", "2"]]}],
            "board": {"fab_profile": "jlcpcb_2layer", **board}}


def _globals(result: dict) -> list[tuple[float, float]]:
    return [tuple(s["at_mm"]) for s in result["fiducials"]["sites"] if s["kind"] == "global"]


SHAPES = {
    "L": ({"outline_polygon": L}, 30),
    "slant": ({"outline_polygon": SLANT}, 30),
    "rounded_L": ({"outline_polygon": L, "corner_radius_mm": 2}, 30),
    "rounded_rect": ({"size_mm": [40, 30], "corner_radius_mm": 5}, 30),
    "circle": ({"outline_polygon": CIRCLE}, 25),
    "plus": ({"outline_polygon": PLUS}, 25),
    "L_with_cutout_in_a_corner": (
        {"outline_polygon": L, "cutouts": [{"at_mm": [5, 24], "diameter_mm": 4}]}, 30),
    "rect_with_cutout_in_a_corner": (
        {"size_mm": [40, 30], "cutouts": [{"rect_mm": [30, 20, 38, 28]}]}, 30),
}


@pytest.mark.parametrize("name", SHAPES)
def test_three_far_apart_and_inside_the_outline(name, tmp_path):
    raw, reach = SHAPES[name]
    r = build_pcb(_spec(raw), tmp_path / "b.kicad_pcb", fiducials=True)
    pts = _globals(r)
    assert len(pts) == 3
    board = parse_board_spec(raw)
    box = [(0, 0), (40, 0), (40, 30), (0, 30)]
    cutouts = [c.polygon for c in board.cutouts]
    for p in pts:
        # 0.011: an arc is a polygon here, its sides up to 0.01 mm inside it
        assert on_laminate(p, board.outline_polygon or box, [], EDGE - 0.011), p
        assert on_laminate(p, None, cutouts, 1.5 - 0.011), p
    assert r["fiducials"]["pattern"]["shape"] == "scalene"
    assert r["fiducials"]["pattern"]["height_ratio"] > 0.3
    assert max(math.dist(p, q) for p in pts for q in pts) > reach
    assert r["features_on_board"] == {
        "ok": True, "checked": True, "counts": {"fiducial": 3}, "off_board": []}
    assert "warnings" not in r


def test_the_l_uses_its_three_outer_corners(tmp_path):
    r = build_pcb(_spec({"outline_polygon": L}), tmp_path / "b.kicad_pcb", fiducials=True)
    assert sorted(_globals(r)) == [(EDGE, EDGE), (EDGE, 30 - EDGE), (40 - EDGE, EDGE)]


def test_a_part_in_a_corner_moves_the_dot_and_not_off_the_board(tmp_path):
    spec = _spec({"outline_polygon": L}, at=((4, 26), (13, 9)))
    r = build_pcb(spec, tmp_path / "b.kicad_pcb", fiducials=True)
    assert len(_globals(r)) == 3 and r["features_on_board"]["ok"]
    assert all(math.dist(p, (4, 26)) > 1.5 for p in _globals(r))


@pytest.mark.parametrize(("polygon", "count"), [
    ([[0, 0], [60, 0], [58, 8], [0, 8]], 2),        # room for a line only
    ([[0, 0], [60, 0], [58, 7], [0, 7]], 0),        # narrower than twice the distance
    ([[0, 0], [8, 0], [8, 8], [7, 9], [0, 9]], 1),
])
def test_no_room_for_three_places_fewer_and_says_so(polygon, count, tmp_path):
    r = build_pcb(_spec({"outline_polygon": polygon}, at=((1.5, 1.5), (1.5, 3))),
                  tmp_path / "b.kicad_pcb", fiducials=True)
    assert len(_globals(r)) == r["fiducials"]["auto_global"] == count
    said = [w for w in r["warnings"] if "no room for more" in w]
    assert len(said) == 1 and said[0].startswith(f"{count or 'no'} global fiducial")
    assert r.get("features_on_board", {"ok": True})["ok"]


def test_a_local_fiducial_is_not_put_in_the_notch(tmp_path):
    outline = [[0, 0], [60, 0], [60, 30], [35, 30], [35, 27], [25, 27], [25, 60], [0, 60]]
    spec = {"parts": [{"ref": "U1", "value": "MCU", "footprint": "QFN-32",
                       "pcb_at_mm": [30, 22]}],
            "nets": [{"name": "V", "nodes": [["U1", "1"]]}],
            "board": {"outline_polygon": outline}}
    for fill in ([], [[24, 17], [36, 17]]):          # with its upper corners taken too
        spec["board"]["mounting_holes"] = [{"at_mm": p, "diameter_mm": 3} for p in fill]
        r = build_pcb(copy.deepcopy(spec), tmp_path / "b.kicad_pcb", fiducials=True)
        for s in r["fiducials"]["sites"]:
            assert on_laminate(tuple(s["at_mm"]), outline, [], 1.0), s
        assert r["features_on_board"]["ok"]


@pytest.mark.parametrize("board", [
    {"size_mm": [40, 30]}, {"outline_polygon": [[0, 0], [40, 0], [40, 30], [0, 30]]}, {}])
def test_a_rectangle_is_not_searched(board, tmp_path, monkeypatch):
    """It keeps its three corners, so its file does not change."""
    monkeypatch.setattr(fiducial_search, "_search", None)
    r = build_pcb(_spec(board, at=((9, 9), (30, 20))), tmp_path / "b.kicad_pcb", fiducials=True)
    dots = _globals(r)
    assert len(dots) == 3 and r["features_on_board"]["ok"]
    if board:
        assert dots == [(EDGE, EDGE), (40 - EDGE, EDGE), (40 - EDGE, 30 - EDGE)]


# --- the check ------------------------------------------------------------------------

PINNED_OFF = {"outline_polygon": L,
              "fiducials": [{"at_mm": [4, 4]}, {"at_mm": [36, 4]}, {"at_mm": [36, 26]},
                            {"at_mm": [39.5, 10]}],
              "mounting_holes": [{"at_mm": [14, 24], "diameter_mm": 3},
                                 {"at_mm": [30, 22], "diameter_mm": 3}]}


def _rows(report: dict) -> list[tuple[str, str, str]]:
    return [(r["ref"], r["kind"], r["finding"]) for r in report["off_board"]]


def test_the_build_reports_what_is_off_the_board(tmp_path):
    r = build_pcb(_spec(PINNED_OFF), tmp_path / "b.kicad_pcb")
    report = r["features_on_board"]
    assert report["ok"] is False
    assert report["counts"] == {"mounting_hole": 2, "fiducial": 4}
    assert sorted(_rows(report)) == [("FID3", "fiducial", "off_board"),
                                     ("FID4", "fiducial", "over_edge"),
                                     ("MH2", "mounting_hole", "off_board")]
    said = [w for w in r["warnings"] if "not wholly on the board" in w]
    assert len(said) == 1 and all(ref in said[0] for ref in ("FID3", "FID4", "MH2"))


def test_a_hole_in_a_cutout_is_off_the_board(tmp_path):
    r = build_pcb(_spec({"size_mm": [40, 30], "cutouts": [{"at_mm": [25, 20], "diameter_mm": 8}],
                         "mounting_holes": [{"at_mm": [25, 20], "diameter_mm": 3}]}),
                  tmp_path / "b.kicad_pcb")
    assert _rows(r["features_on_board"]) == [("MH1", "mounting_hole", "off_board")]


def test_a_board_without_such_features_has_no_report(tmp_path):
    assert "features_on_board" not in build_pcb(_spec({"outline_polygon": L}),
                                                tmp_path / "b.kicad_pcb")


def test_no_readable_outline_is_not_a_pass(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    r = build_pcb(_spec({"size_mm": [40, 30]}), pcb, fiducials=True)
    assert r["features_on_board"]["ok"]
    pcb.write_text(pcb.read_text().replace('"Edge.Cuts"', '"Dwgs.User"'))
    report = fo.features_on_board(pcb)
    assert (report["ok"], report["checked"], report["counts"]) == (False, False, {"fiducial": 3})
    assert fo.feature_warnings(report)
    pcb.write_text("(kicad_pcb (this is not")
    report = fo.features_on_board(pcb)
    assert (report["ok"], report["checked"]) == (False, False)
    assert fo.feature_warnings(report)


def test_a_turned_footprint_is_read_where_its_pads_are(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    head = ('(kicad_pcb (gr_rect (start 0 0) (end 40 30) (layer "Edge.Cuts"))'
            '(footprint "MountingHole:MountingHole_3.2mm" (at 5 15 {rot})'
            ' (property "Reference" "H1") (pad "" np_thru_hole circle (at 0 12)'
            ' (size 3 3) (drill 3))))')
    pcb.write_text(head.format(rot=0))               # at (5, 27)
    assert fo.features_on_board(pcb)["ok"]
    pcb.write_text(head.format(rot=90))              # KiCad: at (17, 15)
    assert fo.features_on_board(pcb)["ok"]
    pcb.write_text(head.format(rot=-90))             # at (-7, 15)
    assert _rows(fo.features_on_board(pcb)) == [("H1", "mounting_hole", "off_board")]
    pcb.write_text(head.format(rot=-90).replace("MountingHole_3.2mm", "DSUB-9_MountingHoles"))
    assert fo.features_on_board(pcb)["counts"] == {}      # a connector


@pytest.mark.parametrize("how", ["mouse_bites", "v_score", "tab_route"])
def test_a_panel_is_checked_and_its_marks_are_on_it(how, tmp_path):
    src, out = tmp_path / "b.kicad_pcb", tmp_path / "p.kicad_pcb"
    build_pcb(_spec({"outline_polygon": L}), src, fiducials=True)
    r = panelize(src, out, {"rows": 1, "cols": 2, "break_method": how,
                            **({"gap_mm": 0} if how == "v_score" else {})})
    report = r["features_on_board"]
    assert report["ok"], report
    assert report["counts"]["fiducial"] == 2 * 3 + len(r["fiducials"])
    assert report["counts"]["mounting_hole"] == len(r["tooling_holes"])
    assert ("mouse_bite" in report["counts"]) == (how == "mouse_bites")
    x, y = r["tooling_holes"][0]["at_mm"]
    text = out.read_text()
    assert text.count(f"(at {x:.4f} {y:.4f})") == 1
    out.write_text(text.replace(f"(at {x:.4f} {y:.4f})", f"(at {-x:.4f} {y:.4f})"))
    assert _rows(fo.features_on_board(out)) == [("TH1", "mounting_hole", "off_board")]


def test_inserted_test_points_are_checked(tmp_path):
    src = tmp_path / "b.kicad_pcb"
    build_pcb(_spec({"outline_polygon": L}), src)
    r = insert_test_points(src, tmp_path / "t.kicad_pcb", nets=["A", "GND"])
    assert r["inserted"] == 2
    assert r["features_on_board"] == {
        "ok": True, "checked": True, "counts": {"test_point": 2}, "off_board": []}


def test_build_project_carries_the_report(tmp_path):
    from silkrein.authoring.authoring import build_project
    r = build_project(_spec(PINNED_OFF), tmp_path, project_name="b", schematic=False)
    assert not r["features_on_board"]["ok"]
    assert any("not wholly on the board" in w for w in r["warnings"])


@needs_kicad
def test_an_export_warns(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from silkrein.core.cli import KiCadCli
    from silkrein.fab import manufacturing as mf
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(_spec(PINNED_OFF), pcb)
    monkeypatch.setattr(mf, "_record", lambda *_a: None)
    pkg = SimpleNamespace(warnings=[], errors=[], drc=None)
    mf._export_drc_record(pkg, KiCadCli(), pcb, None, tmp_path, strict=False)
    assert any("not wholly on the board" in w and "MH2" in w for w in pkg.warnings)


@needs_kicad
def test_drc_is_silent_and_the_fab_package_check_is_not(tmp_path):
    """The reason the check exists: KiCad has no error for the dot at (36, 26)."""
    from silkrein.core.cli import KiCadCli
    pcb, cli = tmp_path / "b.kicad_pcb", KiCadCli()
    off = {"outline_polygon": L, "fiducials": [{"at_mm": p} for p in ([4, 4], [36, 4], [36, 26])]}
    build_pcb(_spec(off), pcb)
    assert cli.drc(pcb).report["violations"] == []
    fab = tmp_path / "fab"
    assert cli.export_gerbers(pcb, fab / "gerbers").ok
    assert cli.export_drill(pcb, fab / "drill").ok
    check = {c["name"]: c for c in check_fab_package(pcb, fab)["checks"]}["features_on_board"]
    assert not check["ok"] and _rows(check) == [("FID3", "fiducial", "off_board")]
    row = dr._fab_package(dr.Review(sch=None, pcb=pcb, fab_dir=fab))
    assert row["status"] == "findings"
    assert any(w == {"check": "features_on_board", "refs": ["FID3"], "count": 1}
               for w in row["worst"]), row
