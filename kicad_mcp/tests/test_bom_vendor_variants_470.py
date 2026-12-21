"""#470 — digikey / mouser / pcbway / generic BOM variants.

The committed project ``fixtures/bom_variants_470`` (built by ``build_project``
from ``bom_variants.spec.json``) has five parts:

- R1, R2 — same 10k part, MPN + DigiKey + Mouser numbers → one BOM line, qty 2;
- C1 — MPN + Mouser number, **no DigiKey number**;
- R3 — no MPN, no manufacturer, no distributor number at all;
- C2 — fully sourced but **DNP** → in no vendor BOM.

Each variant's CSV is read back from disk and checked cell by cell, and its
report must name exactly the lines it could not fill.
"""
from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import pytest
from silkroute.fab import fab_bom_vendor as bv
from silkroute.fab import manufacturing

FIX = Path(__file__).resolve().parent / "fixtures" / "bom_variants_470"
SCH = FIX / "bom_variants.kicad_sch"


def _cli():
    from silkroute.core.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


def _read(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    return rows[0], [dict(zip(rows[0], r, strict=True)) for r in rows[1:]]


def _export(tmp_path, variants, bom_columns=None):
    return bv.export_variants(_cli(), SCH, tmp_path, variants, bom_columns)


def _missing(report) -> dict[str, list[str]]:
    return {",".join(u["refs"]): u["missing"] for u in report["unfilled"]}


# --- no kicad-cli needed ------------------------------------------------------

def test_bom_variants_supported_lists_the_new_variants():
    assert {"digikey", "mouser", "pcbway", "generic"} <= set(
        manufacturing.bom_variants_supported())


@pytest.mark.parametrize("bad", [{}, [], [["Only header"]], [["A", ""]],
                                 [["A", "MPN"], ["A", "Value"]]])
def test_parse_columns_refuses_a_bad_map(bad):
    with pytest.raises(ValueError):
        bv.parse_columns(bad)


def test_parse_columns_takes_a_dict_or_pairs_in_order():
    want = [("Part", "MPN"), ("Refs", "Reference")]
    assert bv.parse_columns({"Part": "MPN", "Refs": "Reference"}) == want
    assert bv.parse_columns([["Part", "MPN"], ["Refs", "Reference"]]) == want


def test_write_variant_reads_distributor_aliases(tmp_path):
    rows = [{"Reference": "U1", "Value": "X", "Footprint": "lib:SOT-23",
             "MPN": "M1", "Manufacturer": "Acme", "Digi-Key_PN": "D1-ND",
             "Mouser Part Number": "595-M1"}]
    bv.write_variant(rows, "digikey", tmp_path)
    bv.write_variant(rows, "mouser", tmp_path)
    _, dk = _read(tmp_path / "bom.digikey.csv")
    _, mo = _read(tmp_path / "bom.mouser.csv")
    assert dk[0]["Digi-Key Part Number"] == "D1-ND"
    assert mo[0]["Mouser Part Number"] == "595-M1"


def test_generic_without_columns_is_an_error_and_writes_nothing(tmp_path):
    res = bv.export_variants(None, SCH, tmp_path, ["generic"], None)
    assert res["errors"] and not res["files"]
    assert not (tmp_path / "bom.generic.csv").exists()


# --- kicad-cli on the committed project --------------------------------------

def test_digikey_variant(tmp_path):
    res = _export(tmp_path, ["digikey"])
    assert not res["errors"], res["errors"]
    header, rows = _read(tmp_path / "bom.digikey.csv")
    assert header == ["Quantity", "Digi-Key Part Number", "Manufacturer Part Number",
                      "Manufacturer", "Reference Designator", "Customer Reference"]
    by_ref = {r["Reference Designator"]: r for r in rows}
    assert set(by_ref) == {"C1", "R1,R2", "R3"}          # C2 is DNP
    assert by_ref["R1,R2"]["Quantity"] == "2"
    assert by_ref["R1,R2"]["Digi-Key Part Number"] == "311-10.0KHRCT-ND"
    assert by_ref["C1"]["Digi-Key Part Number"] == ""
    assert by_ref["C1"]["Manufacturer Part Number"] == "GRM21BR71H104KA01L"
    rep = res["reports"]["digikey"]
    assert _missing(rep) == {
        "C1": ["Digi-Key Part Number"],
        "R3": ["Digi-Key Part Number", "Manufacturer Part Number"],
    }
    assert rep["format_checked"] is False
    assert any("bom.digikey.csv: 2 of 3" in w for w in res["warnings"])


def test_mouser_variant(tmp_path):
    res = _export(tmp_path, ["mouser"])
    _, rows = _read(tmp_path / "bom.mouser.csv")
    by_ref = {r["Reference Designator"]: r for r in rows}
    assert set(by_ref) == {"C1", "R1,R2", "R3"}
    assert by_ref["C1"]["Mouser Part Number"] == "81-GRM21BR71H104KA1L"
    assert by_ref["R1,R2"]["Mouser Part Number"] == "603-RC0603FR-0710KL"
    assert by_ref["R1,R2"]["Quantity"] == "2"
    assert _missing(res["reports"]["mouser"]) == {
        "R3": ["Mouser Part Number", "Manufacturer Part Number"]}


def test_pcbway_variant(tmp_path):
    res = _export(tmp_path, ["pcbway"])
    header, rows = _read(tmp_path / "bom.pcbway.csv")
    assert header[0] == "Item #"
    by_ref = {r["Designator"]: r for r in rows}
    assert set(by_ref) == {"C1", "R1,R2", "R3"}
    assert [r["Item #"] for r in rows] == ["1", "2", "3"]
    assert by_ref["R1,R2"]["Qty"] == "2"
    assert by_ref["C1"]["Package/Footprint"] == "C_0805"   # library nickname dropped
    assert by_ref["R1,R2"]["Mfg Part #"] == "RC0603FR-0710KL"
    assert _missing(res["reports"]["pcbway"]) == {"R3": ["Manufacturer", "Mfg Part #"]}


def test_generic_variant_follows_the_column_map(tmp_path):
    cols = {"Line": "Item", "Parts": "Reference", "N": "Quantity",
            "Maker": "Manufacturer", "PN": "MPN", "LCSC #": "LCSC"}
    res = _export(tmp_path, ["generic"], cols)
    assert not res["errors"], res["errors"]
    header, rows = _read(tmp_path / "bom.generic.csv")
    assert header == list(cols)
    by_ref = {r["Parts"]: r for r in rows}
    assert set(by_ref) == {"C1", "R1,R2", "R3"}
    assert by_ref["R1,R2"]["LCSC #"] == "C98220"
    assert by_ref["R1,R2"]["N"] == "2"
    assert _missing(res["reports"]["generic"]) == {
        "C1": ["LCSC #"], "R3": ["Maker", "PN", "LCSC #"]}
    assert res["reports"]["generic"]["format_checked"] is None


def test_generic_reads_an_arbitrary_property(tmp_path):
    res = _export(tmp_path, ["generic"], [["Ref", "Reference"], ["Dist", "DigiKey"],
                                          ["Datasheet URL", "Datasheet"]])
    _, rows = _read(tmp_path / "bom.generic.csv")
    assert {r["Ref"]: r["Dist"] for r in rows}["R1,R2"] == "311-10.0KHRCT-ND"
    assert "C1" in _missing(res["reports"]["generic"])


def test_export_fab_package_ships_and_reports_the_variants(tmp_path):
    cli = _cli()
    proj = tmp_path / "proj"
    shutil.copytree(FIX, proj)
    pkg = manufacturing.export_fab_package(
        proj / "bom_variants.kicad_pro", tmp_path / "out", include_3d=False,
        bom_variants=["jlcpcb", "digikey", "mouser", "pcbway", "generic"],
        bom_columns={"Refs": "Reference", "PN": "MPN"}, cli=cli)
    boms = {f.path for f in pkg.file_by_category("bom")}
    assert {"bom.jlcpcb.csv", "bom.digikey.csv", "bom.mouser.csv",
            "bom.pcbway.csv", "bom.generic.csv"} <= boms
    assert set(pkg.bom_reports) == {"digikey", "mouser", "pcbway", "generic"}
    d = pkg.to_dict()
    assert d["bom_reports"]["digikey"]["unfilled"]
    manifest = json.loads(pkg.manifest_path.read_text())
    assert manifest["bom_reports"]["pcbway"]["file"] == "bom.pcbway.csv"
    assert not any("unknown bom_variants" in w for w in pkg.warnings)
    # DNP C2 is in none of the vendor BOMs, same as jlcpcb
    for name in ("bom.jlcpcb.csv", "bom.digikey.csv", "bom.mouser.csv",
                 "bom.pcbway.csv", "bom.generic.csv"):
        assert "C2" not in (tmp_path / "out" / name).read_text()


def test_a_line_never_hides_differing_distributor_numbers(tmp_path):
    """Grouping is on every exported field, so two symbols with one MPN but
    different DigiKey numbers stay two lines."""
    sch = tmp_path / SCH.name
    text = SCH.read_text()
    first = text.index('"311-10.0KHRCT-ND"')
    sch.write_text(text[:first] + '"311-OTHER-ND"' + text[first + len('"311-10.0KHRCT-ND"'):])
    bv.export_variants(_cli(), sch, tmp_path, ["digikey"])
    _, rows = _read(tmp_path / "bom.digikey.csv")
    pns = sorted(r["Digi-Key Part Number"] for r in rows
                 if r["Reference Designator"] in ("R1", "R2"))
    assert pns == ["311-10.0KHRCT-ND", "311-OTHER-ND"]


def test_bom_columns_without_generic_warns(tmp_path):
    res = _export(tmp_path, ["mouser"], {"A": "MPN"})
    assert any("no effect without the 'generic'" in w for w in res["warnings"])
