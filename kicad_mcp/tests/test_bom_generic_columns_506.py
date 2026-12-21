"""#506 — generic BOM column sources resolve by meaning, not KiCad spelling.

``bom_columns`` written in plain lowercase words must give the same file as
KiCad's own spellings; a source that names no field is refused with the list
of fields that exist; a column empty on every line is reported.
Fixture: ``fixtures/bom_variants_470`` (see ``test_bom_vendor_variants_470``).
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkroute.fab import fab_bom_columns as bc
from silkroute.fab import fab_bom_vendor as bv

SCH = Path(__file__).resolve().parent / "fixtures" / "bom_variants_470" / "bom_variants.kicad_sch"
LOGICAL = [*bv._ALIASES, *bv._DERIVED]


def _cli():
    from silkroute.core.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


# --- no kicad-cli needed ------------------------------------------------------

def test_schematic_fields_lists_placed_symbol_properties():
    fields = bc.schematic_fields(SCH)
    assert {"Reference", "Value", "Footprint", "MPN", "DigiKey", "Mouser"} <= set(fields)
    assert "ki_keywords" not in fields          # a library-definition property


@pytest.mark.parametrize(("source", "want"), [
    ("quantity", "Quantity"), ("QTY", "Quantity"), ("${QUANTITY}", "Quantity"),
    ("reference", "Reference"), ("References", "Reference"),
    ("designator", "Reference"), ("value", "Value"), ("mpn", "MPN"),
    ("digikey", "DigiKey"), ("${DNP}", "${DNP}"), ("Custom", "Custom"),
    ("custom", "Custom"),
])
def test_resolve_source(source, want):
    assert bc.resolve_source(source, LOGICAL, ["Reference", "Custom"]) == want


def test_resolve_source_refuses_an_ambiguous_case_match():
    assert bc.resolve_source("tol", LOGICAL, ["Tol", "TOL"]) is None


def test_resolve_columns_names_every_bad_source_and_the_fields():
    with pytest.raises(ValueError, match="Nope") as exc:
        bc.resolve_columns([("A", "Nope"), ("B", "MPN"), ("C", "Gone")], LOGICAL,
                           ["Reference", "Value", "Tolerance"])
    msg = str(exc.value)
    assert "'Gone' (header 'C')" in msg
    assert "Tolerance" in msg and "Quantity" in msg


def test_empty_columns():
    assert bc.empty_columns(["A", "B"], [["1", ""], ["", ""]]) == ["B"]
    assert bc.empty_columns(["A"], []) == []


# --- kicad-cli ------------------------------------------------------------------

def test_lowercase_map_gives_the_kicad_spelled_file(tmp_path):
    cli = _cli()
    plain, kicad = tmp_path / "plain", tmp_path / "kicad"
    plain.mkdir()
    kicad.mkdir()
    a = bv.export_variants(cli, SCH, plain, ["generic"], {
        "reference": "reference", "value": "value", "footprint": "footprint",
        "quantity": "quantity"})
    b = bv.export_variants(cli, SCH, kicad, ["generic"], {
        "reference": "Reference", "value": "Value", "footprint": "Footprint",
        "quantity": "${QUANTITY}"})
    assert a["errors"] == b["errors"] == []
    text = (plain / "bom.generic.csv").read_text()
    assert text == (kicad / "bom.generic.csv").read_text()
    assert '"R1,R2",10k,kicad_mcp:R_0603,2' in text
    rep = a["reports"]["generic"]
    assert rep["unfilled"] == [] and rep["empty_columns"] == []
    assert a["warnings"] == []


def test_unknown_source_is_refused_with_the_fields(tmp_path):
    res = bv.export_variants(_cli(), SCH, tmp_path, ["generic"],
                             {"Ref": "reference", "Tol": "Tolerance"})
    assert not (tmp_path / "bom.generic.csv").exists()
    assert "generic" not in res["reports"]
    (err,) = res["errors"]
    assert "'Tolerance' (header 'Tol')" in err
    for field in ("Reference", "Value", "MPN", "DigiKey"):
        assert field in err


def test_a_column_empty_on_every_line_is_reported(tmp_path):
    res = bv.export_variants(_cli(), SCH, tmp_path, ["generic"],
                             {"Ref": "reference", "Flag": "${DNP}"})
    assert res["reports"]["generic"]["empty_columns"] == ["Flag"]
    assert any("empty on every line: Flag" in w for w in res["warnings"])
