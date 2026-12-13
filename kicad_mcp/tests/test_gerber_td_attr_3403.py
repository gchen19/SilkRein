"""Issue SR-3403 — gerbonara refused KiCad's ``%TD.AperFunction*%`` after ``%TD*%``.

KiCad 10 plots a footprint's ``fp_poly`` copper (every IFA board's radiator,
footprint ``AE1``) with a bare ``%TD*%`` before the region and a
``%TD.AperFunction*%`` after it. The bare one has already deleted the
attribute, and gerbonara 1.6 raises ``SyntaxError: Attempt to TD delete
previously undefined attribute`` — so ``refill_delta`` raised, and
``export_fab_package`` never measured the plot-time refill on an antenna board.

``silkroute.core.gerber_text`` drops exactly those no-op deletions before
gerbonara parses; every reader (``zone_refill``, ``copper_balance``,
``gerber_inspect``'s stack) goes through it.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

gerbonara = pytest.importorskip("gerbonara", reason="needs the 'gerber' extra")

from silkroute.core.gerber_text import (  # noqa: E402
    drop_undefined_attribute_deletes,
    open_gerber,
)

REPO = Path(__file__).resolve().parents[2]
SOLAR_GERBER = REPO / "solar_charger" / "Gerber"

#: The F.Cu fragment KiCad 10 writes for an IFA board's ``AE1`` radiator.
KICAD_FP_POLY = """\
%TF.GenerationSoftware,KiCad,Pcbnew,10.0.0*%
%TF.FileFunction,Copper,L1,Top*%
%TF.FilePolarity,Positive*%
%FSLAX46Y46*%
%MOMM*%
%LPD*%
G01*
%TA.AperFunction,Conductor*%
%ADD10C,0.200000*%
%TD*%
%TA.AperFunction,Conductor*%
%TO.N,RF_ANT*%
G36*
X1000000Y-1000000D02*
X2000000Y-1000000D01*
X2000000Y-2000000D01*
X1000000Y-1000000D01*
G37*
%TD.AperFunction*%
%TA.AperFunction,EtchedComponent*%
%TD*%
%TO.C,AE1*%
G36*
X3000000Y-1000000D02*
X5000000Y-1000000D01*
X5000000Y-3000000D01*
X3000000Y-1000000D01*
G37*
%TD.AperFunction*%
%TD*%
M02*
"""


def test_only_the_deletion_of_an_undefined_attribute_is_dropped():
    out, dropped = drop_undefined_attribute_deletes(KICAD_FP_POLY)
    assert dropped == [".AperFunction"]
    # The first TD.AperFunction deletes a live TA and stays; the second is gone.
    assert out.count("%TD.AperFunction*%") == 1
    assert out == KICAD_FP_POLY.replace(
        "G37*\n%TD.AperFunction*%\n%TD*%\nM02*", "G37*\n%TD*%\nM02*")


def test_gerbonara_rejects_the_raw_text_and_reads_the_sanitized_one():
    with pytest.raises(SyntaxError, match="previously undefined attribute"):
        gerbonara.rs274x.GerberFile.from_string(KICAD_FP_POLY)
    g = gerbonara.rs274x.GerberFile.from_string(
        drop_undefined_attribute_deletes(KICAD_FP_POLY)[0])
    assert [type(o).__name__ for o in g.objects] == ["Region", "Region"]


@pytest.mark.parametrize("text", [
    "%TO.N,GND*%\n%TD.N*%\nM02*\n",                       # object attr: kept
    "%TA.AperFunction,ViaPad*%\n%TD.AperFunction*%\nM02*\n",  # aperture attr: kept
    "%TF.FileFunction,Copper,L1,Top*%\n%TD.FileFunction*%\nM02*\n",  # file attr: kept
    "G04 #@! TA.AperFunction,ViaPad*\nG04 #@! TD.AperFunction*\nM02*\n",  # X1 compat
])
def test_a_deletion_of_a_live_or_file_attribute_is_left_alone(text):
    assert drop_undefined_attribute_deletes(text) == (text, [])


def test_a_bare_td_clears_both_dictionaries_and_x1_comment_form_is_handled():
    text = ("G04 #@! TA.AperFunction,ViaPad*\n%TO.N,GND*%\n%TD*%\n"
            "%TD.N*%\nG04 #@! TD.AperFunction*\nM02*\n")
    out, dropped = drop_undefined_attribute_deletes(text)
    assert dropped == [".N", ".AperFunction"]
    assert out == "G04 #@! TA.AperFunction,ViaPad*\n%TO.N,GND*%\n%TD*%\nM02*\n"


def test_a_file_attribute_deletion_still_raises():
    """Only the no-op is forgiven: other errors reach the caller unchanged."""
    p_text = "%TF.FileFunction,Copper,L1,Top*%\n%FSLAX46Y46*%\n%MOMM*%\n%TD.FileFunction*%\nM02*\n"
    with pytest.raises(SyntaxError, match="file attribute"):
        gerbonara.rs274x.GerberFile.from_string(drop_undefined_attribute_deletes(p_text)[0])


def test_open_gerber_keeps_the_original_path(tmp_path):
    p = tmp_path / "x-F_Cu.gtl"
    p.write_text(KICAD_FP_POLY)
    g = open_gerber(p)
    assert g.original_path == p
    assert sum(type(o).__name__ == "Region" for o in g.objects) == 2


def test_copper_layer_metrics_reads_fp_poly_copper(tmp_path):
    from silkroute.core.zone_refill import copper_layer_metrics

    p = tmp_path / "x-F_Cu.gtl"
    p.write_text(KICAD_FP_POLY)
    m = copper_layer_metrics(p)
    assert m["regions"] == 2
    assert m["region_area_mm2"] == pytest.approx(0.5 + 2.0)


def test_inspect_gerbers_reads_a_stack_with_fp_poly_copper(tmp_path):
    """``gerber_inspect``'s LayerStack reads a sanitized copy, and reports the
    layer at its own path, not the copy's."""
    if not SOLAR_GERBER.is_dir():
        pytest.skip("solar_charger gerbers missing")
    from silkroute.fab import gerber_inspect as gi

    d = tmp_path / "Gerber"
    shutil.copytree(SOLAR_GERBER, d)
    fcu = d / "solar_charger-F_Cu.gtl"
    text = fcu.read_text()
    i = text.index("%TD*%\n") + len("%TD*%\n")
    fcu.write_text(text[:i] + "%TD.AperFunction*%\n" + text[i:])
    with pytest.raises(SyntaxError):
        gerbonara.rs274x.GerberFile.open(fcu)

    res = gi.inspect_gerbers(d).to_dict()
    assert res["ok"], res["errors"]
    fcu_layer = next(li for li in res["layers"] if li["name"] == "F.Cu")
    assert fcu_layer["copper_area_mm2_approx"] > 0
    assert fcu_layer["file"] == fcu.name
    stack = gi._open_stack(d)
    paths = [Path(layer.original_path) for layer in stack.graphic_layers.values()]
    assert fcu in paths
    assert all(p.parent == d for p in paths), paths


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_refill_delta_measures_an_emitted_ifa_board(tmp_path):
    """The issue's repro: an emitted IFA board, refilled plot, ``refill_delta``."""
    from silkroute.core.cli import KiCadCli
    from silkroute.core.zone_refill import copper_gerbers, refill_delta

    from tests.test_openems_3396_counterpoise_inset import _emit, _result

    pcb = _emit(tmp_path, "ifa", _result())
    cli = KiCadCli()
    d = tmp_path / "gerbers"
    assert cli.export_gerbers(pcb, d, check_zones=True).ok
    raw = copper_gerbers(d)["L1,Top"].read_text()
    assert drop_undefined_attribute_deletes(raw)[1], "fixture no longer exercises SR-3403"

    r = refill_delta(cli, pcb, d)
    assert r["checked"] is True
    assert set(r["layers"]) == {"L1,Top", "L2,Bot"}
    top = r["layers"]["L1,Top"]
    assert top["stored"]["regions"] >= 1 and top["stored"]["region_area_mm2"] > 0
    assert r["changed"] is False, r["changed_layers"]
