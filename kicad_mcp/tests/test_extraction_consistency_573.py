"""#573: an extraction that contradicts itself is caught before copper is built.

Stock footprints read as extractions are correct, so an error on one is a false
alarm; the same extractions with one mistake put in must raise one.
"""
from __future__ import annotations

import pytest
from silkroute.parts.extraction import build_footprint_from_extraction
from silkroute.parts.extraction.consistency import (
    check_extraction_consistency,
    compare_built_to_extraction,
)
from silkroute.parts.extraction.explicit_land import turn_extraction
from silkroute.parts.extraction.models import (
    BallGrid,
    BodyDimensions,
    ExposedPad,
    FootprintExtraction,
    MechanicalHole,
    Pad,
)
from silkroute.parts.footprints.parse import parse_kicad_mod

from ._stock_extraction import STOCK, stock_extraction, stock_files

need_stock = pytest.mark.skipif(not (STOCK / "Package_SO.pretty").is_dir(),
                                reason="KiCad's stock footprints are not installed")
MM_PER_INCH, MIL_PER_MM = 25.4, 1 / 0.0254


def _so8(**more) -> FootprintExtraction:
    ys = [-1.905, -0.635, 0.635, 1.905]
    at = [(-2.475, y) for y in ys] + [(2.475, y) for y in reversed(ys)]
    return FootprintExtraction(
        part_number="P573", package_family="SOIC-8", pin_count=8, pitch_mm=1.27,
        body_mm=BodyDimensions(width=3.9, length=4.9),
        pads=[Pad(number=str(i + 1), position_mm=list(xy), size_mm=[1.95, 0.6], shape="rect")
              for i, xy in enumerate(at)], **more)


def _errors(e: FootprintExtraction) -> set[str]:
    return {i.kind for i in check_extraction_consistency(e) if i.severity == "error"}


def _warnings(e: FootprintExtraction) -> set[str]:
    return {i.kind for i in check_extraction_consistency(e) if i.severity == "warning"}


# --- one mistake at a time ----------------------------------------------------


def _scaled(e: FootprintExtraction, k: float, *what: str) -> FootprintExtraction:
    e = e.model_copy(deep=True)
    lands = [*e.pads, *([e.exposed_pad] if e.exposed_pad else [])]
    for p in lands:
        if "position" in what:
            p.position_mm = [v * k for v in p.position_mm]
        if "size" in what:
            p.size_mm = [v * k for v in p.size_mm]
    if "body" in what:
        e.body_mm.width *= k
        e.body_mm.length *= k
    if "pitch" in what:
        e.pitch_mm *= k
    return e


def _moved(e: FootprintExtraction) -> FootprintExtraction:
    """Measured from pin 1 instead of from the middle."""
    e = e.model_copy(deep=True)
    x, y = e.pads[0].position_mm
    for p in e.pads:
        p.position_mm = [p.position_mm[0] - x, p.position_mm[1] - y]
    return e


def _dropped(e: FootprintExtraction) -> FootprintExtraction:
    e = e.model_copy(deep=True)
    del e.pads[len(e.pads) // 2]
    return e


GROUPS = [("position",), ("size",), ("pitch",), ("body",), ("position", "size", "pitch", "body")]
SLIPS = {f"{'+'.join(g)} in {unit}": (lambda e, g=g, k=k: _scaled(e, k, *g))
         for g in GROUPS for unit, k in (("inch", 1 / MM_PER_INCH), ("mil", MIL_PER_MM))}
MISTAKES = {**SLIPS, "origin at pin 1": _moved, "a pad left out": _dropped,
            "wrong pitch": lambda e: _scaled(e, 1.25, "pitch")}


@pytest.mark.parametrize("mistake", sorted(MISTAKES))
def test_a_mistake_in_an_so8_is_an_error(mistake):
    assert _errors(_so8()) == set()
    assert _errors(MISTAKES[mistake](_so8()))


@need_stock
def test_correct_parts_pass_and_broken_ones_do_not():
    """Over a fixed sample of stock parts: no false alarm, and every kind of
    mistake caught on at least 95 % of them."""
    parts = [e for lib, n in (("Package_SO", 40), ("Package_DFN_QFN", 40), ("Package_QFP", 25),
                              ("Package_SON", 15))
             for e in map(stock_extraction, stock_files(lib, n))
             if e is not None and e.body_mm and e.pitch_mm]
    # Named N pins, but the central pad is listed as lead N+1: not a correct reading.
    parts = [e for e in parts if e.package_family.split("-")[1] == str(e.pin_count)]
    assert len(parts) > 80
    alarms = {e.part_number: _errors(e) for e in parts if _errors(e)}
    assert alarms == {}
    missed = {name: [e.part_number for e in parts if not _errors(make(e))]
              for name, make in MISTAKES.items()}
    assert {n: m for n, m in missed.items() if len(m) > 0.05 * len(parts)} == {}


EP_SLIPS = {f"exposed pad {'+'.join(what)} in {unit}": (
    lambda e, what=what, k=k: _exposed_pad_scaled(e, k, *what))
    for what in (("size",), ("size", "position")) for unit, k in (("inch", 1 / MM_PER_INCH),
                                                                 ("mil", MIL_PER_MM))}


def _exposed_pad_scaled(e: FootprintExtraction, k: float, *what: str) -> FootprintExtraction:
    e = e.model_copy(deep=True)
    if "size" in what:
        e.exposed_pad.size_mm = [v * k for v in e.exposed_pad.size_mm]
    if "position" in what:
        e.exposed_pad.position_mm = [v * k for v in e.exposed_pad.position_mm]
    return e


@need_stock
def test_an_exposed_pad_alone_in_another_unit_is_an_error():
    """The leads are right and only the exposed pad's two numbers were not converted."""
    parts = [e for lib, n in (("Package_SO", 60), ("Package_DFN_QFN", 60), ("Package_SON", 30),
                              ("Package_QFP", 40), ("Package_TO_SOT_SMD", 40))
             for e in map(stock_extraction, stock_files(lib, n))
             if e is not None and e.exposed_pad is not None and not _errors(e)]
    assert len(parts) > 70
    for name, make in EP_SLIPS.items():
        assert [e.part_number for e in parts if not _errors(make(e))] == [], name


# --- counts, grids, holes ------------------------------------------------------


def test_the_family_name_and_the_count_must_agree():
    e = _so8()
    e.package_family = "SOIC-14"
    assert "family_count" in _errors(e)


def test_an_exposed_pad_the_name_promises_must_be_there():
    e = _so8()
    e.package_family = "SOIC-8-1EP"
    assert "exposed_pad_missing" in _errors(e)
    e.exposed_pad = ExposedPad(size_mm=[2.4, 3.1], position_mm=[0, 0])
    assert _errors(e) == set()


def test_an_exposed_pad_over_the_leads_is_an_error():
    e = _so8(exposed_pad=ExposedPad(size_mm=[4.9, 3.9], position_mm=[0, 0]))
    assert "exposed_pad_overlap" in _errors(e)


def test_overlapping_leads_are_an_error():
    e = _so8()
    for p in e.pads:
        p.size_mm = [1.95, 1.4]
    assert "pad_overlap" in _errors(e)


@pytest.mark.parametrize("grid,want", [
    ({"rows": "A-C", "cols": "1-3"}, set()),
    ({"rows": "A-D", "cols": "1-3"}, {"ball_count"}),
    ({"rows": "A-C", "cols": "1-3", "depopulated_balls": ["B2"]}, {"ball_count"}),
    ({"rows": "A-I", "cols": "1-3"}, {"ball_grid"}),
])
def test_a_ball_grid_must_hold_the_balls(grid, want):
    e = FootprintExtraction(
        part_number="B", package_family="BGA-9", pin_count=9,
        ball_grid=BallGrid(pitch_mm=0.8, ball_diameter_mm=0.4, **grid))
    assert _errors(e) == want


def test_a_through_hole_lead_needs_a_hole_smaller_than_its_pad():
    pads = [Pad(number=str(n), position_mm=[(n - 2) * 2.54, 0], size_mm=[1.8, 1.8], shape="circle",
                drill_mm=1.0) for n in (1, 2, 3)]
    e = FootprintExtraction(part_number="T", package_family="TO-220-3", pin_count=3, pads=pads)
    assert _errors(e) == set()
    pads[1].drill_mm = 1.9
    assert "drill" in _errors(e)
    pads[1].drill_mm = None
    assert "drill" in _errors(e)


def test_a_small_offset_is_a_warning():
    e = _so8()
    for p in e.pads:
        p.position_mm[0] += 0.1
    assert _errors(e) == set()
    assert "off_centre" in _warnings(e)


def test_a_dpak_is_judged_by_its_tab():
    """Its leads stand in one row: only the tab says whether the view is mirrored."""
    def lead(n: str, y: float) -> Pad:
        return Pad(number=n, position_mm=[-4.2, y], size_mm=[3.0, 1.6], shape="rect")
    e = FootprintExtraction(
        part_number="D", package_family="TO-252-2", pin_count=2,
        pads=[lead("1", -2.28), lead("3", 2.28)],
        exposed_pad=ExposedPad(size_mm=[6.4, 5.8], position_mm=[2.1, 0.0]))
    assert "clockwise" not in _warnings(e)
    for p in (*e.pads, e.exposed_pad):
        p.position_mm[0] *= -1
    assert "clockwise" in _warnings(e)


# --- the written file -----------------------------------------------------------


@pytest.fixture
def built(tmp_path):
    e = _so8(exposed_pad=ExposedPad(size_mm=[2.4, 3.1], position_mm=[0, 0]))
    res = build_footprint_from_extraction(e, tmp_path / "x.kicad_mod", run_kicad_drc=False)
    assert res.ok, res.error
    return res.path, e


def test_the_written_copper_is_compared(built):
    path, e = built
    assert [i for i in compare_built_to_extraction(path, e) if i.severity == "error"] == []


@pytest.mark.parametrize("change,kind", [
    (lambda e: setattr(e.pads[3], "position_mm", [-2.475, 2.1]), "copper_differs"),
    (lambda e: setattr(e.pads[3], "size_mm", [1.5, 0.6]), "copper_differs"),
    (lambda e: setattr(e.pads[3], "drill_mm", 0.3), "copper_differs"),
    (lambda e: setattr(e.exposed_pad, "size_mm", [2.4, 2.4]), "copper_differs"),
    (lambda e: setattr(e.exposed_pad, "position_mm", [0.4, 0]), "copper_differs"),
    (lambda e: [setattr(p, "position_mm", [-p.position_mm[0], p.position_mm[1]]) for p in e.pads],
     "mirrored"),
])
def test_a_file_that_differs_is_an_error(built, change, kind):
    path, e = built
    change(e)
    found = compare_built_to_extraction(path, e)
    assert kind in {i.kind for i in found if i.severity == "error"}, found


@pytest.mark.parametrize("quarter", [0, 1, 2, 3])
def test_a_plated_slot_survives_a_turn(tmp_path, quarter):
    """The shell slots of a USB socket: 0.6 x 1.7 mm, or 1.7 x 0.6 after a quarter turn. A
    slot compared by one diameter was refused."""
    e = _so8(mechanical_holes=[
        MechanicalHole(position_mm=[0, y], drill_mm=[0.6, 1.7], plated=True,
                       pad_size_mm=[1.0, 2.1], number="S1") for y in (-3.6, 3.6)])
    res = build_footprint_from_extraction(turn_extraction(e, quarter * 90),
                                          tmp_path / "x.pretty" / "x.kicad_mod",
                                          run_kicad_drc=False)
    assert res.ok, res.error
    slots = [p for p in parse_kicad_mod(res.path).pads if p.number == "S1"]
    assert [p.drill_slot_mm for p in slots] == [(0.6, 1.7)] * 2


def test_a_wrong_slot_in_the_file_is_an_error(tmp_path):
    hole = MechanicalHole(position_mm=[0, 0], drill_mm=[0.6, 1.7], plated=True,
                          pad_size_mm=[1.0, 2.1], number="S1")
    e = _so8(mechanical_holes=[hole])
    res = build_footprint_from_extraction(e, tmp_path / "x.pretty" / "x.kicad_mod",
                                          run_kicad_drc=False)
    assert compare_built_to_extraction(res.path, e) == []
    hole.drill_mm = [0.6, 1.2]
    e = _so8(mechanical_holes=[hole])
    assert {i.severity for i in compare_built_to_extraction(res.path, e)} == {"error"}


def test_an_issue_is_a_plain_dict_for_the_result():
    e = _so8()
    e.package_family = "SOIC-14"
    issue = check_extraction_consistency(e)[0].to_dict()
    assert set(issue) == {"kind", "severity", "detail"}
