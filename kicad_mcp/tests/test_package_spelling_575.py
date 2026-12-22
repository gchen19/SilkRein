"""One package under the names its makers give it (#575)."""
from __future__ import annotations

import pytest
from silkroute.parts.extraction.families import family_pin_count, is_tab_family
from silkroute.parts.footprints.package_reference import (
    FOUND,
    PackageQuery,
    find_package_reference,
    footprint_roots,
    parse_package_name,
)
from silkroute.parts.package_family import one_spelling

needs_kicad = pytest.mark.skipif(not footprint_roots(),
                                 reason="KiCad footprint libraries not installed")


@pytest.mark.parametrize(("name", "read"), [
    ("D (SOIC, 8)", "SOIC-8"), ("DBV (SOT-23, 5)", "SOT-23-5"), ("SOIC (D) 8", "SOIC-8"),
    ("8-Lead PDIP", "PDIP-8"), ("16-PDIP", "PDIP-16"), ("5-Lead SOT-23", "SOT-23-5"),
    ("8L SOIC", "SOIC-8"), ("8-Lead Plastic SO", "SO-8"), ("SOIC-8 (D)", "SOIC-8"),
    ("4-Bump WLP", "WLP-4"), ("PG-TO252-3", "TO252-3"), ("LQFP (144)", "LQFP-144"),
    ("8-Lead Standard Small Outline Package [SOIC_N]", "SOIC-8"),
    # a case outline or a body width in the brackets is no count
    ("SOT-23 (318)", "SOT-23 (318)"), ("SOIC (751)", "SOIC (751)"),
    ("DPAK (369)", "DPAK (369)"), ("SOIC (150 mil)", "SOIC (150 MIL)"),
    ("0603 (1608 Metric)", "0603 (1608 METRIC)"), ("SMA (DO-214AC)", "SMA (DO-214AC)"),
])
def test_one_spelling(name, read):
    assert one_spelling(name) == read


@pytest.mark.parametrize(("name", "count"), [
    ("SOT313-2", None), ("SOT314-2", None), ("SOT96-1", None), ("SOT109-3", None),
    ("SOT616-3", None), ("SOT505-1", None), ("SOT-23-5", 5), ("SOT-89-3", 3), ("SOT-143-4", 4),
    ("SOT-223-4", 4), ("SOT-363-6", 6), ("SOT-563-6", 6), ("TO-252-2", 2), ("TO-261-4", 4),
    ("4-SOT-223", 4), ("SOT-23 (318)", None), ("SOIC-8", 8),
])
def test_a_number_behind_an_outline_code_is_no_count(name, count):
    assert family_pin_count(name) == count
    spec = parse_package_name(name)
    assert count is None or spec.pins == count
    assert count is not None or spec is None or spec.pins is None


@pytest.mark.parametrize("name", ["TO-261-4", "TO-261AA", "TO-243AA", "SC-73", "SC-62",
                                  "4-SOT-223", "PG-TO252-3", "SOT-89-3"])
def test_the_jedec_and_jeita_names_of_tab_packages(name):
    assert is_tab_family(name)


@needs_kicad
@pytest.mark.parametrize(("name", "pins", "body", "pitch", "stem"), [
    ("SOT313-2", 48, (7, 7), 0.5, "LQFP-48_7x7mm_P0.5mm"),
    ("SOT96-1", 8, (3.9, 4.9), 1.27, "SOIC-8_3.9x4.9mm_P1.27mm"),
    ("SOT109-3", 16, (3.9, 9.9), 1.27, "SOIC-16_3.9x9.9mm_P1.27mm"),
    ("D (SOIC, 8)", 8, (3.9, 4.9), 1.27, "SOIC-8_3.9x4.9mm_P1.27mm"),
    ("PW (TSSOP, 16)", 16, (4.4, 5), 0.65, "TSSOP-16_4.4x5mm_P0.65mm"),
    ("PT (LQFP, 48)", 48, (7, 7), 0.5, "LQFP-48_7x7mm_P0.5mm"),
    ("8L SOIC", 8, (3.9, 4.9), 1.27, "SOIC-8_3.9x4.9mm_P1.27mm"),
    ("5-Lead SOT-23", 5, (1.6, 2.9), 0.95, "SOT-23-5"),
])
def test_a_makers_name_finds_kicads_package(name, pins, body, pitch, stem):
    found = find_package_reference(PackageQuery(name, pins, pitch, body, has_ep=False))
    assert found.status == FOUND, found.detail
    assert found.reference.lib_id.endswith(f":{stem}")


@needs_kicad
def test_an_outline_code_with_another_count_finds_nothing():
    """SOT96-1 is an SO-8: 14 leads under that name are a misreading."""
    assert find_package_reference(PackageQuery("SOT96-1", 14, 1.27, (3.9, 8.7))).status != FOUND
