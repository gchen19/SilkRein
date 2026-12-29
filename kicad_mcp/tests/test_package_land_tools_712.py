"""#712: ``calculate_land_pattern`` and ``generate_footprint``, through the MCP
server, with their pads compared with KiCad's own part."""
from __future__ import annotations

import asyncio

import pytest
from silkrein.parts.footprints import run_drc
from silkrein.parts.footprints.package_land import PACKAGES
from silkrein.parts.footprints.parse import parse_kicad_mod

from ._stock_extraction import STOCK
from .test_checked_footprint_tools_692 import needs_cli

needs_stock = pytest.mark.skipif(not (STOCK / "Package_SO.pretty").is_dir(),
                                 reason="KiCad's stock footprints are not installed")


def _tool(tool: str, **args) -> dict:
    from kicad_mcp import server
    return asyncio.run(server.mcp._tool_manager.call_tool(tool, args))


@pytest.fixture
def make(tmp_path):
    def run(package: str, dimensions: dict, name: str = "part") -> dict:
        return _tool("generate_footprint", package=package, name=name, dimensions=dimensions,
                     out_dir=str(tmp_path / "gl.pretty"))
    return run


def _pads(length: float, width: float, span: float, x: float, y: float) -> dict:
    return {"pad_length_mm": length, "pad_width_mm": width, "pad_span_mm": span,
            "body_x_mm": x, "body_y_mm": y}


SOT23 = {**_pads(1.475, 0.6, 1.875, 1.3, 2.9), "pin12_span_mm": 1.9}
SOD123 = _pads(0.9, 1.2, 3.3, 2.7, 1.6)
SMA = _pads(2.5, 1.8, 4.0, 4.3, 2.6)
LQFP48 = {**_pads(1.475, 0.3, 8.325, 7.0, 7.0), "pincount": 48, "pitch_mm": 0.5}
PQFP100 = {**_pads(1.75, 0.4, 16.25, 14.0, 20.0), "pad_span_y_mm": 22.25, "pincount": 100,
           "pins_x": 20, "pitch_mm": 0.65}
TO92 = {"pitch_mm": 1.27, "pad_diameter_mm": 1.5, "drill_mm": 0.75, "body_x_mm": 4.8,
        "body_y_mm": 3.8}
TO220 = {"pitch_mm": 2.54, "pad_diameter_mm": 2.0, "drill_mm": 1.1, "body_x_mm": 10.0,
         "body_y_mm": 4.4}
TO252 = {"pincount": 3, "pitch_mm": 2.28, "pad_length_mm": 2.2, "pad_width_mm": 1.2,
         "tab_x_mm": 5.8, "tab_y_mm": 6.4, "tab_to_lead_mm": 6.3, "body_x_mm": 6.5,
         "body_y_mm": 6.22, "lead_numbers": ["1", None, "3"]}
HTSSOP16 = {**_pads(1.05, 0.45, 5.55, 4.4, 5.0), "pincount": 16, "pitch_mm": 0.65,
            "ep_x_mm": 3.4, "ep_y_mm": 5.0}
QFN28 = {**_pads(0.85, 0.25, 3.9, 4.0, 5.0), "pad_span_y_mm": 4.9, "pincount": 28, "pins_x": 6,
         "pitch_mm": 0.5, "ep_x_mm": 2.65, "ep_y_mm": 3.65}
DFN8 = {**_pads(0.825, 0.25, 2.925, 3.0, 2.0), "pincount": 8, "pitch_mm": 0.5,
        "ep_x_mm": 1.7, "ep_y_mm": 1.6}
SITES = {"body_x_mm": 2.0, "body_y_mm": 2.0, "pads": [
    {"number": "1", "x_mm": -1, "y_mm": 0, "size_x_mm": 0.6, "size_y_mm": 1.5},
    {"number": "2", "x_mm": 1, "y_mm": 0, "size_x_mm": 0.6, "size_y_mm": 0.5,
     "shape": "roundrect"}]}


def _copper(path, turn: bool = False) -> list[tuple]:
    """``(number, x, y, size x, size y, drill)`` measured from pad 1's place, so an
    origin on pin 1 is no difference; ``turn`` rotates a quarter clockwise."""
    pads = [p for p in parse_kicad_mod(path).pads if p.number and p.layers != ["B.Cu"]]
    x0, y0 = next(p.position_mm for p in pads if p.number == "1")
    out = []
    for p in pads:
        (x, y), (w, h) = p.position_mm, p.size_mm
        x, y = x - x0, y - y0
        if turn:
            x, y, w, h = -y, x, h, w
        out.append((p.number, *(round(v, 3) + 0.0 for v in (x, y, w, h)), p.drill_mm))
    return sorted(out)


# --- generate_footprint -----------------------------------------------------------

@needs_stock
@pytest.mark.parametrize("package,dims,stock,turn", [
    ("sot23", SOT23, "Package_TO_SOT_SMD.pretty/SOT-23", False),
    ("sod", SOD123, "Diode_SMD.pretty/D_SOD-123", False),
    ("do214", SMA, "Diode_SMD.pretty/D_SMA", False),
    ("lqfp", LQFP48, "Package_QFP.pretty/LQFP-48_7x7mm_P0.5mm", False),
    ("lqfp", PQFP100, "Package_QFP.pretty/PQFP-100_14x20mm_P0.65mm", False),
    ("to252", TO252, "Package_TO_SOT_SMD.pretty/TO-252-2", True),
    ("soic", HTSSOP16, "Package_SO.pretty/HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm", False),
    ("qfn", QFN28, "Package_DFN_QFN.pretty/QFN-28-1EP_4x5mm_P0.5mm_EP2.65x3.65mm", False),
    ("dfn", DFN8, "Package_DFN_QFN.pretty/DFN-8-1EP_3x2mm_P0.5mm_EP1.7x1.6mm", False),
], ids=["sot23", "sod123", "sma", "lqfp48", "pqfp100", "to252", "htssop16ep",
        "qfn28_4x5", "dfn8"])
def test_the_pads_are_the_stock_parts(make, package, dims, stock, turn):
    """Every numbered pad of KiCad's own part: number, place, size and hole. The
    stock TO-252 has its leads on the left, ours has them at the bottom."""
    out = make(package, dims)
    assert (out["ok"], out["warnings"]) == (True, []), out
    got = _copper(out["path"])
    want = _copper(STOCK / f"{stock}.kicad_mod")
    if turn:                                # ours is turned until it lies like the stock part
        want = [(n, y + 0.0, -x + 0.0, h, w, d) for n, x, y, w, h, d in want]
    assert [g[0] for g in got] == [w[0] for w in want]
    for g, w in zip(got, want, strict=True):
        assert g[1:5] == pytest.approx(w[1:5], abs=2e-3), g[0]
        assert g[5] == w[5]
    assert out["pad_count"] == len({w[0] for w in want})


@needs_stock
@pytest.mark.parametrize("package,dims,stock", [
    ("to92", TO92, "TO-92_Inline"), ("to220", TO220, "TO-220-3_Vertical")])
def test_a_leaded_part_has_the_stock_places_and_holes(make, package, dims, stock):
    """The generators choose the pad's width: 1.07 mm for the TO-92 where the stock
    part has 1.05, and 2.0 mm round for the TO-220 where it has 1.905 x 2.0."""
    got = _copper(make(package, dims)["path"])
    want = _copper(STOCK / f"Package_TO_SOT_THT.pretty/{stock}.kicad_mod")
    assert [(g[0], g[1], g[2], g[5]) for g in got] == [(w[0], w[1], w[2], w[5]) for w in want]


EVERY = {"chip": _pads(0.8, 0.95, 1.55, 1.6, 0.8), "sod": SOD123, "do214": SMA, "sot23": SOT23,
         "soic": {**HTSSOP16, "thermal_vias": True}, "dfn": DFN8,
         "qfn": {**QFN28, "thermal_vias": True}, "lqfp": LQFP48, "to92": TO92,
         "to220": {**TO220, "mounting_hole_drill_mm": 3.6, "mounting_hole_offset_y_mm": 8.0},
         "to252": TO252, "land_pattern": SITES}


@needs_cli
@pytest.mark.parametrize("package", sorted(PACKAGES))
def test_every_package_draws_and_kicad_finds_no_error(make, package):
    out = make(package, EVERY[package])
    assert out["ok"], out
    drc = run_drc(out["path"])
    assert (drc.checked, drc.hard_violations()) == (True, [])


def test_thermal_vias_are_holes_with_the_pads_number(make):
    for package in ("soic", "qfn"):
        pads = parse_kicad_mod(make(package, EVERY[package])["path"]).pads
        number = "17" if package == "soic" else "29"
        assert sum(p.pad_type == "thru_hole" and p.number == number for p in pads) >= 4


@pytest.mark.parametrize("package,dims,said", [
    ("sot23", {k: v for k, v in SOT23.items() if k != "pin12_span_mm"}, "missing pin12_span_mm"),
    ("lqfp", {**LQFP48, "body_size_mm": 7}, "unknown body_size_mm"),
    ("lqfp", {**LQFP48, "pad_width_mm": 0.5}, "touch"),
    ("lqfp", {**LQFP48, "pad_width_mm": 0.6}, "overlap"),
    ("lqfp", {**LQFP48, "pincount": 47}, "pins_x"),
    ("qfn", {**QFN28, "pins_x": 14}, "leaves 0 of 28"),
    ("qfn", {**QFN28, "thermal_vias": "false"}, "true or false"),
    ("soic", {**HTSSOP16, "ep_x_mm": None}, "pass ep_x_mm"),
    ("sod", {**SOD123, "cathode_pin": "K"}, "cathode_pin"),
    ("sod", {**SOD123, "body_x_mm": -1}, "not a positive length"),
    ("sod", {**SOD123, "body_x_mm": "2.7"}, "must be a number"),
    ("to220", {**TO220, "mounting_hole_drill_mm": 3.6}, "needs both"),
    ("land_pattern", {**SITES, "pads": [{"number": "1"}]}, "pads[0]"),
    ("land_pattern", {**SITES, "pads": []}, "at least one"),
    ("bga", {}, "generate_footprint_bga"),
    ("LQFP-48", LQFP48, "without a lead count"),
])
def test_what_gives_no_land_is_refused_and_nothing_written(make, tmp_path, package, dims, said):
    out = make(package, dims)
    assert out["ok"] is False
    assert said in out["error"], out["error"]
    assert not list(tmp_path.rglob("*.kicad_mod"))


def test_an_exchanged_body_is_said(make):
    out = make("qfn", {**QFN28, "body_x_mm": 5.0, "body_y_mm": 4.0})
    assert out["ok"]
    assert any("exchanged" in w for w in out["warnings"])


# --- calculate_land_pattern ---------------------------------------------------------

@needs_stock
@pytest.mark.parametrize("drawing,stock", [
    # JEDEC MS-012 AA, and KiCad's own inputs for the others
    ({"package": "soic", "lead_span_mm": [5.8, 6.2], "terminal_width_mm": [0.31, 0.51],
      "terminal_length_mm": [0.4, 1.27], "pincount": 8, "pitch_mm": 1.27,
      "body_mm": [3.9, 4.9]}, "Package_SO.pretty/SOIC-8_3.9x4.9mm_P1.27mm"),
    ({"package": "lqfp", "lead_span_mm": 9.0, "terminal_width_mm": [0.17, 0.27],
      "terminal_length_mm": [0.45, 0.75], "pincount": 48, "pitch_mm": 0.5, "body_mm": 7.0},
     "Package_QFP.pretty/LQFP-48_7x7mm_P0.5mm"),
    ({"package": "qfn", "lead_span_mm": [3.9, 4.1], "lead_span_y_mm": [4.9, 5.1],
      "terminal_width_mm": [0.18, 0.3], "terminal_length_mm": [0.3, 0.5], "pincount": 28,
      "pins_x": 6, "pitch_mm": 0.5, "ep_mm": [2.65, 3.65]},
     "Package_DFN_QFN.pretty/QFN-28-1EP_4x5mm_P0.5mm_EP2.65x3.65mm"),
], ids=["soic8", "lqfp48", "qfn28_4x5"])
def test_a_drawing_gives_the_stock_land_and_feeds_the_generator(make, drawing, stock):
    out = _tool("calculate_land_pattern", **drawing)
    assert out["ok"], out
    made = make(out["package"], out["dimensions"])
    assert made["ok"], made
    # the pads it told are the pads that are written
    written = sorted([p.number, *p.position_mm, *p.size_mm]
                     for p in parse_kicad_mod(made["path"]).pads if p.number)
    assert sorted(out["pads"]) == [[n, *(pytest.approx(v, abs=1e-3) for v in rest)]
                                   for n, *rest in written]
    want = _copper(STOCK / f"{stock}.kicad_mod")
    for g, w in zip(_copper(made["path"]), want, strict=True):
        assert g[0] == w[0]
        assert g[1:5] == pytest.approx(w[1:5], abs=0.051), g[0]       # one rounding step


def test_the_fillets_are_reported_per_axis():
    out = _tool("calculate_land_pattern", package="soic", lead_span_mm=[5.8, 6.2],
                terminal_width_mm=[0.31, 0.51], terminal_length_mm=[0.4, 1.27], pincount=8,
                pitch_mm=1.27, body_mm=[3.9, 4.9])
    x = out["fillets"]["x"]
    assert x["goals_mm"] == {"toe": 0.35, "heel": 0.35, "side": 0.03}
    assert x["achieved_mm"]["toe"] == pytest.approx(0.35, abs=0.03)
    # the largest part leaves the smaller toe: (Z - Lmax) / 2 to (Z - Lmin) / 2
    z = x["z_max_mm"]
    assert x["range_mm"]["toe"] == pytest.approx([(z - 6.2) / 2, (z - 5.8) / 2])
    larger = _tool("calculate_land_pattern", package="soic", lead_span_mm=[5.8, 6.2],
                   terminal_width_mm=[0.31, 0.51], terminal_length_mm=[0.4, 1.27], pincount=8,
                   pitch_mm=1.27, body_mm=[3.9, 4.9], density="A")
    assert larger["dimensions"]["pad_length_mm"] > out["dimensions"]["pad_length_mm"]


SOT = {"package": "sot23", "lead_span_mm": [2.1, 2.64], "terminal_width_mm": [0.3, 0.5],
       "terminal_length_mm": [0.4, 0.6], "pitch_mm": 0.95, "body_mm": [1.3, 2.9]}


def test_a_sot23_takes_the_lead_pitch(make):
    out = _tool("calculate_land_pattern", **SOT)
    assert out["dimensions"]["pin12_span_mm"] == 1.9
    assert make("sot23", out["dimensions"])["ok"]
    wrong = _tool("calculate_land_pattern", **{**SOT, "pitch_mm": 1.9})
    assert wrong["ok"] is False
    assert "0.95" in wrong["error"]


@pytest.mark.parametrize("change,said", [
    ({"package": "do214"}, "no fillet goals"),
    ({"package": "to252"}, "no fillet goals"),
    ({"terminal_length_mm": None}, "terminal_length"),
    ({"lead_span_mm": [2.64, 2.1]}, "lead_span_mm"),
    ({"lead_span_mm": [-1, 2]}, "lead_span_mm"),
    ({"body_mm": None}, "body_mm is needed"),
    ({"pitch_mm": None}, "pitch_mm is needed"),
    ({"ep_mm": 1.0}, "a sot23 has none"),
    ({"pincount": 6}, "three-pin"),
    ({"package": "lqfp", "lead_form": "j_lead", "pincount": 20}, "PLCC"),
    ({"package": "soic", "pincount": 7}, "even"),
])
def test_a_drawing_that_gives_no_land_says_why(change, said):
    out = _tool("calculate_land_pattern", **{**SOT, **change})
    assert out["ok"] is False
    assert said in out["error"], out["error"]


def test_lands_that_touch_are_no_land():
    """0.4 mm pitch with a lead as wide as the gap."""
    out = _tool("calculate_land_pattern", package="soic", lead_span_mm=[6.2, 6.6],
                terminal_width_mm=[0.38, 0.4], terminal_length_mm=[0.45, 0.75], pincount=16,
                pitch_mm=0.4, body_mm=[4.4, 5.0])
    assert out["ok"] is False
    assert "cannot work" in out["error"]
