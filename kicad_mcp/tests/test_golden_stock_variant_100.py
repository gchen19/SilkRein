"""#100 — a stock-library variant golden absorbs a KiCad library redraw, nothing else.

``tl431_shunt_ref`` embeds the stock ``Reference_Voltage:TL431DBZ``, which KiCad
10.0.9 redrew (pins 2.54 -> 1.27 mm plus a line); the field placer then sets U1's
Reference and Value differently. The variant records that sheet. These tests
hold the rule that lets a variant pass: it may differ from the main golden in
``lib_symbols`` and in the instances of the redrawn symbols, and nowhere else.
"""
from __future__ import annotations

import re

from kicad_mcp.authoring.sch_gd.verification import golden as gh

_MAIN = gh.GOLDEN_DIR / "tl431_shunt_ref.canon.sch"
_VARIANT = gh.STOCK_VARIANT_DIR / "tl431_shunt_ref.kicad-10.0.9.canon.sch"


def test_the_committed_variant_differs_only_by_the_redrawn_symbol():
    main, variant = _MAIN.read_text(), _VARIANT.read_text()
    assert main != variant
    assert gh.differs_only_by_stock(main, variant)


def test_a_moved_wire_is_not_a_library_redraw():
    main, variant = _MAIN.read_text(), _VARIANT.read_text()
    m = re.search(r"\(wire\s*\(pts\s*\(xy ([\d.]+) ", variant)
    assert m, "no wire in the variant"
    moved = variant[:m.start(1)] + f"{float(m.group(1)) + 1.27:.4f}" + variant[m.end(1):]
    assert not gh.differs_only_by_stock(main, moved)


def test_an_unchanged_symbols_field_may_not_move():
    main, variant = _MAIN.read_text(), _VARIANT.read_text()
    # a part whose lib symbol is the same in both: its fields are ours, not KiCad's
    m = re.search(r'\(lib_id "(?!Reference_Voltage:TL431DBZ)[^"]+"\)', variant)
    assert m, "no other part in the variant"
    at = re.compile(r'\(property "Reference" "[^"]*"\s*\(at ([\d.]+) ')
    n = at.search(variant, m.end())
    assert n
    moved = variant[:n.start(1)] + f"{float(n.group(1)) + 0.254:.4f}" + variant[n.end(1):]
    assert not gh.differs_only_by_stock(main, moved)


def test_a_variant_is_used_only_when_it_matches(tmp_path, monkeypatch):
    main, variant = _MAIN.read_text(), _VARIANT.read_text()
    assert gh._stock_variant_match("tl431_shunt_ref", variant, main) == _VARIANT.name
    assert gh._stock_variant_match("tl431_shunt_ref", variant + " ", main) is None
    monkeypatch.setattr(gh, "STOCK_VARIANT_DIR", tmp_path)
    assert gh._stock_variant_match("tl431_shunt_ref", variant, main) is None
