"""KiCad's footprint for a package, found by what the datasheet says about it (#575)."""
from __future__ import annotations

from pathlib import Path

import pytest
from silkroute.parts.footprints.package_reference import (
    AMBIGUOUS,
    FOUND,
    INSUFFICIENT,
    NONE,
    UNAVAILABLE,
    PackageQuery,
    PackageReferenceResult,
    find_package_reference,
    footprint_roots,
    parse_package_name,
    query_from_footprint,
)
from silkroute.parts.footprints.parse import parse_kicad_mod

from tests._footprint_text import dip8, dual_row, pad, soic8, write

needs_kicad = pytest.mark.skipif(not footprint_roots(),
                                 reason="KiCad footprint libraries not installed")


@pytest.mark.parametrize(("name", "family", "pins", "body", "pitch", "ep"), [
    ("SOIC-8_3.9x4.9mm_P1.27mm", "SOIC", 8, (3.9, 4.9), 1.27, False),
    ("QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm", "QFN", 32, (5, 5), 0.5, True),
    ("Texas_PW0020A_TSSOP-20_4.4x6.5mm_P0.65mm", "TSSOP", 20, (4.4, 6.5), 0.65, False),
    ("QFN-32_L5.0-W5.0-P0.50-BL-EP3.4", "QFN", 32, (5, 5), 0.5, True),
    ("HTSSOP-16_L5.0-W4.4-P0.65-LS6.4-BL-EP", "HTSSOP", 16, (5, 4.4), 0.65, True),
    # EasyEDA does not always name the pad: the drawing decides
    ("HTSSOP-16_L5.0-W4.4-P0.65-LS6.4-BL", "HTSSOP", 16, (5, 4.4), 0.65, None),
])
def test_names_are_read(name, family, pins, body, pitch, ep):
    spec = parse_package_name(name)
    assert (spec.family, spec.pins, spec.body_mm, spec.pitch_mm, spec.has_ep) == (
        family, pins, body, pitch, ep)


def test_a_name_that_says_nothing_gives_no_query(tmp_path):
    fp = parse_kicad_mod(write(tmp_path / "a.kicad_mod", soic8("U5_land_v3")))
    assert query_from_footprint(fp) is None


@pytest.mark.parametrize(("name", "read"), [
    ("SOT-23-5", True), ("TO-252-3_TabPin2", True), ("SOIC-8_3.9x4.9mm_P1.27mm", True),
    ("SOIC-8-N7_3.9x4.9mm_P1.27mm", False), ("DIP-8_W7.62mm_Socket", False),
    ("Bosch_LGA-8_3x3mm_P0.8mm_ClockwisePinNumbering", False)])
def test_variants_are_not_the_package(tmp_path, name, read):
    fp = parse_kicad_mod(write(tmp_path / "a.kicad_mod", soic8(name)))
    assert (query_from_footprint(fp) is not None) is read


# --- a small library of our own ------------------------------------------------------

@pytest.fixture
def root(tmp_path) -> Path:
    lib = tmp_path / "footprints"
    msop = {"pins": 8, "pitch": 0.65, "span": 4.2, "land": (1.4, 0.4), "body": (3, 3)}
    for name, text in {
        "SOIC-8_3.9x4.9mm_P1.27mm": soic8(),
        "SOIC-8W_5.3x5.3mm_P1.27mm": soic8(span=7.2, body=(5.3, 5.3)),
        "SOIC-8-N7_3.9x4.9mm_P1.27mm": soic8(leave_out=frozenset({7})),
        "MSOP-8_3x3mm_P0.65mm": dual_row("m", **msop),
        "MSOP-8-1EP_3x3mm_P0.65mm_EP1.5x1.8mm": dual_row(
            "m", **msop, more=(pad("9", 0, 0, 1.5, 1.8),)),
    }.items():
        write(lib / "Package_SO.pretty" / f"{name}.kicad_mod", text.replace('"m"', f'"{name}"'))
    write(lib / "Package_DIP.pretty" / "DIP-8_W7.62mm.kicad_mod", dip8())
    write(lib / "Package_DIP.pretty" / "DIP-8_W10.16mm.kicad_mod", dip8(span=10.16))
    write(lib / "Package_DIP.pretty" / "DIP-8_W7.62mm_Socket.kicad_mod", dip8(body_dx=1))
    return lib


def _find(root: Path, *args: object, **kw: object) -> PackageReferenceResult:
    return find_package_reference(PackageQuery(*args, **kw), roots=[root])


def test_family_pins_pitch_and_body_find_it(root):
    res = _find(root, "SOIC-8", 8, 1.27, (3.9, 4.9), has_ep=False)
    assert res.status == FOUND
    assert res.reference.lib_id == "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
    # A footprint that lost pin 7 must not find a friend.
    assert not any("N7" in c.lib_id for c in res.candidates)


def test_another_vendors_name_finds_it(root):
    res = _find(root, "VSSOP", 8, 0.65, (3, 3), has_ep=False)
    assert (res.status, res.reference.path.stem) == (FOUND, "MSOP-8_3x3mm_P0.65mm")


def test_the_exposed_pad_decides_between_two(root):
    assert _find(root, "MSOP", 8, 0.65, (3, 3), has_ep=True).reference.path.stem.endswith(
        "EP1.5x1.8mm")
    unsaid = _find(root, "MSOP", 8, 0.65, (3, 3))
    assert unsaid.status == AMBIGUOUS and unsaid.reference is None
    assert len(unsaid.others) == 2


def test_no_pitch_and_no_body_is_insufficient(root):
    res = _find(root, "SOIC", 8)
    assert res.status == INSUFFICIENT
    assert "pitch" in res.detail


def test_two_body_widths_and_none_given_is_ambiguous(root):
    assert _find(root, "SOIC", 8, 1.27, has_ep=False).status == AMBIGUOUS


def test_a_dip_needs_its_row_spacing(root):
    assert _find(root, "DIP", 8, 2.54, has_ep=False).status == AMBIGUOUS
    res = _find(root, "PDIP-8", 8, 2.54, row_mm=7.62, has_ep=False)
    assert res.reference.path.stem == "DIP-8_W7.62mm"
    assert not any("Socket" in c.lib_id for c in res.candidates)


def test_nothing_of_this_size_is_none_and_no_library_is_unavailable(root):
    assert _find(root, "SOIC", 8, 1.27, (12, 12), has_ep=False).status == NONE
    assert find_package_reference(PackageQuery("SOIC", 8, 1.27), roots=[]).status == UNAVAILABLE


def test_result_is_plain_data(root):
    import json
    out = _find(root, "SOIC-8", 8, 1.27, (3.9, 4.9), has_ep=False).to_dict()
    assert json.loads(json.dumps(out))["status"] == "found"


# --- KiCad's library -------------------------------------------------------------------

@needs_kicad
@pytest.mark.parametrize(("query", "stem"), [
    (PackageQuery("QFN", 32, 0.5, (5, 5), has_ep=True, ep_size_mm=(3.1, 3.1)),
     "QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm"),
    (PackageQuery("SOT-23-5", 5), "SOT-23-5"),
    (PackageQuery("SOT-23", 3), "SOT-23"),
    (PackageQuery("DPAK", 2), "TO-252-2_TabPin1"),
    (PackageQuery("0603", 2), "R_0603_1608Metric"),
    (PackageQuery("TO-92", 3), "TO-92_Inline"),
])
def test_stock_packages(query, stem):
    res = find_package_reference(query)
    assert (res.status, res.reference.path.stem) == (FOUND, stem)


@needs_kicad
@pytest.mark.parametrize(("name", "stem", "not_for"), [
    ("TO-92S", "TO-92S", "TO-92_Inline"), ("TO-92FLAT", "TO-92Flat", "TO-92_Inline"),
    ("TO-92", "TO-92_Inline", "TO-92S"),
    ("TO-220-3_VERTICAL", "TO-220-3_Vertical", "TO-220-3_Horizontal_TabUp"),
    ("TO-220-3_HORIZONTAL_TABUP", "TO-220-3_Horizontal_TabUp", "TO-220-3_Horizontal_TabDown"),
    ("TO-247-3", "TO-247-3_Vertical", "TO-247-3_Horizontal_TabUp"),
    ("TO-247-3_HORIZONTAL_TABUP", "TO-247-3_Horizontal_TabUp", "TO-247-3_Vertical")])
def test_a_named_lead_form_excludes_the_others(name, stem, not_for):
    res = find_package_reference(PackageQuery(name, 3))
    assert res.reference.path.stem == stem
    assert not_for not in [c.path.stem for c in res.candidates]


@needs_kicad
@pytest.mark.parametrize(("name", "pins", "stem"), [
    ("SOT-223-4", 4, "SOT-223-3_TabPin2"), ("TO-261-4", 4, "SOT-223-3_TabPin2"),
    ("TO-263-6", 6, "TO-263-5_TabPin3"), ("TO-263-8", 8, "TO-263-7_TabPin4"),
    ("TO-252-4", 4, "TO-252-3_TabPin2"), ("TO-252-6", 6, "TO-252-5_TabPin3")])
def test_a_name_may_count_the_tab_of_a_middle_lead(name, pins, stem):
    res = find_package_reference(PackageQuery(name, pins))
    assert res.status == FOUND
    assert stem in [c.path.stem for c in res.candidates]


@needs_kicad
@pytest.mark.parametrize(("name", "lands", "stem"), [
    ("PowerPAK SO-8", 5, "PowerPAK_SO-8_Single"), ("PowerPAK SO-8", 6, "PowerPAK_SO-8_Dual"),
    ("PowerPAK 1212-8", 5, "Vishay_PowerPAK_1212-8_Single"), ("PG-TDSON-8", 5, "TDSON-8-1"),
    ("LFPAK56", 5, "LFPAK56"), ("SOT669", 5, "LFPAK56"), ("SO-8FL", 5, "ONSemi_SO-8FL_488AA"),
    ("PowerDI3333-8", 5, "Diodes_PowerDI3333-8")])
def test_a_package_with_joined_drain_leads(name, lands, stem):
    """Eight leads by name and count, on five lands."""
    res = find_package_reference(PackageQuery(name, 8, lands=lands))
    assert (res.status, res.reference.path.stem) == (FOUND, stem)
    # with a lead lost it is not looked up as something it is not
    lost = find_package_reference(PackageQuery(name, 8, lands=lands - 1))
    assert lost.reference is None or lost.reference.path.stem != stem


@needs_kicad
def test_a_candidate_that_fits_less_well_is_no_reference():
    """The 4 x 4 mm body asked for exists; a 3 x 3 mm one may not stand in for it."""
    res = find_package_reference(PackageQuery("QFN", 16, 0.5, (3, 3), has_ep=True,
                                              ep_size_mm=(1.7, 1.7)))
    assert res.status == FOUND
    assert res.looser and not set(res.looser) & set(res.candidates)
    assert all(c.score > res.reference.score for c in res.looser)


@needs_kicad
def test_a_metric_code_read_as_an_inch_code_is_not_guessed():
    assert find_package_reference(PackageQuery("0603", 2, body_mm=(0.6, 0.3))).status == AMBIGUOUS


@needs_kicad
def test_formed_leads_are_ambiguous():
    assert find_package_reference(PackageQuery("TO-220-5", 5, 1.7)).status == AMBIGUOUS
