"""SR-2555 (fab-bundle part) — the fab bundle names the stackup and tells the
person placing the order which one to select.

``jlcpcb_4layer`` defaults to JLC04161H-3313 (SR-2567); JLCPCB builds
JLC04161H-7628 when an order names no stackup, and a 50 ohm trace sized on
the first is about 76 ohm on the second. Before this the name was on
``build_project``'s result only: ``manifest.json`` had no stackup key and the
bundle carried no order instruction.

The name is not stored in the project. It is read back from the board: the
``(stackup)`` in the ``.kicad_pcb`` compared layer for layer with the
published catalog — so a board the catalog does not describe is reported as
undetermined, never as its nearest entry.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import zipfile
from pathlib import Path

import pytest

from kicad_mcp import fab_stackup as fs
from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring import fab_stackup_catalog as cat
from kicad_mcp.authoring.pcb_writer import parse_spec

REPO_ROOT = Path(__file__).resolve().parent.parent
LPF = REPO_ROOT / "examples" / "phase_8" / "two_stage_lpf.kicad_pcb"
NOTE = "STACKUP_ORDER_NOTE.txt"


def _spec(layers: int | None, **board) -> dict:
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"},
                  {"ref": "R2", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "RF", "nodes": [["R1", "1"]]},
                 {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"]]}],
    }
    if layers is not None:
        spec["board"] = {"layers": layers, "size_mm": [30.0, 20.0], **board}
    return spec


def _board(tmp_path: Path, name: str, layers: int | None, **board) -> Path:
    pcb = tmp_path / f"{name}.kicad_pcb"
    build_pcb(parse_spec(_spec(layers, **board)), pcb)
    return pcb


# --- the catalog knows what each fab builds unasked ---------------------------


def test_every_fab_and_layer_count_has_one_sourced_default():
    groups: dict[tuple[str, int], list[cat.CatalogStackup]] = {}
    for e in cat.load_catalog().values():
        groups.setdefault((e.fab, e.layers), []).append(e)
    for key, entries in groups.items():
        defaults = [e for e in entries if e.fab_default]
        assert len(defaults) == 1, (key, [e.name for e in defaults])
        assert defaults[0].fab_default_basis, key
        assert defaults[0].source_url.startswith("https://")
        assert all(e.fab_default_basis is None
                   for e in entries if not e.fab_default), key
    jlc4 = next(e for e in groups[("jlcpcb", 4)] if e.fab_default)
    assert jlc4.name == "JLC04161H-7628" and jlc4.fab_name == "JLCPCB"
    assert "No requirement Stackup" in jlc4.fab_default_basis


# --- the record, from a board file alone --------------------------------------


def test_default_jlc_4layer_board_is_named_and_must_be_selected(tmp_path):
    rec = fs.stackup_record(_board(tmp_path, "jlc4", 4,
                                   fab_profile="jlcpcb_4layer"))
    assert rec["determined"] is True and rec["status"] == "exact"
    assert rec["name"] == "JLC04161H-3313"
    assert rec["determined_by"] == "board_file_match"
    assert (rec["fab"], rec["fab_name"]) == ("jlcpcb", "JLCPCB")
    assert rec["copper_layers"] == 4
    assert rec["select_at_order"] is True
    default = rec["fab_default"]
    assert default["name"] == "JLC04161H-7628"
    assert default["is_board_stackup"] is False
    assert {(d["layer"], d["board"], d["catalog"])
            for d in default["differs_in"]} >= {
        ("dielectric 1", 0.0994, 0.2104), ("dielectric 1", 4.1, 4.4)}
    # the catalog entry's table rides along
    table = rec["catalog"]
    assert table["finished_thickness_mm"] == 1.6
    assert table["thickness_tolerance_mm"] == 0.16
    assert table["source_url"] == "https://jlcpcb.com/impedance"
    assert [(r["name"], r["thickness_mm"]) for r in table["layer_rows"]] == [
        ("F.Cu", 0.035), ("dielectric 1", 0.0994), ("In1.Cu", 0.0152),
        ("dielectric 2", 1.265), ("In2.Cu", 0.0152), ("dielectric 3", 0.0994),
        ("B.Cu", 0.035)]
    # what the fab default does to a 50 ohm trace
    [ref] = rec["impedance"]["reference"]
    assert (ref["layer"], ref["kind"], ref["target_ohm"]) == (
        "F.Cu", "microstrip", 50.0)
    # SR-3037: 0.149 mm / 75.8 ohm / 0.350 mm while the note read IPC-2141A.
    # SR-3120: 0.175 mm / 71.9 ohm / 0.372 mm as bare copper; the board now
    # declares JLCPCB's solder mask and the line is priced under it.
    assert ref["impedance_basis"] == "masked"
    assert ref["bare_ohm"] == pytest.approx(53.2, abs=0.2)
    assert ref["width_mm"] == pytest.approx(0.155, abs=0.001)
    assert ref["on"]["JLC04161H-7628"] == pytest.approx(71.5, abs=0.5)
    assert ref["width_for_target_on"]["JLC04161H-7628"] == pytest.approx(
        0.348, abs=0.002)
    [w] = fs.order_warnings(rec)
    assert "select JLC04161H-3313 when ordering" in w
    assert "JLCPCB builds JLC04161H-7628" in w and "71.5 ohm" in w


def test_a_board_on_the_fab_default_carries_no_warning(tmp_path):
    rec = fs.stackup_record(_board(tmp_path, "k7628", 4,
                                   fab_profile="jlcpcb_4layer",
                                   fab_stackup="JLC04161H-7628"))
    assert rec["determined"] and rec["name"] == "JLC04161H-7628"
    assert rec["select_at_order"] is False
    assert rec["fab_default"]["is_board_stackup"] is True
    assert fs.order_warnings(rec) == []
    note = fs.render_order_note(rec, "k7628")
    assert "STACKUP:  JLC04161H-7628" in note
    assert "SELECT THIS STACKUP" not in note


def test_six_layer_default_names_the_no_requirement_build(tmp_path):
    rec = fs.stackup_record(_board(tmp_path, "jlc6", 6,
                                   fab_profile="jlcpcb_6layer"))
    assert rec["name"] == "JLC06161H-3313" and rec["select_at_order"]
    assert rec["fab_default"]["name"] == "JLC-6L-1.6-no-requirement"
    # the two differ only in the centre prepreg: the top-layer trace does not
    # move, and the warning does not invent a shift
    assert rec["impedance"]["reference"][0]["on"][
        "JLC-6L-1.6-no-requirement"] == pytest.approx(50.0, abs=0.1)
    assert [d["layer"] for d in rec["fab_default"]["differs_in"]] == [
        "dielectric 3"]
    [w] = fs.order_warnings(rec)
    assert "select JLC06161H-3313" in w and "is unchanged" in w


def test_an_unpublished_stackup_is_undetermined_not_its_nearest(tmp_path):
    rec = fs.stackup_record(_board(tmp_path, "gen4", 4))   # the generic table
    assert rec["determined"] is False and rec["status"] == "nearest"
    assert rec["name"] is None and rec["select_at_order"] is False
    assert rec["nearest"]["name"] == "JLC04161H-3313"
    assert rec["nearest"]["deltas"]
    assert "could not be determined" in rec["detail"]
    # both things the fab could build instead are priced
    # (SR-3120: the generic board declares no mask, so its 0.163 mm line is 50
    # ohm BARE; on the two JLCPCB stackups the same copper is under JLCPCB's
    # mask — 51.8 / 73.9 ohm before the catalog carried it — and the note says
    # the two are not on the same footing)
    assert rec["impedance"]["impedance_basis"] == "bare_copper"
    assert rec["impedance"]["on_basis"] == {"JLC04161H-3313": "masked",
                                            "JLC04161H-7628": "masked"}
    on = rec["impedance"]["reference"][0]["on"]
    assert on["JLC04161H-3313"] == pytest.approx(48.8, abs=0.5)
    assert on["JLC04161H-7628"] == pytest.approx(70.2, abs=0.5)
    assert "declares no solder mask, so its own figure is bare" in " ".join(
        fs.render_order_note(rec, "gen4").split())
    [w] = fs.order_warnings(rec)
    assert "could not be determined" in w and "JLC04161H-3313" in w
    note = fs.render_order_note(rec, "gen4")
    assert "THE FAB STACKUP FOR THIS BOARD COULD NOT BE DETERMINED." in note
    assert "Nearest published stackup: JLC04161H-3313" in note
    assert "JLCPCB builds JLC04161H-7628 for an order that names no" in note


def test_a_board_with_no_stackup_block_says_so(tmp_path):
    rec = fs.stackup_record(_board(tmp_path, "bare", None))
    assert rec["determined"] is False and rec["status"] == "no_stackup"
    assert rec["copper_layers"] == 2
    assert "declares no (stackup)" in rec["detail"]
    # nothing on a 2-layer board without an impedance class depends on it
    assert fs.order_warnings(rec) == []
    assert "COULD NOT BE DETERMINED" in fs.render_order_note(rec, "bare")


def test_fab_profile_narrows_the_comparison(tmp_path):
    pcb = _board(tmp_path, "jlc4", 4, fab_profile="jlcpcb_4layer")
    rec = fs.stackup_record(pcb, "jlcpcb_4layer")
    assert rec["name"] == "JLC04161H-3313"
    assert rec["compared_with"] == "fab profile jlcpcb_4layer"
    # the same layers are not a stackup OSH Park publishes
    rec = fs.stackup_record(pcb, "oshpark_4layer")
    assert rec["determined"] is False and rec["name"] is None
    assert rec["nearest"]["name"] == "OSHPark-4L-FR408HR"
    # an unknown profile is noted, not fatal
    rec = fs.stackup_record(pcb, "no_such_fab")
    assert rec["name"] == "JLC04161H-3313"
    assert any("no_such_fab" in n for n in rec["notes"])


def test_the_order_note_for_a_default_jlc_4layer_board(tmp_path):
    rec = fs.stackup_record(_board(tmp_path, "jlc4", 4,
                                   fab_profile="jlcpcb_4layer"))
    note = fs.render_order_note(rec, "jlc4")
    lines = note.splitlines()
    assert lines[0] == "STACKUP ORDER NOTE - jlc4"
    assert lines[3] == "SELECT THIS STACKUP WHEN ORDERING:  JLC04161H-3313"
    assert "NOT what JLCPCB builds" in note
    assert "IF THE FAB DEFAULT (JLC04161H-7628) IS BUILT INSTEAD:" in note
    assert "on JLC04161H-7628: 71.5 ohm  (50 ohm there needs 0.348 mm)" in note
    assert "is 0.155 mm wide on this board's stackup (under" in note   # SR-3120
    assert "solder mask: 0.01524 mm over the copper, 0.03048 mm over the" in note
    assert "dielectric 1 thickness_mm: this board 0.0994, JLC04161H-7628 0.2104" in note
    assert "source: https://jlcpcb.com/impedance (retrieved 2026-12-24)" in note
    assert "finished thickness 1.6 mm +/- 0.16 mm" in note
    assert "Controlled-impedance net classes declared in the project: none." in note
    assert max(len(ln) for ln in lines) <= 78
    assert fs.readme_lines(rec)[2].startswith(
        "**Select `JLC04161H-3313` when ordering.**")


# --- kicad-cli: the bundle and the MCP tool -----------------------------------


def _cli():
    from kicad_mcp.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


def _call(tool: str, args: dict) -> dict:
    from kicad_mcp.server import mcp
    res = asyncio.run(mcp.call_tool(tool, args))
    return res[1] if isinstance(res, tuple) else json.loads(res[0].text)


@pytest.fixture(scope="module")
def jlc4_bundle(tmp_path_factory) -> tuple[dict, dict, Path]:
    """build_project -> export_fab_package, both through the registered MCP
    server, on a default ``jlcpcb_4layer`` board."""
    _cli()
    tmp = tmp_path_factory.mktemp("bundle_2555")
    built = _call("build_project", {
        "spec": _spec(4, fab_profile="jlcpcb_4layer"),
        "out_dir": str(tmp / "proj"), "project_name": "jlc4"})
    res = _call("export_fab_package", {
        "project": str(tmp / "proj" / "jlc4.kicad_pro"),
        "out_dir": str(tmp / "fab"), "include_3d": False, "zip_bundle": True})
    return built, res, tmp / "fab"


def test_tool_result_names_the_stackup_the_build_named(jlc4_bundle):
    built, res, _ = jlc4_bundle
    assert res["ok"], res["errors"]
    st = res["stackup"]
    assert built["stackup"]["entry"] == st["name"] == "JLC04161H-3313"
    assert st["determined"] and st["select_at_order"]
    assert st["fab_default"]["name"] == "JLC04161H-7628"
    assert st["order_note"] == NOTE
    [w] = [w for w in res["warnings"] if w.startswith("stackup: ")]
    assert "select JLC04161H-3313 when ordering" in w and "71.5 ohm" in w
    assert st["warnings"] == [w.removeprefix("stackup: ")]


def test_manifest_note_readme_and_zip_all_carry_it(jlc4_bundle):
    _, res, out = jlc4_bundle
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["stackup"] == res["stackup"]
    assert manifest["stackup"]["catalog"]["finished_thickness_mm"] == 1.6
    assert len(manifest["stackup"]["catalog"]["layer_rows"]) == 7
    [f] = [f for f in manifest["files"] if f["category"] == "stackup"]
    assert f["path"] == NOTE and f["size_bytes"] > 0
    note = (out / NOTE).read_text()
    assert "SELECT THIS STACKUP WHEN ORDERING:  JLC04161H-3313" in note
    assert "on JLC04161H-7628: 71.5 ohm" in note
    readme = (out / "README.md").read_text()
    assert "## Stackup" in readme and "### `stackup`" in readme
    assert "**Select `JLC04161H-3313` when ordering.**" in readme
    assert readme.index("## Stackup") < readme.index("## Contents")
    with zipfile.ZipFile(res["zip_path"]) as zf:
        assert NOTE in zf.namelist()
        assert zf.read(NOTE).decode() == note
        assert json.loads(zf.read("manifest.json"))["stackup"]["name"] == (
            "JLC04161H-3313")


def test_tool_lists_impedance_classes_and_says_a_solved_laminate_is_unlisted(
        tmp_path):
    """``impedance_solve: "height"`` back-solves the dielectric heights, so the
    board is no longer the published entry it started from: the bundle lists
    the class (target, layer, width) and says the stackup is undetermined."""
    _cli()
    _call("build_project", {
        "spec": _spec(4, fab_profile="jlcpcb_4layer", controlled_impedance=True,
                      impedance_solve="height",
                      impedance_targets=[{"net": "RF", "z0": 50,
                                          "width_mm": 0.2}]),
        "out_dir": str(tmp_path / "proj"), "project_name": "ci",
        "sheet_layout": "search"})          # #366: the board has the spec's net names
    res = _call("export_fab_package", {
        "project": str(tmp_path / "proj" / "ci.kicad_pro"),
        "out_dir": str(tmp_path / "fab"), "include_3d": False,
        "fab_profile": "jlcpcb_4layer"})
    st = res["stackup"]
    assert st["determined"] is False and st["status"] == "nearest"
    assert st["fab_profile"] == "jlcpcb_4layer"
    [c] = st["impedance"]["classes"]
    assert (c["net_class"], c["kind"], c["layer"], c["width_mm"],
            c["target_ohm"], c["nets"]) == (
        "Z50_RF", "single", "F.Cu", 0.2, 50.0, ["RF"])
    assert c["board_ohm"] == pytest.approx(50.0, abs=0.5)
    # SR-3120: the height is solved under JLCPCB's mask, so the same 0.2 mm trace
    # on the fab default reads under it too (67.9 ohm as bare copper)
    assert c["impedance_basis"] == "masked" and c["bare_ohm"] > 51.5
    assert c["on"]["JLC04161H-7628"] == pytest.approx(64.8, abs=0.5)
    assert any(w.startswith("stackup: ") and "could not be determined" in w
               for w in res["warnings"])
    note = (tmp_path / "fab" / NOTE).read_text()
    assert "Z50_RF (single): target 50 ohm, layer F.Cu, width 0.2 mm" in note
    manifest = json.loads(Path(res["manifest_path"]).read_text())
    assert manifest["stackup"]["impedance"]["classes"] == [c]


def test_tool_says_so_when_an_older_board_states_no_stackup(tmp_path):
    """The committed 2-layer LPF predates the catalog and has no (stackup):
    manifest and result say the name is unknown instead of omitting the key."""
    _cli()
    if not LPF.is_file():
        pytest.skip(f"fixture missing: {LPF}")
    for ext in (".kicad_pcb", ".kicad_sch", ".kicad_pro"):
        shutil.copy(LPF.with_suffix(ext), tmp_path / f"lpf{ext}")
    res = _call("export_fab_package", {
        "project": str(tmp_path / "lpf.kicad_pro"),
        "out_dir": str(tmp_path / "fab"), "include_3d": False})
    st = res["stackup"]
    assert st["determined"] is False and st["status"] == "no_stackup"
    assert st["name"] is None and "declares no (stackup)" in st["detail"]
    assert not [w for w in res["warnings"] if w.startswith("stackup: ")]
    manifest = json.loads(Path(res["manifest_path"]).read_text())
    assert manifest["stackup"]["determined"] is False
    assert "COULD NOT BE DETERMINED" in (tmp_path / "fab" / NOTE).read_text()
    assert "**NOT DETERMINED**" in (tmp_path / "fab" / "README.md").read_text()


def test_a_record_that_cannot_be_built_is_recorded_not_swallowed(
        tmp_path, monkeypatch):
    from kicad_mcp.manufacturing import FabPackage

    monkeypatch.setattr(fs, "stackup_record", lambda *_a, **_k: 1 / 0)
    pkg = FabPackage(project_name="x", out_dir=tmp_path,
                     manifest_path=tmp_path / "manifest.json")
    assert fs.add_to_package(pkg, tmp_path / "x.kicad_pcb", tmp_path,
                             fab_profile=None, project_name="x") is None
    assert pkg.stackup["determined"] is False
    assert pkg.stackup["status"] == "error"
    assert "ZeroDivisionError" in pkg.stackup["detail"]
    # SR-3354: an exception the record does not expect is also marked as a defect
    assert pkg.stackup["check_error"]["type"] == "ZeroDivisionError"
    assert pkg.warnings[0] == f"stackup: {pkg.stackup['detail']}"
    assert len(pkg.warnings) == 2 and "defect in the check" in pkg.warnings[1]
    assert pkg.to_dict()["stackup"] == pkg.stackup
    assert fs.readme_lines(pkg.stackup)[2].startswith("**NOT DETERMINED**")
