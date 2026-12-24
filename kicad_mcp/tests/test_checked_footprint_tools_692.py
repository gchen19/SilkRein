"""#692: the ``generate_footprint_*`` tools draw a DFN with two rows, refuse a land
that cannot work, and say when the body does not lie between the pads."""
from __future__ import annotations

import asyncio
import math
import shutil

import pytest
from silkrein.parts.footprints import qfn, run_drc, save_current_format, soic
from silkrein.parts.footprints.parse import parse_kicad_mod

from ._stock_extraction import STOCK

needs_stock = pytest.mark.skipif(not (STOCK / "Package_SO.pretty").is_dir(),
                                 reason="KiCad's stock footprints are not installed")
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not installed")

TWOPAD = {"body_length_mm": 1.6, "body_width_mm": 0.8, "pad_length_mm": 0.8,
          "pad_width_mm": 0.95, "pad_pitch_mm": 1.55}
SOIC8 = {"pincount": 8, "pitch_mm": 1.27, "pad_length_mm": 1.95, "pad_width_mm": 0.6,
         "pad_span_mm": 4.95, "body_length_mm": 3.9, "body_width_mm": 4.9}
QFN16 = {"pincount": 16, "pitch_mm": 0.5, "pad_length_mm": 0.8, "pad_width_mm": 0.3,
         "pad_span_mm": 2.9, "body_size_mm": 3.0, "ep_size_mm": 1.7}
DFN8 = {"pincount": 8, "pitch_mm": 0.5, "pad_length_mm": 0.825, "pad_width_mm": 0.25,
        "pad_span_mm": 2.925, "body_size_mm": 3.0, "body_size_y_mm": 2.0,
        "ep_size_mm": 1.7, "ep_size_y_mm": 1.6, "sides": 2}
BGA16 = {"rows": 4, "cols": 4, "pitch_mm": 0.8, "ball_diameter_mm": 0.4}
DIP8 = {"pincount": 8, "pitch_mm": 2.54, "row_spacing_mm": 7.62, "pad_diameter_mm": 1.6,
        "drill_diameter_mm": 0.8, "body_length_mm": 10.16, "body_width_mm": 6.35}
GOOD = {"twopad": TWOPAD, "soic": SOIC8, "qfn": QFN16, "bga": BGA16, "dip": DIP8}


@pytest.fixture
def call(tmp_path):
    """Call a tool through the MCP server, as a client does."""
    from kicad_mcp import server

    def run(tool: str, base: dict, name: str = "part", **over) -> dict:
        args = {"name": name, "out_dir": str(tmp_path / "gl.pretty"), **base, **over}
        return asyncio.run(server.mcp._tool_manager.call_tool(f"generate_footprint_{tool}", args))
    return run


def _copper(path) -> list[tuple]:
    return sorted((p.number, p.position_mm, p.size_mm) for p in parse_kicad_mod(path).pads
                  if p.number)


# --- two sides or four --------------------------------------------------------

@needs_stock
@pytest.mark.parametrize("tool,args,stock", [
    ("qfn", DFN8, "Package_DFN_QFN.pretty/DFN-8-1EP_3x2mm_P0.5mm_EP1.7x1.6mm"),
    ("qfn", {"pincount": 8, "pitch_mm": 0.5, "pad_length_mm": 0.85, "pad_width_mm": 0.3,
             "pad_span_mm": 1.9, "body_size_mm": 2.0, "sides": 2},
     "Package_DFN_QFN.pretty/DFN-8_2x2mm_P0.5mm"),
    ("soic", SOIC8, "Package_SO.pretty/SOIC-8_3.9x4.9mm_P1.27mm"),
], ids=["dfn8_ep", "dfn8", "soic8"])
def test_the_copper_is_the_stock_part(call, tool, args, stock):
    """Every numbered pad of KiCad's own part: number, place and size."""
    out = call(tool, args)
    assert (out["ok"], out["warnings"]) == (True, [])
    want = _copper(STOCK / f"{stock}.kicad_mod")
    got = _copper(out["path"])
    assert [n for n, *_ in got] == [n for n, *_ in want]
    for (_, at, size), (_, at0, size0) in zip(got, want, strict=True):
        assert at == pytest.approx(at0, abs=1e-4)
        assert size == pytest.approx(size0, abs=1e-4)


@pytest.mark.parametrize("name,description,sides", [
    ("DFN-8", "", 2), ("Acme_WSON8", "", 2), ("U7", "8-Lead DFN 3x3", 2), ("QFN-12", "", 4),
    ("QFN-12", "drop-in for a DFN-12", 4)])
def test_the_package_name_decides_when_sides_is_left_out(call, name, description, sides):
    out = call("qfn", QFN16, name, pincount=12, ep_size_mm=None, pad_span_mm=3.0,
               description=description,
               **({"body_size_y_mm": 4.0} if sides == 2 else {}))
    assert (out["ok"], out["sides"], out["warnings"]) == (True, sides, [])
    xs = {round(p.position_mm[0], 3) for p in parse_kicad_mod(out["path"]).pads if p.number}
    assert (len(xs) == 2) == (sides == 2)


def test_a_small_qfn_is_asked_about(call):
    """KiCad's stock QFN-8-1EP_6x5mm has two rows, so the name alone is no proof."""
    out = call("qfn", QFN16, "QFN-8", pincount=8)
    assert out["sides"] == 4
    assert "pass sides=2" in out["warnings"][0]
    assert call("qfn", QFN16, "QFN-8", pincount=8, sides=4)["warnings"] == []


def test_an_unnamed_eight_pad_package_is_not_silently_a_quad(call):
    out = call("qfn", QFN16, "U7", pincount=8)
    assert out["sides"] == 4
    assert "sides=2" in out["warnings"][0]


def test_sides_wins_over_the_name_and_says_so(call):
    assert "DFN / SON" in call("qfn", QFN16, "DFN-16", sides=4)["warnings"][0]
    out = call("qfn", QFN16, "QFN-16", sides=2, body_size_y_mm=4.5)
    assert out["sides"] == 2
    assert "calls the package a QFN" in out["warnings"][0]


@pytest.mark.parametrize("over,says", [
    ({"pincount": 10}, "sides=2"), ({"pincount": 0}, "split"), ({"pincount": -4}, "split"),
    ({"pincount": 7, "sides": 2}, "split"), ({"sides": 3}, "sides must be"),
    ({"name": "QFN_or_DFN"}, "pass sides"), ({"body_size_y_mm": 4.0}, "square"),
    ({"ep_size_mm": None, "thermal_vias": True}, "ep_size_mm"),
])
def test_a_no_lead_package_that_cannot_be_drawn_is_refused(call, over, says):
    out = call("qfn", QFN16, **over)
    assert (out["ok"], out["path"], out["pad_count"]) == (False, None, 0)
    assert says in out["error"]


# --- lands that cannot work ---------------------------------------------------

@pytest.mark.parametrize("tool,key", [
    (tool, key) for tool, args in GOOD.items() for key in args
    if key not in ("pincount", "rows", "cols")])
@pytest.mark.parametrize("value", [0.0, -1.0, math.nan, math.inf])
def test_a_length_that_is_not_positive_is_refused(call, tmp_path, tool, key, value):
    out = call(tool, GOOD[tool], **{key: value})
    assert out["ok"] is False
    assert key in out["error"]
    assert not list(tmp_path.rglob("*.kicad_mod"))


@pytest.mark.parametrize("tool,over", [
    ("soic", {"pad_span_mm": 1.0}), ("qfn", {"pad_span_mm": 2.2, "ep_size_mm": 2.5}),
    ("qfn", {"ep_size_mm": 2.5}), ("dip", {"pitch_mm": 0.1}), ("twopad", {"pad_pitch_mm": 0.5}),
    ("soic", {"pad_width_mm": 1.27}),                # the pads only touch
    ("twopad", {"pad_pitch_mm": 0.8}),
])
def test_a_shorted_land_is_refused_and_not_written(call, tmp_path, tool, over):
    good = call(tool, GOOD[tool])
    before = (tmp_path / "gl.pretty" / "part.kicad_mod").read_bytes()
    assert good["ok"] is True
    out = call(tool, GOOD[tool], **over)
    assert (out["ok"], out["path"]) == (False, None)
    assert {i["kind"] for i in out["issues"]} <= {"pad_overlap", "pads_touch"}
    assert out["issue_count"] == len(out["issues"]) > 0
    # the sound footprint of that name is still there
    assert (tmp_path / "gl.pretty" / "part.kicad_mod").read_bytes() == before


@pytest.mark.parametrize("tool,over", [("soic", {"pincount": 7}), ("dip", {"pincount": 0}),
                                       ("bga", {"rows": 0}), ("bga", {"cols": -1})])
def test_a_bad_count_is_an_answer_not_an_exception(call, tool, over):
    assert call(tool, GOOD[tool], **over)["ok"] is False


@pytest.mark.parametrize("tool", GOOD)
def test_a_library_that_cannot_be_written_is_an_answer(call, tmp_path, tool):
    (tmp_path / "gl.pretty").write_text("a file")
    assert call(tool, GOOD[tool])["ok"] is False


# --- the body -----------------------------------------------------------------

@pytest.mark.parametrize("tool,over", [
    ("soic", {"body_length_mm": 4.9, "body_width_mm": 3.9}),       # length and width exchanged
    ("soic", {"pincount": 14, "body_length_mm": 8.65, "body_width_mm": 3.9}),
    ("qfn", {"body_size_mm": 2.0, "body_size_y_mm": 3.0, "name": "DFN", "sides": 2,
             "pincount": 8}),
    ("qfn", {"body_size_mm": 2.0}), ("qfn", {"body_size_mm": 5.0}),
    ("dip", {"body_length_mm": 6.35, "body_width_mm": 10.16}),
    ("twopad", {"body_length_mm": 0.5}), ("twopad", {"body_length_mm": 3.2}),
])
def test_a_body_off_its_pads_warns(call, tool, over):
    out = call(tool, GOOD[tool], **over)
    assert out["ok"] is True
    assert "does not sit between the rows" in "".join(out["warnings"])


@pytest.mark.parametrize("tool", GOOD)
def test_a_body_between_its_pads_does_not_warn(call, tool):
    assert call(tool, GOOD[tool], {"qfn": "QFN-16"}.get(tool, "part"))["warnings"] == []


def test_the_courtyard_holds_a_pulled_back_body(call):
    """The two-row courtyard used to look at the pads alone."""
    out = call("qfn", {"pincount": 6, "pitch_mm": 0.4, "pad_length_mm": 0.25,
                       "pad_width_mm": 0.2, "pad_span_mm": 0.85, "body_size_mm": 1.2, "sides": 2})
    assert out["warnings"] == []


def test_an_exposed_pad_outside_the_courtyard_warns(call):
    out = call("qfn", DFN8, ep_size_y_mm=3.0)
    assert "courtyard leaves out" in "".join(out["warnings"])


# --- thermal vias -------------------------------------------------------------

def test_vias_that_do_not_fit_reach_the_tool_s_caller(call):
    out = call("qfn", DFN8, "DFN-8", ep_size_mm=0.5, thermal_vias=True)
    assert out["ok"] is True
    assert "do not fit" in out["warnings"][0]
    fits = call("qfn", DFN8, "DFN-8", thermal_vias=True)
    assert fits["warnings"] == []
    assert any(p.drill_mm for p in parse_kicad_mod(fits["path"]).pads)


@pytest.mark.parametrize("make,body", [(soic, {"body_length_mm": 3.9, "body_width_mm": 4.9}),
                                       (qfn, {"body_size_mm": 4.9})])
def test_the_generators_keep_the_message(tmp_path, make, body):
    fp = make(name="x", pincount=8, pitch_mm=1.27, pad_length_mm=1.0, pad_width_mm=0.6,
              pad_span_mm=4.95, ep_size_mm=0.5, thermal_vias=True, **body)
    _path, warnings = save_current_format(fp, tmp_path)
    assert len([w for w in warnings if "do not fit" in w]) == 1


@needs_cli
@pytest.mark.parametrize("vias", [False, True])
def test_kicad_accepts_the_dfn(call, vias):
    drc = run_drc(call("qfn", DFN8, thermal_vias=vias)["path"])
    assert not drc.error
    assert drc.hard_violations() == []


def test_a_part_built_from_one_row_says_it_too(tmp_path):
    """``generate_part`` draws a continued row with the same generators."""
    from silkrein.parts.extraction.generate import build_footprint_from_extraction
    from silkrein.parts.extraction.models import (
        BodyDimensions,
        ExposedPad,
        FootprintExtraction,
    )
    from silkrein.parts.extraction.models import Pad as Land
    row = [Land(number=str(i + 1), position_mm=(-2.475, -1.905 + 1.27 * i), size_mm=(1.95, 0.6),
                shape="rect") for i in range(4)]
    e = FootprintExtraction(
        part_number="X", package_family="SOIC-8", pin_count=8, pitch_mm=1.27, pads=row,
        body_mm=BodyDimensions(length=4.9, width=3.9),
        exposed_pad=ExposedPad(size_mm=(0.6, 2.5), position_mm=(0, 0),
                               thermal_via_recommended=True))
    res = build_footprint_from_extraction(e, tmp_path / "x.kicad_mod", run_kicad_drc=False)
    assert res.ok, res.error
    assert res.copper_source == "parametric"
    assert len([w for w in res.warnings if "do not fit" in w]) == 1
