"""SR-3060 — ``generate_connector``'s description agrees with what the tool does.

It listed USB-C and FFC/FPC under "Out of scope" while ``_FAMILY_DISPATCH``
built both. Read as a client reads it: the registered tool's description.
"""
from __future__ import annotations

import asyncio
import inspect
import re

import pytest

from kicad_mcp import server
from kicad_mcp.connectors import supported_families
from kicad_mcp.connectors.build import _FAMILY_DISPATCH
from kicad_mcp.connectors.generators import _FFC_PITCH_DEFAULTS


def _description() -> str:
    tools = asyncio.run(server.mcp.list_tools())
    return next(t.description for t in tools if t.name == "generate_connector")


def _sections() -> tuple[str, str]:
    """``(supported + kwargs, out of scope)``."""
    before, _, rest = _description().partition("Out of scope")
    assert rest, "the description no longer has an 'Out of scope' paragraph"
    return before, rest.split("\n\n", 1)[0]


def _squash(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _bullet(head: str) -> str:
    """One kwarg's or family's bullet, on one line."""
    text = " ".join(_sections()[0].split())
    return next(b for b in text.split(" - ") if b.startswith(f"``{head}``"))


@pytest.mark.parametrize("family", supported_families())
def test_supported_family_is_named_and_not_called_out_of_scope(family):
    supported, out_of_scope = _sections()
    assert f"``{family}``" in supported
    stem = re.sub(r"_\d+P$", "", family)  # USB_C_16P -> "USB-C" in prose
    assert _squash(stem) not in _squash(out_of_scope)


def _call(tmp_path, family: str, pincount: int, **kw) -> dict:
    return asyncio.run(server.mcp._tool_manager.call_tool(
        "generate_connector",
        {"family": family, "pincount": pincount, "out_dir": str(tmp_path), **kw}))


@pytest.mark.parametrize(("family", "pins"), [("USB_C_16P", 16), ("USB_C_24P", 24)])
def test_usb_c_pincount_is_stated_and_enforced(family, pins, tmp_path):
    stated = re.search(rf"``{family}`` \([^)]*?\b(\d+)\)", _bullet("USB_C_16P"))
    assert stated, _bullet("USB_C_16P")
    assert int(stated.group(1)) == pins
    assert _call(tmp_path, family, pins)["ok"]
    assert not _call(tmp_path, family, 40 - pins)["ok"]


@pytest.mark.parametrize("family", ["FFC", "FPC"])
def test_ribbon_pitches_are_stated_and_enforced(family, tmp_path):
    stated = {float(x) for x in re.findall(r"\d+\.\d+", _bullet("FFC"))}
    assert stated == set(_FFC_PITCH_DEFAULTS)
    assert "required" in _bullet("FFC")
    for pitch in sorted(stated):
        assert _call(tmp_path, family, 6, pitch_mm=pitch)["ok"]
    assert not _call(tmp_path, family, 6)["ok"]
    assert not _call(tmp_path, family, 6, pitch_mm=0.3)["ok"]


def _families_taking(kwarg: str) -> set[str]:
    return {f for f, (fn, _kw) in _FAMILY_DISPATCH.items()
            if kwarg in inspect.signature(fn).parameters}


def test_optional_kwargs_name_the_families_that_take_them(tmp_path):
    everything = set(supported_families())
    assert "pin headers only" in _bullet("rows")
    assert _families_taking("rows") == {"PIN_HEADER", "PIN_HEADER_SMT"}
    assert "JST / FFC / FPC" in _bullet("include_mount_tabs")
    assert _families_taking("include_mount_tabs") == {
        f for f in everything if f.startswith("JST_")} | {"FFC", "FPC"}
    assert "all but USB-C" in _bullet("pitch_mm")
    assert _families_taking("pitch_mm") == everything - {"USB_C_16P", "USB_C_24P"}
    assert _families_taking("polarized") == everything
    # "one its family does not take is refused"
    assert not _call(tmp_path, "SCREW_TERMINAL", 3, rows=1)["ok"]


def test_two_row_pincount_is_per_row(tmp_path):
    assert "PER ROW" in _bullet("rows")
    out = _call(tmp_path, "PIN_HEADER", 3, rows=2)
    assert out["ok"], out
    with open(out["kicad_sym_path"], encoding="utf-8") as fh:
        assert fh.read().count("(pin ") == 6
