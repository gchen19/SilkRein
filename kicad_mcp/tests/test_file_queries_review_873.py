"""Review findings on the file-based query surface (#873) — one test each."""
from __future__ import annotations

import shutil
from pathlib import Path

from silkrein.core import cli, queries

BOARD = (Path(__file__).resolve().parent
         / "datasets/hand_authored_references/ams1117/good_placement.kicad_pcb")


def _write_pcb(path: Path, body: str = "") -> Path:
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "test")\n'
        '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        '  (net 0 "") (net 1 "SIG")\n'
        + body + ')\n', encoding="utf-8")
    return path


def test_failed_drc_is_not_a_clean_zero(tmp_path, monkeypatch):
    """A kicad-cli run with no report gives checked=False, not 0 violations."""
    pcb = tmp_path / "p.kicad_pcb"
    shutil.copy2(BOARD, pcb)
    shutil.copy2(BOARD.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_pro"))
    monkeypatch.setattr(cli.KiCadCli, "drc", lambda self, *a, **kw: cli.CliResult(
        returncode=1, stdout="", stderr="kicad-cli gave no report", report=None))
    got = queries.board_summary(run_drc=True, pcb_path=str(pcb))
    drc = got["drc_summary"]
    assert got["ok"] is True and drc["checked"] is False
    assert drc["violation_count"] is None and drc["unconnected_net_count"] is None
    assert "no report" in drc["reason"]


def test_describe_region_returns_vias(tmp_path):
    """A single-point via must be found by point_rect_distance, not stroke_touches_rect."""
    pcb = _write_pcb(tmp_path / "v.kicad_pcb",
                     '\t(via (at 5 5) (size 0.6) (drill 0.3) '
                     '(layers "F.Cu" "B.Cu") (net 1) (uuid "v1"))\n')
    got = queries.describe_region(4, 4, 2, 2, pcb_path=str(pcb))
    assert got["ok"] is True and got["counts"]["vias"] == 1
    assert got["vias"][0]["relation"] == "inside"
    away = queries.describe_region(20, 20, 2, 2, pcb_path=str(pcb))
    assert away["counts"]["vias"] == 0


def test_board_summary_survives_drc_failure(tmp_path, monkeypatch):
    """No .kicad_pro or no kicad-cli loses the DRC verdict, not the summary."""
    bare = tmp_path / "bare.kicad_pcb"
    shutil.copy2(BOARD, bare)
    got = queries.board_summary(run_drc=True, pcb_path=str(bare))
    assert got["ok"] is True and got["counts"]["footprints"] == 3
    assert got["drc_summary"]["checked"] is False
    assert got["drc_summary"]["reason"]

    monkeypatch.setattr(cli, "KiCadCli", lambda *a, **kw: (_ for _ in ()).throw(
        cli.KiCadCliNotFoundError("kicad-cli not found")))
    got = queries.board_summary(run_drc=True, pcb_path=str(BOARD))
    assert got["ok"] is True and got["counts"]["footprints"] == 3
    assert got["drc_summary"]["checked"] is False
    assert "not found" in got["drc_summary"]["reason"]


def test_bad_files_are_refused_not_raising(tmp_path):
    empty = _write_pcb(tmp_path / "empty.kicad_pcb", "")
    empty.write_text("", encoding="utf-8")
    truncated = tmp_path / "trunc.kicad_pcb"
    truncated.write_text("(kicad_pcb (version 20241229)", encoding="utf-8")
    sch = tmp_path / "wrong.kicad_sch"
    sch.write_text('(kicad_sch (version 20241229) (lib_symbols))\n', encoding="utf-8")
    for bad in (empty, truncated, sch):
        for call in (
            lambda bad=bad: queries.find_footprints(pcb_path=str(bad)),
            lambda bad=bad: queries.describe_net("SIG", pcb_path=str(bad)),
            lambda bad=bad: queries.describe_region(0, 0, 10, 10, pcb_path=str(bad)),
            lambda bad=bad: queries.board_summary(run_drc=False, pcb_path=str(bad)),
        ):
            res = call()
            assert res["ok"] is False and res["source"] == "file" and res.get("reason")


def test_arc_inside_zone_outline_is_not_a_track(tmp_path):
    """find_all is recursive: an (arc …) in a zone's polygon is not a track."""
    pcb = _write_pcb(tmp_path / "z.kicad_pcb",
                     '\t(zone (net 1) (net_name "SIG") (layer "F.Cu") '
                     '(polygon (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10) '
                     '(arc (start 0 0) (mid 0 5) (end 0 10) (width 0.2) '
                     '(layer "F.Cu") (net 1)))))\n')
    got = queries.describe_net("SIG", pcb_path=str(pcb))
    assert got["ok"] is True
    assert got["counts"]["tracks"] == 0 and got["counts"]["arcs"] == 0


def test_unknown_on_net_is_refused(tmp_path):
    got = queries.find_footprints(on_net="NO_SUCH_NET", pcb_path=str(BOARD))
    assert got["ok"] is False and "not found" in got["reason"]


def test_board_summary_shapes_match_live_mode():
    got = queries.board_summary(run_drc=False, pcb_path=str(BOARD))
    assert isinstance(got["copper_layers"], list)
    assert all("name" in c and "id" not in c for c in got["copper_layers"])
    assert isinstance(got["stackup"], list)
    assert all("type_name" in row for row in got["stackup"])
    assert {"x_mm", "y_mm", "w_mm", "h_mm"} <= set(got["outline_mm"])


def test_stackup_thickness_matches_live_nm_key_and_material_name(tmp_path):
    """File mode reports thickness_nm and material_name, like live mode."""
    pcb = _write_pcb(
        tmp_path / "su.kicad_pcb",
        '  (setup (stackup\n'
        '    (layer "F.Cu" (type "copper") (thickness 0.035))\n'
        '    (layer "dielectric 1" (type "core") (thickness 1.53) '
        '(material "FR4") (epsilon_r 4.5))\n'
        '    (layer "B.Cu" (type "copper") (thickness 0.035))))\n')
    rows = queries.board_summary(run_drc=False, pcb_path=str(pcb))["stackup"]
    assert [r["thickness_nm"] for r in rows] == [35000, 1530000, 35000]
    assert rows[1]["material_name"] == "FR4" and rows[1]["epsilon_r"] == 4.5
    assert all("thickness" not in r and "material" not in r for r in rows)


def test_live_stackup_summary_uses_the_same_thickness_nm_key():
    """Live mode's own key agrees with its docstring and with file mode."""
    class L:
        type = 2
        layer = None
        thickness = 1530000
        material_name = "FR4"
        user_name = ""
    class Board:
        def get_enabled_layers(self):
            return []
        def get_stackup(self):
            return type("S", (), {"layers": [L()]})()
    rows = queries._stackup_summary(Board())
    assert rows == [{"type": 2, "type_name": "dielectric",
                     "thickness_nm": 1530000, "material_name": "FR4"}]


def test_drc_refilled_is_true_on_a_real_run():
    got = queries.board_summary(run_drc=True, pcb_path=str(BOARD))
    assert got["drc_summary"]["checked"] is True
    assert got["drc_summary"]["refilled"] is True


def test_circular_outline_gets_both_sides(tmp_path):
    pcb = _write_pcb(tmp_path / "c.kicad_pcb",
                     '\t(gr_circle (center 10 10) (end 20 10) '
                     '(stroke (width 0.05)) (layer "Edge.Cuts"))\n')
    got = queries.board_summary(run_drc=False, pcb_path=str(pcb))
    box = got["outline_mm"]
    assert box["x_mm"] == 0 and box["y_mm"] == 0
    assert box["w_mm"] == 20 and box["h_mm"] == 20


def test_footprint_bbox_accounts_for_pad_rotation(tmp_path):
    pcb = _write_pcb(tmp_path / "r.kicad_pcb",
                     '\t(footprint "t:R" (layer "F.Cu") (at 10 10 90) '
                     '(property "Reference" "R1" (at 0 -2 0) (layer "F.SilkS")) '
                     '(pad "1" smd rect (at 0 0) (size 4 1) '
                     '(layers "F.Cu") (net 1 "SIG")))\n')
    got = queries.find_footprints(pcb_path=str(pcb))
    assert got["ok"] and got["count"] == 1
    bb = got["footprints"][0]["bbox_mm"]
    assert bb["w"] == 1 and bb["h"] == 4
