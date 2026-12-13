"""SR-2216 — a SR-2179 relocated PWR_FLAG may only move to wiring that is
electrically its glyph's node, not to another drawn island of the same spec net.

On the SR-319 fixture +3V3 is drawn as U1 VOUT's wiring plus a separate glyph
island; the flag moved onto the VOUT island, which left the glyph undriven
(``power_pin_not_driven``) and shorted two power_out pins (``pin_to_pin``).
End to end: ``test_pwr_flag_completeness_319.py::test_repro_erc_clean_and_flags_placed``.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

from kicad_mcp.authoring.sch_gd.serialize_emit import _SerializePass


def _pass(segs, glyphs=()):
    return NS(_net_segments=lambda net: list(segs),
              geometry=NS(power_symbols=list(glyphs)))


def _pts(segs, ps, sym, glyphs=()):
    return set(_SerializePass._node_points(_pass(segs, [ps, *glyphs]), ps, sym))


_GLYPH = NS(net="+3V3", lib="power:+3V3", at=(10.0, 10.0), sym_at=None)
_ISLAND = [((10.0, 10.0), (10.0, 20.0)), ((10.0, 20.0), (15.0, 20.0))]
_VOUT = [((40.0, 10.0), (50.0, 10.0))]


def test_a_second_island_of_the_net_is_not_offered():
    assert _pts(_ISLAND + _VOUT, _GLYPH, (10.0, 10.0)) == {
        (10.0, 10.0), (10.0, 20.0), (15.0, 20.0)}


def test_a_tee_onto_a_span_joins_the_node():
    tee = [((12.0, 20.0), (12.0, 30.0))]        # starts mid-span of the island
    assert (12.0, 30.0) in _pts(_ISLAND + tee + _VOUT, _GLYPH, (10.0, 10.0))


def test_an_island_carrying_another_rail_glyph_of_the_net_is_the_same_node():
    other = NS(net="+3V3", lib="power:+3V3", at=(40.0, 10.0), sym_at=None)
    assert (50.0, 10.0) in _pts(_ISLAND + _VOUT, _GLYPH, (10.0, 10.0), [other])


def test_a_pwr_flag_rendered_glyph_does_not_join_islands():
    flagged = NS(net="+3V3", lib="power:PWR_FLAG", at=(40.0, 10.0), sym_at=None)
    assert (50.0, 10.0) not in _pts(_ISLAND + _VOUT, _GLYPH, (10.0, 10.0), [flagged])
