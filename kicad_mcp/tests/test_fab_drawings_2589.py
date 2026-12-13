"""SR-2589 — the assembly drawing and the fabrication drawing.

The acceptance run is on a copy of ``solar_charger``: both drawings render,
and every placed, non-DNP reference is on its side's assembly page exactly
once — read back out of the PDF with ``pdftotext``, against a list taken
from the board text here, not from the product's own check.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import fab_drawings as fd

REPO_ROOT = Path(__file__).resolve().parent.parent
SOLAR = REPO_ROOT.parent / "solar_charger"
LPF = REPO_ROOT / "examples" / "phase_8" / "two_stage_lpf.kicad_pcb"
TWO_SIDED = (REPO_ROOT / "tests" / "datasets" / "hand_authored_references"
             / "bq25622" / "good_placement.kicad_pcb")
SOLAR_DNP = ["J3", "J4", "J7", "J8"]     # (dnp yes) in the schematic sheets

def _restale_dnp(pcb: Path) -> None:
    """SR-2697 synced the tracked testbed, so its board now carries ``dnp`` on
    J3/J4/J7/J8 like the schematic. Clear it on this COPY to recreate the stale
    board (the pre-SR-2697 testbed) whose reconciliation this file pins."""
    text = pcb.read_text()
    assert text.count("(attr through_hole dnp)") == len(SOLAR_DNP), "testbed DNP set moved"
    pcb.write_text(text.replace("(attr through_hole dnp)", "(attr through_hole)"))



@pytest.fixture(scope="module")
def cli():
    from kicad_mcp.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


def _pdftotext(pdf: Path, mode: str) -> str:
    exe = shutil.which("pdftotext")
    if not exe:
        pytest.skip("pdftotext not installed")
    return subprocess.run([exe, mode, str(pdf), "-"], capture_output=True,
                          text=True, check=True).stdout


def _pdf_tokens(pdf: Path) -> list[str]:
    """Every word of the PDF as its own text object (``-bbox``): two
    references drawn touching each other stay two words, where the layout
    mode would fuse them into one."""
    import html
    return [html.unescape(w) for w in
            re.findall(r"<word [^>]*>([^<]*)</word>", _pdftotext(pdf, "-bbox"))]


def _pdf_text(pdf: Path) -> str:
    return " ".join(_pdftotext(pdf, "-raw").split())


def _refs_by_side(pcb: Path) -> dict[str, list[str]]:
    """``{"F": [...], "B": [...]}`` straight from the board text."""
    sides: dict[str, list[str]] = {"F": [], "B": []}
    text = pcb.read_text()
    for block in re.split(r"\n\t\(footprint ", text)[1:]:
        side = re.search(r'\n\t\t\(layer "([FB])\.Cu"\)', block).group(1)
        sides[side].append(
            re.search(r'\(property "Reference" "([^"]+)"', block).group(1))
    return sides


def _stage_lpf(tmp_path: Path) -> Path:
    if not LPF.is_file():
        pytest.skip(f"fixture missing: {LPF}")
    for suf in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        shutil.copy(LPF.with_suffix(suf), tmp_path / LPF.with_suffix(suf).name)
    return tmp_path / LPF.with_suffix(".kicad_pro").name


# --- solar_charger, through the registered server ----------------------------


@pytest.fixture(scope="module")
def solar(cli, tmp_path_factory) -> tuple[dict, Path, Path]:
    import asyncio

    from kicad_mcp.server import mcp

    if not (SOLAR / "solar_charger.kicad_pcb").is_file():
        pytest.skip("solar_charger not present")
    proj = tmp_path_factory.mktemp("solar_2589")
    for src in SOLAR.iterdir():
        if src.is_file() and (src.suffix.startswith(".kicad_")
                              or src.name.endswith("-lib-table")):
            shutil.copy(src, proj / src.name)
    pcb = proj / "solar_charger.kicad_pcb"
    _restale_dnp(pcb)
    before = hashlib.sha256(pcb.read_bytes()).hexdigest()
    out = tmp_path_factory.mktemp("solar_2589_out")
    res = asyncio.run(mcp.call_tool("export", {
        "project_path": str(proj / "solar_charger.kicad_pro"),
        "out_dir": str(out), "kinds": ["assembly_drawing", "fab_drawing"],
        "fab_profile": "jlcpcb_4layer"}))
    payload = res[1] if isinstance(res, tuple) else json.loads(res[0].text)
    assert hashlib.sha256(pcb.read_bytes()).hexdigest() == before, \
        "the source board was written to"
    return payload, out, pcb


def test_both_drawings_render(solar):
    res, out, _ = solar
    assert res["assembly_drawing"]["ok"], res["assembly_drawing"]["errors"]
    assert res["fab_drawing"]["ok"], res["fab_drawing"]["errors"]
    assert sorted(p.name for p in out.iterdir()) == [
        "solar_charger-assembly_bottom.pdf", "solar_charger-assembly_top.pdf",
        "solar_charger-fab_drawing.pdf"]
    for p in out.iterdir():
        assert p.read_bytes().startswith(b"%PDF") and p.stat().st_size > 5000


@pytest.mark.parametrize("side,letter", [("top", "F"), ("bottom", "B")])
def test_every_populated_ref_is_on_its_side_once(solar, side, letter):
    res, out, pcb = solar
    by_side = _refs_by_side(pcb)
    assert len(by_side["F"]) == 52 and len(by_side["B"]) == 63
    tokens = _pdf_tokens(out / f"solar_charger-assembly_{side}.pdf")
    populated = [r for r in by_side[letter] if r not in SOLAR_DNP]
    counts = {r: tokens.count(r) for r in populated}
    assert {r: n for r, n in counts.items() if n != 1} == {}
    other = "B" if letter == "F" else "F"
    assert [r for r in by_side[other] if r in tokens] == []
    rec = res["assembly_drawing"]["sides"][side]
    assert rec["components"] == len(by_side[letter])
    assert rec["missing"] == [] and rec["repeated"] == {} and rec["wrong_side"] == []
    assert rec["refs_added"] == []       # library footprints already name themselves


def test_dnp_is_the_union_and_the_disagreement_is_reported(solar):
    res, out, pcb = solar
    asm = res["assembly_drawing"]
    assert "dnp" not in re.findall(r"\(attr ([^)]*)\)", pcb.read_text())
    assert asm["dnp"] == {"board": [], "schematic": SOLAR_DNP, "disagree": SOLAR_DNP}
    assert asm["sides"]["top"]["dnp"] == ["J3", "J4", "J8"]
    assert asm["sides"]["bottom"]["dnp"] == ["J7"]
    assert any("disagree on DNP for J3, J4, J7, J8" in w for w in asm["warnings"])
    top = _pdf_text(out / "solar_charger-assembly_top.pdf")
    assert "DO NOT POPULATE (crossed out): J3, J4, J8" in top
    assert "52 components on this side, 49 to populate" in top
    bottom = _pdf_text(out / "solar_charger-assembly_bottom.pdf")
    assert "viewed from the bottom (mirrored)" in bottom


def test_fab_drawing_states_the_board(solar):
    res, out, pcb = solar
    fab = res["fab_drawing"]
    text = pcb.read_text()
    vias = len(re.findall(r"^\t\(via$", text, re.MULTILINE))
    assert (fab["width_mm"], fab["height_mm"], fab["thickness_mm"]) == (70.0, 28.0, 1.6)
    assert fab["copper_layers"] == 4 and len(fab["stackup"]) == 13
    assert fab["drill_table"][0] == {
        "count": vias, "shape": "Round", "x_mm": 0.3, "y_mm": 0.3, "plated": True,
        "source": "Via", "start_layer": "F.Cu", "stop_layer": "B.Cu"}
    # SR-2751 removed one +3V0 via (302 -> 301).
    assert fab["hole_count"] == fab["holes_drawn"] == 301
    assert fab["copper_finish"] is None
    assert fab["fab_profile"]["key"] == "jlcpcb_4layer"
    # KiCad measures 0.101 mm between tracks; the profile's floor is 0.127.
    assert fab["below_fab_floor"] and "clearance" in fab["below_fab_floor"][0]
    page = _pdf_text(out / "solar_charger-fab_drawing.pdf")
    for needle in ("solar_charger — FABRICATION DRAWING", "70.00 mm", "28.00 mm",
                   "DRILL TABLE", "STACKUP (4 copper layers)", "JLCPCB 4-layer",
                   "UNDER THE FLOOR", "not stored in the board file"):
        assert needle in page, needle
    # the first table row, cell by cell in drawing order
    assert f"{vias} Round 0.300 PTH Via F.Cu - B.Cu" in page
    assert "301 total" in page


# --- a build_project board: no reference on Fab, no holes, no stackup ---------


def test_emitted_board_gets_its_references_added(tmp_path, cli):
    pro = _stage_lpf(tmp_path)
    pcb = pro.with_suffix(".kicad_pcb")
    assert "${REFERENCE}" not in pcb.read_text()
    res = fd.assembly_drawing(cli, pcb, pro.with_suffix(".kicad_sch"), tmp_path / "o")
    assert res["ok"], res["errors"]
    top = res["sides"]["top"]
    assert top["refs_added"] == ["C1", "C2", "R1", "R2"] and top["missing"] == []
    assert res["sides"]["bottom"] == {"populated": False}
    assert [Path(f).name for f in res["files"]] == ["assembly_top.pdf"]
    tokens = _pdf_tokens(tmp_path / "o" / "assembly_top.pdf")
    assert all(tokens.count(r) == 1 for r in ("C1", "C2", "R1", "R2"))
    assert res["dnp"] == {"board": [], "schematic": [], "disagree": []}


def test_a_reference_that_is_not_drawn_is_an_error(tmp_path, cli, monkeypatch):
    pro = _stage_lpf(tmp_path)
    real = fd.annotate_for_assembly

    def no_refs(text, side, name, dnp):
        _, info = real(text, side, name, dnp)
        return text, info                 # the board as it was: no ref on Fab

    monkeypatch.setattr(fd, "annotate_for_assembly", no_refs)
    res = fd.assembly_drawing(cli, pro.with_suffix(".kicad_pcb"), None, tmp_path / "o")
    assert not res["ok"]
    assert res["sides"]["top"]["missing"] == ["C1", "C2", "R1", "R2"]
    assert any("no reference drawn for C1, C2, R1, R2" in e for e in res["errors"])
    assert any("schematic DNP flags could not be read" in w for w in res["warnings"])


def test_board_with_no_holes_and_no_stackup(tmp_path, cli):
    pro = _stage_lpf(tmp_path)
    res = fd.fab_drawing(cli, pro.with_suffix(".kicad_pcb"), tmp_path / "o")
    assert res["ok"], res["errors"]
    assert res["hole_count"] == res["holes_drawn"] == 0 and res["stackup"] == []
    assert res["minimums"]["drill_mm"] is None      # KiCad says 2147.48 mm
    assert res["fab_profile"] is None and res["warnings"] == []
    page = _pdf_text(tmp_path / "o" / "fab_drawing.pdf")
    assert "2147" not in page and "min drill n/a" in page
    assert "(no stackup stored in the board file)" in page
    assert "No fabricator profile named" in page
    assert f"{res['width_mm']:.2f} mm" in page


def test_unknown_fab_profile_warns_and_still_draws(tmp_path, cli):
    pro = _stage_lpf(tmp_path)
    res = fd.fab_drawing(cli, pro.with_suffix(".kicad_pcb"), tmp_path / "o",
                         fab_profile="nope")
    assert res["ok"] and res["fab_profile"] is None
    assert any("'nope' not known" in w for w in res["warnings"])


def test_back_side_footprints_get_mirrored_references(tmp_path, cli):
    if not TWO_SIDED.is_file():
        pytest.skip(f"fixture missing: {TWO_SIDED}")
    pcb = tmp_path / TWO_SIDED.name
    shutil.copy(TWO_SIDED, pcb)
    by_side = _refs_by_side(pcb)
    assert len(by_side["B"]) == 3
    res = fd.assembly_drawing(cli, pcb, None, tmp_path / "o")
    assert res["ok"], res["errors"]
    assert res["sides"]["bottom"]["refs_added"] == sorted(by_side["B"])
    tokens = _pdf_tokens(tmp_path / "o" / "assembly_bottom.pdf")
    assert all(tokens.count(r) == 1 for r in by_side["B"])
    assert not [r for r in by_side["F"] if r in tokens]
    annotated, _ = fd.annotate_for_assembly(pcb.read_text(), "B", "x", ())
    added = re.findall(r'\(fp_text user "\$\{REFERENCE\}"\n.*\n\t\t\t\(layer "([^"]+)"\)\n'
                       r"(.*)\n", annotated)
    assert len(added) == 3
    assert all(layer == "B.Fab" and "(justify mirror)" in fx for layer, fx in added)


# --- pure helpers ------------------------------------------------------------


def test_read_excellon_rounds_slots_and_flips_y(tmp_path):
    drl = tmp_path / "b.drl"
    drl.write_text("M48\nMETRIC\nT1C0.300\nT2C0.600\n%\nG90\nG05\nT1\n"
                   "X10.5Y-20.25\nX11.0Y-20.25\nT2\n"
                   "X5.9Y-7.18G85X5.1Y-7.18\nM30\n")
    assert fd.read_excellon(drl) == [
        {"d": 0.3, "x": 10.5, "y": 20.25}, {"d": 0.3, "x": 11.0, "y": 20.25},
        {"d": 0.6, "x": 5.9, "y": 7.18, "x2": 5.1, "y2": 7.18}]


def test_outline_box_covers_arcs_and_circles():
    def board(body):
        return f'(kicad_pcb\n{body})\n'
    line = ('\t(gr_line (start 10 10) (end 30 10) (layer "Edge.Cuts"))\n'
            '\t(gr_line (start 0 0) (end 99 99) (layer "F.SilkS"))\n')
    assert fd.outline_box(board(line)) == (10.0, 10.0, 30.0, 10.0)
    # a half circle bulging to x = 40, between (30,10) and (30,30)
    arc = '\t(gr_arc (start 30 10) (mid 40 20) (end 30 30) (layer "Edge.Cuts"))\n'
    box = fd.outline_box(board(line + arc))
    assert box == pytest.approx((10.0, 10.0, 40.0, 30.0))
    circle = '\t(gr_circle (center 50 50) (end 55 50) (layer "Edge.Cuts"))\n'
    assert fd.outline_box(board(circle)) == pytest.approx((45.0, 45.0, 55.0, 55.0))
    assert fd.outline_box(board("")) is None


def test_dnp_attribute_is_set_on_the_copy_only_where_asked():
    text = LPF.read_text() if LPF.is_file() else pytest.skip("fixture missing")
    fps = {f["ref"]: f for f in fd.read_footprints(text)}
    assert not any(f["dnp"] for f in fps.values())
    annotated, info = fd.annotate_for_assembly(text, "F", "x", {"R2"})
    after = {f["ref"]: f for f in fd.read_footprints(annotated)}
    assert [r for r, f in after.items() if f["dnp"]] == ["R2"]
    assert info["dnp"] == ["R2"]
    assert all(f["ref_on_fab"] for f in after.values())
    assert '"Cmts.User"' in annotated and '"Cmts.User"' not in text


def test_kicads_int_max_minimum_is_not_a_dimension():
    assert fd._mm("0.3000 mm") == 0.3
    assert fd._mm("2147.4836 mm") is None and fd._mm(None) is None


# --- export_fab_package ------------------------------------------------------


def _fab(pro: Path, out: Path, **kw) -> dict:
    from kicad_mcp.tools import fab
    return fab.export_fab_package(str(pro), str(out), include_3d=False, **kw)


def test_fab_package_default_has_no_drawings_and_opt_in_adds_only_them(tmp_path, cli):
    pro = _stage_lpf(tmp_path)
    base = _fab(pro, tmp_path / "base")
    assert "drawings" not in base
    base_manifest = (tmp_path / "base" / "manifest.json").read_text()
    assert "drawings" not in json.loads(base_manifest)
    assert "assembly" not in base_manifest and "fab_drawing" not in base_manifest
    assert not {f["category"] for f in base["files"]} & {"drawings"}

    res = _fab(pro, tmp_path / "fab", drawings=["fab", "assembly", "bogus"],
               fab_profile="jlcpcb_2layer")
    assert res["ok"], res["errors"]
    assert any("unknown drawings ['bogus']" in w for w in res["warnings"])

    def files(r):
        return {f["path"]: f["category"] for f in r["files"]}

    added = {p: c for p, c in files(res).items() if p not in files(base)}
    assert added == {"assembly_top.pdf": "drawings", "fab_drawing.pdf": "drawings"}
    assert {p: c for p, c in files(res).items() if p not in added} == files(base)
    manifest = json.loads(Path(res["manifest_path"]).read_text())
    assert manifest["drawings"] == res["drawings"]
    assert list(res["drawings"]) == ["assembly", "fab"]
    assert res["drawings"]["assembly"]["sides"]["top"]["missing"] == []
    assert res["drawings"]["fab"]["fab_profile"]["key"] == "jlcpcb_2layer"
    assert "files" not in res["drawings"]["fab"]
    for f in manifest["files"]:
        if f["path"] in added:
            data = (tmp_path / "fab" / f["path"]).read_bytes()
            assert f["sha256"] == hashlib.sha256(data).hexdigest()
    readme = (tmp_path / "fab" / "README.md").read_text()
    assert "### `drawings` — 2 files" in readme and "(no description)" not in readme
