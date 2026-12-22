"""#583: a package of unknown size is said to be unknown, never larger, and every
known size is the same measure: the nominal outline, leads included."""
from __future__ import annotations

import pytest

from kicad_mcp.footprints.triage import (
    package_area,
    package_fits,
    package_size,
    triage_parts,
)


def _part(mpn: str, package: str, price: float = 1.0) -> dict:
    return {"mpn": mpn, "unit_price": price, "currency": "USD",
            "quantity_available": 100, "product_status": "Active",
            "parameters": {"Supplier Device Package": package}}


@pytest.mark.parametrize("name", [
    "DSBGA-6", "6-DSBGA", "WLCSP", "WLCSP-9", "4-X2SON", "X2SON-4", "6-UDFN",
    "6-UDFN Exposed Pad", "12-VQFN-HR", "16-VQFN-HR", "20-UQFN", "Module",
    "LQFP-48", "20-SSOP", "SOIC-16 Wide", '16-SOIC (0.295", 7.50mm Width)', "", None,
])
def test_a_name_that_fixes_no_size_is_unknown(name):
    size = package_size(name)
    assert (size.area, size.source) == (None, "unknown")
    assert package_area(name) is None


@pytest.mark.parametrize("name,area", [
    ("DFN-8 (2.00mm x 2.00mm)", 4.0),
    ("8-WSON (2.00 mm x 2.00 mm)", 4.0),
    ("DFN-8 2x2mm", 4.0),
    ("8-UDFN (3.00mm x 2.00mm x 0.60mm)", 6.0),
    ("6-DSBGA (1.2x0.8)", 0.96),
    ("4-X2SON (1x1)", 1.0),
    ("14-VQFN-HR (3x2)", 6.0),
    ("VSON-8-1EP_3x3mm_P0.65mm_EP1.6x2.4mm", 9.0),
    ("48-LQFP (7x7)", 81.0),              # leads reach 1 mm past each side
])
def test_a_size_in_the_string_is_read(name, area):
    size = package_size(name)
    assert size.source == "string"
    assert size.area == pytest.approx(area)


@pytest.mark.parametrize("name,length,width", [
    ("SOT-553", 1.6, 1.6), ("SOT-583", 2.1, 1.6), ("6-SOT-563", 1.6, 1.6),
    ("SOT-23-5", 2.9, 2.8), ("SOT-23-3", 2.9, 2.4), ("SC-70-5", 2.0, 2.1),
    ("SOIC-8", 4.9, 6.0), ('8-SOIC (0.154", 3.90mm Width)', 4.9, 6.0),
    ("MSOP-8", 3.0, 4.9), ("8-VSSOP", 3.0, 4.9), ("TSSOP-16", 5.0, 6.4),
    ('8-TSSOP, 8-MSOP (0.118", 3.00mm Width)', 3.0, 4.9),
    ("0603 (1608 Metric)", 1.6, 0.8),
    # the bracketed size of a leaded part is its body, so the table wins
    ("8-SOIC (3.9x4.9)", 4.9, 6.0),
])
def test_table_sizes_are_the_outline_with_leads(name, length, width):
    size = package_size(name)
    assert size.source == "table"
    assert size.area == pytest.approx(length * width)


def test_a_bare_dfn_is_said_to_be_an_assumption():
    assert package_size("DFN-8").source == "typical"
    res = triage_parts({"part_class": "buck", "package_ceiling": "QFN-20"},
                       [_part("B", "8-SOIC"), _part("A", "DFN-8")])
    checks = {e["candidate"]["mpn"]: e["evaluation"]["checks"][0]
              for e in res["meets"] + res["fails"]}
    assert checks["A"]["status"] == "meets"
    assert "DFN-8 names no size, 9 mm² assumed" in checks["A"]["note"]
    assert checks["B"]["status"] == "fails"


def test_the_ceiling_check_names_the_unknown_package():
    assert package_fits("DSBGA-6", "SOT-23-5") is None
    (row,) = triage_parts({"part_class": "buck", "package_ceiling": "SOT-23-5"},
                          [_part("BGA", "DSBGA-6")])["marginal"]
    assert "size of DSBGA-6 is unknown" in row["evaluation"]["checks"][0]["note"]


@pytest.mark.parametrize("ranking", ["lexicographic", "weighted", "pareto"])
@pytest.mark.parametrize("unknown", ["DSBGA-6", "WLCSP", "4-X2SON", "6-UDFN", "Module"])
def test_no_reason_claims_an_order_for_an_unknown_size(ranking, unknown):
    parts = [_part("BGA", unknown), _part("SOT", "SOT-23-5")]
    res = triage_parts({"part_class": "buck", "priorities": ["package"]}, parts,
                       ranking=ranking)
    why = res["ranked"][0]["why_over_next"]
    assert "unknown for BGA" in why
    for text in [r["why_over_next"] for r in res["ranked"]] + [res["rationale"]]:
        assert "smaller" not in text
        assert "better package" not in text
    sources = {r["candidate"]["mpn"]: r["field_sources"]["package"] for r in res["ranked"]}
    assert (sources["BGA"]["area_mm2"], sources["BGA"]["area_from"]) == (None, "unknown")
    assert sources["SOT"]["area_from"] == "table"


def test_a_pareto_trade_off_with_an_unknown_size_says_unknown():
    parts = [_part("BGA", "DSBGA-6", price=0.5), _part("SOT", "SOT-23-5", price=1.0)]
    res = triage_parts({"part_class": "buck", "priorities": ["package", "price"]}, parts,
                       ranking="pareto")
    assert res["ranked"][0]["why_over_next"] == (
        "trade-off with SOT on the same layer (better price; package unknown for BGA); "
        "MPN order")


def test_two_known_sizes_are_still_ordered():
    res = triage_parts({"part_class": "buck", "priorities": ["package"]},
                       [_part("BIG", "8-SOIC"), _part("SMALL", "SOT-23-5")])
    assert res["ranked"][0]["why_over_next"] == (
        "smaller package than BIG (SOT-23-5, 8.12 mm² vs SOIC-8, 29.4 mm²)")


def test_any_unknown_priority_is_unknown_not_worse():
    known, blank = _part("KNOWN", "SOT-23-5"), _part("BLANK", "SOT-23-5")
    known["parameters"]["Current - Output"] = "1A"
    res = triage_parts({"part_class": "buck", "priorities": ["output_current"]},
                       [blank, known])
    assert res["ranked"][0]["why_over_next"] == (
        "output_current is unknown for BLANK, which ranks after (1 A vs unknown)")
