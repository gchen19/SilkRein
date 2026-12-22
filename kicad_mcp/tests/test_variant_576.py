"""#576: the package an order code names, from the tables vendors print."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("pypdf")

from silkroute.parts.extraction.variant import Variant, check_variant, resolve_variant
from silkroute.parts.package_family import family_classes, find_packages, same_family

from tests._text_pdf import write_text_pdf

TI_OLD = """XY358 dual operational amplifier
PACKAGE OPTION ADDENDUM
Orderable Device  Status  Package Type  Package Drawing  Pins  Package Qty
XY358DGKR   ACTIVE  VSSOP  DGK  8  2500  RoHS & Green
XY358DR     ACTIVE  SOIC   D    8  2500  RoHS & Green
XY358P      ACTIVE  PDIP   P    8  50    RoHS & Green"""
TI_NEW = """TPS5430 step-down converter
Orderable part number  Status  Material type  Package | Pins  Package qty | Carrier
TPS5430DDAR.A  Active  Production  SO PowerPAD (DDA) | 8  2500 | LARGE T&R
TPS54302DDCR   Active  Production  SOT-23-THIN (DDC) | 6  3000 | LARGE T&R"""
TI_DEVICE_TABLE = "PART NUMBER  PACKAGE\nXY358D  SOIC (8), XY358DGK  VSSOP (8), XY358DSG  WSON (8)"
# TI prints the base number as the marking of the SOIC
TI_MARKED = """XY393 dual comparator
Orderable part number  Status  Package | Pins  Package qty | Carrier  RoHS  Temp  Part marking
XY393D     Obsolete  Production  SOIC (D) | 8       -        Yes  0 to 70  XY393
XY393DR    Active    Production  SOIC (D) | 8       2500 | LARGE T&R  Yes  NIPDAU  0 to 70  XY393
XY393DGKR  Active    Production  VSSOP (DGK) | 8    2500 | LARGE T&R  Yes  NIPDAU  0 to 70  MBS
XY393P     Active    Production  PDIP (P) | 8       50 | TUBE  Yes  NIPDAU  0 to 70  XY393P
XY393PWR   Active    Production  TSSOP (PW) | 8     2000 | LARGE T&R  Yes  NIPDAU  0 to 70  Y393"""
STM32 = """Ordering information scheme
Example: STM32 G 031 K 8 T 6
K = 32 pins
C = 48 pins
T = LQFP
U = UFQFPN"""
ST = """Order code   Package    Packing
LIS3DHTR     LGA-16     Tape and reel
LD1117V33    TO-220     Tube
LD1117S33TR  SOT-223    Tape and reel"""
ADI = """Model 1  Temperature Range  Package Description  Package Option  Branding
AD8605ARTZ-REEL7  -40C to +125C  5-Lead SOT-23  RJ-5  B3
AD8606ARMZ        -40C to +125C  8-Lead MSOP    RM-8  B6A
AD8606ARZ-REEL    -40C to +125C  8-Lead SOIC_N  R-8"""
LTC = """LEAD FREE FINISH  TAPE AND REEL  PART MARKING  PACKAGE DESCRIPTION
LT3045EDD#PBF   LT3045EDD#TRPBF   LGYP  10-Lead (3mm x 3mm) Plastic DFN
LT3045EMSE#PBF  LT3045EMSE#TRPBF  3045  12-Lead Plastic MSOP
LT3045EQ#PBF    LT3045EQ#TRPBF    LT3045Q  5-Lead Plastic DD-Pak"""
MICROCHIP = """PRODUCT IDENTIFICATION SYSTEM   PART NO. X /XX
Package:  MC = Plastic DFN (2x3), 8-lead
          SN = Plastic SOIC (150 mil Body), 8-lead
          P  = Plastic DIP (300 mil body), 8-lead"""
ATMEL = """Speed  Power supply  Ordering code  Package
20  1.8 - 5.5V  ATmega328P-AU  32A   Industrial
20  1.8 - 5.5V  ATmega328P-PU  28P3  Industrial
32A   32-lead, Thin (1.0 mm) Plastic Quad Flat Package (TQFP)
28P3  28-lead, 0.300" Wide, Plastic Dual Inline Package (PDIP)"""
ONSEMI = """Device  Package  Shipping
LM324DR2G     SOIC\u201314 (Pb\u2013Free)  2500 / Tape & Reel
MMBT3904LT1G  SOT\u201323 (Pb\u2013Free)   3,000 / Tape & Reel
LM358DMR2G    Micro8 (Pb\u2013Free)   4,000 / Tape & Reel"""
NEXPERIA = """Type number  Name  Description  Version
74LVC1G08GW  TSSOP5  plastic thin shrink small outline package; 5 leads  SOT353-1
74HC595D     SO16    plastic small outline package; 16 leads  SOT109-1
74HC595DB    SSOP16  plastic shrink small outline package; 16 leads  SOT338-1"""
DIODES = """Part Number  Package  Marking  Reel size
AP62250WU-7  TSOT26   T5       7
AP62250Z6-7  SOT563   T5       7"""
MAXIM = """PART  TEMP RANGE  PIN-PACKAGE
MAX3232CSE+  0C to +70C  16 Narrow SO
MAX3232CUE+T  0C to +70C  16 TSSOP"""


@pytest.fixture
def pdf(tmp_path):
    return lambda *pages: write_text_pdf(tmp_path / "ds.pdf", list(pages))


@pytest.mark.parametrize(("page", "part", "family", "pins", "code"), [
    (TI_OLD, "XY358DGKR", "VSSOP", 8, "DGK"),
    (TI_OLD, "XY358DR", "SOIC", 8, "D"),
    (TI_OLD, "XY358P", "PDIP", 8, "P"),
    (TI_OLD, "XY358DGK", "VSSOP", 8, "DGK"),        # printed only on a reel
    (TI_OLD, "XY358D", "SOIC", 8, "D"),             # not the DGK that starts the same
    (TI_OLD, "XY358DRG4", "SOIC", 8, "D"),
    (TI_OLD, "XY358DGKT", "VSSOP", 8, "DGK"),       # the other reel
    (TI_MARKED, "XY393P", "PDIP", 8, "P"),
    (TI_MARKED, "XY393PW", "TSSOP", 8, "PW"),
    ("Device  Package\nTPS2116DRLR  SOT-5X3 (DRL) | 8  4000", "TPS2116DRLR", "SOT-5X3", 8, "DRL"),
    ("Package  Orderable\nSOIC (D)  8  XY358DR  XY358", "XY358DR", "SOIC", 8, "D"),
    (TI_NEW, "TPS5430DDAR", "SO", 8, "DDA"),
    (TI_NEW, "TPS5430", "SO", 8, "DDA"),            # a base number with one package
    (TI_NEW, "TPS54302DDCR", "SOT-23", 6, "DDC"),
    (TI_DEVICE_TABLE, "XY358DGK", "VSSOP", 8, ""),
    (STM32, "STM32G031K8T6", "LQFP", 32, "T"),
    (STM32, "STM32G031C8U6TR", "UFQFPN", 48, "U"),
    (ST, "LIS3DHTR", "LGA", 16, ""),
    (ST, "LD1117V33", "TO-220", None, ""),
    (ST, "LD1117S33TR", "SOT-223", None, ""),
    (ADI, "AD8605ARTZ-REEL7", "SOT-23", 5, "RJ-5"),
    (ADI, "AD8605ARTZ", "SOT-23", 5, "RJ-5"),
    (ADI, "AD8606ARMZ-REEL", "MSOP", 8, "RM-8"),
    (ADI, "AD8606ARZ", "SOIC_N", 8, "R-8"),
    (ADI, "AD8606AR", "SOIC_N", 8, "R-8"),          # R is the package here, no reel
    (ADI, "AD8605ARTZ-R2", "SOT-23", 5, "RJ-5"),
    (LTC, "LT3045EDD#PBF", "DFN", 10, ""),
    (LTC, "LT3045EMSE", "MSOP", 12, ""),
    (LTC, "LT3045EQ#PBF", "DD-PAK", 5, ""),         # marked LT3045Q, which is no order code
    (LTC, "LT3045EQ", "DD-PAK", 5, ""),
    (MICROCHIP, "MCP6002-E/SN", "SOIC", 8, "SN"),
    (MICROCHIP, "MCP6002T-I/MC", "DFN", 8, "MC"),
    (ATMEL, "ATMEGA328P-AU", "TQFP", 32, "32A"),
    (ATMEL, "ATmega328P-PU", "PDIP", 28, "28P3"),
    (ONSEMI, "LM324DR2G", "SOIC", 14, ""),
    (ONSEMI, "MMBT3904LT1G", "SOT-23", None, ""),
    (ONSEMI, "MMBT3904LT3G", "SOT-23", None, ""),
    (ONSEMI, "LM358DMR2G", "MICRO8", 8, ""),
    (DIODES, "AP62250WU-7", "TSOT-26", 6, ""),
    (NEXPERIA, "74LVC1G08GW", "TSSOP", 5, ""),
    (NEXPERIA, "74HC595D,118", "SO", 16, ""),
    (NEXPERIA, "74HC595D", "SO", 16, ""),           # not the DB that starts the same
    (MAXIM, "MAX3232CSE+", "SO", 16, ""),
    (MAXIM, "MAX3232CUE", "TSSOP", 16, ""),
])
def test_order_code_names_its_package(pdf, page, part, family, pins, code):
    found = resolve_variant(pdf("front page", page), part)
    assert found is not None
    assert (found.family, found.pins, found.code, found.page) == (family, pins, code, 2)


@pytest.mark.parametrize(("page", "part"), [
    (TI_OLD, "XY358"),                      # three packages
    (TI_OLD, "XY358PWR"),                   # not in the table; not the PDIP "XY358P"
    (TI_NEW, "TPS54"),
    (TI_MARKED, "XY393"),                   # its only plain print is the marking
    (TI_MARKED, "XY393N"),
    (TI_MARKED, "XY393DRL"),                # DRL is a SOT-5X3, no reel of D
    ("XY358  SOIC (8)  4.9 mm\nXY358DR SOIC D 8 2500\nXY358PWR TSSOP PW 8 2000", "XY358"),
    (ST, "LD1117"),                         # two packages
    ("AB1234X  SOIC-8  tube\nAB1234X  TSSOP-14  reel", "AB1234X"),
    ("AB1234 converter in SOIC\nAB1234DR SOIC D 8 2500\nAB1234PWR TSSOP PW 8 2000", "AB1234"),
    ("nothing here", "LM358DR"),
    (TI_OLD, ""),
    (TI_OLD, None),
])
def test_unsure_is_none(pdf, page, part):
    assert resolve_variant(pdf(page), part) is None


def test_wrapped_cell(pdf):
    page = "Order code  Marking\nSTLM20W87F  T20\n            SOT323-5L\nSTLM20DD9F  M20  UDFN-4L"
    assert resolve_variant(pdf(page), "STLM20W87F").label() == "SOT-323-5"
    assert resolve_variant(pdf(page), "STLM20DD9F").label() == "UDFN-4"


def test_file_that_is_not_a_pdf(tmp_path):
    broken = tmp_path / "x.pdf"
    broken.write_bytes(b"%PDF-1.4 not really")
    assert resolve_variant(broken, "LM358DR") is None


# --- agreement --------------------------------------------------------------------


def _extraction(family, pins):
    return SimpleNamespace(package_family=family, pin_count=pins)


MSOP8 = Variant("VSSOP", "DGK", 8, 26)


@pytest.mark.parametrize(("family", "pins", "variant", "code", "problems"), [
    ("MSOP-8", 8, MSOP8, "", []),
    ("VSSOP-8", 8, MSOP8, "DGK0008A", []),
    ("SOIC-8", 8, MSOP8, "", ["package"]),
    ("SOIC-14", 14, MSOP8, "", ["package", "pin count"]),
    ("MSOP-8", 8, MSOP8, "D0008A", ["drawing"]),
    ("TO-252-3", 2, Variant("TO-252", "KVU", 3, 9), "", []),        # the tab is a lead or not
    ("SO-8", 8, Variant("SOIC_N", "R-8", 8, 3), "MS-012-AA", []),
    ("anything", 8, None, "", []),
])
def test_check_variant(family, pins, variant, code, problems):
    found = check_variant(_extraction(family, pins), variant, drawing_code=code)
    assert [f.split(":")[0] for f in found] == problems


def test_reason_says_where_the_package_was_read():
    [reason] = check_variant(_extraction("SOIC-8", 8), MSOP8)
    assert "page 26" in reason
    assert "VSSOP-8 (DGK)" in reason


# --- names -------------------------------------------------------------------------


@pytest.mark.parametrize(("a", "b", "same"), [
    ("VSSOP-8", "MSOP-8", True), ("SO-8", "SOIC-8", True), ("SOT-23-5", "TSOP-5", True),
    ("SOT23", "TO-236AB", True), ("WQFN-16-EP", "VQFN", True), ("DIP-8", "PDIP", True),
    ("LQFP-32", "UFQFPN32", False), ("LQFP-32", "WLCSP-36", False), ("TO-220", "TO-263-3", False),
    ("mystery", "SOIC", None),
])
def test_same_family(a, b, same):
    assert same_family(a, b) is same


def test_small_no_lead_parts_go_by_either_name():
    assert same_family("QFN-8", "DFN-8", 8) is True
    assert same_family("QFN-32", "DFN-32", 32) is False


@pytest.mark.parametrize(("text", "family", "pins", "same_as"), [
    ("TSOT26", "TSOT-26", 6, "SOT-23-6"), ("TSOT-25", "TSOT-25", 5, "SOT-23-5"),
    ("TSOT28", "TSOT-28", 8, "TSOT-23-8"), ("TSOT-23-6", "TSOT-23", 6, "SOT-23-6"),
    ("SOT-5X3 (DRL) | 6", "SOT-5X3", 6, "SOT-563"), ("SOT5X3", "SOT-5X3", None, "SOT-583"),
    ("Micro8 (Pb-Free)", "MICRO8", 8, "MSOP-8"), ("Micro-10", "MICRO10", 10, "MSOP-10"),
    ("5-Lead Plastic DD-Pak", "DD-PAK", 5, "TO-263-5"), ("D-Pak", "D-PAK", None, "TO-252"),
    ("PG-DSO-8", "PG-DSO", 8, "SOIC-8"), ("PG-TO252-3", "TO-252", 3, "DPAK"),
    ("SuperSOT-6", "SUPERSOT6", 6, "SOT-23-6"),
])
def test_names_with_a_number_of_their_own(text, family, pins, same_as):
    [found] = find_packages(text)
    assert (found.family, found.pins) == (family, pins)
    assert same_family(found.family, same_as) is True


def test_infineons_prefix_is_not_part_of_the_name():
    assert same_family("PG-TO252-3", "DPAK") is True
    assert same_family("PG-DSO-8", "TSSOP-8") is False


@pytest.mark.parametrize("text", ["Micro8 Leadless", "PG-TDSO-8", "SuperSOT-8"])
def test_names_that_only_begin_like_another(text):
    assert not family_classes(text) & {"msop", "so", "sot23"}


def test_prose_is_not_a_package():
    assert find_packages("so 5 of them, for this reason") == []
    assert family_classes("") == frozenset()


def test_base_number_beside_all_its_packages_is_unsure(pdf):
    assert resolve_variant(pdf("XY358  SOIC (8)  VSSOP (8)"), "XY358") is None
    assert resolve_variant(pdf("LMV321  SOT-23 (5), SC70 (5)"), "LMV321") is None


# TI's current first page: the number is printed once, beside any of its packages
CELLS = ("D (SOIC, 8)  4.9 mm x 6 mm", "DGK (VSSOP, 8)  3 mm x 4.9 mm", "P (PDIP, 8)  9.81 mm")
OLD_CELLS = ("SOIC (8)  4.90 mm x 3.91 mm", "VSSOP (8)  3.00 mm x 3.00 mm", "PDIP (8)  9.81 mm")
TI_ORDERS = """Orderable part number  Status  Package | Pins  Package qty | Carrier  RoHS  Marking
XY393DR    Active  Production  SOIC (D) | 8    2500 | LARGE T&R  Yes  XY393
XY393DGKR  Active  Production  VSSOP (DGK) | 8    2500 | LARGE T&R  Yes  MBS
XY393P     Active  Production  PDIP (P) | 8    50 | TUBE  Yes  XY393P
XY393BIDR    Active  Production  SOIC (D) | 8    2500 | LARGE T&R  Yes  X393B
XY393BIDGKR  Active  Production  VSSOP (DGK) | 8    2500 | LARGE T&R  Yes  3BMB"""


def _device_table(cells, at, part="XY393"):
    rows = [f"{part if i == at else '':10}{c}" for i, c in enumerate(cells)]
    if at == "between":
        rows.insert(1, part)
    return "\n".join(["Package Information", "PART NUMBER  PACKAGE  PACKAGE SIZE", *rows,
                      "(1) For more information, see Section 11."])


@pytest.mark.parametrize("orders", [(), (TI_ORDERS,)])
@pytest.mark.parametrize("cells", [CELLS, OLD_CELLS])
@pytest.mark.parametrize("at", [0, 1, 2, "between"])
def test_a_number_printed_once_beside_several_packages_is_unsure(pdf, at, cells, orders):
    """The row it stood on was taken for its package, VSSOP-8 on the middle one."""
    assert resolve_variant(pdf(_device_table(cells, at), *orders), "XY393") is None


@pytest.mark.parametrize("cell", ["D (SOIC, 8)  4.9 mm x 6 mm", "SOIC (8)  4.90 mm x 3.91 mm"])
@pytest.mark.parametrize("part", ["XY393", "XY393B"])
def test_a_base_number_answers_to_its_order_codes(pdf, cell, part):
    """One package in the device table, more in the packaging table."""
    page = _device_table([cell], 0, part)
    assert resolve_variant(pdf(page, TI_ORDERS), part) is None
    assert resolve_variant(pdf(page), part).label().startswith("SOIC-8")


@pytest.mark.parametrize(("part", "label"), [
    ("XY393DR", "SOIC-8 (D)"), ("XY393D", "SOIC-8 (D)"), ("XY393DGKR", "VSSOP-8 (DGK)"),
    ("XY393DGK", "VSSOP-8 (DGK)"), ("XY393P", "PDIP-8 (P)"), ("XY393BIDR", "SOIC-8 (D)"),
    ("XY393BIDGKR", "VSSOP-8 (DGK)"),
])
@pytest.mark.parametrize("cells", [CELLS, OLD_CELLS])
def test_the_order_codes_of_such_a_sheet_still_resolve(pdf, cells, part, label):
    assert resolve_variant(pdf(_device_table(cells, 1), TI_ORDERS), part).label() == label


def test_an_order_code_that_begins_like_another_is_no_base_number(pdf):
    """National's M is a SOIC and MM a VSSOP; XY358D is no XY358DGK."""
    national = ("Orderable part number  Package | Pins\nXY358M/NOPB  SOIC (D) | 8  95 | TUBE\n"
                "XY358MM/NOPB  VSSOP (DGK) | 8  1000 | SMALL T&R")
    assert resolve_variant(pdf(national), "XY358M").label() == "SOIC-8 (D)"
    device = "XY358D  SOIC (8)  4.90 mm\nXY358DGK  VSSOP (8)  3.00 mm"
    assert resolve_variant(pdf(device, TI_OLD), "XY358D").label().startswith("SOIC-8")


def test_a_base_number_in_a_narrow_and_a_wide_body_is_unsure(pdf):
    rows = "XY7720DR  SOIC (D) | 8  2500\nXY7720DWVR  SOIC (DWV) | 8  1000"
    assert resolve_variant(pdf("XY7720 isolator\n" + rows), "XY7720") is None
    assert resolve_variant(pdf("XY7720  SOIC (8)\n" + rows), "XY7720") is None
    assert resolve_variant(pdf(rows), "XY7720DWVR").label() == "SOIC-8 (DWV)"


def test_two_parts_with_one_package_each_keep_it(pdf):
    page = "PART NUMBER  PACKAGE\nXY5430  DDA (SOIC, 8)\nXY5431  DBV (SOT-23, 5)"
    assert resolve_variant(pdf(page), "XY5430").label() == "SOIC-8 (DDA)"
    assert resolve_variant(pdf(page), "XY5431").label() == "SOT-23-5 (DBV)"
