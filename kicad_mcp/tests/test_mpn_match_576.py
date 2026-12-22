"""#576: which part numbers a library name covers, and which it only resembles.

``OK`` and ``WRONG`` were measured against KiCad 10's stock libraries with the
old prefix rule: it was right on the first table and adopted another part's
footprint on the second.
"""
from __future__ import annotations

import pytest
from silkroute.parts.footprints import kicad_builtin
from silkroute.parts.footprints.mpn_match import (
    EXACT,
    INEXACT,
    PACKING_SUFFIX,
    WILDCARD_FULL,
    match_name,
    package_code,
    same_order_code,
    without_packing,
)

# ordered number -> the stock footprint it has to end on (part of its name)
OK = {
    "NE555DR": "SOIC-8_3.9x4.9mm", "NE555D": "SOIC-8_3.9x4.9mm", "NE555P": "DIP-8",
    "STM32F407VET6": "LQFP-100", "STM32F103C8T6": "LQFP-48", "STM32F103CBU6": "QFN-48",
    "STM32F103RBT6": "LQFP-64", "STM32G431CBT6": "LQFP-48", "STM32G431CBU6": "QFN-48",
    "ATMEGA328P-AU": "TQFP-32", "ATMEGA328P-PU": "DIP-28", "ATMEGA328P-MU": "QFN-32",
    "ATTINY85-20SU": "SOIC-8", "ATTINY85-20PU": "DIP-8", "ATTINY85-20MU": "QFN-20",
    "ATSAMD21G18A-AU": "TQFP-48", "ATSAMD21G18A-MU": "QFN-48",
    "AMS1117-3.3": "SOT-223", "LM1117MP-3.3": "SOT-223", "LM1117DT-3.3": "TO-252",
    "LM1117T-3.3": "TO-220", "MCP1700T-3302E/TT": "SOT-23", "MCP1700T-3302E/MB": "SOT-89",
    "INA219AIDR": "SOIC-8", "INA219AIDCNR": "SOT-23-8",
    "LM2596S-5.0": "TO-263-5", "LM2596T-5.0": "TO-220-5",
    "W25Q128JVSIQ": "SOIC-8_5.3x5.3mm", "W25Q32JVZPIQ": "WSON-8",
    "DRV8833PWPR": "TSSOP-16", "DRV8833RTYR": "QFN-16", "DS18B20Z+": "SOIC-8",
    "DS18B20U+": "SOP-8", "TJA1051T": "SOIC-8", "TJA1051TK/3": "HVSON-8",
    "TJA1051T/3": "SOIC-8", "LT3080EDD": "DFN-8", "LT3080EST": "SOT-223",
    "LM555CN": "DIP-8", "LM555CM": "SOIC-8", "TPS54360DDAR": "PowerPAD-8",
    # KiCad's own THVD1450DR names a VSON-8; its THVD1450D is right
    "THVD1450DR": "SOIC-8_3.9x4.9mm",
    # codes whose KiCad land has another name than the package
    "ADS1115IDGSR": "TSSOP-10_3x3mm", "SN74LVC1G125DCKR": "R-PDSO-G5_DCK-5",
    "TPS22929DDBVR": "SOT-23-6", "TPS2116DRLR": "SOT-583",
    "L293D": "DIP-16", "BAT54SDW": "SOT-363",
}

# numbers whose package code and stock footprint disagree, with no right sibling
MISLABELLED = {
    "DAC8551IADGKR": "DGK", "DAC8560ICDGKT": "DGK", "TLC555CPSR": "PS", "LT1307CMS8#PBF": "MS8",
}

# ordered numbers that took a neighbour's footprint: none of them has a stock part
WRONG = (
    "TPS5430", "NE555PWR", "NE555PSR", "NE555DGKR", "LM317T", "2N7002DW-7-F",
    "BSS138DW-7-F", "MMBT3904DW1T1G", "BSS138W", "MMBT3904WT1G", "BAV99W", "2N7002T",
    "BAT54WS", "IRF540NS", "IRF540NSTRLPBF", "IRLZ44NSTRLPBF", "IRF3205STRLPBF",
    "L293DD013TR", "6N137S", "MAX98357AEWL+T", "nRF52840-CKAA-R", "ESP32-C3-MINI-1-N4",
    "ESP32-S2-MINI-1", "RP2040-Zero", "LM3241", "LM3242", "LM3930", "LM3581", "AD6200",
    "MAX2321", "LM35",
)


@pytest.mark.parametrize(("name", "mpn", "quality"), [
    ("NE555D", "NE555D", EXACT),
    ("NE555D", "ne555-d", EXACT),
    ("LM2596S-5", "LM2596S-5.0", EXACT),
    ("STM32F103C8Tx", "STM32F103C8T6", WILDCARD_FULL),
    ("STM32L412K8Ux", "STM32L412K8U", WILDCARD_FULL),
    ("NE555D", "NE555DR", PACKING_SUFFIX),
    ("ATmega328P-A", "ATMEGA328P-AU", PACKING_SUFFIX),
    ("DRV8833PWP", "DRV8833PWPR", PACKING_SUFFIX),
    ("W25Q128JVS", "W25Q128JVSIQ", PACKING_SUFFIX),
    ("NE555P", "NE555PWR", INEXACT),        # a DIP-8 is no TSSOP-8
    ("2N7002", "2N7002T", INEXACT),         # SOT-23 / SOT-523: T is no reel here
    ("LM358", "LM358DR", INEXACT),
    ("ATmega328-P", "ATMEGA328P", INEXACT),  # an ATmega328 in a DIP
    ("LM317_TO-220", "LM317T", INEXACT),
    ("LM35", "LM358", None),                # a cut inside a number is no match
    ("LM358", "LM35", None),
    ("TPS5430", "TPS543", None),
    ("MAX232", "MAX2321", None),
])
def test_match_quality(name, mpn, quality):
    hit = match_name(name, mpn)
    assert (hit and hit.quality) == quality


@pytest.mark.parametrize(("a", "b", "same"), [
    ("LM358DR", "LM358D", True), ("LM358D", "LM358DR", True), ("BQ25622RYKR", "BQ25622RYK", True),
    ("LM358", "LM3580", False), ("LM358", "LM358PWR", False), ("LM358DR", "LM358PWR", False),
    ("NE555P", "NE555PWR", False),
    # a family set off with a hyphen, and a package letter
    ("LM358-N", "LM358N", False), ("LM2904-N", "LM2904N", False), ("LM324N", "LM324-N", False),
    ("ATMEGA328-P", "ATMEGA328P", False), ("LM358-N", "LM358-N", True),
    ("TPS22918D", "TPS22918DRL", False), ("TPS22918DRL", "TPS22918DRLR", True),
    # one part on two reels
    ("TPS62130RGTR", "TPS62130RGTT", True), ("INA219AIDCNR", "INA219AIDCNT", True),
    ("MMBT3904LT1G", "MMBT3904LT3G", True), ("LM358DR", "LM358DR2G", True),
    ("AD8605ARTZ-R2", "AD8605ARTZ-REEL7", True),
    ("W25Q128JVSIQ", "W25Q128JVSIM", False),
    ("NE555-DR", "NE555DR", True), ("LM2596S-5.0", "LM2596S-5.0/NOPB", True),
])
def test_two_order_codes_of_one_package(a, b, same):
    assert (same_order_code(a, b) is not None) is same
    assert (same_order_code(b, a) is not None) is same


TI, ADI, ST = "https://www.ti.com/lit/ds/x.pdf", "https://www.analog.com/x.pdf", "https://st.com/x"


@pytest.mark.parametrize(("mpn", "url", "code", "land", "fits"), [
    ("DAC8551IADGKR", TI, "DGK", "P:VSON-8-1EP_3x3mm_P0.65mm", False),
    ("DAC8551IADGKR", TI, "DGK", "P:VSSOP-8_3x3mm_P0.65mm", True),
    ("THVD1450DR", TI, "D", "P:SOIC-8_3.9x4.9mm_P1.27mm", True),
    ("TPS62130RGTR", TI, "RGT", "P:VQFN-16-1EP_3x3mm_P0.5mm", True),
    ("TPS65987DDHRSHR", TI, None, "", None),            # a code that is not listed
    ("M24C01-FDW6TP", ST, None, "", None),              # ST's DW is a TSSOP-8
    ("LT1307CMS8#PBF", ADI, "MS8", "P:MSOP-10_3x3mm_P0.5mm", False),
    ("DAC8551IADGKR", "", None, "", None),              # the maker is not known
])
def test_the_package_code_of_a_known_maker(mpn, url, code, land, fits):
    found = package_code(mpn, url)
    assert (found and found.code) == code
    assert (found.fits(land) if found else None) is fits


@pytest.mark.parametrize(("mpn", "stem"), [
    ("LT3080EQ#PBF", "LT3080EQ"), ("74HC595D,118", "74HC595D"), ("LM358DGKR", "LM358DGK"),
    ("LM358DGK", "LM358DGK"), ("TPS22918DRL", "TPS22918DRL"), ("MAX3232CUE+T", "MAX3232CUE"),
    ("MMBT3904LT3G", "MMBT3904L"), ("LM358", "LM358"),
])
def test_packing_codes_are_taken_off_one_at_a_time(mpn, stem):
    while (shorter := without_packing(mpn)) != mpn:
        mpn = shorter
    assert mpn == stem


@pytest.fixture(scope="module")
def stock():
    roots = kicad_builtin._symbol_roots()
    entries = kicad_builtin._build_index(tuple(str(r) for r in roots)) if roots else ()
    if len(entries) < 10_000:
        pytest.skip("KiCad's stock symbol libraries are not installed")
    return entries


@pytest.mark.parametrize("mpn", OK)
def test_a_stock_part_keeps_its_footprint(stock, mpn):
    hit = kicad_builtin.match_stock(stock, mpn)
    assert hit is not None and hit.how.proven, hit
    assert OK[mpn] in kicad_builtin._entry_footprint(hit.entry), hit


@pytest.mark.parametrize("mpn", WRONG)
def test_a_neighbour_is_never_proven(stock, mpn):
    hit = kicad_builtin.match_stock(stock, mpn)
    assert hit is None or not hit.how.proven, hit


@pytest.mark.parametrize("mpn", MISLABELLED)
def test_a_stock_part_with_another_package_is_not_proven(stock, mpn):
    hit = kicad_builtin.match_stock(stock, mpn)
    assert hit is not None and not hit.how.proven, hit
    assert MISLABELLED[mpn] in hit.conflict
