"""The offline footprint validator accepts what KiCad's own library draws, and still
catches a pad that cannot be connected or soldered (#575)."""
from __future__ import annotations

import random
from pathlib import Path

import pytest
from silkroute.parts.footprints.package_reference import footprint_roots
from silkroute.parts.footprints.validate import validate_footprint

from tests._footprint_text import SMD, THT, box, footprint, pad

COURTYARD = box("F.CrtYd", 8, 8)


def _kinds(text: str, tmp_path: Path, **kw: object) -> list[str]:
    mod = tmp_path / "x.kicad_mod"
    mod.write_text(text)
    report = validate_footprint(mod, include_graphics_checks=True,
                                include_mask_paste_checks=True, **kw)
    return [i.kind for i in report.issues]


def _errors(text: str, tmp_path: Path, **kw: object) -> list[str]:
    mod = tmp_path / "x.kicad_mod"
    mod.write_text(text)
    return [i.kind for i in validate_footprint(
        mod, include_graphics_checks=True, include_mask_paste_checks=True, **kw).errors()]


def test_paste_windows_without_a_number_are_no_pads(tmp_path):
    windows = [pad("", x, y, 0.8, 0.8, layers='"F.Paste"') for x in (-.5, .5) for y in (-.5, .5)]
    text = footprint("QFN", [pad("1", -2, 0, 0.8, 0.3), pad("2", 2, 0, 0.8, 0.3),
                             pad("3", 0, 0, 2.2, 2.2, layers='"F.Cu" "F.Mask"'), *windows],
                     COURTYARD)
    assert _kinds(text, tmp_path, expected_pad_count=3) == []


def test_thermal_vias_in_their_own_pad_are_no_overlap_and_no_stack(tmp_path):
    vias = [pad("3", x, y, 0.5, 0.5, kind="thru_hole circle", layers='"*.Cu"',
                extra="(drill 0.2)") for x in (-.6, 0, .6) for y in (-.6, 0, .6)]
    text = footprint("QFN", [pad("1", -2, 0, 0.8, 0.3), pad("2", 2, 0, 0.8, 0.3),
                             pad("3", 0, 0, 2.2, 2.2), *vias], COURTYARD)
    assert _kinds(text, tmp_path, expected_pad_count=3) == []


def test_via_of_another_number_in_the_thermal_pad_is_a_short(tmp_path):
    via = pad("4", 0, 0, 0.5, 0.5, kind="thru_hole circle", layers=THT, extra="(drill 0.2)")
    text = footprint("QFN", [pad("3", 0, 0, 2.2, 2.2), via], COURTYARD)
    assert "pad_overlap" in _errors(text, tmp_path)


def test_turned_pads_are_measured_as_turned(tmp_path):
    """0.3 wide at 0.5 mm pitch, written as 0.9x0.3 turned by 90 degrees."""
    row = [pad(str(i), i * 0.5, 0, 0.9, 0.3, angle=90) for i in range(1, 5)]
    assert _errors(footprint("Q", row, COURTYARD), tmp_path) == []
    # and the same pads left unturned run into each other
    flat = [pad(str(i), i * 0.5, 0, 0.9, 0.3) for i in range(1, 5)]
    assert "pad_overlap" in _errors(footprint("Q", flat, COURTYARD), tmp_path)


def test_round_balls_on_a_diagonal_do_not_overlap(tmp_path):
    """Their boxes do."""
    balls = [pad("A1", 0, 0, 0.5, 0.5, kind="smd circle"),
             pad("B2", 0.4, 0.4, 0.5, 0.5, kind="smd circle")]
    assert _errors(footprint("BGA", balls, COURTYARD), tmp_path) == []


def test_numbered_pad_without_copper_is_an_error(tmp_path):
    text = footprint("X", [pad("1", -1, 0, 0.6, 0.6),
                           pad("2", 1, 0, 0.6, 0.6, layers='"F.Paste" "F.Mask"')], COURTYARD)
    assert "smd_pad_no_copper_layer" in _errors(text, tmp_path)


@pytest.mark.parametrize("layers", ['"F.Cu"', '"F.Cu" "F.Paste"', '"F.Cu" "B.Mask"'])
def test_numbered_pad_under_the_solder_mask_is_an_error(tmp_path, layers):
    text = footprint("X", [pad("1", -1, 0, 0.6, 0.6),
                           pad("2", 1, 0, 0.6, 0.6, layers=layers)], COURTYARD)
    mod = tmp_path / "x.kicad_mod"
    mod.write_text(text)
    (issue,) = validate_footprint(mod).errors()
    assert issue.kind == "pad_no_mask_opening"
    assert "2" in f"{issue.pad_a} {issue.description}"


def test_a_separate_mask_window_opens_the_pad(tmp_path):
    text = footprint("X", [pad("1", -2, 0, 0.6, 0.6),
                           pad("2", 1, 0, 2, 2, layers='"F.Cu" "F.Paste"'),
                           pad("", 1, 0, 1.6, 1.6, layers='"F.Mask"')], COURTYARD)
    assert _errors(text, tmp_path) == []


def test_two_lands_of_one_number_count_once_for_the_expected_pins(tmp_path):
    text = footprint("X", [pad("1", -2, 0, 0.6, 0.6), pad("2", 2, -1, 0.6, 0.6),
                           pad("2", 2, 1, 0.6, 0.6)], COURTYARD)
    for count in (2, 3):
        assert _kinds(text, tmp_path, expected_pad_count=count) == []
    assert _kinds(text, tmp_path, expected_pad_count=4) != []


def test_pads_left_at_the_origin_are_still_caught(tmp_path):
    text = footprint("X", [pad(str(i), 0, 0, 0.6, 0.6, layers=SMD) for i in range(1, 5)],
                     COURTYARD)
    assert "stacked_at_origin" in _kinds(text, tmp_path)


@pytest.mark.skipif(not footprint_roots(), reason="KiCad footprint libraries not installed")
def test_kicads_own_packages_pass():
    libs = ("Package_DFN_QFN", "Package_SO", "Package_QFP", "Package_SON", "Package_LGA",
            "Package_TO_SOT_SMD", "Package_BGA", "Connector_USB")
    root = footprint_roots()[0]
    files = [f for lib in libs for f in sorted((root / f"{lib}.pretty").glob("*.kicad_mod"))]
    picked = random.Random(575).sample(files, min(150, len(files)))
    bad = {f.stem: [i.kind for i in r.errors()] for f in picked
           if not (r := validate_footprint(f)).ok}
    # RGY and RUM0016E and the PG-DSO-20-85 carry real numbering slips in KiCad.
    known = ("Texas_RGY", "Texas_RUM0016E", "Infineon_PG-DSO-20-85")
    assert {n: k for n, k in bad.items() if not n.startswith(known)} == {}
