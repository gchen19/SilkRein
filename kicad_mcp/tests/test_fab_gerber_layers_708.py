"""#708 — the gerbers are the fab layers, drills are split by plating, and the
export itself says when the board uses a layer that got no gerber.

Before: every declared layer was plotted, plated and non-plated holes shared one
``MixedPlating`` file, and a board with pads on ``F.Paste`` and no paste gerber
exported with ``ok`` true and no word about it.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core import gerber_layers as gl
from silkrein.core.cli import KiCadCli
from silkrein.fab import fab_gerber_layers as fgl
from silkrein.fab.drill_census import excellon_plating
from silkrein.fab.fab_completeness import check_fab_package
from silkrein.fab.manufacturing import export_fab_package

HERE = Path(__file__).resolve().parent
DIVIDER = HERE.parent / "examples/phase_4b_2"
LADDER = HERE / "fixtures/autoroute_2105/decap_ladder.kicad_pcb"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

NOTE = ('\t(gr_text "stiffener here" (at 100 47 0) (layer "Dwgs.User")\n'
        "\t\t(effects (font (size 1 1) (thickness 0.15))))\n")


# --- the layer list -------------------------------------------------------------


def test_the_layer_list_is_the_fab_layers_plus_what_is_asked_for():
    (flag, listed), wanted = gl.layer_args(["F.Fab", "F.Cu"]), listed_fab()
    assert flag == "--layers"
    assert set(listed.split(",")) == wanted | {"F.Fab"}
    assert listed.split(",").count("F.Cu") == 1
    assert gl.layer_args(["all", "F.Fab"]) == []       # KiCad's own default: every layer


def listed_fab() -> set[str]:
    return {"F.Cu", "B.Cu", *(f"In{i}.Cu" for i in range(1, 31)), "F.Mask", "B.Mask",
            "F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "Edge.Cuts"}


# --- the check, on files written here -------------------------------------------


def _gerbers(folder: Path, functions: dict[str, str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, fn in functions.items():
        (folder / name).write_text(f"%TF.FileFunction,{fn}*%\n%FSLAX46Y46*%\n%MOMM*%\nM02*\n")
    return folder


LADDER_FILES = {"b-F_Cu.gtl": "Copper,L1,Top", "b-B_Cu.gbl": "Copper,L2,Bot",
                "b-F_Mask.gts": "Soldermask,Top", "b-F_Silkscreen.gto": "Legend,Top",
                "b-Edge_Cuts.gm1": "Profile,NP"}


def _pkg() -> SimpleNamespace:
    return SimpleNamespace(gerber_layers=None, warnings=[])


def test_a_used_layer_without_a_gerber_is_warned_about_with_its_cause(tmp_path):
    pkg = _pkg()
    fgl.add_to_package(pkg, LADDER, _gerbers(tmp_path, LADDER_FILES))
    assert pkg.gerber_layers["ok"] is False
    assert pkg.gerber_layers["missing"] == [
        {"layer": "F.Paste", "used_by": {"pads": 14}, "declared": False}]
    (warning,) = pkg.warnings
    assert "14 pads on F.Paste and no F.Paste gerber" in warning
    assert "layer table has no F.Paste" in warning

    pkg = _pkg()
    fgl.add_to_package(pkg, LADDER, _gerbers(tmp_path, {"b-F_Paste.gtp": "Paste,Top"}))
    assert pkg.gerber_layers["ok"] is True and pkg.warnings == []


def test_a_check_that_cannot_run_says_so_and_does_not_raise(tmp_path):
    pkg = _pkg()
    fgl.add_to_package(pkg, tmp_path / "gone.kicad_pcb", _gerbers(tmp_path / "g", LADDER_FILES))
    assert pkg.gerber_layers["checked"] is False and "ok" not in pkg.gerber_layers
    assert any("gerber layer check failed" in w for w in pkg.warnings)


# --- through kicad-cli ------------------------------------------------------------


@pytest.fixture
def divider(tmp_path) -> Path:
    """The committed divider, emitted before #105 (pads on ``F.Paste``, no such
    layer in its table), with a note on ``Dwgs.User``."""
    src = tmp_path / "src"
    src.mkdir()
    for f in DIVIDER.glob("voltage_divider.kicad_*"):
        shutil.copy(f, src)
    pcb = src / "voltage_divider.kicad_pcb"
    text = pcb.read_text()
    assert '"F.Paste" user' not in text and '"F.Cu" "F.Paste" "F.Mask"' in text
    text = text.replace('\t\t(27 "Margin" user)\n',
                        '\t\t(17 "Dwgs.User" user "User.Drawings")\n\t\t(27 "Margin" user)\n')
    pcb.write_text(text.rstrip().removesuffix(")") + NOTE + ")\n")
    return pcb


def _export(pcb: Path, out: Path, **kw):
    return export_fab_package(pcb, out, include_3d=False, **kw)


def _layers(pkg, category: str = "gerbers") -> set[str]:
    return {Path(f.path).stem.rsplit("-", 1)[1] for f in pkg.file_by_category(category)
            if not f.path.endswith(".gbrjob")}


FAB_FILES = {"F_Cu", "B_Cu", "F_Mask", "B_Mask", "F_Silkscreen", "B_Silkscreen", "Edge_Cuts"}


@needs_cli
def test_the_export_warns_about_its_missing_paste_gerber(divider, tmp_path):
    out = tmp_path / "fab"
    # An earlier export's paste gerber in the folder must not stand in for one.
    _gerbers(out / "gerbers", {"oldrev-F_Paste.gtp": "Paste,Top"})
    pkg = _export(divider, out)
    assert _layers(pkg) == FAB_FILES
    assert [m["layer"] for m in pkg.gerber_layers["missing"]] == ["F.Paste"]
    assert any("no F.Paste gerber was written" in w for w in pkg.warnings)
    assert pkg.gerber_layers["not_plotted"] == {"Dwgs.User": 1}
    assert any("Dwgs.User (1)" in w and "extra_gerber_layers" in w for w in pkg.warnings)
    manifest = json.loads(pkg.manifest_path.read_text())
    assert manifest["gerber_layers"] == pkg.gerber_layers


@needs_cli
def test_other_layers_are_plotted_when_named(divider, tmp_path):
    pkg = _export(divider, tmp_path / "a", extra_gerber_layers=["F.Fab", "Dwgs.User", "F.Bogus"])
    assert _layers(pkg) == FAB_FILES | {"F_Fab", "User_Drawings"}
    row = pkg.gerber_layers
    assert row["extra"] == ["Dwgs.User", "F.Fab"] and row["not_plotted"] == {}
    assert row["unknown_layers"] == ["F.Bogus"]        # kicad-cli skips it at exit 0
    assert any("F.Bogus" in w for w in pkg.warnings)

    pkg = _export(divider, tmp_path / "b", extra_gerber_layers=["all"])
    assert _layers(pkg) >= FAB_FILES | {"F_Courtyard", "B_Fab", "Margin", "User_Drawings"}
    assert pkg.gerber_layers["unknown_layers"] == []


@needs_cli
@pytest.mark.parametrize(("method", "extra"), [("v_score", {"User_Comments"}),
                                               ("mouse_bites", set())])
def test_a_panel_keeps_its_score_lines_and_splits_its_drills(divider, tmp_path, method, extra):
    pkg = _export(divider, tmp_path / "fab", panel={
        "rows": 1, "cols": 2, "rail_mm": 5, "break_method": method})
    assert _layers(pkg, "panel_gerbers") == FAB_FILES | extra
    assert [m["layer"] for m in pkg.gerber_layers["panel"]["missing"]] == ["F.Paste"]
    hits = {p.name.rsplit("-", 1)[1]: excellon_plating(p)
            for p in (pkg.out_dir / "panel/drill").glob("*.drl")}
    assert set(hits) == {"PTH.drl", "NPTH.drl"}
    assert hits["NPTH.drl"]["nonplated_hits"] > 0      # rail tooling holes at least
    assert hits["NPTH.drl"]["plated_hits"] == hits["PTH.drl"]["nonplated_hits"] == 0


@needs_cli
def test_a_split_package_passes_the_board_comparison(divider, tmp_path):
    """The readers take the two files, an NPTH one with no hits included, and one
    merged file is still there for a caller that asks for it."""
    cli = KiCadCli()
    pcb = divider
    pcb.write_text(pcb.read_text().replace(
        '\t\t(27 "Margin" user)\n', '\t\t(13 "F.Paste" user)\n\t\t(27 "Margin" user)\n'))
    assert cli.export_gerbers(pcb, tmp_path / "gerbers").ok
    assert cli.export_drill(pcb, tmp_path / "drill").ok
    assert sorted(p.name for p in (tmp_path / "drill").iterdir()) == [
        "voltage_divider-NPTH.drl", "voltage_divider-PTH.drl"]
    by = {c["name"]: c["ok"] for c in check_fab_package(pcb, tmp_path)["checks"]}
    assert by["layers"] and by["drill_count_consistent"] and by["copper_layer_set"]

    assert cli.export_drill(pcb, tmp_path / "one", separate_plating=False).ok
    assert [p.name for p in (tmp_path / "one").iterdir()] == ["voltage_divider.drl"]
