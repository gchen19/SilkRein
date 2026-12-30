"""#712: the ``validate_footprint`` tool checks an existing ``.kicad_mod`` file. The rules
themselves are tested in ``test_footprint_validator.py`` and ``test_footprint_compliance.py``;
here it is the tool, called through the server."""
from __future__ import annotations

import asyncio
import json

import pytest

from ._stock_extraction import STOCK

COURTYARD = '(fp_rect (start -2 -1) (end 2 1) (stroke (width 0.05)) (layer "F.CrtYd"))'
SILK_ON_PAD_1 = ('(fp_line (start -1.3 -0.3) (end -0.7 0.3) (stroke (width 0.12)) '
                 '(layer "F.SilkS"))')


def _pad(number: str, x: float, more: str = "") -> str:
    return (f'(pad "{number}" smd rect (at {x} 0) (size 0.6 0.6) '
            f'(layers "F.Cu" "F.Paste" "F.Mask"){more})')


def _call(path, **args) -> dict:
    from silkrein.server import server
    out = asyncio.run(server.mcp._tool_manager.call_tool(
        "validate_footprint", {"kicad_mod_path": str(path), **args}))
    json.dumps(out)
    return out


@pytest.fixture
def mod(tmp_path):
    def write(*items: str):
        path = tmp_path / "PART.kicad_mod"
        path.write_text("\n".join(
            ['(footprint "PART"', '(version 20241229)', '(layer "F.Cu")', *items, ')', '']))
        return path
    return write


def _found(out: dict) -> list[tuple[str, str]]:
    return [(i["severity"], i["kind"]) for i in out["issues"]]


def test_a_good_footprint_passes_and_is_not_changed(mod):
    path = mod(_pad("1", -1), _pad("2", 1), COURTYARD)
    before = path.read_bytes()
    out = _call(path, expected_pad_count=2, include_graphics_checks=True,
                include_mask_paste_checks=True)
    assessment = out.pop("assessment")
    assert out == {"ok": True, "path": str(path), "pad_count": 2, "issues": [],
                   "parse_error": None}
    assert (assessment["verdict"], assessment["judged"], assessment["unit"]) == ("clean", 2, "pads")
    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_pads_that_touch_are_an_error_that_names_both(mod):
    out = _call(mod(_pad("1", 0), _pad("2", 0.4)))
    assert out["ok"] is False
    assert out["parse_error"] is None
    assert _found(out) == [("error", "pad_overlap")]
    assert {out["issues"][0]["pad_a"], out["issues"][0]["pad_b"]} == {"1", "2"}


def test_a_wrong_pad_count_is_a_warning(mod):
    path = mod(_pad("1", -1), _pad("2", 1))
    out = _call(path, expected_pad_count=8)
    assert out["ok"] is True
    assert _found(out) == [("warning", "pad_count_mismatch")]
    assert "expected 8" in out["issues"][0]["description"]


def test_the_graphics_checks_run_when_asked(mod):
    path = mod(_pad("1", -1), _pad("2", 1), SILK_ON_PAD_1)
    assert _call(path)["issues"] == []
    out = _call(path, include_graphics_checks=True)
    assert out["ok"] is True
    assert set(_found(out)) == {("warning", "courtyard_missing"), ("warning", "silk_over_pad")}


def test_the_mask_and_paste_checks_run_when_asked(mod):
    path = mod(_pad("1", -1, " (solder_paste_margin 0.05)"), _pad("2", 1))
    assert _call(path)["issues"] == []
    out = _call(path, include_mask_paste_checks=True)
    assert _found(out) == [("warning", "paste_expansion_positive")]


def test_a_missing_file_is_a_report_not_an_exception(tmp_path):
    out = _call(tmp_path / "none.kicad_mod")
    assert out["ok"] is False
    assert out["parse_error"]
    assert out["pad_count"] == 0
    assert _found(out) == [("error", "unparseable")]


@pytest.mark.parametrize("text", ["this is not a footprint", '(footprint "CUT" (pad "1" smd'])
def test_a_file_that_does_not_parse(tmp_path, text):
    """The server's file check (#844) refuses it by argument name before the tool runs; the
    tool body alone, as a library caller has it, answers with ``parse_error``."""
    from silkrein.server.tools.package_lands import validate_footprint
    path = tmp_path / "BAD.kicad_mod"
    path.write_text(text)
    refused = _call(path)
    assert refused["ok"] is False
    assert refused["argument"] == "kicad_mod_path"
    assert refused["error_type"] == "input"
    report = validate_footprint(str(path))
    assert report["ok"] is False
    assert report["parse_error"]
    assert _found(report) == [("error", "unparseable")]


@pytest.mark.skipif(not (STOCK / "Package_SO.pretty").is_dir(),
                    reason="KiCad's stock libraries are not installed")
def test_a_stock_footprint_passes():
    out = _call(STOCK / "Package_SO.pretty" / "SOIC-8_3.9x4.9mm_P1.27mm.kicad_mod",
                expected_pad_count=8, include_graphics_checks=True,
                include_mask_paste_checks=True)
    assert (out["ok"], out["pad_count"], out["issues"]) == (True, 8, [])
