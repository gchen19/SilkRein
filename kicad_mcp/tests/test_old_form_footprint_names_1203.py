"""#1203 — a part on a KiCad 6 / 7 library footprint keeps its reference and value.

Such a file stores the two as ``(fp_text reference REF** …)`` / ``(fp_text value …)``. The
emitter wrote the part's own only into ``(property "Reference" …)``, so the board and the
pick-and-place file called the part ``REF**``. The judge is KiCad: the names in
``kicad-cli pcb export pos`` against the spec's.
"""
from __future__ import annotations

import csv
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.cli import KiCadCli

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, build_pcb

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
_FONT = "(effects (font (size 1 1) (thickness 0.15)))"
_REST = f"""
  (fp_text user "${{REFERENCE}}" (at 0 0) (layer "F.Fab") {_FONT})
  (fp_line (start -1.5 -1) (end 1.5 -1) (layer "F.CrtYd") (width 0.05))
  (fp_line (start 1.5 -1) (end 1.5 1) (layer "F.CrtYd") (width 0.05))
  (fp_line (start 1.5 1) (end -1.5 1) (layer "F.CrtYd") (width 0.05))
  (fp_line (start -1.5 1) (end -1.5 -1) (layer "F.CrtYd") (width 0.05))
  (pad "1" smd rect (at -0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "2" smd rect (at 0.8 0) (size 0.8 0.9) (layers "F.Cu" "F.Paste" "F.Mask")))
"""
_FORMS = {
    # unquoted and with a bare ``hide``, as KiCad 6 wrote them
    "Old": f"""(footprint "Old" (version 20211014) (generator pcbnew) (layer "F.Cu") (attr smd)
  (fp_text reference REF** (at 0 -2) (layer "F.SilkS") {_FONT}
    (tstamp 6c2f4a55-0d3c-4b8e-9f53-1d8d1a0e0c01))
  (fp_text value Old (at 0 2) (layer "F.Fab") hide {_FONT}
    (tstamp 6c2f4a55-0d3c-4b8e-9f53-1d8d1a0e0c02))""",
    "Quoted": f"""(footprint "Quoted" (version 20221018) (generator pcbnew)
  (layer "F.Cu") (attr smd)
  (fp_text "reference" "REF**" (at 0 -2) (layer "F.SilkS") {_FONT})
  (fp_text "value" "Quoted" (at 0 2) (layer "F.Fab") {_FONT})""",
    "New": f"""(footprint "New" (version 20241229) (generator "pcbnew") (layer "F.Cu") (attr smd)
  (property "Reference" "REF**" (at 0 -2 0) (layer "F.SilkS") {_FONT})
  (property "Value" "New" (at 0 2 0) (layer "F.Fab") {_FONT})""",
    "Bare": '(footprint "Bare" (version 20241229) (generator "x") (layer "F.Cu") (attr smd)',
}
PARTS = {"R1": ("1k", "Old"), "R2": ("2k 1%", "Old"), "R3": ("3k", "Quoted"),
         "R4": ("4k", "New"), "R5": ("5k", "Bare")}


@pytest.fixture(autouse=True)
def _library(tmp_path, monkeypatch):
    lib = tmp_path / "lib" / "own.pretty"
    lib.mkdir(parents=True)
    for name, head in _FORMS.items():
        (lib / f"{name}.kicad_mod").write_text(head + _REST)
    (lib / "Kicad5.kicad_mod").write_text(
        _FORMS["Old"].replace('(footprint "Old"', "(module Kicad5") + _REST)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path / "lib"))
    before = set(FOOTPRINT_CATALOG)
    yield
    for key in set(FOOTPRINT_CATALOG) - before:
        del FOOTPRINT_CATALOG[key]


def _spec(**r2) -> dict:
    parts = [{"ref": ref, "value": value, "footprint": f"own:{fp}", "at_mm": [100 + 6 * i, 60]}
             for i, (ref, (value, fp)) in enumerate(PARTS.items())]
    parts[1].update(r2)
    return {"parts": parts,
            "nets": [{"name": "A", "nodes": [[ref, "1"] for ref in PARTS]},
                     {"name": "B", "nodes": [[ref, "2"] for ref in PARTS]}]}


def _names(pos: Path) -> dict[str, str]:
    with pos.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == len(PARTS)
    return {row["Ref"]: row["Val"] for row in rows}


WANTED = {ref: value for ref, (value, _fp) in PARTS.items()}


def _texts(board: Path) -> dict[str, dict[str, list]]:
    """Reference -> field -> its node, for each footprint of ``board``."""
    out = {}
    for fp in sexpr.find_all(sexpr.load(board), "footprint"):
        fields = {p[1]: p for p in sexpr.find_all(fp, "property")}
        kinds = {str(sexpr._sym(t[1]) or t[1]) for t in sexpr.find_all(fp, "fp_text")}
        assert kinds == {"user"}
        out[fields["Reference"][2]] = fields
    return out


@needs_kicad
@pytest.mark.parametrize("pose", [{}, {"rotation_deg": 90}, {"layer": "B.Cu", "rotation_deg": 90}])
def test_kicad_exports_the_names_of_the_spec(tmp_path, pose):
    board = tmp_path / "b.kicad_pcb"
    build_pcb(_spec(**pose), board)
    KiCadCli().export_pos(board, tmp_path / "pos.csv")
    assert _names(tmp_path / "pos.csv") == WANTED


def test_the_old_form_becomes_the_field_with_the_library_look(tmp_path):
    board = tmp_path / "b.kicad_pcb"
    spec = _spec()
    spec["board"] = {"silk_references": "library"}
    build_pcb(spec, board)
    texts = _texts(board)
    assert {ref: f["Value"][2] for ref, f in texts.items()} == WANTED
    old = texts["R1"]
    assert sexpr.first(old["Reference"], "at")[1:3] == [0, -2]
    assert sexpr.value_of(old["Reference"], "layer") == "F.SilkS"
    assert sexpr.first(old["Reference"], "hide") is None
    assert str(sexpr.value_of(old["Value"], "hide")) == "yes"
    # a file that names neither: hidden, so nothing new is drawn on the board
    assert str(sexpr.value_of(texts["R5"]["Reference"], "hide")) == "yes"


@needs_kicad
def test_the_fab_package_places_the_parts_of_the_bom(tmp_path):
    from silkrein.fab.manufacturing import export_fab_package
    build_project(_spec(), tmp_path / "p", project_name="old")
    drc = KiCadCli().drc(tmp_path / "p/old.kicad_pcb", report_path=tmp_path / "drc.json",
                         schematic_parity=True)
    assert drc.report["schematic_parity"] == []
    pkg = export_fab_package(tmp_path / "p/old.kicad_pro", tmp_path / "out",
                             include_3d=False, bom_variants=["jlcpcb"])
    assert pkg.errors == []
    assert _names(tmp_path / "out/pick_and_place.csv") == WANTED


def test_a_kicad_5_footprint_is_refused_with_the_way_out(tmp_path):
    spec = _spec(footprint="own:Kicad5")
    with pytest.raises(lf.FootprintResolutionError, match=r"KiCad 5 format.*fp upgrade") as err:
        build_pcb(spec, tmp_path / "b.kicad_pcb")
    assert "own:Kicad5" in str(err.value)


# --- #1250: the refusal comes before the schematic search ---------------------------------------

@pytest.mark.parametrize("how", [{}, {"schematic": False}, {"strict_footprints": False}])
def test_a_build_on_a_kicad_5_footprint_writes_no_file(tmp_path, how):
    spec = _spec(footprint="own:Kicad5")
    spec["parts"][3]["footprint"] = "own:Kicad5"
    with pytest.raises(lf.FootprintResolutionError, match=r"KiCad 5 format.*fp upgrade") as err:
        build_project(spec, tmp_path / "out", project_name="old", **how)
    assert err.value.parts == [("R2", "own:Kicad5"), ("R4", "own:Kicad5")]
    assert not list(tmp_path.glob("out/**/*"))


def test_check_spec_names_the_parts_on_a_kicad_5_footprint():
    from silkrein.authoring.authoring.spec_check import check_spec
    rule = "parts.footprint_kicad_5"
    for schematic in (True, False):
        got = check_spec(_spec(footprint="own:Kicad5"), schematic=schematic)
        (hit,) = [f for f in got["findings"] if f["rule"] == rule]
        assert got["ok"] is False and hit["severity"] == "error" and hit["refs"] == ["R2"]
        assert "own:Kicad5" in hit["message"] and "fp upgrade" in hit["message"]
    clean = check_spec(_spec())
    assert rule not in clean["counts"]["by_rule"] and clean["ok"] is True


# --- #1249: a property without a position is no text of the board --------------------------------

_FIELDS = """
  (property "MPN" "XYZ123")
  (property "Layered" "XYZ124" (layer "F.SilkS"))
  (property "Shown" "XYZ125" (at 1 1 0) (layer "F.Fab") (effects (font (size 1 1))))
  (property ki_fp_filters "R_*")"""


def _fielded(tmp_path, **pose) -> Path:
    lib = tmp_path / "lib" / "own.pretty"
    (lib / "Fields.kicad_mod").write_text(_FORMS["New"] + _FIELDS + _REST)
    board = tmp_path / "b.kicad_pcb"
    parts = [{"ref": ref, "value": "1k", "footprint": "own:Fields", "at_mm": [x, 60], **pose}
             for ref, x in (("R1", 100), ("R2", 110))]
    build_pcb({"parts": parts, "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]}]},
              board)
    return board


@pytest.mark.parametrize(("pose", "fab", "silk"), [
    ({}, "F.Fab", "F.SilkS"),
    ({"layer": "B.Cu", "rotation_deg": 90}, "B.Fab", "B.SilkS")])
def test_a_property_without_a_position_gets_one_and_is_hidden(tmp_path, pose, fab, silk):
    fields = _texts(_fielded(tmp_path, **pose))
    for name, layer in (("MPN", fab), ("Layered", silk)):
        node = fields["R1"][name]
        assert sexpr.first(node, "at")[1:3] == [0, 0]
        assert sexpr.value_of(node, "layer") == layer
        assert str(sexpr.value_of(node, "hide")) == "yes"
        assert sexpr.value_of(node, "uuid") != sexpr.value_of(fields["R2"][name], "uuid")
    # one with a position is the library's own business, and KiCad's filter list is no text
    assert sexpr.first(fields["R1"]["Shown"], "hide") is None
    filters = next(n for k, n in fields["R1"].items() if str(sexpr._sym(k) or k) == "ki_fp_filters")
    assert len(filters) == 3


@needs_kicad
def test_kicad_prints_no_property_without_a_position(tmp_path):
    svg = tmp_path / "fab.svg"
    subprocess.run(["kicad-cli", "pcb", "export", "svg", "-l", "F.Fab,F.SilkS", "--mode-single",
                    "-o", str(svg), str(_fielded(tmp_path))], check=True, capture_output=True)
    drawn = svg.read_text()
    assert drawn.count("XYZ125") >= 2                       # the reader sees texts at all
    assert "XYZ123" not in drawn and "XYZ124" not in drawn
