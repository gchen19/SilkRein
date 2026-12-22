"""The footprint comparator reads pitch along a row, and sees drill, pad type,
copper side, solder mask, land overlap and where the lands sit in the body (#575)."""
from __future__ import annotations

from pathlib import Path

import pytest
from silkroute.parts.footprints.diff import (
    FootprintFidelityDiff,
    diff_footprint,
    measure_package,
)
from silkroute.parts.footprints.package_reference import footprint_roots
from silkroute.parts.footprints.parse import parse_kicad_mod

from tests._footprint_text import box, dip8, dual_row, footprint, pad, soic8, write


def _diff(tmp_path: Path, mine: str, theirs: str) -> FootprintFidelityDiff:
    return diff_footprint(write(tmp_path / "mine.kicad_mod", mine),
                          write(tmp_path / "ref.kicad_mod", theirs))


def _critical(diff: FootprintFidelityDiff) -> list[str]:
    return [c.dimension for c in diff.mismatches("critical")]


def test_the_row_spacing_is_no_pitch(tmp_path):
    """0.3 mm more toe on each side is another density level."""
    diff = _diff(tmp_path, soic8(span=5.25), soic8())
    assert diff.fidelity == "close"
    assert diff.check("pitch_y").status == "match"
    assert diff.check("pitch_x").status == "skipped"
    span = diff.check("row_span")
    assert (span.status, span.severity) == ("mismatch", "soft")


@pytest.mark.parametrize("step", [-0.05, 0.05])
def test_a_pitch_off_by_a_twentieth_is_caught_on_a_fine_pitch_part(tmp_path, step):
    tssop = {"pins": 20, "span": 5.72, "land": (1.48, 0.4), "body": (4.4, 6.5)}
    diff = _diff(tmp_path, dual_row("T", pitch=0.65 + step, **tssop),
                 dual_row("T", pitch=0.65, **tssop))
    assert diff.fidelity == "mismatch"
    assert "pitch_y" in _critical(diff)


@pytest.mark.parametrize(("change", "dimension"), [
    ({"layers": '"B.Cu" "B.Mask" "B.Paste"'}, "copper_side"),
    ({"layers": '"F.Cu" "F.Paste"'}, "solder_mask"),
    ({"body_dx": 1.0}, "body_offset"),
    ({"leave_out": frozenset({3})}, "pin_numbers"),
    ({"numbers": {1: "2", 2: "1"}}, "pin_assignment"),
    ({"numbers": {1: "8", 8: "1", 2: "7", 7: "2", 3: "6", 6: "3", 4: "5", 5: "4"}},
     "pin_assignment"),
    ({"angle": 90}, "pad_size"),
    ({"kind": "thru_hole circle", "drill": 0.4, "layers": '"*.Cu" "*.Mask"'}, "pad_type"),
])
def test_a_dangerous_change_is_a_named_mismatch(tmp_path, change, dimension):
    diff = _diff(tmp_path, soic8(**change), soic8())
    assert diff.fidelity == "mismatch"
    assert dimension in _critical(diff)


def test_a_mirrored_pin_map_is_called_mirrored(tmp_path):
    flip = {1: "8", 8: "1", 2: "7", 7: "2", 3: "6", 6: "3", 4: "5", 5: "4"}
    diff = _diff(tmp_path, soic8(numbers=flip), soic8())
    assert "MIRRORED" in diff.check("pin_assignment").detail


def test_a_halved_drill_is_critical_and_a_wider_one_is_not(tmp_path):
    small = _diff(tmp_path, dip8(drill=0.4), dip8())
    assert _critical(small) == ["drill"]
    wide = _diff(tmp_path, dip8(drill=1.1), dip8())
    assert wide.fidelity == "close"
    assert wide.check("drill").severity == "soft"


def test_lands_that_miss_each_other(tmp_path):
    """The same pins and pitch, for a body twice as wide."""
    diff = _diff(tmp_path, soic8(span=7.7), soic8())
    assert "land_overlap" in _critical(diff)


def test_smaller_lands_in_the_same_place_are_only_close(tmp_path):
    assert _diff(tmp_path, soic8(land=(1.5, 0.45)), soic8()).fidelity == "close"


def test_relabelled_exposed_pad_is_explained(tmp_path):
    def with_ep(number: str) -> str:
        return soic8(more=(pad(number, 0, 0, 2.3, 3),))

    diff = _diff(tmp_path, with_ep("EP"), with_ep("9"))
    assert "land 9 is numbered EP" in diff.check("pin_numbers").detail


def test_paste_windows_do_not_change_the_verdict(tmp_path):
    windows = tuple(pad("", x, 0, 0.9, 1.2, layers='"F.Paste"') for x in (-0.6, 0.6))
    ep = pad("9", 0, 0, 2.3, 3, layers='"F.Cu" "F.Mask"')
    diff = _diff(tmp_path, soic8(more=(ep, *windows)), soic8(more=(ep,)))
    assert diff.fidelity != "mismatch"
    assert diff.check("pad_count").status == "match"


def test_measure_package(tmp_path):
    fp = parse_kicad_mod(write(tmp_path / "a.kicad_mod",
                               soic8(more=(pad("9", 0, 0, 2.3, 3),))))
    drawn = measure_package(fp)
    assert (drawn.pins, drawn.lands) == (8, 9)
    assert drawn.pitch_mm == pytest.approx(1.27)
    assert drawn.row_mm == pytest.approx(4.95)
    assert drawn.body_mm == pytest.approx((3.9, 4.9))
    assert drawn.ep_size_mm == pytest.approx((2.3, 3))


@pytest.mark.parametrize("pins", [4, 6, 8])
def test_row_distance_of_a_short_dip(tmp_path, pins):
    """A DIP-6 is shorter than it is wide."""
    fp = parse_kicad_mod(write(tmp_path / "a.kicad_mod", dip8(pins=pins)))
    assert measure_package(fp).row_mm == pytest.approx(7.62)


def test_a_two_pad_part_has_a_span_and_no_pitch(tmp_path):
    def chip(x: float) -> str:
        return footprint("R", [pad("1", -x, 0, 0.8, 0.95), pad("2", x, 0, 0.8, 0.95)])

    diff = _diff(tmp_path, chip(0.9), chip(0.825))
    assert diff.fidelity in ("exact", "close")
    assert diff.check("pitch_x").status == "skipped"


# --- a tab that shares a lead's number -------------------------------------------------

def _dpak(tab: str = "2", numbers: str = "123", *, with_tab: bool = True) -> str:
    """A DPAK: three leads 2.28 mm apart, and the tab, which is the middle one."""
    leads = [pad(n, -4.2, y, 2.2, 1.2) for n, y in zip(numbers, (-2.28, 0, 2.28), strict=True)]
    return footprint("TO-252-3", leads + ([pad(tab, 2.1, 0, 6.4, 5.8)] if with_tab else []))


@pytest.mark.parametrize(("change", "word"), [
    ({"numbers": "213"}, "pin 1"), ({"numbers": "132"}, "pin 3"),
    ({"tab": "1"}, "of pin 2 at (4.9, 0.0) is pin 1"),
    ({"with_tab": False}, "the tab of pin 2 is missing")])
def test_a_lead_and_its_tab_are_compared_one_by_one(tmp_path, change, word):
    """The middle of both together hardly moves when lead 2 and its neighbour are
    exchanged beside the tab."""
    diff = _diff(tmp_path, _dpak(**change), _dpak())
    assert diff.fidelity == "mismatch"
    assert word in " ".join(c.detail for c in diff.mismatches("critical"))


@pytest.mark.parametrize(("along", "away", "which", "said"), [
    (0.3, 0, 0, True), (0.3, 0, 1, True), (-0.3, 0, 1, True), (0, 0.6, 1, True),
    (0.1, 0, 0, False), (0, 0.2, 0, False)])
def test_a_tab_or_its_lead_that_moved_alone(tmp_path, along, away, which, said):
    """The middle of the two moves half as far or less, and that of all lands not at all."""
    tab, lead = ("2", 2.1, 0, 6.4, 5.8), ("2", -4.2, 0, 2.2, 1.2)
    outer = [pad("1", -4.2, -2.28, 2.2, 1.2), pad("3", -4.2, 2.28, 2.2, 1.2)]

    def drawn(*moved: float) -> str:
        two = [[*tab], [*lead]]
        for i, by in enumerate(moved, start=1):
            two[which][i] += by
        return footprint("TO-252-3", [*outer, *(pad(*p) for p in two)])

    shift = _diff(tmp_path, drawn(away, along), drawn()).check("land_shift")
    assert (shift is not None and shift.status == "mismatch") is said


def test_an_equal_tab_package_is_equal(tmp_path):
    assert _diff(tmp_path, _dpak(), _dpak()).fidelity == "exact"


def test_a_fab_dot_is_no_body(tmp_path):
    """EasyEDA draws nothing on F.Fab but a dot at pin 1."""
    plain = soic8().replace('(start -1.95 -2.45) (end 1.95 2.45)',
                            '(start -2.5 -2.4) (end -2.4 -2.3)')
    assert plain != soic8()
    diff = _diff(tmp_path, plain, soic8())
    assert "body_extent" not in {c.dimension for c in diff.mismatches()}
    assert "body_offset" not in _critical(diff)


@pytest.mark.parametrize("body", [(6.35, 40.64), (0.6, 0.3), (0.8, 0.6), (4.4, 9.7)])
def test_a_body_across_its_lands_is_said_whatever_its_sides(tmp_path, body):
    """A DIP-32's is six times as long as wide, a 0201's 0.3 mm shorter than long."""
    lands = [pad("1", -0.6 * body[0], 0, 0.3, 0.3), pad("2", 0.6 * body[0], 0, 0.3, 0.3)]
    upright = footprint("X", lands, box("F.Fab", *body))
    across = footprint("X", lands, box("F.Fab", *reversed(body)))
    assert _diff(tmp_path, upright, upright).check("body_extent").status == "match"
    said = _diff(tmp_path, across, upright).check("body_extent")
    assert said.status == "mismatch" and "the body lies across its lands" in said.detail


@pytest.mark.skipif(not footprint_roots(), reason="KiCad footprint libraries not installed")
@pytest.mark.parametrize(("name", "pins", "pitch"), [
    ("Package_SO:SO-4_4.4x3.6mm_P2.54mm", 4, 2.54), ("Package_DIP:DIP-4_W7.62mm", 4, 2.54),
    ("Package_TO_SOT_SMD:SOT-223-3_TabPin2", 3, 2.3), ("Package_TO_SOT_SMD:SOT-89-3", 3, 1.5),
    ("Package_TO_SOT_SMD:TO-252-3_TabPin2", 3, 2.28),
    ("Package_TO_SOT_SMD:TO-263-7_TabPin4", 7, 1.27), ("Package_TO_SOT_SMD:SOT-223", 4, 2.3),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", 8, 1.27),
    ("Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm", 16, 0.5)])
def test_leads_and_pitch_of_stock_packages(name, pins, pitch):
    path = footprint_roots()[0] / f"{name.replace(':', '.pretty/')}.kicad_mod"
    if not path.is_file():
        pytest.skip(f"this KiCad has no {name}")
    drawn = measure_package(parse_kicad_mod(path))
    assert (drawn.pins, drawn.pitch_mm) == (pins, pytest.approx(pitch, abs=0.01))
