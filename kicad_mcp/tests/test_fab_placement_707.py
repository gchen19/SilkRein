"""#707 — the placement file is on the gerbers' origin, is checked against the
board row by row, and can be written in JLCPCB's columns.

The board is two-sided with a drill/place origin at (90, 60), which KiCad-drawn
boards have and SilkRein's do not. Expected values are written out by hand from
the ``(at …)`` of each footprint, not read back from the code under test.
"""
from __future__ import annotations

import csv
import re
import shutil
from pathlib import Path

import pytest
from silkrein.fab import fab_completeness as fc
from silkrein.fab import fab_placement as fp
from silkrein.fab import fab_placement_rotations as rot

from kicad_mcp.cli import KiCadCli

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

SOIC = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
#: ref, footprint, side, x, y, rotation
PARTS = [
    ("C1", "Capacitor_SMD:C_0603_1608Metric", "F", 120, 50, 0),
    ("U1", SOIC, "F", 110, 70, 90),
    ("U2", SOIC, "B", 130, 70, 30),
    ("U3", "mylib:SOIC-8_3.9x4.9mm_P1.27mm", "F", 100, 45, 0),
    ("Q1", "Package_TO_SOT_SMD:SOT-23", "B", 115, 60, 270),
]
#: ref -> X, Y, rotation, side of KiCad's file: page origin, Y up
KICAD = {
    "C1": (120, -50, 0, "top"), "U1": (110, -70, 90, "top"), "U2": (130, -70, 30, "bottom"),
    "U3": (100, -45, 0, "top"), "Q1": (115, -60, -90, "bottom"),
}
#: ref -> JLCPCB's row. U1: 90 + 270. U2: 180 - 30 + 270 = 420. Q1: 180 + 90, no offset.
JLC = {
    "C1": ("120.0000", "-50.0000", "Top", "0.0000"),
    "U1": ("110.0000", "-70.0000", "Top", "0.0000"),
    "U2": ("130.0000", "-70.0000", "Bottom", "60.0000"),
    "U3": ("100.0000", "-45.0000", "Top", "0.0000"),
    "Q1": ("115.0000", "-60.0000", "Bottom", "270.0000"),
}


def _footprint(i: int, ref: str, name: str, s: str, x, y, a) -> str:
    y1, y2 = (-0.6, 0.6) if s == "F" else (0.6, -0.6)
    pads = "".join(
        f'(pad "{n}" smd rect (at -1 {py} {a}) (size 0.8 0.8) '
        f'(layers "{s}.Cu" "{s}.Mask" "{s}.Paste"))' for n, py in (("1", y1), ("2", y2)))
    return (f'(footprint "{name}" (layer "{s}.Cu") '
            f'(uuid "00000000-0000-4000-8000-0000000000{i:02d}") (at {x} {y} {a})'
            f' (property "Reference" "{ref}" (at 0 0 {a}) (layer "{s}.Fab"))'
            f' (property "Value" "v" (at 0 1 {a}) (layer "{s}.Fab")) (attr smd) {pads})\n')


def _board(path: Path, origin=(90, 60)) -> Path:
    aux = f"(aux_axis_origin {origin[0]} {origin[1]})" if origin else ""
    body = "".join(_footprint(i, *p) for i, p in enumerate(PARTS))
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")\n'
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (13 "F.Paste" user) (15 "B.Paste" user) '
        '(1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user) (35 "F.Fab" user) '
        f'(33 "B.Fab" user))\n(setup {aux}) (net 0 "")\n{body}'
        '(via (at 100 65) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 0) '
        '(uuid "00000000-0000-4000-8000-0000000000aa"))\n'
        '(gr_rect (start 90 40) (end 140 80) (stroke (width 0.1) (type default)) (fill no) '
        '(layer "Edge.Cuts") (uuid "00000000-0000-4000-8000-0000000000ab")))\n')
    return path


def _rows(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.reader(fh))


def _package(tmp_path: Path, **pos_options) -> tuple[Path, Path]:
    pcb, out, cli = _board(tmp_path / "b.kicad_pcb"), tmp_path / "fab", KiCadCli()
    assert cli.export_gerbers(pcb, out / "gerbers").ok
    assert cli.export_drill(pcb, out / "drill").ok
    assert cli.export_pos(pcb, out / "pick_and_place.csv", **pos_options).ok
    return pcb, out


def _checks(pcb: Path, out: Path) -> dict[str, dict]:
    return {c["name"]: c for c in fc.check_fab_package(pcb, out)["checks"]}


# --- one origin -------------------------------------------------------------------

@needs_kicad
def test_gerbers_drill_and_placement_are_on_one_origin_with_a_drill_origin_set(tmp_path):
    _pcb, out = _package(tmp_path)
    got = {r["ref"]: (r["x"], r["y"], r["rot"], r["side"])
           for r in fp.read_pos(out / "pick_and_place.csv")}
    assert got == KICAD
    edge = next((out / "gerbers").glob("*Edge_Cuts*")).read_text()
    assert "X90000000Y-40000000" in edge and "X140000000Y-80000000" in edge
    drills = "".join(p.read_text() for p in (out / "drill").glob("*.drl"))
    assert re.findall(r"^X.*$", drills, re.MULTILINE) == ["X100.0Y-65.0"]


# --- the completeness check -------------------------------------------------------

@needs_kicad
def test_a_correct_package_pairs_every_row(tmp_path):
    row = _checks(*_package(tmp_path))["pnp_vs_board"]
    assert (row["ok"], row["checked"], row["rows"]) == (True, True, 5)
    assert row["gerber_origin"] == "page origin"


@needs_kicad
def test_a_placement_file_on_the_drill_origin_is_refused_and_named(tmp_path):
    row = _checks(*_package(tmp_path, use_drill_origin=True))["pnp_vs_board"]
    assert row["ok"] is False
    assert row["mismatched_count"] == 5
    assert "drill/place origin" in row["problem"] and "108.167 mm" in row["problem"]


@needs_kicad
@pytest.mark.parametrize(("old", "new", "ref", "key"), [
    ("120.000000", "121.000000", "C1", "xy_mm"),
    ("90.000000,top", "180.000000,top", "U1", "rotation_deg"),
    ("30.000000,bottom", "30.000000,top", "U2", "side"),
    ('"C1"', '"C9"', "C9", "not_on_board"),
])
def test_one_wrong_field_is_found_and_named(tmp_path, old, new, ref, key):
    pcb, out = _package(tmp_path)
    pos = out / "pick_and_place.csv"
    text = pos.read_text()
    assert text.count(old) == 1
    pos.write_text(text.replace(old, new))
    row = _checks(pcb, out)["pnp_vs_board"]
    assert row["ok"] is False and "problem" not in row
    assert [(m["ref"], key in m, len(m)) for m in row["mismatched"]] == [(ref, True, 2)]


@needs_kicad
def test_the_design_review_row_names_the_parts(tmp_path):
    from silkrein.server import design_review as dr
    pcb, out = _package(tmp_path, use_drill_origin=True)
    got = dr._fab_package(dr.Review(sch=None, pcb=pcb, fab_dir=out))
    row = next(w for w in got["worst"] if w["check"] == "pnp_vs_board")
    assert sorted(row["refs"]) == sorted(KICAD)
    assert row["mismatched_count"] == 5 and "drill/place origin" in row["problem"]


def test_repeated_references_pair_by_position():
    fps = [{"ref": "H1", "lib_id": "a:b", "x": x, "y": 10, "rot": r, "side": "top", "pads": {}}
           for x, r in ((10, 0), (20, 90))]
    rows = [{"ref": "H1", "x": 20, "y": -10, "rot": 90, "side": "top"},
            {"ref": "H1", "x": 10, "y": -10, "rot": 0, "side": "top"}]
    assert fp._compare(rows, fps, (0, 0)) == []
    assert len(fp._compare([rows[0], rows[0]], fps, (0, 0))) == 1


@pytest.mark.parametrize(("text", "checks", "why"), [
    (None, [], "no pick-and-place CSV"),
    ("Ref,Val\n", [], "not a KiCad position CSV"),
    ("Ref,Val,Package,PosX,PosY,Rot,Side\n", [], "origin of the gerbers"),
])
def test_what_could_not_be_compared_is_not_a_pass(tmp_path, text, checks, why):
    pos = tmp_path / "pick_and_place.csv"
    if text is not None:
        pos.write_text(text)
    [row] = fp.placement_checks(tmp_path / "none.kicad_pcb", pos if text else None, checks)
    assert (row["ok"], row["checked"]) == (False, False) and why in row["reason"]


# --- JLCPCB's layout --------------------------------------------------------------

@needs_kicad
def test_jlcpcb_layout_columns_sides_and_rotations(tmp_path):
    pcb, out = _package(tmp_path)
    path, report = fp.write_vendor(pcb, out / "pick_and_place.csv", "jlcpcb")
    head, *rows = _rows(path)
    assert path.name == "pick_and_place.jlcpcb.csv"
    assert head == ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]
    assert {r[0]: tuple(r[1:]) for r in rows} == JLC
    [fixed] = report["corrected"]
    assert (fixed["footprint"], fixed["offset_deg"]) == (SOIC, 270)
    assert sorted(fixed["refs"]) == ["U1", "U2"]
    why = {u["footprint"]: u for u in report["unverified"]}
    assert why["Capacitor_SMD:C_0603_1608Metric"]["reason"] == "no entry"
    assert why["Package_TO_SOT_SMD:SOT-23"]["readings_deg"] == [180, 270]
    assert "not KiCad's Package_SO" in why["mylib:SOIC-8_3.9x4.9mm_P1.27mm"]["reason"]
    warned = fp._warning(path.name, "jlcpcb", report)
    assert all(u in warned for u in why)
    assert warned.index("SOT-23 (sources disagree)") < warned.index("C_0603_1608Metric (no entry)")
    assert _checks(pcb, out)["pnp_jlcpcb_vs_board"]["ok"] is True
    path.write_text(path.read_text().replace("60.0000\n", "61.0000\n"))
    bad = _checks(pcb, out)["pnp_jlcpcb_vs_board"]
    assert (bad["ok"], bad["mismatched"]) == (False, ["U2"])


@needs_kicad
def test_export_fab_package_writes_and_reports_it(tmp_path):
    from kicad_mcp.manufacturing import export_fab_package
    src = Path(__file__).parent / "fixtures" / "bom_variants_470"
    proj = tmp_path / "p"
    shutil.copytree(src, proj)
    pkg = export_fab_package(proj / "bom_variants.kicad_pro", tmp_path / "out", include_3d=False,
                             pos_variants=["jlcpcb", "nonesuch"],
                             panel={"rows": 1, "cols": 2, "rail_mm": 5})
    assert any("unknown pos_variants ['nonesuch']" in w for w in pkg.warnings)
    names = {f.path for f in pkg.files}
    reports = pkg.to_dict()["pos_reports"]["jlcpcb"]
    assert set(reports) == {"pick_and_place.jlcpcb.csv", "panel/pick_and_place.jlcpcb.csv"} <= names
    single, panel = (_rows(tmp_path / "out" / p) for p in sorted(reports, reverse=True))
    assert len(single) - 1 == reports["pick_and_place.jlcpcb.csv"]["rows"] > 0
    refs = {r[0] for r in single[1:]}
    assert {f"{r}_{i}" for r in refs for i in (1, 2)} <= {r[0] for r in panel[1:]}
    for name, rep in reports.items():
        for u in rep["unverified"]:
            assert any(w.startswith(name) for w in pkg.warnings), u
    plain = export_fab_package(proj / "bom_variants.kicad_pro", tmp_path / "plain",
                               include_3d=False)
    assert plain.pos_reports is None
    assert not (tmp_path / "plain" / "pick_and_place.jlcpcb.csv").exists()


# --- the offsets ------------------------------------------------------------------

def test_a_generated_footprint_gets_the_offset_only_in_kicads_orientation():
    name = "kicad_mcp:SOIC-8_3.9x5.08mm_P1.27mm"
    top = {"1": (-2.7, -1.9), "2": (-2.7, -0.6)}
    assert rot.offset_for(name, top, bottom=False)[0] == 270
    assert rot.offset_for(name, {k: (x, -y) for k, (x, y) in top.items()}, bottom=True)[0] == 270
    turned = {"1": (1.9, -2.7), "2": (0.6, -2.7)}
    assert rot.offset_for(name, turned, bottom=False)[0] is None
    assert rot.offset_for("kicad_mcp:CP_EIA-3216-18", top, bottom=False)[0] is None


def _stock() -> list[Path]:
    root = Path("/usr/share/kicad/footprints")
    return sorted(root.glob("*.pretty/*.kicad_mod"))


@pytest.mark.skipif(not _stock(), reason="KiCad's footprint libraries are not installed")
def test_every_offset_matches_stock_footprints_of_one_orientation():
    for pattern, _deg, library, dual in rot.OFFSETS:
        hits = [p for p in _stock() if p.parent.name == f"{library}.pretty"
                and re.match(pattern, p.stem)]
        assert hits, pattern
        for path in hits if dual else ():
            pads: dict[str, tuple[float, float]] = {}
            for m in re.finditer(r'\(pad "([^"]*)" \w+ \w+\s*\(at (\S+) ([^\s)]+)',
                                 path.read_text()):
                pads.setdefault(m[1], (float(m[2]), float(m[3])))
            if "2" in pads:      # SOIC-4 / -5-6 / -14-16 leave pin 2 out
                assert rot.pin1_top_left(pads, bottom=False), path.stem
