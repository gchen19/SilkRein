"""SR-2310 — a power symbol's net name must not sit on its own arrowhead.

SR-2230 moved the Value text onto the glyph's extent, ``POWER_VALUE_OFFSET_MM`` past
the anchor. It shipped at 3.0 mm; KiCad draws the text CENTRED on that point and
turns it with the glyph, and the stock rail arrow ends at 2.54 mm, so the 1.27 mm
text spanned 2.37-3.64 mm and the arrowhead ran through it at every rotation.
Blind judges preferred the round-6 drawing 13-5 on the 29 sheets it changed.

The oracle is KiCad's own power library: the glyph's drawn extent and the Value
position the library itself ships.
"""
from __future__ import annotations

import re

import pytest

from kicad_mcp.authoring.sch.label_geometry import (
    POWER_VALUE_OFFSET_MM,
    bboxes_for_power_symbol_rotations,
)
from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
from kicad_mcp.authoring.symbol_lib import (
    SymbolNotFound,
    extract_symbol_block,
    parse_body_bbox,
)

_TEXT_H = 1.27
_MIN_GAP_MM = 0.3
_RAILS = ("+5V", "+3V3", "VCC", "VDD", "+12V", "+1V8")
_LIB_VALUE_AT = re.compile(r'\(property "Value" "[^"]*"\s*\(at ([-\d.]+) ([-\d.]+)')


def _stock(net: str) -> str:
    lib = power_symbol_for(net)
    assert lib, net
    try:
        return extract_symbol_block(lib)
    except SymbolNotFound:
        pytest.skip(f"KiCad stock power library not installed ({lib})")


@pytest.mark.parametrize("net", _RAILS)
def test_value_text_clears_the_drawn_arrow(net):
    tip = parse_body_bbox(_stock(net))[3]
    gap = POWER_VALUE_OFFSET_MM - _TEXT_H / 2 - tip
    assert gap >= _MIN_GAP_MM, (net, tip, gap)


@pytest.mark.parametrize("net", _RAILS)
def test_value_offset_is_where_kicad_puts_it(net):
    m = _LIB_VALUE_AT.search(_stock(net))
    assert m, net
    assert float(m.group(2)) == pytest.approx(POWER_VALUE_OFFSET_MM)


@pytest.mark.parametrize("rot", (0, 90, 180, 270))
def test_text_stays_inside_the_modelled_box(rot):
    """The placers reserve ``along`` = body 4.0 + text 1.27; the far edge of the
    text must still be inside it, or the move trades one overlap for another."""
    bb = bboxes_for_power_symbol_rotations("+5V", (0.0, 0.0), lib_id="power:+5V")[rot]
    along = max(abs(c) for c in bb)
    far_edge = POWER_VALUE_OFFSET_MM + _TEXT_H / 2
    assert far_edge <= along + 1e-9, (rot, far_edge, along)
