"""#573: a complete extraction is built from exactly the pads it lists.

The oracle is KiCad's stock library: a stock footprint read as an extraction must
come back with the same copper, turned at most, or be refused. A silent
difference is what the parametric generators used to give.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
from silkroute.core import sexpr
from silkroute.parts.extraction import build_footprint_from_extraction
from silkroute.parts.extraction.consistency import check_extraction_consistency
from silkroute.parts.extraction.explicit_land import body_box, plan_land, turn_extraction
from silkroute.parts.extraction.families import normalize_family
from silkroute.parts.extraction.models import (
    BallGrid,
    BodyDimensions,
    ExposedPad,
    FootprintExtraction,
    Pad,
    Pin,
)
from silkroute.parts.extraction.pad_set import prepare_pads
from silkroute.parts.footprints.pad_land import land_box
from silkroute.parts.footprints.parse import parse_kicad_mod

from . import _live_parts as live
from ._stock_extraction import STOCK, stock_extraction, stock_files

need_stock = pytest.mark.skipif(not (STOCK / "Package_SO.pretty").is_dir(),
                                reason="KiCad's stock footprints are not installed")
CHECKPOINTS = Path(__file__).parent / "datasets" / "phase_10b" / "extraction_checkpoints"


def _build(e: FootprintExtraction, tmp_path: Path):
    return build_footprint_from_extraction(e, tmp_path / "x.pretty" / "x.kicad_mod",
                                           run_kicad_drc=False)


def _pad(n, x: float, y: float, w: float = 0.6, h: float = 0.3, drill: float | None = None,
         shape: str = "rect") -> Pad:
    return Pad(number=str(n), position_mm=[x, y], size_mm=[w, h], shape=shape, drill_mm=drill)


def _part(family: str, pads: list[Pad], count: int, *, body=(2.0, 3.0), pitch=None,
          **more) -> FootprintExtraction:
    return FootprintExtraction(
        part_number="P573", package_family=family, pin_count=count, pads=pads, pitch_mm=pitch,
        body_mm=BodyDimensions(width=body[0], length=body[1]) if body else None, **more)


def _dual(n: int, pitch: float, x: float, w: float = 0.6, h: float = 0.3) -> list[Pad]:
    """``n`` pads in two columns, pin 1 top left, counter-clockwise."""
    half = n // 2
    ys = [(i - (half - 1) / 2) * pitch for i in range(half)]
    return [_pad(i + 1, -x, y, w, h) for i, y in enumerate(ys)] + [
        _pad(half + i + 1, x, y, w, h) for i, y in enumerate(reversed(ys))]


def _turn(x: float, y: float, w: float, h: float, quarter: int) -> tuple[float, ...]:
    for _ in range(quarter):
        x, y, w, h = y, -x, h, w
    return x, y, w, h


def _wanted(e: FootprintExtraction, quarter: int = 0) -> Counter:
    sites = [(p.number, p.position_mm, p.size_mm, p.drill_mm or 0.0) for p in e.pads]
    if e.exposed_pad:
        number = str(max(int(p.number) for p in e.pads if p.number.isdigit()) + 1)
        sites.append((number, e.exposed_pad.position_mm, e.exposed_pad.size_mm, 0.0))
    return Counter((n, *(round(v, 3) + 0.0 for v in _turn(*at, *size, quarter)), drill)
                   for n, at, size, drill in sites)


def _copper(path: Path) -> Counter:
    return Counter((p.number, *(round(v, 3) + 0.0 for v in (*p.position_mm, *p.size_mm)),
                    p.drill_mm or 0.0)
                   for p in parse_kicad_mod(path).pads
                   if p.number and any(x.endswith(".Cu") for x in p.layers))


def _at(path: Path) -> dict[str, tuple[float, float]]:
    return {p.number: p.position_mm for p in parse_kicad_mod(path).pads if p.number}


def _lines(path: Path, layer: str) -> set[tuple[float, float]]:
    out = set()
    for node in sexpr.loads(path.read_text()):
        if isinstance(node, list) and sexpr.tag_of(node) == "fp_line" and str(
                sexpr.first(node, "layer")[1]) == layer:
            out |= {tuple(map(float, sexpr.first(node, k)[1:3])) for k in ("start", "end")}
    return out


# --- the sweep ---------------------------------------------------------------


@need_stock
@pytest.mark.parametrize("library,count,refused_at_most", [
    ("Package_SO", 40, 2), ("Package_DFN_QFN", 50, 2), ("Package_SON", 25, 3),
    ("Package_LGA", 15, 1), ("Package_QFP", 25, 0), ("Package_TO_SOT_SMD", 40, 0),
    ("Package_TO_SOT_THT", 20, 1), ("Package_BGA", 8, 1),
])
def test_stock_copper_comes_back_or_is_refused(tmp_path, library, count, refused_at_most):
    differ, refused, built = [], [], 0
    for path in stock_files(library, count):
        e = stock_extraction(path)
        if e is None:
            continue
        res = _build(e, tmp_path)
        if not res.ok:
            assert res.error
            refused.append((path.stem, res.error))
            continue
        built += 1
        got = _copper(res.path)
        # A lead named twice (a stock tab's extra lands) may be drawn once.
        if not any(set(got) == set(_wanted(e, k)) for k in range(4)):
            differ.append(path.stem)
    assert differ == []
    assert len(refused) <= refused_at_most, refused
    assert built > count // 2


@need_stock
@pytest.mark.parametrize("name", [
    "SOT-23", "SOT-23-5", "SOT-23-6", "SOT-89-3", "SOT-323_SC-70", "SOT-363_SC-70-6",
    "TO-252-2", "TO-252-3_TabPin2", "SOT-223-3_TabPin2", "SOT-223-8",
])
def test_small_power_and_signal_packages_match_stock(tmp_path, name):
    """Most of these were refused for lack of a generator, SOT-23 came out mirrored."""
    path = STOCK / "Package_TO_SOT_SMD.pretty" / f"{name}.kicad_mod"
    if not path.exists():
        pytest.skip(f"{name} is not in this KiCad version")
    e = stock_extraction(path)
    if e is None:
        pytest.skip(f"{name} has a custom-shaped pad")
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert res.copper_source == "extracted"
    # Stock already has the usual pose, so nothing is turned either.
    assert set(_copper(res.path)) == set(_wanted(e))


# --- families without a generator --------------------------------------------


@pytest.mark.parametrize("family,pads,count", [
    ("SOT-23-5", [_pad(1, -1.1, -0.95), _pad(2, -1.1, 0), _pad(3, -1.1, 0.95),
                  _pad(4, 1.1, 0.95), _pad(5, 1.1, -0.95)], 5),
    ("SOT-23-6", _dual(6, 0.95, 1.1), 6),
    ("SC-70-6", _dual(6, 0.65, 0.95), 6),
    ("WSON-8", _dual(8, 0.5, 0.95), 8),
    ("VSON-10", _dual(10, 0.5, 1.4), 10),
    ("SON-8", _dual(8, 0.65, 1.4), 8),
    ("SO-8", _dual(8, 1.27, 2.7, 1.5, 0.6), 8),
    ("TSOP-6", _dual(6, 0.95, 1.3), 6),
    ("DFN-8", _dual(8, 0.5, 0.95), 8),
])
def test_a_family_without_a_generator_is_built(tmp_path, family, pads, count):
    e = _part(family, pads, count)
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert res.copper_source == "extracted"
    assert _copper(res.path) == _wanted(e)
    assert not [i for i in res.issues if i["kind"] == "unknown_family"]


def test_an_unknown_family_is_built_and_said(tmp_path):
    res = _build(_part("ZORK-6", _dual(6, 0.95, 1.1), 6), tmp_path)
    assert res.ok, res.error
    assert any("ZORK-6" in w for w in res.warnings)


def test_an_irregular_pad_set_is_not_idealised(tmp_path):
    """One longer lead, one missing position: both used to be drawn away."""
    pads = _dual(8, 0.65, 1.4)
    pads[4].size_mm = [1.1, 0.3]
    pads[4].position_mm[0] = 1.15
    pads[2].position_mm[1] += 0.1
    e = _part("SOIC-8", pads, 8)
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert _copper(res.path) == _wanted(e)


# --- pose --------------------------------------------------------------------


@pytest.mark.parametrize("quarter", [1, 2, 3])
def test_a_turned_drawing_is_turned_back(tmp_path, quarter):
    straight = _part("SOIC-8", _dual(8, 1.27, 2.7, 1.5, 0.6), 8, body=(3.9, 4.9))
    turned = straight.model_copy(deep=True)
    for p in turned.pads:
        x, y, w, h = _turn(*p.position_mm, *p.size_mm, quarter)
        p.position_mm, p.size_mm = [x, y], [w, h]
    res = _build(turned, tmp_path)
    assert res.ok, res.error
    assert _copper(res.path) == _wanted(straight)
    assert [i["kind"] for i in res.issues] == ["turned"]


def test_a_mirrored_drawing_stays_mirrored_and_is_said(tmp_path):
    """A clockwise package exists; turning it over silently would swap its pins."""
    e = _part("SOIC-8", _dual(8, 1.27, 2.7, 1.5, 0.6), 8, body=(3.9, 4.9))
    for p in e.pads:
        p.position_mm[0] *= -1
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert any(_copper(res.path) == _wanted(e, k) for k in range(4))
    assert "clockwise" in [i["kind"] for i in res.issues]


def test_a_clockwise_lga_is_reported(tmp_path):
    """It used to pass in silence, but only 4 of KiCad's LGAs run clockwise, and each
    says so in its name: any other one is a bottom view."""
    e = _part("LGA-8", _dual(8, 0.65, 1.0), 8, body=(2.5, 2.5))
    for p in e.pads:
        p.position_mm[0] *= -1
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert [i["kind"] for i in res.issues] == ["clockwise"]


@pytest.mark.parametrize("body", [(3.9, 4.9), (4.9, 3.9)])
def test_the_body_lies_between_its_rows(tmp_path, body):
    """``body_mm`` says which side is longer, the pads which way that is."""
    res = _build(_part("SOIC-8", _dual(8, 1.27, 2.7, 1.5, 0.6), 8, body=body), tmp_path)
    xs, ys = zip(*_lines(res.path, "F.Fab"), strict=True)
    assert (max(xs), max(ys)) == pytest.approx((1.95, 2.45))


# --- tabs and exposed pads ---------------------------------------------------


@need_stock
@pytest.mark.parametrize(("library", "name", "family", "body"), [
    ("Package_SO", "SSOP-14_5.3x6.2mm_P0.65mm", "SSOP-14", (5.3, 6.2)),
    ("Package_SO", "SSOP-16_5.3x6.2mm_P0.65mm", "SSOP-16", (5.3, 6.2)),
    ("Package_SO", "SOIC-8_5.3x6.2mm_P1.27mm", "SOIC-8", (5.3, 6.2)),
    ("Package_SO", "SOIC-8_7.5x5.85mm_P1.27mm", "SOIC-8", (7.5, 5.85)),
    ("Package_SO", "SOIC-4_4.55x2.6mm_P1.27mm", "SOIC-4", (4.55, 2.6)),
    ("Package_SO", "SOP-4_3.8x4.1mm_P2.54mm", "SOP-4", (3.8, 4.1)),
    ("Package_TO_SOT_SMD", "SOT-665", "SOT-665", (1.2, 1.6)),
    ("Package_TO_SOT_SMD", "SOT-666", "SOT-666", (1.2, 1.6)),
    ("Package_TO_SOT_SMD", "SOT-89-5", "SOT-89-5", (2.5, 4.5)),
    ("Package_TO_SOT_SMD", "SOT-223-3_TabPin2", "TO-261AA", (3.5, 6.5)),
    ("Package_TO_SOT_SMD", "SOT-223-3_TabPin2", "SC-73", (3.5, 6.5)),
])
@pytest.mark.parametrize("swapped", [False, True])
def test_the_body_lies_as_kicad_draws_it(tmp_path, library, name, family, body, swapped):
    path = STOCK / f"{library}.pretty" / f"{name}.kicad_mod"
    if not path.is_file():
        pytest.skip(f"this KiCad has no {name}")
    boxes = [(p.number, land_box(p)) for p in parse_kicad_mod(path).pads if p.number]
    e = _part(family, [_pad(n, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2, b[2] - b[0], b[3] - b[1])
                       for n, b in boxes], len({n for n, _ in boxes}),
              body=body[::-1] if swapped else body)
    x0, y0, x1, y1 = body_box(e, normalize_family(family))[0]
    assert (round(x1 - x0, 2), round(y1 - y0, 2)) == body


def _fab_box(path: Path) -> tuple[float, float, float, float] | None:
    """The extent of the straight lines on F.Fab: the module's outline."""
    at = []
    for node in sexpr.loads(path.read_text()):
        if isinstance(node, list) and str(sexpr.tag_of(node)) in ("fp_line", "fp_rect", "fp_poly"):
            if str(sexpr.first(node, "layer")[1]) != "F.Fab":
                continue
            pts = sexpr.first(node, "pts")
            at += pts[1:] if pts else [sexpr.first(node, k) for k in ("start", "end")]
    if not at:
        return None
    xs, ys = zip(*((float(p[1]), float(p[2])) for p in at), strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def test_a_module_is_as_wide_as_its_lead_rows():
    """ESP32-S3-WROOM-1: 18 mm wide, 25.5 mm long, with leads on three sides of one end.
    It was drawn lying on its side, its antenna outside the courtyard."""
    e = live.truth_extraction("ESP32-S3-WROOM-1")
    assert body_box(e, normalize_family(e.package_family))[0] == (-9.0, -12.75, 9.0, 12.75)
    land = plan_land(prepare_pads(turn_extraction(e, 90)).extraction, "MODULE-41")
    assert land.body == (-12.75, -9.0, 12.75, 9.0)


def test_a_body_that_holds_the_leads_neither_way_round_is_said():
    e = live.truth_extraction("ESP32-S3-WROOM-1")
    assert not [i for i in check_extraction_consistency(e) if i.kind == "extent"]
    e.body_mm = BodyDimensions(width=13, length=25.5)
    assert [i for i in check_extraction_consistency(e) if i.kind == "extent"]


@need_stock
def test_modules_lie_as_kicad_draws_them():
    """Before, 16 of 49 radio modules had width and length exchanged."""
    wrong, seen = [], 0
    for path in stock_files("RF_Module"):
        e = stock_extraction(path)
        box = _fab_box(path)
        if e is None or box is None:
            continue
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        if abs(w - h) < 0.1 * max(w, h):
            continue
        seen += 1
        for p in e.pads:                    # measured from the middle of the body
            p.position_mm = [p.position_mm[0] - (x0 + x1) / 2, p.position_mm[1] - (y0 + y1) / 2]
        e.body_mm = BodyDimensions(width=min(w, h), length=max(w, h))
        box = body_box(e, normalize_family(e.package_family))[0]
        if (box[2] - box[0] > box[3] - box[1]) != (w > h):
            wrong.append(path.stem)
    assert seen >= 30
    assert len(wrong) <= 4, wrong           # breakout boards on one or two pin rows


def _dpak(leads: list[Pad], **more) -> FootprintExtraction:
    return _part("TO-252-2", leads, 2, body=(6.1, 6.6), **more)


def test_dpak_tab_carries_the_missing_lead_number(tmp_path):
    """Leads 1 and 3 with the tab as exposed pad: the tab is the drain, pin 2."""
    res = _build(_dpak([_pad(1, -4.2, -2.28, 3.0, 1.6), _pad(3, -4.2, 2.28, 3.0, 1.6)],
                       exposed_pad=ExposedPad(size_mm=[6.4, 5.8], position_mm=[2.1, 0.0])),
                 tmp_path)
    assert res.ok, res.error
    assert _at(res.path)["2"] == (2.1, 0.0)
    assert set(_at(res.path)) == {"1", "2", "3"}


def test_dpak_without_its_tab_is_refused(tmp_path):
    res = _build(_dpak([_pad(1, -4.2, -2.28, 3.0, 1.6), _pad(3, -4.2, 2.28, 3.0, 1.6)]), tmp_path)
    assert not res.ok
    assert "tab" in res.error


def test_exposed_pad_keeps_size_place_and_number(tmp_path):
    e = _part("WSON-8-1EP", _dual(8, 0.5, 1.4), 8, exposed_pad=ExposedPad(
        size_mm=[0.9, 1.6], position_mm=[0.1, -0.2], number="9"))
    res = _build(e, tmp_path)
    assert res.ok, res.error
    ep = [p for p in parse_kicad_mod(res.path).pads if p.number == "9"]
    assert [(p.position_mm, p.size_mm) for p in ep] == [((0.1, -0.2), (0.9, 1.6))]


@pytest.mark.parametrize("pin_count", [8, 9])
def test_an_exposed_pad_listed_as_lead_nine_is_one_land(tmp_path, pin_count):
    """Datasheets number the PowerPAD; some readings count it as a lead as well."""
    e = _part("SOIC-8", [*_dual(8, 1.27, 2.7, 1.5, 0.6), _pad(9, 0, 0, 2.4, 3.1)], pin_count,
              body=(3.9, 4.9))
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert _copper(res.path) == _wanted(e)
    assert "exposed_pad_in_pads" in [i["kind"] for i in res.issues]
    ep = [p for p in parse_kicad_mod(res.path).pads if p.number == "9"]
    assert "F.Paste" not in ep[0].layers            # windowed, as an exposed pad is


def test_a_lost_pad_is_refused_not_invented(tmp_path):
    pads = _dual(8, 0.5, 1.4)
    del pads[5]
    res = _build(_part("WSON-8", pads, 8), tmp_path)
    assert not res.ok
    assert res.path is None
    assert not (tmp_path / "x.pretty" / "x.kicad_mod").exists()


# --- marks -------------------------------------------------------------------


def test_the_cathode_is_marked_clear_of_the_pads(tmp_path):
    from silkroute.parts.footprints.validate import find_silk_over_pads
    e = _part("SOD-123", [_pad(1, 1.65, 0, 0.9, 1.2), _pad(2, -1.65, 0, 0.9, 1.2)], 2,
              body=(1.6, 2.7), pins=[Pin(number="1", name="K", function="passive"),
                                    Pin(number="2", name="A", function="passive")])
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert _at(res.path)["1"][0] < 0                # the cathode goes left
    silk = _lines(res.path, "F.SilkS")
    assert min(x for x, _ in silk) < -2.1           # a bar beyond the cathode pad
    assert max(x for x, _ in silk) < 1.65
    assert find_silk_over_pads(parse_kicad_mod(res.path)) == []


@pytest.mark.parametrize(("family", "names", "at"), [
    ("CP_EIA-3528-21", ("Anode", "Cathode"), "1"),
    ("Tantalum Case B", ("Cathode", "Anode"), "2"),
    ("SMD Aluminum Electrolytic", ("+", "-"), "1"),
    ("SOD-123", ("Anode", "Cathode"), "2"),
    ("SOD-123", ("+", "-"), "2"),
    ("SMD-2", ("Anode", "Cathode"), None),          # a diode or a capacitor
])
def test_the_bar_is_at_the_plus_end_of_a_capacitor(tmp_path, family, names, at):
    e = _part(family, [_pad(1, -1.5, 0, 1.4, 2.2), _pad(2, 1.5, 0, 1.4, 2.2)], 2, body=(2.8, 3.5),
              pins=[Pin(number=str(i), name=n, function="passive")
                    for i, n in enumerate(names, 1)])
    r = _build(e, tmp_path)
    assert r.ok, r.error
    silk = [x for x, _ in _lines(r.path, "F.SilkS")]
    if at is None:
        assert abs(min(silk) + max(silk)) < 0.05
        assert any("no polarity mark is drawn" in w for w in r.warnings)
        return
    # the bar goes round the outer side of its pad, which lies on the left
    assert -min(silk) > max(silk) + 0.05
    assert _at(r.path)[at][0] < 0


# --- ball grids without a list of balls ---

@pytest.mark.parametrize("family", ["WLP", "WLP-4", "4-WLP", "WLP (4)", "4-Bump WLP", "WLCSP",
                                    "Wafer Level Package", "NanoStar", "TFLGA-4"])
def test_a_ball_grid_is_built_under_any_name(tmp_path, family):
    grid = BallGrid(rows="A-B", cols="1-2", pitch_mm=0.4, ball_diameter_mm=0.25)
    r = _build(_part(family, [], 4, body=(0.83, 0.83), ball_grid=grid), tmp_path)
    assert r.ok, r.error
    assert set(_at(r.path)) == {"A1", "A2", "B1", "B2"}
    assert any("no rule knows" in w for w in r.warnings) == (family in (
        "Wafer Level Package", "NanoStar"))


@pytest.mark.parametrize("family", ["QFN-4", "SOIC-4", "SOT-143", "SOT-23",
                                    "TO-252", "SC-70-5", "DIP-4", "0603", "SOD-123"])
def test_a_ball_grid_under_the_name_of_a_leaded_package_is_refused(tmp_path, family):
    grid = BallGrid(rows="A-B", cols="1-2", pitch_mm=0.4, ball_diameter_mm=0.25)
    r = _build(_part(family, [], 4, body=(0.83, 0.83), ball_grid=grid), tmp_path)
    assert not r.ok and "empty pads" in r.error


@pytest.mark.parametrize("e", [
    _part("SOIC-8", _dual(8, 1.27, 2.7, 1.5, 0.6), 8, body=(3.9, 4.9)),
    _part("SOT-23", [_pad(1, -0.94, -0.95, 1.4, 0.6), _pad(2, -0.94, 0.95, 1.4, 0.6),
                     _pad(3, 0.94, 0, 1.4, 0.6)], 3, body=(1.3, 2.9)),
    _part("DIP-8", [p.model_copy(update={"drill_mm": 0.8})
                    for p in _dual(8, 2.54, 3.81, 1.6, 1.6)], 8, body=(6.35, 9.27)),
])
def test_what_is_built_validates_clean(tmp_path, e):
    from silkroute.parts.footprints.validate import validate_footprint
    res = _build(e, tmp_path)
    assert res.ok, res.error
    report = validate_footprint(res.path, include_graphics_checks=True)
    assert [(i.kind, i.message) for i in report.issues] == []


def test_a_ball_named_like_a_number_is_written_quoted(tmp_path):
    """``1E1`` read back as 10 in a staggered grid."""
    pads = [_pad(f"{r}E{c}", c * 0.5 - 1, r * 0.5 - 1, 0.25, 0.25, shape="circle")
            for r in (1, 2, 3) for c in (1, 2, 3)]
    res = _build(_part("BGA-9", pads, 9), tmp_path)
    assert res.ok, res.error
    assert '(pad "1E1" ' in res.path.read_text()


# --- the parametric way, for what is not fully listed --------------------------


def test_one_side_is_continued_and_said(tmp_path):
    e = _part("SOIC-8", _dual(8, 1.27, 2.7, 1.5, 0.6)[:4], 8, body=(3.9, 4.9), pitch=1.27)
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert res.copper_source == "parametric"
    assert "continued" in [i["kind"] for i in res.issues]
    assert _copper(res.path) == _wanted(_part("SOIC-8", _dual(8, 1.27, 2.7, 1.5, 0.6), 8))


def test_ball_grid_rows_may_start_past_a(tmp_path):
    e = _part("BGA-6", [], 6, body=(3, 4), ball_grid=BallGrid(
        rows="C-D", cols="2-4", pitch_mm=0.8, ball_diameter_mm=0.4))
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert set(_at(res.path)) == {"C2", "C3", "C4", "D2", "D3", "D4"}
    assert _at(res.path)["C2"] == (-0.8, -0.4)


def test_ball_grid_uses_the_extracted_land(tmp_path):
    e = _part("BGA-9", [_pad("A1", -0.8, -0.8, 0.35, 0.35, shape="circle")], 9, body=(3, 3),
              ball_grid=BallGrid(rows="A-C", cols="1-3", pitch_mm=0.8, ball_diameter_mm=0.5))
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert {p.size_mm for p in parse_kicad_mod(res.path).pads} == {(0.35, 0.35)}


@pytest.mark.parametrize("family", ["SOIC-7", "QFN-10", "LQFP-31", "SOT-23", "TO-252-2", "0603",
                                    "BGA-9", "DIP-7", "SOD-123", "TO-220-3", "NONSENSE", ""])
@pytest.mark.parametrize("pads", [
    [], [_pad(1, 0, 0)], [_pad(1, -1, 0), _pad(1, 1, 0)], [_pad(1, -1, 0, 0, 0)],
    [_pad("", -1, 0), _pad("x", 1, 0)], _dual(6, 0.5, 1.0),
])
def test_a_bad_extraction_is_an_answer_not_a_crash(tmp_path, family, pads):
    res = _build(_part(family, [p.model_copy(deep=True) for p in pads], 7, body=None), tmp_path)
    assert res.ok or res.error


@pytest.mark.parametrize("path", sorted(CHECKPOINTS.glob("*.extraction.json")),
                         ids=lambda p: p.name.split(".")[0])
def test_committed_extractions_are_built_as_they_are(tmp_path, path):
    raw = json.loads(path.read_text())
    e = FootprintExtraction.model_validate(raw.get("extraction", raw))
    res = _build(e, tmp_path)
    if not e.pads and e.ball_grid is None:      # the LQFP-100 page lists no lands
        assert not res.ok
        assert "empty pads" in res.error
        return
    assert res.ok, res.error
    if res.copper_source == "extracted" and e.ball_grid is None:
        got = {k[:-1] for k in _copper(res.path)}
        assert any(got == {k[:-1] for k in _wanted(e, q)} for q in range(4))
