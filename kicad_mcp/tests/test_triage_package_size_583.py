"""#583: a package of unknown size is said to be unknown, never larger, and every
known size is the same measure: the nominal outline, leads included."""
from __future__ import annotations

import pytest
from silkroute.parts.footprints.supply import DEFAULT_SUPPLY_ORDER, _merge_candidates

from kicad_mcp.footprints.triage import (
    extract_fields,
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
    "LQFP-48", "20-SSOP", "SOIC-16 (9x9)", "SOIC-16 Wide",
    '28-SOIC (0.295", 7.50mm Width)', '8-SOIC (0.240", 6.10mm Width)', "", None,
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
    ("44-MQFP (10x10)", 13.2 * 13.2), ("100-PQFP (20x14)", 23.2 * 17.2),    # 1.6 mm
    # a name with several bodies: the stated body decides, and its leads are added
    ("16-SOIC (10.3x7.5)", 10.3 * 10.3), ("SOIC-16 (10.30mm x 7.50mm)", 10.3 * 10.3),
    ("SOIC-16 Wide (10.3x7.5)", 10.3 * 10.3), ("8-SOIC (5.3x5.3)", 5.3 * 7.9),
    ("8-VSSOP (2.3x2)", 2.0 * 3.1), ("28-TSSOP (9.7x4.4)", 9.7 * 6.4),
    ("20-SSOP (7.2x5.3)", 7.2 * 7.8), ("SOT-23-3 (2.9x1.6)", 2.9 * 2.8),
    ("SOIC-16W_7.5x10.3mm_P1.27mm", 10.3 * 10.3), ("SOIC-8_3.9x4.9mm_P1.27mm", 4.9 * 6.0),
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
    ("8-SOIC (3.9x4.9)", 4.9, 6.0), ("SOIC-8 (5x4)", 4.9, 6.0),
    ("8-VSSOP (3x3)", 3.0, 4.9), ("SOT-23-5 (2.9x1.6)", 2.9, 2.8),
    ("SOT-223 (6.5x3.5)", 6.5, 7.0),
    # DigiKey's width decides between the bodies one name stands for
    ('16-SOIC (0.295", 7.50mm Width)', 10.3, 10.3), ('8-SOIC (0.209", 5.30mm Width)', 5.2, 7.9),
    ('8-SOIC (0.173", 4.40mm Width)', 5.0, 6.2), ('20-SSOP (0.209", 5.30mm Width)', 7.2, 7.8),
    # or already the outline
    ("MSOP-8 (3x4.9)", 3.0, 4.9), ("TSSOP-8 (3.0x6.4)", 3.0, 6.4),
])
def test_table_sizes_are_the_outline_with_leads(name, length, width):
    size = package_size(name)
    assert size.source == "table"
    assert size.area == pytest.approx(length * width)


@pytest.mark.parametrize("package,ceiling,status", [
    ("16-SOIC (10.3x7.5)", "SOIC-16", "fails"),
    ("8-SOIC (5.3x5.3)", "SOIC-8", "fails"),
    ("8-VSSOP (2.3x2)", "SOT-23-5", "meets"),
    ("16-SOIC (9.9x3.9)", "SOIC-16", "meets"),
])
def test_a_ceiling_is_judged_on_the_stated_body(package, ceiling, status):
    ((entry,),) = [res[status] for res in [triage_parts(
        {"part_class": "buck", "package_ceiling": ceiling}, [_part("A", package)])]]
    if status == "fails":
        assert entry["evaluation"]["checks"][0]["note"] == f"{package} is larger than {ceiling}"


NARROW, WIDE = '16-SOIC (0.154", 3.90mm Width)', '16-SOIC (0.295", 7.50mm Width)'


def _digikey(mpn: str, device: str, case: str, **extra) -> dict:
    part = {**_part(mpn, device), **extra}
    part["parameters"]["Package / Case"] = case
    return part


@pytest.mark.parametrize("device,case,ceiling,status", [
    ("16-SOIC", WIDE, "SOIC-16", "fails"), ("16-SOIC", WIDE, "SOT-23-5", "fails"),
    ("20-SSOP", '20-SSOP (0.209", 5.30mm Width)', "SOT-223", "fails"),
    ("20-SSOP", "20-SSOP", "SOT-223", "marginal"),
    ("16-SOIC", NARROW, "SOIC-16", "meets"),
    ("16-SOIC (10.3x7.5)", WIDE, "SOIC-16", "fails"),
    ("8-VSSOP", '8-VFSOP (0.091", 2.30mm Width)', "SOT-23-5", "meets"),
    ("8-VSSOP", '8-TSSOP, 8-MSOP (0.118", 3.00mm Width)', "MSOP-8", "meets"),
])
def test_the_body_width_in_the_other_digikey_parameter_is_read(device, case, ceiling, status):
    (entry,) = triage_parts({"part_class": "buck", "package_ceiling": ceiling},
                            [_digikey("A", device, case)])[status]
    if (device, case, ceiling) == ("16-SOIC", WIDE, "SOIC-16"):
        assert case in entry["evaluation"]["checks"][0]["note"]


def test_a_name_of_unknown_size_is_not_replaced_by_the_other_parameters_name():
    fields = extract_fields("buck", _digikey("A", "TO-252-3", "TO-252-3, DPAK (2 Leads + Tab)"))
    assert fields["package_raw"] == "TO-252-3"


def test_a_wide_body_is_not_ranked_as_the_narrow_one_it_is_named_like():
    for wide, why in ((_digikey("WIDE", "16-SOIC", WIDE), "smaller package than WIDE"),
                      (_part("WIDE", "SOIC-16 Wide"), "package size is unknown for WIDE")):
        res = triage_parts({"part_class": "buck", "priorities": ["package"]},
                           [wide, _part("QFN", "64-QFN (8x8)")])
        assert [r["candidate"]["mpn"] for r in res["ranked"]] == ["QFN", "WIDE"]
        assert why in res["ranked"][0]["why_over_next"]


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("wide,status,source", [
    (WIDE, "fails", "table"), ("SOIC-16 Wide", "marginal", "unknown")])
def test_a_vendor_that_states_only_the_name_does_not_hide_another_ones_width(
        flip, wide, status, source):
    rows = [{**_part("A", "16-SOIC"), "source": "mouser"},
            _digikey("A", "16-SOIC", wide, source="digikey")]
    (cand,) = _merge_candidates(rows[::-1] if flip else rows, DEFAULT_SUPPLY_ORDER)
    (entry,) = triage_parts({"part_class": "buck", "package_ceiling": "SOIC-16"},
                            [cand])[status]
    assert entry["field_sources"]["package"]["area_from"] == source
    # and it still fails a ceiling that even the smaller reading is over
    assert triage_parts({"part_class": "buck", "package_ceiling": "SOIC-8"},
                        [cand])["counts"]["fails"] == 1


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
