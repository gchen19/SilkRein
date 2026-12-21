"""Panelization (issue SR-759) — panel spec, rails, mouse-bites/v-score, emission.

Structured around the issue's three acceptance bullets:

1. **A 2x2 panel of a toy board round-trips.** ``test_2x2_*`` build a toy board,
   panelize it, run the REAL ``kicad-cli pcb drc`` on the panel (it must add no
   violation type the single board doesn't already have), export the panel's
   gerbers and check ``inspect_gerbers`` sees four board images plus the rail
   features, and run ``export_fab_package(panel=…)`` so the panel set lands in
   the same SHA-256 manifest.
2. **A rail width below the fab profile minimum is refused at panel-spec
   parse.** ``test_refuse_*`` — every per-fab minimum raises out of
   ``parse_panel_spec``, and ``panelize`` writes NOTHING when it does.
3. **Break-tab placement that would overhang an SMD pad near a board edge is
   flagged.** ``test_tab_*`` — a tab first slides along the edge to a clear
   position; what cannot be cleared comes back in ``tab_pad_conflicts``.

Plus the default-off canary: panelizing must not touch the source board, and a
fab package with no ``panel=`` must contain no panel artifacts at all.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.panelize import (
    PanelSpec,
    panelize,
    parse_panel_spec,
    plan_panel,
    read_source_board,
    trace_substrate,
)
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.cli import KiCadCli
from kicad_mcp.gerber_inspect import inspect_gerbers
from kicad_mcp.manufacturing import export_fab_package


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


JLC = "jlcpcb_2layer"

# A 20 x 20 mm toy: two 0603s, both well clear of every board edge, so the
# baseline panel has nothing for the tab audit to complain about.
TOY = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [5, 5]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [5, 10]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"]]},
    ],
    "board": {"layers": 2, "size_mm": [20, 20], "origin_mm": [0, 0],
              "fab_profile": JLC},
}

PANEL_2X2 = {"rows": 2, "cols": 2, "rail_mm": 5.0, "fab_profile": JLC}


def _toy_pcb(tmp_path: Path, spec: dict | None = None,
             name: str = "toy") -> Path:
    out = tmp_path / f"{name}.kicad_pcb"
    build_pcb(spec or TOY, out, center_on_page=False)
    return out


def _violation_types(cli: KiCadCli, pcb: Path, *,
                     rules_from: Path | None = None) -> set[str]:
    # SR-1202: a panel is written to a NEW stem, so it has no project of its own.
    # Grading it against KiCad's built-ins while the source board is graded
    # against its own rules would make the ``panel <= single`` comparison
    # meaningless — both sides must be measured under the SAME rules.
    res = cli.drc(pcb, schematic_parity=False, rules_from=rules_from or pcb)
    assert res.report is not None, f"no DRC report for {pcb}"
    return {v["type"] for v in res.report["violations"]}


# --- acceptance 2: per-fab minimums refuse AT PARSE --------------------------


def test_rail_below_fab_minimum_refused_at_parse():
    """JLCPCB wants a 5 mm rail; 3 mm must not get past the spec parse."""
    with pytest.raises(ValueError) as exc:
        parse_panel_spec({"rows": 2, "cols": 2, "rail_mm": 3.0,
                          "fab_profile": JLC})
    msg = str(exc.value)
    assert "rail_mm" in msg and "3.0" in msg and "5.0" in msg, msg
    assert JLC in msg, "the message must name the profile that refused it"


def test_same_rail_is_legal_on_a_looser_profile():
    """The refusal is the FAB's, not a global constant — generic allows 3 mm."""
    spec = parse_panel_spec({"rows": 2, "cols": 2, "rail_mm": 3.0,
                             "fab_profile": "generic_2layer"})
    assert spec.rail_mm == 3.0


def test_rail_defaults_to_the_profile_minimum():
    assert parse_panel_spec({"rows": 2, "cols": 2, "fab_profile": JLC}).rail_mm == 5.0
    assert parse_panel_spec(
        {"rows": 2, "cols": 2, "fab_profile": "generic_2layer"}).rail_mm == 3.0


def test_panelize_writes_nothing_when_the_spec_is_refused(tmp_path: Path):
    """Refused at parse means refused BEFORE emission — no half-written panel."""
    src = _toy_pcb(tmp_path)
    out = tmp_path / "panel.kicad_pcb"
    with pytest.raises(ValueError):
        panelize(src, out, {"rows": 2, "cols": 2, "rail_mm": 1.0,
                            "fab_profile": JLC})
    assert not out.exists(), "a refused panel must not leave a file behind"


def test_refuse_street_narrower_than_the_router_bit():
    with pytest.raises(ValueError, match="minimum routed street"):
        parse_panel_spec({"rows": 1, "cols": 2, "gap_mm": 0.5,
                          "fab_profile": JLC})


def test_refuse_tab_shorter_than_the_fab_minimum():
    with pytest.raises(ValueError, match="minimum break tab"):
        parse_panel_spec({"rows": 1, "cols": 2, "tab_width_mm": 1.0,
                          "fab_profile": JLC})


def test_refuse_tooling_hole_that_does_not_fit_the_rail():
    with pytest.raises(ValueError, match="does not fit"):
        parse_panel_spec({"rows": 1, "cols": 2, "rail_mm": 5.0,
                          "tooling_hole_mm": 4.5, "fab_profile": JLC})


def test_refuse_tooling_hole_below_the_drill_minimum():
    with pytest.raises(ValueError, match="minimum hole"):
        parse_panel_spec({"rows": 1, "cols": 2, "rail_mm": 10.0,
                          "tooling_hole_mm": 0.1, "fab_profile": JLC})


def test_refuse_vscore_outside_the_thickness_window():
    """V-cut is a blade: JLC scores 0.6-3.0 mm, nothing else."""
    panel = {"rows": 1, "cols": 2, "break_method": "v_score",
             "gap_mm": 0, "fab_profile": JLC}
    with pytest.raises(ValueError, match="thickness"):
        parse_panel_spec(panel, board_thickness_mm=0.4)
    with pytest.raises(ValueError, match="thickness"):
        parse_panel_spec(panel, board_thickness_mm=3.5)
    assert parse_panel_spec(panel, board_thickness_mm=1.6).gap_mm == 0.0


def test_refuse_vscore_with_a_routed_gap():
    with pytest.raises(ValueError, match="gap_mm must be 0"):
        parse_panel_spec({"rows": 1, "cols": 2, "break_method": "v_score",
                          "gap_mm": 2.0, "fab_profile": JLC})


def test_refuse_mouse_bite_pitch_below_the_hole():
    with pytest.raises(ValueError, match="slot, not a row of holes"):
        parse_panel_spec({"rows": 1, "cols": 2, "mouse_bite_hole_mm": 0.8,
                          "mouse_bite_pitch_mm": 0.6, "fab_profile": JLC})


@pytest.mark.parametrize("bad", [
    {"break_method": "snap"},
    {"rail_sides": "diagonal"},
    {"rows": 0},
    {"cols": -1},
    {"rail_mm": -1.0},
])
def test_refuse_structurally_invalid_panels(bad: dict):
    with pytest.raises(ValueError):
        parse_panel_spec({"rows": 1, "cols": 2, "fab_profile": JLC, **bad})


def test_vscore_thickness_is_read_off_the_board(tmp_path: Path):
    """The V-score gate fires from the BOARD's own thickness, unprompted."""
    thick = {**TOY, "board": {**TOY["board"], "target_thickness_mm": 3.2}}
    src = _toy_pcb(tmp_path, thick, name="thick")
    assert read_source_board(src).thickness_mm == pytest.approx(3.2, abs=1e-3)
    with pytest.raises(ValueError, match="thickness"):
        panelize(src, tmp_path / "p.kicad_pcb",
                 {"rows": 1, "cols": 2, "break_method": "v_score",
                  "gap_mm": 0, "fab_profile": JLC})


# --- acceptance 1: the 2x2 round trip ---------------------------------------


@pytest.fixture(scope="module")
def panel_2x2(tmp_path_factory) -> tuple[Path, Path, dict]:
    """``(source_pcb, panel_pcb, panelize_result)`` for the 2x2 toy panel."""
    d = tmp_path_factory.mktemp("panel2x2")
    src = d / "toy.kicad_pcb"
    build_pcb(TOY, src, center_on_page=False)
    out = d / "toy-panel.kicad_pcb"
    return src, out, panelize(src, out, PANEL_2X2)


def test_2x2_panel_geometry(panel_2x2):
    """20 x 20 board, 2 mm streets, 5 mm top/bottom rails ⇒ 42 x 56 mm."""
    _src, out, r = panel_2x2
    assert out.is_file()
    assert r["board_count"] == 4
    assert r["board_size_mm"] == [20.0, 20.0]
    assert r["panel_size_mm"] == [42.0, 56.0]
    assert r["board_origins_mm"] == [[0.0, 7.0], [22.0, 7.0],
                                     [0.0, 29.0], [22.0, 29.0]]
    assert r["rails_mm"] == {"left": 0.0, "top": 5.0, "right": 0.0, "bottom": 5.0}
    # 3 horizontal streets x 2 columns x 2 tabs + 2 vertical streets x 2 tabs.
    assert r["street_count"] == 5
    assert r["tab_count"] == 16, r["tabs"]
    assert len(r["tabs"]) == r["tab_count"]
    assert r["mouse_bite_holes"] == 64
    assert len(r["tooling_holes"]) == 4
    assert len(r["fiducials"]) == 3
    assert r["tab_pad_conflicts"] == []
    assert r["warnings"] == []


def test_2x2_panel_substrate_is_one_connected_piece(panel_2x2):
    """Every board is held by tabs — nothing falls out of the panel."""
    src, _out, _r = panel_2x2
    layout, _clashes = plan_panel(parse_panel_spec(PANEL_2X2),
                                  read_source_board(src))
    loops, components = trace_substrate(layout)
    assert components == 1, "the panel substrate is not connected"
    assert len(loops) == 12
    assert all(len(loop) >= 4 for loop in loops)


def test_2x2_panel_copies_are_distinctly_identified(panel_2x2):
    """Distinct refdes AND distinct UUIDs — a panel of clones is not a board."""
    _src, out, r = panel_2x2
    assert r["refdes_map"] == {"R1": ["R1_1", "R1_2", "R1_3", "R1_4"],
                               "R2": ["R2_1", "R2_2", "R2_3", "R2_4"]}
    text = out.read_text()
    for ref in ("R1_1", "R1_2", "R1_3", "R1_4", "R2_4"):
        assert f'"{ref}"' in text
    from kicad_mcp import sexpr
    tree = sexpr.load(out)
    uuids = [u[1] for u in sexpr.find_all(tree, "uuid")]
    assert len(uuids) == len(set(uuids)), "duplicate UUIDs in the panel"
    assert len(uuids) > 40


def test_2x2_panel_nets_are_per_copy(panel_2x2):
    """4 copies x 3 nets + net 0. Shared nets would ratsnest copy to copy."""
    _src, out, r = panel_2x2
    assert r["net_count"] == 13
    text = out.read_text()
    for k in range(1, 5):
        for name in ("VIN", "MID", "GND"):
            assert f'"{name}_{k}"' in text, f"{name}_{k} missing"


def test_2x2_panel_drc_is_clean(cli: KiCadCli, panel_2x2, tmp_path: Path):
    """The REAL gate: kicad-cli DRC on the panel adds no violation type.

    ``lib_footprint_issues`` is the minimal emitter's known cosmetic warning
    (one per footprint, suppressed by project rule_severities in the full
    build_project path) and is present on the single board too. Anything else —
    ``invalid_outline``, ``copper_edge_clearance``, ``hole_clearance``,
    ``holes_co_located`` — would be a panelization defect.
    """
    src, out, _r = panel_2x2
    single = _violation_types(cli, src)
    panel = _violation_types(cli, out, rules_from=src)
    assert panel <= single, f"panelization introduced {sorted(panel - single)}"
    assert panel <= {"lib_footprint_issues"}, sorted(panel)


def test_2x2_panel_gerbers_show_four_board_images(cli: KiCadCli, panel_2x2,
                                                  tmp_path: Path):
    """inspect_gerbers: 4x the board's copper flashes, plus rails + drills."""
    pytest.importorskip("gerbonara", reason="needs the 'gerber' extra")
    src, out, r = panel_2x2

    def _export(pcb: Path, label: str) -> dict:
        d = tmp_path / label
        d.mkdir()
        assert cli.export_gerbers(pcb, d).ok
        assert cli.export_drill(pcb, d).ok
        return inspect_gerbers(d).to_dict()

    single = _export(src, "single")
    panel = _export(out, "panel")
    assert not single["degraded"] and not panel["degraded"]

    def _layer(res: dict, name: str) -> dict:
        return next(x for x in res["layers"] if x["name"] == name)

    def _pad_flashes(res: dict) -> int:
        """Board-pad flashes on F.Cu — the fiducials use a different aperture."""
        return sum(a["count"] for a in _layer(res, "F.Cu")["apertures"]
                   if a["shape"] != "circle")

    assert _pad_flashes(single) == 4, "toy board should flash 4 pads"
    assert _pad_flashes(panel) == 16, "the panel must carry 4 board images"
    # The rails add three fiducial flashes that no single board has.
    circles = [a for a in _layer(panel, "F.Cu")["apertures"]
               if a["shape"] == "circle"]
    assert sum(a["count"] for a in circles) == 3, circles
    # Outline: the panel extent, not the board's (stroke width included).
    assert panel["board_outline"]["size_mm"] == [42.1, 56.1]
    assert single["board_outline"]["size_mm"] == [20.1, 20.1]
    # Drills: 64 mouse bites + 4 tooling holes; the toy board has none.
    assert single["drill_summary"]["total_hits"] == 0
    assert panel["drill_summary"]["by_size"] == {"0.5mm": 64, "3.175mm": 4}
    assert panel["drill_summary"]["total_hits"] == r["mouse_bite_holes"] + 4


def test_2x2_panel_is_deterministic(panel_2x2, tmp_path: Path):
    src, out, _r = panel_2x2
    again = tmp_path / "again.kicad_pcb"
    panelize(src, again, PANEL_2X2)
    assert again.read_bytes() == out.read_bytes()


# --- acceptance 1 (cont.): the fab package grows a panel mode ----------------


@pytest.fixture(scope="module")
def panel_bundle(tmp_path_factory):
    proj = tmp_path_factory.mktemp("panel_proj")
    build_project(TOY, proj, project_name="toypanel")
    out = tmp_path_factory.mktemp("panel_fab")
    return export_fab_package(proj / "toypanel.kicad_pro", out,
                              name="toypanel", include_3d=False,
                              panel={**PANEL_2X2})


def test_fab_package_panel_files_are_in_the_manifest(panel_bundle):
    """The panel set lands next to the single-board set, hashed the same way."""
    pkg = panel_bundle
    assert pkg.panel is not None
    assert pkg.panel["board_count"] == 4
    cats = {f.category for f in pkg.files}
    assert {"gerbers", "drill", "panel", "panel_gerbers", "panel_drill"} <= cats

    manifest = json.loads(Path(pkg.manifest_path).read_text())
    assert manifest["panel"]["panel_size_mm"] == [42.0, 56.0]
    recorded = {f["path"]: f for f in manifest["files"]}
    panel_files = [p for p in recorded if p.startswith("panel/")]
    assert len(panel_files) >= 8, panel_files
    for rel in panel_files:
        entry = recorded[rel]
        assert len(entry["sha256"]) == 64
        assert entry["size_bytes"] > 0
        assert (pkg.out_dir / rel).is_file()
    assert "panel/toypanel-panel.kicad_pcb" in recorded


def test_fab_package_panel_gerbers_are_the_panel(panel_bundle):
    pytest.importorskip("gerbonara", reason="needs the 'gerber' extra")
    res = inspect_gerbers(panel_bundle.out_dir / "panel" / "gerbers").to_dict()
    assert res["board_outline"]["size_mm"] == [42.1, 56.1]


def test_fab_package_panel_errors_do_not_sink_the_bundle(tmp_path: Path):
    """A refused panel is an ERROR, not an exception — the board set survives."""
    proj = tmp_path / "proj"
    build_project(TOY, proj, project_name="toybad")
    pkg = export_fab_package(proj / "toybad.kicad_pro", tmp_path / "fab",
                             name="toybad", include_3d=False,
                             panel={"rows": 2, "cols": 2, "rail_mm": 1.0,
                                    "fab_profile": JLC})
    assert any(e.startswith("panelize:") for e in pkg.errors), pkg.errors
    assert pkg.panel is None
    assert {f.category for f in pkg.files} >= {"gerbers", "drill"}


# --- acceptance 3: break tabs vs SMD pads at the board edge ------------------


def _edge_board(pads_at: list[float], y_mm: float = 0.6,
                width_mm: float = 20.0) -> dict:
    parts = [{"ref": f"R{i + 1}", "value": "10k", "footprint": "0603",
              "at_mm": [x, y_mm]} for i, x in enumerate(pads_at)]
    return {
        "parts": parts,
        "nets": [{"name": "N", "nodes": [[p["ref"], "1"] for p in parts]}],
        "board": {"layers": 2, "size_mm": [width_mm, 20], "origin_mm": [0, 0],
                  "fab_profile": JLC},
    }


def test_tab_slides_clear_of_an_edge_pad(tmp_path: Path):
    """One part on the ideal tab centre: the tab MOVES, and says nothing."""
    src = _toy_pcb(tmp_path, _edge_board([20.0], width_mm=40.0), name="slide")
    panel = {"rows": 1, "cols": 2, "rail_mm": 5.0, "tabs_per_edge": 1,
             "tab_width_mm": 3.0, "fab_profile": JLC}
    r = panelize(src, tmp_path / "slide-panel.kicad_pcb", panel)
    assert r["tab_pad_conflicts"] == []
    assert r["warnings"] == []
    # Ideal centre is the board mid-point (20 mm in); it had to move off it.
    local = sorted({round(t["centre_mm"][0] - o[0], 4)
                    for t in r["tabs"] if t["axis"] == "h"
                    for o in r["board_origins_mm"]
                    if 0 <= t["centre_mm"][0] - o[0] <= 40})
    assert local, r["tabs"]
    assert all(abs(x - 20.0) > 1.0 for x in local), local


def test_unavoidable_tab_pad_overlap_is_flagged(tmp_path: Path):
    """A part row along the whole top edge: nowhere clear ⇒ reported, not silent."""
    crowded = _edge_board([2 + 1.9 * i for i in range(10)])
    src = _toy_pcb(tmp_path, crowded, name="crowded")
    r = panelize(src, tmp_path / "crowded-panel.kicad_pcb",
                 {"rows": 1, "cols": 2, "rail_mm": 5.0, "fab_profile": JLC})
    conflicts = r["tab_pad_conflicts"]
    assert conflicts, "an unavoidable tab/pad overlap must be reported"
    for c in conflicts:
        assert c["edge"] == "top"
        assert c["pad"].startswith("R")
        assert len(c["pad_rect_local_mm"]) == 4
        assert len(c["pad_projection_mm"]) == 2
        assert c["keepout_depth_mm"] == 1.0
        assert "overhangs SMD pad" in c["message"]
    # Mirrored into warnings so a caller reading only `warnings` still sees it.
    assert all(c["message"] in r["warnings"] for c in conflicts)
    # And the panel is still emitted — flagged, not refused.
    assert Path(r["path"]).is_file()


def _crowded_top_edge(tmp_path: Path) -> Path:
    return _toy_pcb(tmp_path, _edge_board([2 + 1.9 * i for i in range(10)]), name="crowded")


def test_vscore_panel_reports_no_tab_conflicts(tmp_path: Path):
    """#109: no tabs are placed, so no tab can land on a pad."""
    r = panelize(_crowded_top_edge(tmp_path), tmp_path / "p.kicad_pcb",
                 {"rows": 2, "cols": 2, "gap_mm": 0, "break_method": "v_score",
                  "fab_profile": JLC})
    assert r["tab_count"] == 0
    assert r["tab_pad_conflicts"] == []
    assert not [w for w in r["warnings"] if "break tab" in w]


@pytest.mark.parametrize("panel,clash", [
    ({"rows": 1, "cols": 2, "rail_sides": "none"}, False),       # top edge = panel edge
    ({"rows": 1, "cols": 2, "rail_sides": "left_right"}, False),
    ({"rows": 2, "cols": 1, "rail_sides": "none"}, True),        # the rows share a street
    ({"rows": 1, "cols": 1, "rail_sides": "top_bottom"}, True),
])
def test_a_tab_conflict_needs_a_street_on_that_edge(tmp_path: Path, panel, clash):
    r = panelize(_crowded_top_edge(tmp_path), tmp_path / "p.kicad_pcb",
                 {**panel, "fab_profile": JLC})
    assert r["tab_count"] > 0
    assert bool(r["tab_pad_conflicts"]) is clash


def test_pads_clear_of_the_edge_produce_no_conflicts(tmp_path: Path):
    src = _toy_pcb(tmp_path, name="clean")
    r = panelize(src, tmp_path / "clean-panel.kicad_pcb", PANEL_2X2)
    assert r["tab_pad_conflicts"] == []


def test_tab_keepout_depth_is_tunable(tmp_path: Path):
    """The audit's reach is a knob — a deeper keep-out sees more pads."""
    src = _toy_pcb(tmp_path, _edge_board([2 + 1.9 * i for i in range(10)],
                                         y_mm=2.5), name="deep")
    base = {"rows": 1, "cols": 2, "rail_mm": 5.0, "fab_profile": JLC}
    shallow = panelize(src, tmp_path / "a.kicad_pcb", {**base})
    deep = panelize(src, tmp_path / "b.kicad_pcb", {**base, "tab_keepout_mm": 4.0})
    assert shallow["tab_pad_conflicts"] == []
    assert deep["tab_pad_conflicts"], "a 4 mm keep-out must reach a 2.5 mm pad"


# --- V-score panels ---------------------------------------------------------


def test_vscore_panel_has_no_streets_and_documents_its_lines(tmp_path: Path):
    src = _toy_pcb(tmp_path, name="vs")
    r = panelize(src, tmp_path / "vs-panel.kicad_pcb",
                 {"rows": 2, "cols": 2, "rail_mm": 5.0, "gap_mm": 0,
                  "break_method": "v_score", "fab_profile": JLC})
    # Boards butt together; rails are top/bottom only ⇒ 2*20 x (5 + 2*20 + 5).
    assert r["panel_size_mm"] == [40.0, 50.0]
    assert r["street_count"] == 0
    assert r["mouse_bite_holes"] == 0
    assert r["edge_cut_loops"] == 1, "a scored panel is one plain rectangle"
    assert r["vscore_lines_mm"]["x"] == [20.0]
    assert r["vscore_lines_mm"]["y"] == [5.0, 25.0, 45.0]
    text = Path(r["path"]).read_text()
    assert '(19 "Cmts.User" user "User.Comments")' in text
    # 1 vertical + 3 horizontal score lines, each with a label, + the layer row.
    assert text.count('"Cmts.User"') == 2 * (1 + 3) + 1


def test_vscore_panel_keeps_one_comments_layer_row(tmp_path: Path):
    """#109: a source board that already enables Cmts.User got a second row."""
    src = _toy_pcb(tmp_path, name="cm")
    row = '(19 "Cmts.User" user "User.Comments")'
    if row not in src.read_text():      # since #105 an emitted board has the row
        src.write_text(src.read_text().replace("(layers\n", f"(layers\n    {row}\n", 1))
    assert src.read_text().count(row) == 1
    r = panelize(src, tmp_path / "cm-panel.kicad_pcb",
                 {"rows": 1, "cols": 2, "gap_mm": 0, "break_method": "v_score",
                  "fab_profile": JLC})
    assert Path(r["path"]).read_text().count(row) == 1


def test_vscore_panel_drc_is_clean(cli: KiCadCli, tmp_path: Path):
    src = _toy_pcb(tmp_path, name="vsd")
    r = panelize(src, tmp_path / "vsd-panel.kicad_pcb",
                 {"rows": 1, "cols": 2, "rail_mm": 5.0, "gap_mm": 0,
                  "break_method": "v_score", "fab_profile": JLC})
    assert _violation_types(cli, Path(r["path"]), rules_from=src) \
        <= _violation_types(cli, src)


def test_tab_route_panel_omits_the_perforations(tmp_path: Path):
    src = _toy_pcb(tmp_path, name="tr")
    r = panelize(src, tmp_path / "tr-panel.kicad_pcb",
                 {"rows": 1, "cols": 2, "rail_mm": 5.0,
                  "break_method": "tab_route", "fab_profile": JLC})
    assert r["mouse_bite_holes"] == 0
    assert r["tab_count"] > 0
    assert r["street_count"] > 0


# --- rail variants + advisory checks ----------------------------------------


def test_railless_panel_has_no_tooling_or_fiducials(tmp_path: Path):
    src = _toy_pcb(tmp_path, name="norail")
    r = panelize(src, tmp_path / "norail-panel.kicad_pcb",
                 {"rows": 1, "cols": 2, "rail_sides": "none",
                  "fab_profile": JLC})
    assert r["panel_size_mm"] == [42.0, 20.0]
    assert r["tooling_holes"] == []
    assert r["fiducials"] == []
    assert r["street_count"] == 1


def test_all_sides_rail_panel(tmp_path: Path):
    src = _toy_pcb(tmp_path, name="allrail")
    r = panelize(src, tmp_path / "allrail-panel.kicad_pcb",
                 {"rows": 1, "cols": 1, "rail_sides": "all", "rail_mm": 5.0,
                  "fab_profile": JLC})
    # 5 + 2 + 20 + 2 + 5 on both axes.
    assert r["panel_size_mm"] == [34.0, 34.0]
    assert r["street_count"] == 4
    assert len(r["tooling_holes"]) == 4


def test_oversized_panel_is_warned_not_refused(tmp_path: Path):
    """JLC tops out at 400 x 500 mm — say so, but still emit."""
    big = {**TOY, "board": {**TOY["board"], "size_mm": [200, 200]}}
    src = _toy_pcb(tmp_path, big, name="big")
    r = panelize(src, tmp_path / "big-panel.kicad_pcb",
                 {"rows": 3, "cols": 3, "rail_mm": 5.0, "fab_profile": JLC})
    assert any("larger than the" in w for w in r["warnings"]), r["warnings"]
    assert Path(r["path"]).is_file()


def test_panel_spec_object_bypasses_reparse(tmp_path: Path):
    src = _toy_pcb(tmp_path, name="obj")
    spec = PanelSpec(rows=1, cols=2, rail_mm=5.0, fab_profile=JLC)
    r = panelize(src, tmp_path / "obj-panel.kicad_pcb", spec)
    assert r["board_count"] == 2
    assert r["panel"]["rail_mm"] == 5.0


def test_source_without_an_outline_is_refused(tmp_path: Path):
    src = tmp_path / "bare.kicad_pcb"
    build_pcb({"parts": [], "nets": []}, src, emit_outline=False)
    with pytest.raises(ValueError, match=r"no Edge\.Cuts outline"):
        panelize(src, tmp_path / "x.kicad_pcb", {"rows": 1, "cols": 2,
                                                 "fab_profile": JLC})


# --- default-off canary -----------------------------------------------------


def test_panelizing_does_not_touch_the_source_board(tmp_path: Path):
    """The single board is read-only input — byte-identical after panelizing."""
    src = _toy_pcb(tmp_path, name="canary")
    before = src.read_bytes()
    panelize(src, tmp_path / "canary-panel.kicad_pcb", PANEL_2X2)
    assert src.read_bytes() == before


def test_no_panel_spec_means_no_panel_anything(tmp_path: Path):
    """Default-off: a bundle exported without ``panel=`` carries none of it."""
    proj = tmp_path / "proj"
    build_project(TOY, proj, project_name="nopanel")
    pkg = export_fab_package(proj / "nopanel.kicad_pro", tmp_path / "fab",
                             name="nopanel", include_3d=False)
    assert pkg.panel is None
    assert "panel" not in pkg.to_dict()
    assert not (pkg.out_dir / "panel").exists()
    assert all(not f.category.startswith("panel") for f in pkg.files)
    assert all(not f.path.startswith("panel/") for f in pkg.files)
    manifest = json.loads(Path(pkg.manifest_path).read_text())
    assert "panel" not in manifest
    assert {f["category"] for f in manifest["files"]} <= {
        "gerbers", "drill", "pos", "bom", "pdf", "3d", "drc", "stackup", "meta"}


def test_fab_profiles_expose_their_panel_minimums():
    from kicad_mcp.authoring.board_spec import list_fab_profiles
    profiles = {p["key"]: p for p in list_fab_profiles()}
    assert profiles[JLC]["min_panel_rail_mm"] == 5.0
    assert profiles[JLC]["min_panel_gap_mm"] == 2.0
    assert profiles[JLC]["max_panel_size_mm"] == [400.0, 500.0]
    assert profiles["generic_2layer"]["min_panel_rail_mm"] == 3.0
    assert profiles["generic_2layer"]["max_panel_size_mm"] is None


# --- strings the panel carries over from the source (#109) ------------------

KIT_N3 = (Path(__file__).resolve().parents[2] / "renders" / "router_comparison-2026-06-20"
          / "n3_fixture" / "kit_n3.kicad_pcb")


@pytest.mark.parametrize("panel", [
    {},
    {"rows": 2, "cols": 2, "break_method": "tab_route", "rail_sides": "all"},
    {"rows": 2, "cols": 2, "break_method": "v_score", "gap_mm": 0},
])
def test_a_board_with_a_line_break_in_its_text_panels_to_a_loadable_board(
        cli: KiCadCli, tmp_path: Path, panel: dict):
    """kit_n3 carries the silkscreen text ``"JTAG_EN\\n"``. The panel used to write
    that escape as a raw line break, which KiCad refuses, so every panel of the
    board failed to load."""
    src = tmp_path / KIT_N3.name
    src.write_bytes(KIT_N3.read_bytes())
    out = Path(panelize(src, tmp_path / "panel.kicad_pcb", panel)["path"])
    copies = panel.get("rows", 1) * panel.get("cols", 1)
    assert out.read_text().count('"JTAG_EN\\n"') == copies
    load = cli.export_pos(out, tmp_path / "panel.csv")
    assert load.ok, load.stderr


def test_a_net_name_that_needs_escaping_survives_the_panel_net_table(tmp_path: Path):
    src = _toy_pcb(tmp_path, name="esc")
    src.write_text(src.read_text().replace('"MID"', '"MI\\"D"'))
    r = panelize(src, tmp_path / "esc-panel.kicad_pcb", PANEL_2X2)
    names = {name for _, name in read_source_board(r["path"]).nets}
    assert {f'MI"D_{k}' for k in range(1, 5)} <= names
