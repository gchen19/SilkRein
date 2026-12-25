"""Issue SR-3466 — ``inspect_gerbers`` could not open an IFA board's own gerbers.

An ``openems_synthesize_ifa`` board plots F.Cu, B.Cu and Edge.Cuts (plus the
courtyards and margin, which are not board layers). gerbonara's
``LayerStack.from_files`` identifies layers from file names and refuses a set
with fewer than six identified layers ("Cannot figure out gerber file
mapping"), so ``inspect_gerbers`` / ``render_gerbers`` / ``diff_gerbers_vs_pcb``
all failed on these boards. ``gerber_inspect._open_stack`` now falls back to
the ``%TF.FileFunction`` attribute KiCad writes in every gerber (and its
Excellon comment twin), else KiCad's file naming. A normal stack still goes
through gerbonara's own identification.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

gerbonara = pytest.importorskip("gerbonara", reason="needs the 'gerber' extra")

from silkrein.fab import gerber_inspect as gi  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SOLAR_GERBER = REPO / "solar_charger" / "Gerber"

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not installed")


@pytest.fixture(scope="module")
def ifa_bundle(tmp_path_factory):
    """An emitted IFA board (writer only, no solve) and its gerbers + drill."""
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not installed")
    from silkrein.core.cli import KiCadCli

    from tests.test_openems_3396_counterpoise_inset import _emit, _result

    tmp = tmp_path_factory.mktemp("ifa3466")
    pcb = _emit(tmp, "ifa", _result())
    d = tmp / "gerbers"
    cli = KiCadCli()
    # every declared layer, as a bundle from before #708 (or another tool) has them
    assert cli.export_gerbers(pcb, d, check_zones=True, extra_layers=["all"]).ok
    assert cli.export_drill(pcb, d).ok
    return pcb, d


@needs_cli
def test_gerbonara_alone_refuses_the_ifa_stack(ifa_bundle):
    """The control: the pre-fix call still fails, so the test exercises SR-3466."""
    _, d = ifa_bundle
    files = gi._gather_fab_files(d)
    with pytest.raises(ValueError, match="Cannot figure out gerber file mapping"):
        gerbonara.LayerStack.from_files(files)


@needs_cli
def test_inspect_gerbers_opens_an_ifa_board(ifa_bundle):
    _, d = ifa_bundle
    res = gi.inspect_gerbers(d).to_dict()
    assert res["ok"], res["errors"]
    names = {li["name"]: li for li in res["layers"]}
    assert set(names) == {"F.Cu", "B.Cu", "Edge.Cuts"}
    assert res["copper_layer_count"] == 2
    assert names["F.Cu"]["file"] == "ifa-F_Cu.gtl"
    assert names["F.Cu"]["copper_area_mm2_approx"] > 0
    assert names["B.Cu"]["copper_area_mm2_approx"] > 0
    w, h = res["board_outline"]["size_mm"]
    assert w > 10 and h > 10
    assert res["drill_summary"]["total_hits"] >= 1
    # The note says where the map came from and what was left out.
    note = next(x for x in res["warnings"] if "%TF.FileFunction" in x)
    assert "ifa-F_Courtyard.gbr" in note and "ifa-Margin.gbr" in note


@needs_cli
def test_diff_gerbers_vs_pcb_on_an_ifa_board(ifa_bundle):
    pcb, d = ifa_bundle
    res = gi.diff_gerbers_vs_pcb(d, pcb).to_dict()
    assert not res["errors"], res["errors"]
    checks = {c["name"]: c for c in res["checks"]}
    assert checks["copper_layer_set"]["ok"], checks["copper_layer_set"]
    assert sorted(checks["copper_layer_set"]["detail"]["gerber"]) == ["B.Cu", "F.Cu"]
    assert res["ok"], res["checks"]


@needs_cli
def test_render_gerbers_on_an_ifa_board(ifa_bundle, tmp_path):
    pytest.importorskip("matplotlib")
    _, d = ifa_bundle
    res = gi.render_gerbers(d, label="ifa3466", root=tmp_path, dpi=60).to_dict()
    assert res["ok"], res["errors"]
    assert {"F.Cu", "B.Cu"} <= set(res["layers"])
    assert Path(res["composite"]).is_file()


def test_three_file_kicad_stack_without_protel_extensions(tmp_path):
    """F.Cu, B.Cu, Edge.Cuts alone — named ``.gbr`` so neither gerbonara's
    rules nor the Protel extensions identify them; the attributes do."""
    if not SOLAR_GERBER.is_dir():
        pytest.skip("solar_charger gerbers missing")
    for src, dst in (("F_Cu.gtl", "F_Cu.gbr"), ("B_Cu.gbl", "B_Cu.gbr"),
                     ("Edge_Cuts.gm1", "Edge_Cuts.gbr")):
        shutil.copy(SOLAR_GERBER / f"solar_charger-{src}", tmp_path / f"b-{dst}")
    res = gi.inspect_gerbers(tmp_path).to_dict()
    assert res["ok"], res["errors"]
    assert {li["name"] for li in res["layers"]} == {"F.Cu", "B.Cu", "Edge.Cuts"}
    assert res["board_outline"] is not None


def test_kicad_file_naming_is_the_fallback_without_attributes(tmp_path):
    """Strip the X2 headers: the ``<board>-F_Cu.gbr`` name still maps the layer."""
    if not SOLAR_GERBER.is_dir():
        pytest.skip("solar_charger gerbers missing")
    for src, dst in (("F_Cu.gtl", "F_Cu.gbr"), ("B_Cu.gbl", "B_Cu.gbr"),
                     ("Edge_Cuts.gm1", "Edge_Cuts.gbr")):
        text = (SOLAR_GERBER / f"solar_charger-{src}").read_text()
        text = "".join(ln for ln in text.splitlines(keepends=True)
                       if not ln.startswith("%TF."))
        (tmp_path / f"b-{dst}").write_text(text)
    res = gi.inspect_gerbers(tmp_path).to_dict()
    assert res["ok"], res["errors"]
    assert {li["name"] for li in res["layers"]} == {"F.Cu", "B.Cu", "Edge.Cuts"}


def test_a_stack_nothing_identifies_still_reports_gerbonaras_refusal(tmp_path):
    """No KiCad attribute and no KiCad name: the original refusal reaches the caller."""
    if not SOLAR_GERBER.is_dir():
        pytest.skip("solar_charger gerbers missing")
    text = (SOLAR_GERBER / "solar_charger-F_Cu.gtl").read_text()
    text = "".join(ln for ln in text.splitlines(keepends=True) if not ln.startswith("%TF."))
    (tmp_path / "mystery.gbr").write_text(text)
    res = gi.inspect_gerbers(tmp_path).to_dict()
    assert not res["ok"]
    assert "Cannot figure out gerber file mapping" in res["errors"][0]


def test_a_normal_stack_keeps_gerbonaras_map():
    """solar_charger's 4-layer stack opens through gerbonara, with no KiCad-map note."""
    if not SOLAR_GERBER.is_dir():
        pytest.skip("solar_charger gerbers missing")
    stack = gi._open_stack(SOLAR_GERBER)
    assert getattr(stack, "silkrein_layer_map", None) is None
    assert gi._layer_map_notes(stack) == []


@needs_cli
def test_the_default_layer_list_opens_too(ifa_bundle, tmp_path):
    """The fab layers alone (#708) are an even smaller stack: same layers read."""
    from kicad_mcp.cli import KiCadCli
    pcb, _ = ifa_bundle
    cli = KiCadCli()
    assert cli.export_gerbers(pcb, tmp_path).ok
    assert cli.export_drill(pcb, tmp_path).ok
    res = gi.inspect_gerbers(tmp_path).to_dict()
    assert res["ok"], res["errors"]
    assert {li["name"] for li in res["layers"]} == {"F.Cu", "B.Cu", "Edge.Cuts"}
    assert not any("skipped" in w for w in res["warnings"])
