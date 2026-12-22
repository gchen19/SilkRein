"""Misreadings that keep the pads consistent among themselves, and the names that must not
turn a right part into a wrong one (#573, #575)."""
from __future__ import annotations

import pytest
from silkroute.parts.extraction.consistency import check_extraction_consistency
from silkroute.parts.extraction.dimension_check import TURNED
from silkroute.parts.extraction.exposed_pad import sort_lands
from silkroute.parts.extraction.families import family_pin_count
from silkroute.parts.extraction.generate_part_build import _withhold_confirmation
from silkroute.parts.extraction.generate_part_result import GeneratePartResult
from silkroute.parts.extraction.models import (
    BallGrid,
    BodyDimensions,
    ExposedPad,
    FootprintExtraction,
    Pad,
    Pin,
)
from silkroute.parts.footprints.package_reference import footprint_roots
from silkroute.parts.symbols.symbol_pins import read_symbol_pins

from ._stock_extraction import STOCK, stock_extraction, stock_files
from .test_verify_stock_575 import SMD, _build, _said, no_drc  # noqa: F401 — a fixture

pytestmark = pytest.mark.skipif(not footprint_roots(),
                                reason="KiCad footprint libraries not installed")

FIT = {"rows_off_body", "balls_off_body", "first_lead", "row_order", "row_gap"}


def _pad(number, x: float, y: float, w: float = 1.0, h: float = 0.3) -> Pad:
    return Pad(number=str(number), position_mm=[x, y], size_mm=[w, h], shape="rect")


def _rows(count: int, x: float, pitch: float, *, w: float = 1.9, h: float = 0.6) -> list[Pad]:
    """Two rows of ``count`` / 2 leads, numbered as an SOIC."""
    half = count // 2
    ys = [(i - (half - 1) / 2) * pitch for i in range(half)]
    return [*(_pad(i + 1, -x, y, w, h) for i, y in enumerate(ys)),
            *(_pad(count - i, x, y, w, h) for i, y in enumerate(ys))]


def _part(family: str, pads: list[Pad], body: tuple[float, float], pitch: float | None,
          **more) -> FootprintExtraction:
    return FootprintExtraction(
        part_number="ZZ1234", package_family=family, pitch_mm=pitch, pads=pads,
        pin_count=more.pop("pin_count", len({p.number for p in pads})),
        body_mm=BodyDimensions(width=min(body), length=max(body)), **more)


def _stock(lib: str, name: str, family: str | None = None) -> FootprintExtraction:
    e = stock_extraction(STOCK / f"{lib}.pretty" / f"{name}.kicad_mod", family=family)
    assert e is not None
    return e


def _kinds(e: FootprintExtraction) -> set[str]:
    return {i.kind for i in check_extraction_consistency(e)}


def _pins(*names: str) -> list[Pin]:
    return [Pin(number=str(i), name=n, function="passive") for i, n in enumerate(names, 1)]


# --- the reading against the form of the package --------------------------------------

@pytest.mark.parametrize(("library", "allowed"), [
    ("Package_SO", {"SSO-8-7_6.4x9.7mm_P2.54mm"}), ("Package_QFP", set()),
    ("Package_DFN_QFN", {"MPS_QFN-18_2x3mm_P0.4mm"}), ("Package_CSP", set()),
    ("Package_SON", set()), ("Package_LGA", {"LGA-28_5.2x3.8mm_P0.5mm"})])
def test_stock_packages_fit_their_bodies(library, allowed):
    found = {f.stem for f in stock_files(library, 150)
             if (e := stock_extraction(f)) is not None and _kinds(e) & FIT}
    assert found <= allowed


@pytest.mark.parametrize("by", [1, -1, 2])
@pytest.mark.parametrize(("lib", "name"), [
    ("Package_SO", "SOIC-16_3.9x9.9mm_P1.27mm"), ("Package_QFP", "TQFP-44_10x10mm_P0.8mm"),
    ("Package_DFN_QFN", "QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm")])
def test_numbers_that_begin_one_place_further_on_are_said(lib, name, by):
    e = _stock(lib, name)
    n = e.pin_count
    pads = [p.model_copy(update={"number": str((int(p.number) - 1 + by) % n + 1)})
            for p in e.pads]
    assert "first_lead" in _kinds(e.model_copy(update={"pads": pads}))


@pytest.mark.parametrize(("x", "said"), [(4.65, False), (2.7, True), (7.5, True)])
def test_the_rows_of_another_body_are_said(x, said):
    """An SOIC-22, which KiCad does not have: 7.5 mm wide, rows 9.3 mm apart."""
    e = _part("SOIC-22", _rows(22, x, 1.27), (7.5, 14.0), 1.27)
    assert ("rows_off_body" in _kinds(e)) is said


@pytest.mark.parametrize(("pitch", "said"), [(0.4, False), (0.8, True)])
@pytest.mark.parametrize("as_grid", [True, False])
def test_a_grid_larger_than_its_package_is_said(pitch, said, as_grid):
    balls = [_pad(f"{r}{c + 1}", (c - 2) * pitch, (i - 2) * pitch, 0.2, 0.2)
             for i, r in enumerate("ABCDE") for c in range(5)]
    e = _part("WLCSP-25", [] if as_grid else balls, (2.1, 2.1), pitch, pin_count=25,
              ball_grid=BallGrid(rows="A-E", cols="1-5", pitch_mm=pitch, ball_diameter_mm=0.2)
              if as_grid else None)
    assert ("balls_off_body" in _kinds(e)) is said


def test_leads_of_one_row_that_do_not_count_along_it_are_said():
    def row(*numbers: int) -> FootprintExtraction:
        pads = [Pad(number=str(n), position_mm=[i * 2.54 - 3.81, 0], size_mm=[1.7, 1.7],
                    shape="circle", drill_mm=1.0) for i, n in enumerate(numbers)]
        return _part("SIP-4", pads, (3.0, 10.0), 2.54)
    assert "row_order" in _kinds(row(1, 3, 2, 4))
    assert not {"row_order"} & (_kinds(row(1, 2, 3, 4)) | _kinds(row(4, 3, 2, 1)))


@pytest.mark.parametrize("lost", [5, 14])
def test_a_lost_lead_shows_when_the_rest_was_counted_again(lost):
    whole = sorted(_rows(22, 4.65, 1.27), key=lambda p: int(p.number))
    left = [p for p in whole if p.number != str(lost)]
    left = [p.model_copy(update={"number": str(i)}) for i, p in enumerate(left, 1)]
    assert "row_gap" in _kinds(_part("SOIC", left, (7.5, 14.0), 1.27))
    assert "row_gap" not in _kinds(_part("SOIC", whole, (7.5, 14.0), 1.27))


@pytest.mark.parametrize("family", ["LFCSP-28", "LFCSP_WQ-28", "QFN-28"])
def test_a_mirrored_lfcsp_is_no_ball_grid(family):
    e = _stock("Package_CSP", "LFCSP-28-1EP_5x5mm_P0.5mm_EP3.14x3.14mm", family)
    pads = [p.model_copy(update={"position_mm": [-p.position_mm[0], p.position_mm[1]]})
            for p in e.pads]
    assert "clockwise" in _kinds(e.model_copy(update={"pads": pads}))


@pytest.mark.parametrize("family", ["0603", "SOD-123", "SMA"])
def test_a_part_with_two_ends_has_two_lands(family):
    e = _part(family, [_pad(1, -0.8, 0, 0.8, 0.9)], (0.8, 1.6), None)
    assert any(i.severity == "error" for i in check_extraction_consistency(e))


def test_a_large_ball_grid_is_checked_in_seconds(monkeypatch):
    """The usual size of a pad was found again for every ball."""
    from silkroute.parts.extraction import exposed_pad
    calls = []
    real = exposed_pad.median_area
    monkeypatch.setattr(exposed_pad, "median_area", lambda pads: calls.append(1) or real(pads))
    balls = [_pad(f"{r}{c}", c, i, 0.4, 0.4) for i, r in enumerate("ABCDEFGHJKLMNPRT")
             for c in range(1, 17)]
    sort_lands(_part("BGA-256", balls, (17, 17), 1.0))
    assert len(calls) < 10


@pytest.mark.parametrize(("family", "count"), [("0603 LED", 2), ("0603", 2), ("0603-4Pin", None)])
def test_a_chip_code_is_no_pin_count(family, count):
    assert family_pin_count(family) == count


# --- the verdict: what KiCad's footprint does not settle -------------------------------

@pytest.mark.parametrize(("lib", "name", "claimed"), [
    ("Package_SO", "SOIC-8_3.9x4.9mm_P1.27mm", "TSSOP-8"),
    ("Package_SO", "TSSOP-8_4.4x3mm_P0.65mm", "SOIC-8"),
    ("Package_SO", "SOIC-16_3.9x9.9mm_P1.27mm", "SSOP-16")])
def test_lands_of_another_gull_wing_package_are_a_question(
        tmp_path, no_drc, lib, name, claimed):  # noqa: F811
    verdict = _build(_stock(lib, name, claimed), tmp_path).verification
    assert verdict["status"] == "unconfirmed"
    assert "drawing of the same package" in _said(verdict)


@pytest.mark.parametrize(("name", "claimed"), [
    ("TSSOP-14_4.4x5mm_P0.65mm", "HTSSOP-14"), ("SOIC-8_3.9x4.9mm_P1.27mm", "ESOP-8"),
    ("SOIC-8_3.9x4.9mm_P1.27mm", "PSOP-8"), ("MSOP-8_3x3mm_P0.65mm", "HMSOP-8")])
def test_a_name_with_a_heat_slug_and_no_land_for_it(tmp_path, no_drc, name, claimed):  # noqa: F811
    verdict = _build(_stock("Package_SO", name, claimed), tmp_path).verification
    assert verdict["status"] == "unconfirmed"
    assert "names a package with an exposed pad" in _said(verdict)


@pytest.mark.parametrize("label", ["9:EP:ground:x", "PAD:PowerPAD:passive", "9:GND:exposed_pad"])
def test_an_exposed_pad_of_the_pin_table_without_a_land(tmp_path, no_drc, label):  # noqa: F811
    number, name, function = label.split(":")[:3]
    e = _stock("Package_SO", "SOIC-8_3.9x4.9mm_P1.27mm")
    e.pins = [*_pins(*"ABCDEFGH"), Pin(number=number, name=name, function=function)]
    verdict = _build(e, tmp_path).verification or {}
    assert verdict.get("status") != "confirmed"
    if number == "PAD" or function == "exposed_pad":
        assert "the pin table lists an exposed pad" in _said(verdict)


def _tabbed(names: tuple[str, ...], *, tab: str | None = None,
            hint: str | None = None) -> FootprintExtraction:
    """An SOT-223 whose tab is pad 4."""
    e = _stock(SMD, "SOT-223-3_TabPin2", "SOT-223")
    slug = max(e.pads, key=lambda p: p.size_mm[0] * p.size_mm[1])
    pins = _pins(*names) + ([Pin(number="4", name=tab, function="passive")] if tab else [])
    return e.model_copy(update={
        "pads": [p for p in e.pads if p is not slug], "pins": pins, "pin_count": 3,
        "exposed_pad": ExposedPad(number="4", size_mm=slug.size_mm,
                                  position_mm=slug.position_mm, net_hint=hint)})


@pytest.mark.parametrize(("names", "tab", "hint", "asked"), [
    (("BASE", "COLLECTOR", "EMITTER"), "EMITTER", None, True),
    (("BASE", "COLLECTOR", "EMITTER"), "COLLECTOR", None, False),
    (("GND", "3.3V", "VIN"), "GND", None, True),
    (("GND", "VOUT", "VIN"), None, "connected to pin 1 (GND)", True),
    (("GND", "VOUT", "VIN"), None, "connected to pin 2", False)])
def test_words_for_the_tabs_net(tmp_path, no_drc, names, tab, hint, asked):  # noqa: F811
    verdict = _build(_tabbed(names, tab=tab, hint=hint), tmp_path).verification
    assert ("one piece of metal" in _said(verdict)) is asked
    assert verdict["status"] == ("unconfirmed" if asked else "confirmed")


# --- right parts under the names and numbers datasheets use ----------------------------

@pytest.mark.parametrize("family", ["SOT-89", "TO-243AA", "SC-62", "SOT-89-3"])
@pytest.mark.parametrize("label", [None, "4", "TAB"])
def test_a_sot89_with_three_leads_is_not_held_against_one_with_five(
        tmp_path, no_drc, family, label):  # noqa: F811
    pads = [_pad(1, -1.95, -1.5, 1.5, 0.9), _pad(2, -1.85, 0, 1.7, 0.9),
            _pad(3, -1.95, 1.5, 1.5, 0.9)]
    e = _part(family, pads, (2.5, 4.5), 1.5, pins=_pins("G", "D", "S"), exposed_pad=ExposedPad(
        number=label, size_mm=[3.3, 1.9], position_mm=[0.8, 0.0]))
    result = _build(e, tmp_path)
    assert result.verification["status"] != "contradicted", result.error
    assert "SOT-89-3" in result.verification["reference"]["name"]


@pytest.mark.parametrize("family", ["TO-263-2", "D2PAK", "TO-263AB", "PG-TO263-2"])
def test_a_diode_whose_tab_has_its_own_number_is_a_question(tmp_path, no_drc, family):  # noqa: F811
    e = _stock(SMD, "TO-263-2_TabPin1", family)
    slug = max(e.pads, key=lambda p: p.size_mm[0] * p.size_mm[1])
    e = e.model_copy(update={
        "pads": [p for p in e.pads if p is not slug], "pin_count": 2, "pins": _pins("K", "A"),
        "body_mm": BodyDimensions(width=9.2, length=10.1),
        "exposed_pad": ExposedPad(number="CASE", size_mm=slug.size_mm,
                                  position_mm=slug.position_mm)})
    verdict = _build(e, tmp_path).verification
    assert verdict["status"] == "unconfirmed"
    assert "has the tab as number 1, and it is number 3 here" in _said(verdict)


@pytest.mark.parametrize("family", ["DFN1006-3", "DFN1006", "X2-DFN1006-3"])
def test_a_dfn1006_is_no_picostar(tmp_path, no_drc, family):  # noqa: F811
    e = _stock("Package_DFN_QFN", "Diodes_DFN1006-3", family)
    e = e.model_copy(update={"body_mm": BodyDimensions(width=0.6, length=1.0),
                             "pins": _pins("B", "E", "C")})
    assert _build(e, tmp_path).verification["status"] == "confirmed"


@pytest.mark.parametrize(("name", "pins"), [("SOT-553", 5), ("SOT-563", 6)])
def test_tis_name_for_a_sot563(tmp_path, no_drc, name, pins):  # noqa: F811
    e = _stock(SMD, name, f"DRL (SOT-5X3, {pins})")
    e = e.model_copy(update={"pins": _pins(*"ABCDEF"[:pins])})
    assert _build(e, tmp_path).verification["status"] == "confirmed"


@pytest.mark.parametrize("name", ["", "1"])
def test_ends_without_a_name_are_no_placeholders(tmp_path, no_drc, name):  # noqa: F811
    e = _stock("Resistor_SMD", "R_0603_1608Metric", "0603")
    e = e.model_copy(update={"body_mm": BodyDimensions(width=0.8, length=1.6), "pins": [
        Pin(number=n, name=name and n, function="passive") for n in "12"]})
    assert _build(e, tmp_path).verification["status"] == "confirmed"


def test_a_pin_the_table_does_not_list_is_a_placeholder(tmp_path, no_drc):  # noqa: F811
    e = _stock("Package_SO", "SOIC-8_3.9x4.9mm_P1.27mm")
    e = e.model_copy(update={"pins": _pins(*"ABCDEFG")})
    assert "no name for pads 8" in _said(_build(e, tmp_path).verification)


@pytest.mark.parametrize("label", ["EP", "TAB", "Thermal Pad", "EP (17)"])
@pytest.mark.parametrize("function", ["ground", "passive"])
def test_the_exposed_pads_label_is_its_name(tmp_path, no_drc, label, function):  # noqa: F811
    e = _stock("Package_DFN_QFN", "QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm")
    ep = e.exposed_pad.model_copy(update={"number": label})
    e = e.model_copy(update={"exposed_pad": ep, "pins": [
        *_pins(*(f"P{i}" for i in range(16))), Pin(number=label, name=label, function=function)]})
    result = _build(e, tmp_path)
    assert result.verification["status"] == "confirmed"
    names = {p.number: p.name for p in read_symbol_pins(result.kicad_sym_path)}
    assert names["17"] == label


def test_an_outline_beside_right_holes_is_a_question(tmp_path, no_drc):  # noqa: F811
    """A TO-220 measured from its leads and not from the middle of the body."""
    e = _stock("Package_TO_SOT_THT", "TO-220-3_Vertical", "TO-220")
    middle = sum(p.position_mm[0] for p in e.pads) / 3
    e = e.model_copy(update={
        "body_mm": BodyDimensions(width=4.4, length=10.0), "pitch_mm": 2.54,
        "pads": [p.model_copy(update={"position_mm": [p.position_mm[0] - middle, 0.0]})
                 for p in e.pads]})
    assert _build(e, tmp_path).verification["status"] == "unconfirmed"


def test_a_module_whose_outline_lies_beside_right_lands_is_a_question(tmp_path, no_drc):  # noqa: F811
    e = _stock("RF_Module", "ESP32-S2-WROVER")
    e = e.model_copy(update={"part_number": "ESP32-S2-WROVER", "pins": [],
                             "body_mm": BodyDimensions(width=18.0, length=31.0)})
    verdict = _build(e, tmp_path).verification
    assert verdict["status"] == "unconfirmed"
    assert "body_offset" in _said(verdict)


@pytest.mark.parametrize("name", ["SOT-223-6_TabPin3", "SOT-223-5", "SOT-223-6", "SOT-223-8"])
def test_every_sot223_finds_itself(tmp_path, no_drc, name):  # noqa: F811
    e = _stock(SMD, name, "SOT-223")
    e = e.model_copy(update={"pins": [Pin(number=n, name=f"P{n}", function="passive")
                                      for n in sorted({p.number for p in e.pads})]})
    verdict = _build(e, tmp_path).verification
    assert verdict["status"] != "contradicted", _said(verdict)
    assert verdict["reference"]["name"].endswith(name)


@pytest.mark.parametrize(("source", "status"), [
    ("kicad_builtin", "confirmed"), ("lcsc", "unconfirmed")])
def test_kicad_settles_which_way_an_exposed_pad_lies(source, status):
    result = GeneratePartResult(ok=True, part_number="X", source="extraction")
    result.verification = {"status": "confirmed", "reasons": [], "reference": {"source": source}}
    _withhold_confirmation(result, [f"its land is 1.7 x 2 mm: {TURNED}"])
    assert result.verification["status"] == status
    _withhold_confirmation(result, ["the order code is another package's"])
    assert result.verification["status"] == "unconfirmed"


@pytest.mark.parametrize("pitch", [0.65, None])
def test_rows_with_places_left_out_need_no_printed_pitch(pitch):
    e = _stock("Package_SO", "Infineon_PG-DSO-20-U03_7.5x12.8mm", "PG-DSO-20")
    e = e.model_copy(update={"pitch_mm": pitch})
    assert not [i for i in check_extraction_consistency(e) if i.severity == "error"]
