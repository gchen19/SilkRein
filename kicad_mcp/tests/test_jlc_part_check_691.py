"""#691 - an LCSC code whose catalog part is not the symbol's part.

JLCPCB places by the code and the jlcpcb BOM has no MPN column, so the export has
to say it. No network and no recorded answers: the catalog is a stub throughout, and
its package and description spellings are typed here, not captured.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.core.cli import CliResult
from silkrein.fab import fab_jlc_part_check as pc
from silkrein.fab import manufacturing

FIX = Path(__file__).resolve().parent / "fixtures" / "bom_variants_470"


def _answer(code, **part):
    return {"ok": True, "code": code, "found": True, "source": "live",
            "part": {"lcsc": code, "library_type": "basic", "preferred": False,
                     "assembly_stock": 1000, "assembly_moq": 1, "price_tiers": [], **part}}


def _row(**kw):
    return {"Reference": "R1,R2", "Value": "10k", "Footprint": "Resistor_SMD:R_0603_1608Metric",
            "MPN": "RC0603FR-0710KL", "LCSC": "C98220", **kw}


def _check(row, **part):
    return pc.check_line(row, {"C98220": _answer("C98220", **part)})


# --- one line -----------------------------------------------------------------

def test_a_code_of_another_part_differs_with_both_readings():
    e = _check(_row(), mpn="BSS138", package="SOT-23")
    assert e["status"] == "differs" and e["differs"] == ["mpn", "package"]
    assert (e["mpn"]["symbol"], e["mpn"]["catalog"]) == ("RC0603FR-0710KL", "BSS138")
    assert (e["package"]["symbol"], e["package"]["catalog"]) == ("R_0603_1608Metric", "SOT-23")


def test_the_right_part_matches_and_a_reel_code_does_not_matter():
    assert _check(_row(), mpn="RC0603FR-0710KL", package="0603")["status"] == "match"
    e = _check(_row(Reference="U1", Value="TPS62130", MPN="TPS62130RGTR",
                    Footprint="Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm"),
               mpn="TPS62130RGTT", package="VQFN-16-EP(3x3)")
    assert e["status"] == "match"


def test_the_right_part_on_the_wrong_land_differs():
    e = _check(_row(), mpn="RC0603FR-0710KL", package="0805")
    assert e["differs"] == ["package"]


def test_a_part_number_that_only_begins_the_other_is_not_settled():
    row = _row(Reference="U1", MPN="AMS1117", Footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2")
    e = _check(row, mpn="AMS1117-3.3", package="SOT-223")
    assert e["status"] == "not_checked"
    assert "AMS1117-3.3" in e["why"]


@pytest.mark.parametrize(("answer", "why"), [
    ({}, "not asked"),
    ({"ok": False, "error": "offline"}, "offline"),
    ({"ok": True, "found": False, "part": None}, "not in JLCPCB's catalog"),
])
def test_no_catalog_answer_is_not_checked(answer, why):
    e = pc.check_line(_row(), {"C98220": answer} if answer else {})
    assert e["status"] == "not_checked" and why in e["why"]


@pytest.mark.parametrize("code", ["", "98220", "~"])
def test_no_usable_code_is_not_checked(code):
    assert pc.check_line(_row(LCSC=code), {})["status"] == "not_checked"


def test_an_answer_without_part_number_or_package_is_not_a_match():
    e = _check(_row())
    assert e["status"] == "not_checked" and "no part number" in e["why"]


def test_a_part_without_mpn_that_is_no_passive_is_not_checked():
    e = _check(_row(Reference="U1", MPN="", Footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"),
               mpn="NE555DR", package="SOIC-8")
    assert e["package"]["status"] == "match" and e["status"] == "not_checked"
    assert "no MPN" in e["why"]


# --- passives without an MPN --------------------------------------------------------

def test_a_passive_without_mpn_is_matched_by_value_and_package():
    text = "100mW Thick Film Resistors 75V ±100ppm/℃ ±1% 10kΩ 0603 Chip Resistor"
    e = _check(_row(MPN=""), mpn="X", package="0603", description=text)
    assert e["status"] == "match" and e["value"]["catalog"] == "10kΩ"
    e = _check(_row(MPN="", Value="1k"), mpn="X", package="0603", description=text)
    assert e["differs"] == ["value"]
    e = _check(_row(MPN=""), mpn="X", package="0402", description=text)
    assert e["differs"] == ["package"]


def test_a_passive_without_mpn_needs_both_readings():
    e = _check(_row(MPN=""), mpn="X", package="0603", description="Chip Resistor")
    assert e["status"] == "not_checked" and "no value" in e["why"]
    e = _check(_row(MPN=""), mpn="X", description="10kΩ")
    assert e["status"] == "not_checked" and "no package" in e["why"]


@pytest.mark.parametrize(("ref", "value", "text", "status"), [
    ("C1", "0.1uF", "16V 100nF X7R ±10% 0402", "match"),
    ("C1", "100nF 16V", "16V 100nF X7R", "match"),
    ("C1", "100", "50V 100pF C0G", "not_checked"),      # 100 what?
    ("R1", "100", "±1% 100Ω 0603", "match"),
    ("R1", "0R", "0Ω 0603", "match"),
    ("R1", "1M", "1mΩ 2512", "differs"),                 # mega is not milli
    ("L1", "10uH", "1A 10uH ±20% 100mΩ 25MHz", "match"),  # the ohms are the winding's
    ("R1", "10k", "10kΩ 4.7kΩ", "not_checked"),
    ("R1", "10nF", "10kΩ", "not_checked"),
])
def test_values(ref, value, text, status):
    assert pc.compare_value([ref], value, text)["status"] == status


@pytest.mark.parametrize("ref", ["U1", "LED1", "RN1", "CN1", "FB1"])
def test_only_r_c_and_l_have_a_value_to_compare(ref):
    assert pc.compare_value([ref], "10k", "10kΩ") is None


# --- packages ---------------------------------------------------------------------

@pytest.mark.parametrize(("footprint", "package", "status"), [
    # one land, another maker's name for it
    ("SOIC-8_3.9x4.9mm_P1.27mm", "SOP-8", "match"),
    ("SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8_150mil", "match"),
    ("SOT-23", "SOT-23-3L", "match"),
    ("SOT-353_SC-70-5", "SC-70-5", "match"),
    ("D_SMA", "SMA(DO-214AC)", "match"),
    ("QFN-32-1EP_5x5mm_P0.5mm", "QFN-32-EP(5x5)", "match"),
    # the catalog states no body, so a narrow VSSOP is no contradiction
    ("VSSOP-8_2.3x2mm_P0.5mm", "VSSOP-8", "match"),
    # another body, another lead count, another kind, another mount
    ("SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8_208mil", "differs"),
    ("QFN-32-1EP_5x5mm_P0.5mm", "QFN-32(4x4)", "differs"),
    ("SOT-23", "SOT-23-5", "differs"),
    ("SOT-323_SC-70", "SOT-353", "differs"),
    ("D_SMA", "SOD-123", "differs"),
    ("TO-220-3_Vertical", "TO-252-2", "differs"),
    # a name that says no package is never a match nor a difference
    ("R_0603_1608Metric", "SMD", "not_checked"),
    ("CP_Elec_6.3x7.7", "SMD,D6.3xL7.7mm", "not_checked"),
    ("Crystal_SMD_3225-4Pin_3.2x2.5mm", "SMD3225-4P", "not_checked"),
])
def test_packages(footprint, package, status):
    assert pc.compare_package(footprint, package)["status"] == status


# --- the export -----------------------------------------------------------------------

def _export(tmp_path, lookup, **kw):
    from silkrein.core.cli import KiCadCli
    try:
        cli = KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")
    proj = tmp_path / "proj"
    shutil.copytree(FIX, proj)
    return manufacturing.export_fab_package(
        proj / "bom_variants.kicad_pro", tmp_path / "out", include_3d=False,
        bom_variants=["jlcpcb"], jlc_lookup=lookup, cli=cli, **kw)


def test_export_warns_about_the_code_of_another_part(tmp_path):
    pkg = _export(tmp_path, lambda c: _answer(c, mpn="BSS138", package="SOT-23"),
                  jlc_catalog=True)
    rep = pkg.bom_reports["jlcpcb"]["part_check"]
    assert rep["checked"] and rep["counts"] == {"differs": 1, "not_checked": 2, "match": 0}
    assert rep["differs"][0]["refs"] == ["R1", "R2"]
    assert {tuple(e["refs"]) for e in rep["not_checked"]} == {("C1",), ("R3",)}
    warning = next(w for w in pkg.warnings if "different part" in w)
    for word in ("R1,R2 C98220", "RC0603FR-0710KL", "BSS138", "R_0603", "SOT-23"):
        assert word in warning
    manifest = json.loads(pkg.manifest_path.read_text())
    assert manifest["bom_reports"]["jlcpcb"]["part_check"] == rep


def test_export_is_quiet_about_the_right_part(tmp_path):
    pkg = _export(tmp_path, lambda c: _answer(c, mpn="RC0603FR-0710KL", package="0603"),
                  jlc_catalog=True)
    assert pkg.bom_reports["jlcpcb"]["part_check"]["counts"]["match"] == 1
    assert not any("LCSC code" in w for w in pkg.warnings)


def test_export_names_a_code_the_catalog_does_not_answer(tmp_path):
    pkg = _export(tmp_path, lambda c: {"ok": True, "found": False, "part": None},
                  jlc_catalog=True)
    assert any("not confirmed" in w and "R1,R2 C98220" in w for w in pkg.warnings)


def test_export_without_the_catalog_says_nothing_was_checked(tmp_path):
    pkg = _export(tmp_path, None)
    rep = pkg.bom_reports["jlcpcb"]["part_check"]
    assert rep["checked"] is False and "jlc_catalog=True" in rep["why"]


def test_a_failed_symbol_export_is_a_warning_not_a_pass(tmp_path):
    class Cli:
        def _run(self, *args):
            return CliResult(returncode=1, stdout="", stderr="no such field",
                             command=list(args))

    pkg = manufacturing.FabPackage("x", tmp_path, tmp_path / "manifest.json")
    pkg.bom_reports = {"jlcpcb": {"file": "bom.jlcpcb.csv"}}
    pkg.jlc_catalog = {"summary": {}, "parts": {}}
    pc.add_to_package(pkg, Cli(), tmp_path / "x.kicad_sch")
    assert pkg.bom_reports["jlcpcb"]["part_check"]["checked"] is False
    assert "no such field" in pkg.warnings[0]


def test_a_stated_body_ten_percent_apart_is_not_a_match():
    """A 4.40 mm SO for a 3.90 mm land is inside the 10 % of area ``packages_agree`` allows."""
    from silkrein.fab.fab_jlc_part_check import compare_package
    got = compare_package("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8 (4.40mm Width)")
    assert (got["status"], got["what"]) == ("differs", "body")
    narrow = compare_package("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8_150mil")
    assert narrow["status"] == "match"
    assert compare_package("Package_TO_SOT_SMD:SOT-23", "SOT-23-3")["status"] == "match"
