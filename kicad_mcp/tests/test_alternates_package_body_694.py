"""#694: a package name sold with several bodies is not a drop-in by name alone.

The listings are hand-written in DigiKey's wording; no distributor was asked.
"""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.alternates import compare_footprint, find_alternates
from silkrein.parts.footprints.supply import DEFAULT_SUPPLY_ORDER, _merge_candidates

NARROW = '8-SOIC (0.154", 3.90mm Width)'
MID = '8-SOIC (0.173", 4.40mm Width)'
WIDE = '8-SOIC (0.209", 5.30mm Width)'
WIDE_16 = '16-SOIC (0.295", 7.50mm Width)'
MSOP = '8-TSSOP, 8-MSOP (0.118", 3.00mm Width)'
DUAL_OPAMP = {"1": "OUT1", "2": "IN1-", "3": "IN1+", "4": "V-",
              "5": "IN2+", "6": "IN2-", "7": "OUT2", "8": "V+"}
SPEC = {"part_class": "opamp", "constraints": [
    {"field": "gain_bandwidth_hz", "op": ">=", "value": 1, "unit": "MHz"}]}


def _listing(mpn, device, case=None, **extra):
    params = {"Supplier Device Package": device, "Gain Bandwidth Product": "1.2 MHz"}
    if case:
        params["Package / Case"] = case
    return {"mpn": mpn, "source": "digikey", "quantity_available": 10,
            "pins": DUAL_OPAMP, "parameters": params, **extra}


def _classified(original, candidate):
    (row,) = find_alternates(original, [candidate], requirement=SPEC)["alternates"]
    assert row["pins"]["status"] in ("match", "not_compared")
    assert row["parameters"]["status"] == "meets"
    return row


def _status(a, b):
    one, two = (compare_footprint({"package": x}, {"package": y})
                for x, y in ((a, b), (b, a)))
    assert one["status"] == two["status"]
    return one["status"]


@pytest.mark.parametrize("original,candidate", [
    ((NARROW,), (WIDE,)),
    # as DigiKey lists LM358DR and LM358PSR: the width is in the other parameter only
    (("8-SOIC", NARROW), ("8-SO", WIDE)),
])
def test_a_wider_soic_is_another_package(original, candidate):
    row = _classified(_listing("LM358DR", *original), _listing("LM358PSR", *candidate))
    assert row["class"] == "functional"
    assert row["footprint"]["status"] == "different"
    assert row["footprint"]["reason"] == "body width 3.9 mm vs 5.3 mm"
    assert "body width 3.9 mm vs 5.3 mm" in row["reason"]


def test_the_same_stated_width_is_still_a_drop_in():
    row = _classified(_listing("LM358DR", "8-SOIC", NARROW), _listing("LM358DT", "8-SO", NARROW))
    assert row["class"] == "drop_in"
    assert row["footprint"]["basis"] == "package_dims"


@pytest.mark.parametrize("candidate", [("SOT-23-8 Thin, TSOT-23-8",), ("TSOT-23-8",),
                                       ("SOT-23-8", "SOT-23-8 Thin, TSOT-23-8")])
def test_a_thin_sot23_is_another_package(candidate):
    row = _classified(_listing("A", "SOT-23-8"), _listing("B", *candidate))
    assert row["class"] == "functional"
    assert "TSOT" in row["footprint"]["reason"]
    assert _classified(_listing("A", *candidate), _listing("B", *candidate))["class"] == "drop_in"


@pytest.mark.parametrize("original,candidate,missing", [
    (("8-SOIC",), ("8-SOIC",), "the original or the candidate"),
    (("8-SOIC", NARROW), ("8-SOIC",), "the candidate"),
    (("8-SOIC",), ("8-SO", WIDE), "the original"),
])
def test_a_name_with_no_size_stated_is_unknown(original, candidate, missing):
    row = _classified(_listing("A", *original), _listing("B", *candidate))
    assert row["class"] == "unknown"
    assert row["possible"] == ["drop_in", "functional"]
    assert row["footprint"]["reason"].endswith(f"stated for {missing}")


@pytest.mark.parametrize("a,b,status", [
    (NARROW, MID, "different"),                 # their outlines are within 6 % in area
    (NARROW, "SOIC-8 (4.9x3.9)", "same"), (NARROW, "SOIC-8 (4.9x6.0)", "same"),
    (WIDE, "8-SOIC (5.3x5.3)", "same"), (WIDE_16, "SOIC-16 (10.3x7.5)", "same"),
    ('16-SOIC (0.154", 3.90mm Width)', "SOIC-16 Wide", "different"),
    (WIDE_16, "SOIC-16 Wide", "unknown"),
    (MSOP, '8-VFSOP, 8-MSOP (0.091", 2.30mm Width)', "different"),
    (MSOP, "8-VSSOP (3x3)", "same"),
    ("16-WQFN (3x3)", "16-VQFN (4x4)", "different"), ("16-WQFN (3x3)", "16-VQFN", "unknown"),
    ("DFN-8", "DFN-8", "unknown"), ("8-WSON (2x3)", "8-WSON (3x2)", "same"),
    ("48-LQFP (7x7)", "48-LQFP (7x7)", "same"), ("48-LQFP", "48-LQFP", "unknown"),
    ("Module", "Module", "unknown"), ("6-DSBGA", "6-DSBGA", "unknown"),
    # names with one body need no size
    ("SOT-23-5", "SC-74A, SOT-753", "same"), ("0603 (1608 Metric)", "0603", "same"),
    ("SOT-223-4", "SOT-223-4", "same"), ("TO-252-3", "TO-252-3", "same"),
    ("DO-214AC, SMA", "DO-214AC, SMA", "same"), ("8-PDIP", '8-DIP (0.300", 7.62mm)', "same"),
    ('24-DIP (0.300", 7.62mm)', '24-DIP (0.600", 15.24mm)', "different"),
    ("24-DIP", "24-DIP", "unknown"),
    # three leads: TO-236 is 1.3 mm wide, SOT-23-3 may also be the 1.6 mm body
    ("TO-236AB", "SOT-23 (TO-236)", "same"), ("SOT-23-3", "SOT-23-3", "unknown"),
    ("SOT-23-3 (2.9x1.3)", "SOT-23-3 (2.9x1.6)", "different"),
])
def test_what_the_strings_state_decides(a, b, status):
    assert _status(a, b) == status


@pytest.mark.parametrize("text", [
    NARROW, MID, WIDE, WIDE_16, MSOP, '8-SOIC (0.240", 6.10mm Width)', "SOIC-16 Wide",
    '28-SOIC (0.295", 7.50mm Width)', '20-SSOP (0.209", 5.30mm Width)', "20-SSOP",
    '8-TSSOP (0.173", 4.40mm Width)', "TSSOP-8 (3.0x6.4)", "MSOP-8 (3x4.9)",
    "12-VQFN-HR (3x2)", "U-DFN2020-6", "PowerPAK SO-8", "1008 (2520 Metric)", "SOT-23-THIN",
])
def test_a_text_never_differs_from_itself(text):
    assert _status(text, text) != "different"


@pytest.mark.parametrize("original,status", [
    (NARROW, "unknown"), (WIDE_16.replace("16-", "8-"), "different")])
def test_vendors_that_state_two_widths_do_not_settle_it(original, status):
    rows = [{**_listing("B", "8-SOIC", NARROW), "source": "mouser"}, _listing("B", "8-SOIC", WIDE)]
    (merged,) = _merge_candidates(rows, DEFAULT_SUPPLY_ORDER)
    got = compare_footprint(_listing("A", "8-SOIC", original), merged, "opamp")
    assert got["status"] == status, got
    assert "3.9 mm" in got["reason"] and "5.3 mm" in got["reason"]
