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
from silkrein.fab import fab_bom_formats as ff
from silkrein.fab import fab_bom_vendor as bv
from silkrein.fab import manufacturing

FIX = Path(__file__).resolve().parent / "fixtures" / "bom_variants_470"
SCH = FIX / "bom_variants.kicad_sch"


def _cli():
    from silkrein.core.cli import KiCadCli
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
    assert dk[0]["DigiKey Part Number"] == "D1-ND"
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
    assert header == ["Quantity 1", "DigiKey Part Number", "Manufacturer Part Number",
                      "Manufacturer Name", "Reference Designator", "Customer Reference"]
    by_ref = {r["Reference Designator"]: r for r in rows}
    assert set(by_ref) == {"C1", "R1,R2", "R3"}          # C2 is DNP
    assert by_ref["R1,R2"]["Quantity 1"] == "2"
    assert by_ref["R1,R2"]["DigiKey Part Number"] == "311-10.0KHRCT-ND"
    assert by_ref["C1"]["DigiKey Part Number"] == ""
    assert by_ref["C1"]["Manufacturer Part Number"] == "GRM21BR71H104KA01L"
    rep = res["reports"]["digikey"]
    assert _missing(rep) == {
        "C1": ["DigiKey Part Number"],
        "R3": ["DigiKey Part Number", "Manufacturer Part Number"],
    }
    assert rep["format_checked"] is True and rep["too_long"] == []
    assert any("bom.digikey.csv: 2 of 3" in w for w in res["warnings"])


def test_mouser_variant(tmp_path):
    res = _export(tmp_path, ["mouser"])
    header, rows = _read(tmp_path / "bom.mouser.csv")
    # Mouser's own names: its upload left "Quantity" and "Manufacturer" unset
    assert header == ["Mouser Part Number", "Mfr Part Number", "Mfr Name", "Quantity 1",
                      "Reference Designator", "Description"]
    by_ref = {r["Reference Designator"]: r for r in rows}
    assert set(by_ref) == {"C1", "R1,R2", "R3"}
    assert by_ref["C1"]["Mouser Part Number"] == "81-GRM21BR71H104KA1L"
    assert by_ref["R1,R2"]["Mouser Part Number"] == "603-RC0603FR-0710KL"
    assert by_ref["R1,R2"]["Quantity 1"] == "2"
    assert _missing(res["reports"]["mouser"]) == {
        "R3": ["Mouser Part Number", "Mfr Part Number"]}


def test_pcbway_variant(tmp_path):
    """The headers PCBWay's own KiCad plug-in uploads, its four necessary ones
    required, and the mount type read from the board."""
    res = bv.export_variants(_cli(), SCH, tmp_path, ["pcbway"],
                             pcb=SCH.with_suffix(".kicad_pcb"))
    header, rows = _read(tmp_path / "bom.pcbway.csv")
    assert header == ["Designator", "Quantity", "Value", "Footprint", "MPN",
                      "Manufacturer", "Mount_Type"]
    by_ref = {r["Designator"]: r for r in rows}
    assert set(by_ref) == {"C1", "R1,R2", "R3"}
    assert by_ref["R1,R2"]["Quantity"] == "2"
    assert by_ref["C1"]["Footprint"] == "C_0805"   # library nickname dropped
    assert by_ref["R1,R2"]["MPN"] == "RC0603FR-0710KL"
    assert {r["Mount_Type"] for r in rows} == {"smt"}
    # Manufacturer is optional for PCBWay: R3 has none and is named for its MPN only
    assert by_ref["R3"]["Manufacturer"] == ""
    assert _missing(res["reports"]["pcbway"]) == {"R3": ["MPN"]}


def test_pcbway_without_a_board_says_the_mount_type_is_empty(tmp_path):
    res = _export(tmp_path, ["pcbway"])
    assert res["reports"]["pcbway"]["empty_columns"] == ["Mount_Type"]
    assert any("empty on every line: Mount_Type" in w for w in res["warnings"])


def test_mount_types_reads_only_what_the_footprint_declares():
    from silkrein.layout.authoring.pcb.footprint_attrs import mount_types

    def fp(ref, attr):
        return (f'\t(footprint "x"\n\t\t(property "Reference" "{ref}")\n'
                f"{attr}\t)\n")
    text = ("(kicad_pcb\n" + fp("R1", "\t\t(attr smd dnp)\n")
            + fp("J1", "\t\t(attr through_hole)\n") + fp("X1", "") + ")\n")
    assert mount_types(text) == {"R1": "smt", "J1": "tht"}
    assert bv._mount(["R1", "X1"], mount_types(text)) == "smt"
    assert bv._mount(["J1", "R1"], mount_types(text)) == "smt/tht"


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
    assert set(pkg.bom_reports) == {"jlcpcb", "digikey", "mouser", "pcbway", "generic"}
    jlc = pkg.bom_reports["jlcpcb"]
    assert jlc["rows"] == 3 and _missing(jlc) == {"C1": ["LCSC Part #"], "R3": ["LCSC Part #"]}
    assert any(w.startswith("bom.jlcpcb.csv: 2 of 3") for w in pkg.warnings)
    _, pcbway = _read(tmp_path / "out" / "bom.pcbway.csv")
    assert {r["Mount_Type"] for r in pcbway} == {"smt"}     # the bundle's board was read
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
    pns = sorted(r["DigiKey Part Number"] for r in rows
                 if r["Reference Designator"] in ("R1", "R2"))
    assert pns == ["311-10.0KHRCT-ND", "311-OTHER-ND"]


def test_bom_columns_without_generic_warns(tmp_path):
    res = _export(tmp_path, ["mouser"], {"A": "MPN"})
    assert any("no effect without the 'generic'" in w for w in res["warnings"])


@pytest.mark.parametrize("other", ["C1111", ""])
@pytest.mark.parametrize("variant", ["jlcpcb", "lcsc"])
def test_jlcpcb_and_lcsc_lines_carry_one_part_number(tmp_path, variant, other):
    """Two 10k 0603 with different LCSC codes, or one without, are two lines: a
    line reading ``C1111,C98220`` names no part, and a merged blank would order
    R1's number for R2."""
    sch = tmp_path / SCH.name
    sch.write_text(SCH.read_text().replace('"C98220"', f'"{other}"', 1))
    res = manufacturing._export_bom_variant(_cli(), sch, variant, tmp_path)
    assert res.ok
    header, rows = _read(tmp_path / f"bom.{variant}.csv")
    codes = {r[header[0]]: r["LCSC Part #"] for r in rows if r[header[0]].startswith("R")}
    assert sorted((codes["R1"], codes["R2"])) == sorted((other, "C98220"))


# --- what each format was checked against ------------------------------------

def _headers(variant: str) -> list[str]:
    if variant in bv.VARIANTS:
        return [h for h, _ in bv.VARIANTS[variant]["columns"]]
    return manufacturing._BOM_VARIANT_SPECS[variant]["labels"].split(",")


def test_every_vendor_variant_has_a_format_record():
    assert set(ff.FORMATS) == set(manufacturing.bom_variants_supported()) - {"raw", "generic"}


@pytest.mark.parametrize("variant", sorted(ff.FORMATS))
def test_format_checked_needs_a_vendor_page_that_was_read(variant):
    fmt = ff.FORMATS[variant]
    read = [b for b in fmt["basis"] if b["access"] in ("read", "screen")]
    assert fmt["not_checked"]
    for b in fmt["basis"]:
        assert b["access"] in ("read", "screen", "search", "third_party")
        assert b["url"].startswith("https://") and b["date"] and b["states"]
    if fmt["checked"]:
        assert read and fmt["required_by_vendor"]
        for group in fmt["required_by_vendor"]:
            assert set(group) & set(_headers(variant)), group
            assert set(group) & set(manufacturing._BOM_VARIANT_SPECS.get(variant, {}).get(
                "required") or bv.VARIANTS[variant]["required"]), group
        assert all(b["url"] in ff.note(variant) and b["date"] in ff.note(variant) for b in read)
    else:
        assert not fmt["required_by_vendor"]
        assert ff.note(variant).startswith("not checked against a page the vendor publishes")


def test_every_vendor_format_is_checked():
    """A new variant starts unchecked; whoever adds one lists it here."""
    assert [v for v, f in ff.FORMATS.items() if not f["checked"]] == []


def test_an_unchecked_format_says_so(monkeypatch):
    monkeypatch.setitem(ff.FORMATS, "new", {
        "checked": False, "required_by_vendor": [], "basis": [], "not_checked": "no page"})
    rep = ff.stamp("new")
    assert rep["format_checked"] is False
    assert rep["format_note"] == "not checked against a page the vendor publishes: no page"


@pytest.mark.parametrize("extra, cut", [(0, []), (1, [
    {"line": 2, "header": "Reference Designator", "length": 256, "limit": 255}])])
def test_a_reference_list_mylists_would_cut_is_reported(tmp_path, monkeypatch, extra, cut):
    refs = "R1," + "R" * (252 + extra)                      # 255 characters fit
    rows = [{"Reference": "C1", "Value": "1u", "Footprint": "l:C", "MPN": "C", "DigiKey": "C-ND"},
            {"Reference": refs, "Value": "10k", "Footprint": "l:R", "MPN": "R", "DigiKey": "R-ND"}]
    monkeypatch.setattr(bv, "_wide_rows", lambda *_: rows)
    res = bv.export_variants(None, SCH, tmp_path, ["digikey", "mouser"])
    assert res["reports"]["digikey"]["too_long"] == cut
    assert "too_long" not in res["reports"]["mouser"]
    said = [w for w in res["warnings"] if "longer than the vendor's field" in w]
    assert len(said) == len(cut) and all("256 characters, the field takes 255" in w for w in said)
    _, written = _read(tmp_path / "bom.digikey.csv")
    assert written[1]["Reference Designator"] == refs       # nothing is cut in our file


def test_a_customer_reference_longer_than_digikeys_field_is_reported(tmp_path):
    rows = [{"Reference": f"U{n}", "Value": "x" * n, "Footprint": "l:U", "MPN": "M"}
            for n in (48, 49)]
    assert bv.write_variant(rows, "digikey", tmp_path)["too_long"] == [
        {"line": 2, "header": "Customer Reference", "length": 49, "limit": 48}]


def _digikey_warnings(tmp_path, monkeypatch, rows):
    monkeypatch.setattr(bv, "_wide_rows", lambda *_: rows)
    res = bv.export_variants(None, SCH, tmp_path, ["digikey"])
    return res["reports"]["digikey"], res["warnings"]


def test_a_line_digikey_would_look_up_by_its_value_is_reported(tmp_path, monkeypatch):
    rows = [{"Reference": "R1", "Value": "10k", "Footprint": "l:R", "MPN": "M"},
            {"Reference": "R2", "Value": "11k", "Footprint": "l:R", "DigiKey": "D-ND"},
            {"Reference": "R3", "Value": "12k", "Footprint": "l:R"}]
    rep, warnings = _digikey_warnings(tmp_path, monkeypatch, rows)
    assert rep["no_part_number"] == [3]
    assert sum("part line(s) 3 have no part number" in w for w in warnings) == 1
    rep, warnings = _digikey_warnings(tmp_path, monkeypatch, rows[:2])
    assert rep["no_part_number"] == []
    assert not any("no part number" in w for w in warnings)


@pytest.mark.parametrize("lines, said", [(300, 0), (301, 1)])
def test_more_lines_than_a_guest_list_takes_is_a_warning(tmp_path, monkeypatch, lines, said):
    rows = [{"Reference": f"R{n}", "Value": "1", "Footprint": "l:R", "MPN": f"M{n}"}
            for n in range(lines)]
    _, warnings = _digikey_warnings(tmp_path, monkeypatch, rows)
    assert sum("takes 300" in w for w in warnings) == said


def test_reports_carry_the_format_record(tmp_path):
    rows = [{"Reference": "R1", "Value": "10k", "Footprint": "l:R_0603", "MPN": "M"}]
    pcbway = bv.write_variant(rows, "pcbway", tmp_path)
    mouser = bv.write_variant(rows, "mouser", tmp_path)
    assert pcbway["format_checked"] is True and "number_source" not in pcbway
    assert "github.com/pcbway" in pcbway["format_note"]
    assert mouser["format_checked"] is True
    assert [b["access"] for b in mouser["format_basis"]] == ["screen", "search"]
    assert "mouser.com/bomtool" in mouser["format_note"]
    assert "forbid storing" in mouser["number_source"]
