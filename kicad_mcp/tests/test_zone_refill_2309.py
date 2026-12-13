"""SR-2309 — the fab export's plot-time zone refill is measured against the stored fill.

``--check-zones`` stays the default (SilkRoute-emitted boards have unfilled zones;
rerouted ones can carry stale fills), but ``export_fab_package`` now plots the stored
fill too, reports the per-layer difference as ``zone_refill``, warns when a STORED pour
was changed, and ships the stored fill unchanged under ``refill_zones=False``.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.zone_refill import compare_copper, copper_gerbers, refill_warning

pytest.importorskip("gerbonara")

REFS = Path(__file__).parent / "datasets" / "hand_authored_references"
FILLED = REFS / "tps25810"   # every zone carries a current stored fill
UNFILLED = REFS / "lt8640s"  # zones with no stored fill, as build_project emits them

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


# --- synthetic gerbers ------------------------------------------------------------

def _square(x0: float, y0: float, x1: float, y1: float) -> str:
    f = lambda v: f"{round(v * 1e6):d}"  # noqa: E731 — 4.6 mm format
    return (f"G36*\nX{f(x0)}Y{f(y0)}D02*\nX{f(x1)}Y{f(y0)}D01*\n"
            f"X{f(x1)}Y{f(y1)}D01*\nX{f(x0)}Y{f(y1)}D01*\nX{f(x0)}Y{f(y0)}D01*\nG37*\n")


def _gerber(path: Path, layer: str, *squares: tuple[float, float, float, float]) -> None:
    n, side = layer.split(",")
    body = "".join(_square(*s) for s in squares)
    path.write_text(
        f"%TF.FileFunction,Copper,{n},{side}*%\n%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n"
        f"G01*\n{body}M02*\n")


def _pair(tmp_path: Path, stored: dict, refilled: dict) -> tuple[Path, Path]:
    a, b = tmp_path / "stored", tmp_path / "refilled"
    a.mkdir(), b.mkdir()
    for d, layers in ((a, stored), (b, refilled)):
        for i, (layer, squares) in enumerate(layers.items()):
            _gerber(d / f"cu{i}.gbr", layer, *squares)
    return a, b


def test_copper_layers_are_found_by_file_function(tmp_path: Path):
    a, _ = _pair(tmp_path, {"L1,Top": [(0, 0, 10, 10)], "L2,Bot": []}, {})
    (a / "silk.gbr").write_text("%TF.FileFunction,Legend,Top*%\nM02*\n")
    assert sorted(copper_gerbers(a)) == ["L1,Top", "L2,Bot"]


def test_identical_plots_are_unchanged(tmp_path: Path):
    a, b = _pair(tmp_path, {"L1,Top": [(0, 0, 10, 10)]}, {"L1,Top": [(0, 0, 10, 10)]})
    got = compare_copper(a, b)
    assert got["changed"] is False
    assert got["layers"]["L1,Top"]["stored"]["region_area_mm2"] == pytest.approx(100.0)


def test_filler_jitter_stays_under_the_tolerance(tmp_path: Path):
    # 0.0005 mm on one side of a 100 mm square: 0.05 mm² — the SR-873 class of noise.
    a, b = _pair(tmp_path, {"L1,Top": [(0, 0, 100, 100)]},
                 {"L1,Top": [(0, 0, 100, 100.0004)]})
    assert compare_copper(a, b)["changed"] is False


def test_a_pour_pushed_toward_the_edge_is_changed_and_warned(tmp_path: Path):
    # Discovery's shape: the refilled pour reaches 0.575 mm further on every side.
    a, b = _pair(tmp_path, {"L1,Top": [(1.075, 1.075, 148.925, 98.925)]},
                 {"L1,Top": [(0.5, 0.5, 149.5, 99.5)]})
    got = compare_copper(a, b)
    lay = got["layers"]["L1,Top"]
    assert got["changed"] is True and got["changed_layers"] == ["L1,Top"]
    assert lay["extent_growth_mm"] == pytest.approx([0.575] * 4)
    assert lay["area_delta_mm2"] > 100
    w = refill_warning({"checked": True, **got}, "board.kicad_pcb")
    assert w and "L1,Top" in w and "+0.575 mm" in w and "refill_zones=False" in w


def test_materialising_an_unfilled_layer_is_not_warned(tmp_path: Path):
    a, b = _pair(tmp_path, {"L1,Top": [(0, 0, 10, 10)], "L2,Bot": []},
                 {"L1,Top": [(0, 0, 10, 10)], "L2,Bot": [(0, 0, 10, 10)]})
    got = compare_copper(a, b)
    assert got["changed_layers"] == ["L2,Bot"]
    assert refill_warning({"checked": True, **got}, "b.kicad_pcb") is None


def test_unchecked_delta_never_warns():
    assert refill_warning(None, "b") is None
    assert refill_warning({"checked": False, "changed": True}, "b") is None


# --- through kicad-cli ------------------------------------------------------------

def _stage(src_dir: Path, dst: Path) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    for p in src_dir.glob("good_placement.kicad_*"):
        shutil.copy(p, dst / p.name)
    return dst / "good_placement.kicad_pcb"


@needs_cli
def test_check_zones_flag_follows_the_argument(tmp_path: Path):
    from kicad_mcp.cli import KiCadCli

    pcb = _stage(FILLED, tmp_path / "b")
    cli = KiCadCli()
    assert "--check-zones" in cli.export_gerbers(pcb, tmp_path / "on").command
    off = cli.export_gerbers(pcb, tmp_path / "off", check_zones=False)
    assert "--check-zones" not in off.command


@needs_cli
@pytest.mark.parametrize("ref, stored_fill, changed", [
    (FILLED, True, False),    # fills are current: the refill reproduces them
    (UNFILLED, False, True),  # the refill IS the pour — expected, never warned
])
def test_refill_delta_on_reference_boards(
    tmp_path: Path, ref: Path, stored_fill: bool, changed: bool,
):
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.zone_refill import refill_delta

    pcb = _stage(ref, tmp_path / "b")
    cli = KiCadCli()
    assert cli.export_gerbers(pcb, tmp_path / "g").ok
    got = refill_delta(cli, pcb, tmp_path / "g")
    assert got["checked"] and got["stored_fill_present"] is stored_fill
    assert got["changed"] is changed, got["changed_layers"]
    assert refill_warning(got, pcb.name) is None


@needs_cli
def test_fab_package_warns_on_a_stale_fill_and_can_ship_the_stored_one(tmp_path: Path):
    """A stale stored fill — the zone clearance was widened after the fill was saved —
    is what a released third-party board looks like to the refill."""
    from kicad_mcp.manufacturing import export_fab_package

    pcb = _stage(FILLED, tmp_path / "proj")
    text = pcb.read_text()
    stale, n = re.subn(r"(\(connect_pads[^)]*?\(clearance )0\.5\)", r"\g<1>1.5)", text)
    assert n >= 1
    pcb.write_text(stale)

    pkg = export_fab_package(pcb, tmp_path / "out", include_3d=False, bom_variants=["raw"])
    zr = pkg.zone_refill
    assert zr["refill_zones"] is True and zr["checked"] is True
    assert zr["changed"] is True and "L1,Top" in zr["changed_layers"]
    assert zr["layers"]["L1,Top"]["area_delta_mm2"] < 0  # wider clearance → less copper
    assert any("refill_zones=False" in w for w in pkg.warnings), pkg.warnings
    assert pkg.to_dict()["zone_refill"] == zr

    kept = export_fab_package(pcb, tmp_path / "kept", include_3d=False,
                              bom_variants=["raw"], refill_zones=False)
    assert kept.zone_refill["refill_zones"] is False
    assert not any("SR-2309" in w for w in kept.warnings)
    # The kept gerbers ARE the stored-fill plot the comparison was made against
    # (no-refill plots are reproducible; refills are not, SR-873).
    stored = compare_copper(tmp_path / "kept" / "gerbers", tmp_path / "out" / "gerbers")
    assert stored["layers"]["L1,Top"]["stored"] == zr["layers"]["L1,Top"]["stored"]
    assert stored["layers"]["L1,Top"]["changed"] is True
