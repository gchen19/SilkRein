"""A part's pin count against its footprint's, and two names of one package (#575)."""
from __future__ import annotations

import pytest
from silkroute.parts.footprints.mount_agreement import check_mount_agreement


def _check(package: str, footprint: str, *, strict: bool = False) -> dict:
    return check_mount_agreement(
        {"parts": [{"ref": "U1", "value": "x", "mpn": "ZZ1", "package": package,
                    "footprint": footprint}]},
        strict_package=strict, resolve_missing_packages=False)


@pytest.mark.parametrize(("package", "footprint", "pins"), [
    ("8-SOIC", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", ("8 pins", "14")),
    ("SOT-23-5", "Package_TO_SOT_SMD:SOT-23-6", ("5 pins", "6")),
    ("SOT-23-5", "Package_TO_SOT_SMD:SOT-23", ("5 pins", "3")),
    ("48-LQFP (7x7)", "Package_QFP:LQFP-64_10x10mm_P0.5mm", ("48 pins", "64")),
    ("32-QFN", "Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm", ("32 pins", "24")),
    ("8-DIP", "Package_DIP:DIP-14_W7.62mm", ("8 pins", "14")),
])
def test_a_wrong_pin_count_is_an_error_without_being_asked_for(package, footprint, pins):
    res = _check(package, footprint)
    assert res["ok"] is False
    (bad,) = res["mismatches"]
    assert (bad["verdict"], bad["severity"]) == ("package_mismatch", "error")
    assert all(p in bad["reason"] for p in pins)


@pytest.mark.parametrize(("package", "footprint"), [
    ("8-SOIC", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"),
    ("32-QFN", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm"),
    ("33-QFN", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm"),  # counts the pad
    ("TO-252-3", "Package_TO_SOT_SMD:TO-252-2"),                        # counts the tab
    ("TO-236-3, SC-59, SOT-23-3", "Package_TO_SOT_SMD:SOT-23"),
    ("0603 (1608 Metric)", "Resistor_SMD:R_0603_1608Metric"),
    ("SOIC", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"),
])
def test_equal_or_unstated_counts_agree(package, footprint):
    assert _check(package, footprint)["ok"] is True


def test_a_mount_mismatch_is_not_reported_twice():
    res = _check("8-DIP", "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm", strict=True)
    assert [m["verdict"] for m in res["mismatches"]] == ["mount_mismatch"]


@pytest.mark.parametrize(("package", "footprint"), [
    ("16-HTSSOP", "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3x3mm"),
    ("16-WQFN", "Package_DFN_QFN:WQFN-16-1EP_4x4mm_P0.65mm_EP2.1x2.1mm"),
    ("8-WSON", "Package_SON:WSON-8-1EP_6x5mm_P1.27mm_EP3.4x4mm"),
    ("8-MSOP", "Package_SO:VSSOP-8_3x3mm_P0.65mm"),
])
def test_two_names_of_one_package_agree_under_strict(package, footprint):
    assert _check(package, footprint, strict=True)["ok"] is True


def test_other_packages_still_differ_under_strict():
    assert _check("8-SOIC", "Package_SO:MSOP-8_3x3mm_P0.65mm")["ok"] is True
    res = _check("8-SOIC", "Package_SO:MSOP-8_3x3mm_P0.65mm", strict=True)
    assert [m["severity"] for m in res["mismatches"]] == ["warning"]
