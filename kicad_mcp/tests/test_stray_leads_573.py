"""#573: one land that was read in the wrong place, or under the wrong number.

One misread coordinate changes no count, no pitch and no name. The reading must say
which lead it is, and must say nothing of a package that is made like that.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkrein.parts.extraction import bench_cost, families, generate_part_build
from silkrein.parts.extraction.consistency import check_extraction_consistency
from silkrein.parts.extraction.dimension_check import dimension_doubts
from silkrein.parts.extraction.exposed_pad import exposed_numbers, sort_lands
from silkrein.parts.extraction.generate_part_result import (
    GeneratePartResult,
    _estimate_cost_usd,
)
from silkrein.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL
from silkrein.parts.extraction.models import FootprintExtraction, Pad, Pin
from silkrein.parts.extraction.stray_leads import stand_so_in
from silkrein.parts.extraction.wire import WireGeometry, geometry_fields

from ._stock_extraction import STOCK, stock_extraction, stock_files
from .test_explicit_land_573 import _dual, _pad, _part
from .test_lead_count_573 import _build, _ep, _numbers
from .test_wire_schema_576 import _dim

need_stock = pytest.mark.skipif(not (STOCK / "Package_SO.pretty").is_dir(),
                                reason="KiCad's stock footprints are not installed")


def _said(e: FootprintExtraction, kind: str) -> str:
    return "; ".join(i.detail for i in check_extraction_consistency(e) if i.kind == kind)


def _moved(e: FootprintExtraction, number: str, dx: float, dy: float) -> FootprintExtraction:
    out = e.model_copy(deep=True)
    for p in out.pads:
        if p.number == number:
            p.position_mm = [p.position_mm[0] + dx, p.position_mm[1] + dy]
    return out


def _mirrored(e: FootprintExtraction) -> FootprintExtraction:
    out = e.model_copy(deep=True)
    for p in out.pads:
        p.position_mm = [-p.position_mm[0], p.position_mm[1]]
    return out


def _stock(lib: str, name: str) -> FootprintExtraction:
    return stock_extraction(STOCK / f"{lib}.pretty" / f"{name}.kicad_mod")


def _io(*numbers: str) -> list[Pin]:
    return [Pin(number=n, name=f"IO{n}", function="digital_io") for n in numbers]


# --- one lead out of its place --------------------------------------------------


@pytest.mark.parametrize("number", ["1", "2", "5", "9", "10", "14", "18"])
@pytest.mark.parametrize("by", [(0, 0.15), (0, -0.2), (0.4, 0), (-0.5, 0)])
def test_a_lead_off_its_row_or_its_pitch_is_named(number, by):
    whole = _part("TSSOP-18", _dual(18, 0.65, 2.85, 1.5, 0.4), 18, body=(4.4, 6.5), pitch=0.65)
    assert check_extraction_consistency(whole) == []
    assert _said(_moved(whole, number, *by), "stray_lead").startswith(f"lead {number} stands off")


@pytest.mark.parametrize("ball", ["A1", "B2", "C3", "E5"])
def test_a_ball_off_the_grid_is_named(ball):
    balls = [_pad(f"{'ABCDE'[r]}{c + 1}", (c - 2) * 0.5, (r - 2) * 0.5, 0.25, 0.25)
             for r in range(5) for c in range(5)]
    whole = _part("WLCSP-25", balls, 25, body=(3, 3), pitch=0.5)
    assert _said(whole, "stray_lead") == ""
    for by in ((0.1, 0), (0, -0.2)):
        assert _said(_moved(whole, ball, *by), "stray_lead").startswith(
            f"ball {ball} stands off the grid")


@need_stock
def test_stock_packages_have_no_stray_leads():
    """As they are none is named. With one lead moved nearly every one names it."""
    seen, wrong, silent = 0, [], []
    for lib, n in (("SO", 20), ("DFN_QFN", 25), ("QFP", 6), ("SON", 10), ("BGA", 6)):
        for f in stock_files(f"Package_{lib}", n, seed=573):
            e = stock_extraction(f)
            if e is None or not 6 <= len(e.pads) <= 120:
                continue
            seen += 1
            if _said(e, "stray_lead"):
                wrong.append(f.stem)
                continue
            number = e.pads[len(e.pads) // 3].number
            if f" {number} " not in _said(_moved(e, number, 0.15, 0.15), "stray_lead"):
                silent.append(f.stem)
    assert seen >= 40
    assert len(wrong) <= 1, wrong
    assert len(silent) <= 0.05 * seen, silent


def test_a_lead_that_breaks_the_order_alone_is_the_one_that_is_named():
    leads = [_pad(i + 1, -7.65, (i - 2) * 1.7, 4.6, 1.1) for i in range(5)]
    e = _part("TO-263-5", leads, 5, body=(9.25, 10.2), pitch=1.7, exposed_pad=_ep(9.4, 10.8, 1.5))
    got = _moved(e, "3", 0.4, 0)
    assert _said(got, "stray_lead").startswith("lead 3 stands")
    assert _said(got, "pin_order") == ""


@need_stock
def test_a_reference_settles_a_stray_lead_only_where_it_has_it_too(monkeypatch):
    """A long land that is 0.4 mm off still covers most of its place in KiCad's footprint."""
    so = STOCK / "Package_SO.pretty" / "SSOP-18_4.4x6.5mm_P0.65mm.kicad_mod"
    son = STOCK / "Package_DFN_QFN.pretty" / "OnSemi_XDFN-10_1.35x2.2mm_P0.4mm.kicad_mod"
    detail = "lead 1 stands off the row or the pitch of the others"
    assert (stand_so_in(so, detail), stand_so_in(son, detail)) == (False, True)
    issue = [{"kind": "stray_lead", "severity": "warning", "detail": detail}]
    for path, doubts in ((so, [detail]), (son, [])):
        result = GeneratePartResult(ok=True, part_number="X", verification={
            "status": "confirmed", "reference": {"source": "kicad_builtin", "path": str(path)}})
        assert generate_part_build._build_doubts(result, issue) == doubts


# --- parts whose family no rule knows ---------------------------------------------


@need_stock
@pytest.mark.parametrize("name", ["ESP32-S3-WROOM-1", "RN2483", "ESP-12E"])
def test_a_module_is_checked_like_a_package(name):
    e = _stock("RF_Module", name)
    e.package_family = "MODULE"
    kinds = ("clockwise", "pin_order", "stray_lead")
    assert [_said(e, k) for k in kinds] == ["", "", ""]
    assert "bottom view" in _said(_mirrored(e), "clockwise")
    assert _said(_moved(e, "5", 0.4, 0), "stray_lead").startswith("lead 5 ")
    swapped = e.model_copy(deep=True)
    for p in swapped.pads:
        p.number = {"4": "5", "5": "4"}.get(p.number, p.number)
    assert "4 and 5, which" in (said := _said(swapped, "pin_order")) or ": pins 3, 4, 5, 6" in said


@need_stock
def test_a_zigzag_header_runs_no_way_round():
    for way in ("Left", "Right"):
        e = _stock("Connector_PinHeader_1.00mm", f"PinHeader_1x09_P1.00mm_Vertical_SMD_Pin1{way}")
        assert not check_extraction_consistency(e)


# --- counts, tabs and places left out ----------------------------------------------


def test_a_drain_that_is_one_land_is_no_missing_lead():
    pads = [_pad(i + 1, -2.67, -1.905 + 1.27 * i, 1.27, 0.61) for i in range(4)]
    e = _part("PowerPAK SO-8", [*pads, _pad(5, 0.69, 0, 4.2, 4.4)], 5, body=(5.15, 6.15),
              pitch=1.27)
    assert _said(e, "family_count") == _said(e, "stray_lead") == ""
    e.pads = [p for p in e.pads if p.number != "3"]
    assert check_extraction_consistency(e)


@pytest.mark.parametrize("family", ["SOT-223-4", "TO-261-4", "4-SOT-223"])
def test_a_name_that_counts_the_tab_misses_no_lead(family):
    leads = [_pad(i + 1, -3.15, (i - 1) * 2.3, 2, 1.5) for i in range(3)]
    e = _part(family, leads, 3, body=(3.5, 6.5), pitch=2.3,
              exposed_pad=_ep(2, 3.8, 3.15, number="2"))
    assert families.is_tab_family(families.normalize_family(family))
    assert _said(e, "family_count") == ""
    lost = e.model_copy(update={"pads": e.pads[:2]})
    assert check_extraction_consistency(lost)


def test_a_sot_89_5_has_leads_on_both_sides_of_its_tab():
    at = {1: (-1.85, -1.5), 3: (-1.85, 1.5), 4: (1.85, 1.5), 5: (1.85, -1.5)}
    leads = [_pad(n, *xy, 1.5, 0.7) for n, xy in at.items()]
    e = _part("SOT-89-5", [*leads, _pad(2, 0, 0, 2, 4)], 5, body=(2.5, 4.5), pitch=1.5)
    assert _said(e, "clockwise") == ""
    assert "bottom view" in _said(_mirrored(e), "clockwise")


@need_stock
def test_rows_with_places_left_out_at_one_end_are_not_refused():
    e = _stock("Package_SO", "Infineon_PG-DSO-20-U03_7.5x12.8mm")
    e.package_family, e.pitch_mm = "DSO-20", 0.65
    issues = [i for i in check_extraction_consistency(e) if i.kind == "off_centre"]
    assert [i.severity for i in issues] == ["warning"]
    assert "no leads at one end" in issues[0].detail
    for by in (0.4, -2.6):              # no whole places, and off the body
        off = e.model_copy(deep=True)
        for p in off.pads:
            p.position_mm = [p.position_mm[0], p.position_mm[1] + by]
        assert "error" in [i.severity for i in check_extraction_consistency(off)
                           if i.kind == "off_centre"]


# --- lands between the leads --------------------------------------------------------


def _module(inner: list[Pad], names: dict[str, tuple[str, str]], n: int = 20):
    pads = [*_dual(n, 1.5, 7, 1.6, 0.9), *inner]
    pins = [Pin(number=p.number, name=names.get(p.number, (f"IO{p.number}", ""))[0],
                function=names.get(p.number, ("", "digital_io"))[1]) for p in pads]
    return _part("MODULE", pads, len(pads), body=(16, 18), pitch=1.5, pins=pins)


def test_test_points_of_a_module_keep_their_numbers(tmp_path):
    inner = [_pad(f"TP{i}", 2, 3 * i - 9, 1.5, 1.5) for i in range(1, 5)]
    inner += [_pad(f"D{i}", 2.6 * i - 6, 6, 1.6, 1.6) for i in range(1, 4)]
    e = _module(inner, {"D2": ("GND", "ground"), "TP1": ("GND", "ground")})
    assert sort_lands(e).exposed == ()
    built = _build(e, tmp_path)
    assert built.ok, built.error
    assert set(_numbers(built)) == {p.number for p in e.pads}


@need_stock
@pytest.mark.parametrize("count", [52, 51])
def test_an_inner_pad_keeps_the_number_its_pin_has(tmp_path, count):
    """Pads 1 to 50, 56 and 57: 56 became the exposed pad, and got the number 58."""
    e = _stock("RF_Module", "Microchip_BM83")
    e.package_family, e.pin_count = "MODULE", count
    e.pins = _io(*{p.number for p in e.pads})
    built = _build(e, tmp_path)
    assert built.ok, built.error
    assert _numbers(built)[-3:] == ["50", "56", "57"]


@pytest.mark.parametrize("name, function", [("GND", "ground"), ("VSS", "power_in"),
                                            ("EP", "exposed_pad")])
def test_the_exposed_pad_of_a_package_stays_one(name, function):
    e = _part("WSON-8", [*_dual(8, 0.5, 1.4), _pad(9, 0, 0, 1, 1.6)], 8, body=(3, 3), pitch=0.5,
              pins=[*_io(*map(str, range(1, 9))), Pin(number="9", name=name, function=function)])
    assert exposed_numbers(e) == {"9": "9"}


# --- the dimensions of a reply -------------------------------------------------------


def _reply(*dims, ep=(2.2, 2.7), length=0.6) -> WireGeometry:
    pads = [{"number": p.number, "x": p.position_mm[0], "y": p.position_mm[1], "w": length,
             "h": 0.25, "shape": "rect", "drill": []} for p in _dual(16, 0.5, 1.95)]
    exposed = [{"x": 0, "y": 0, "w": ep[0], "h": ep[1], "number": "17", "connects_to": "",
                "thermal_vias": "no", "mask_opening": []}] if ep else []
    return WireGeometry.model_validate({
        "dimensions": list(dims), "pads": pads, "exposed_pad": exposed, "ball_grid": []})


EP_DIMS = (_dim("exposed_pad_x", lo=[2.1], hi=[2.3]), _dim("exposed_pad_y", [2.7]))


@pytest.mark.parametrize("dims, given, said", [
    (EP_DIMS, {}, None),
    ((), {"ep": None}, None),
    (EP_DIMS, {"ep": None}, "no land for it"),
    (EP_DIMS, {"ep": (1.1, 1.35)}, "its land is 1.1 x 1.35"),
    (EP_DIMS, {"ep": (2.7, 2.2)}, "two sides are exchanged"),
    ((_dim("land_length", [0.6]), _dim("land_width", [0.25]), _dim("land_span", [3.9])), {}, None),
    ((_dim("land_span", [4.5]),), {}, None),        # from outside to outside
    ((_dim("land_length", [0.9]),), {}, "land length of 0.9 mm"),
    ((_dim("land_width", lo=[0.35], hi=[0.45]),), {}, "land width of 0.35 to 0.45 mm"),
    ((_dim("land_span", [5.0]),), {}, "land span of 5 mm"),
])
def test_the_lands_are_compared_with_the_dimensions_of_the_reply(dims, given, said):
    got = dimension_doubts(_reply(*dims, **given))
    assert len(got) == (said is not None), got
    assert said is None or said in got[0]
    assert set(got) <= set(geometry_fields(_reply(*dims, **given))[1])     # a review reason


# --- what it cost -------------------------------------------------------------------


def test_each_pass_costs_what_its_own_model_does():
    prices = bench_cost.PRICES_USD_PER_MTOK
    used = {"input_tokens": 1_000_000, "output_tokens": 10_000, "cache_read_tokens": 0,
            "cache_creation_tokens": 0}
    costs = {generate_part_build._pass_cost(SimpleNamespace(**used, model=m)) for m in prices}
    assert costs == {_estimate_cost_usd(**used, model=m) for m in prices}
    assert len(costs) > 1
    assert generate_part_build._pass_cost(SimpleNamespace(**used)) == _estimate_cost_usd(
        **used, model=DEFAULT_EXTRACTION_MODEL)
