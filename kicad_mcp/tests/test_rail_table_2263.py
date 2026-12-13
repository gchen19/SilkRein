"""SR-2263 — ``power_symbol_for`` can answer for every rail KiCad 10's stock ``power``
library draws, not just ten names — behind ``STOCK_RAIL_GLYPHS``, which ships OFF.

``glue`` draws a net as power glyphs only when ``power_symbol_for`` answers; with the
ten-name table ``+3V0`` (76 pins on the three solar sheets), ``VBUS`` (27 pins, seven
fixtures), ``+VDC``, ``+BATT`` and ``VDDA`` ship as a plain label on every pin — six
of solar_charger_full's LETHALs and 25 of its HARDs are ``+3V0`` labels written across
the neighbouring cap or over the other pin's label. ON, the glyphs that replace them
collide with the neighbouring glyph on the same solar sheets (the knob's docstring has
the corpus numbers), which the lane's gate refuses.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch import power_symbols
from kicad_mcp.authoring.sch.net_roles import is_ground_net, is_power_net
from kicad_mcp.authoring.sch.power_symbols import (
    POWER_SYMBOLS,
    STOCK_POWER_NAMES,
    power_symbol_for,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

# The census names: (net, pins on the 104 hand-reference specs).
_CORPUS = {"+3V0": 76, "VBUS": 27, "+VDC": 12, "+BATT": 12, "VDDA": 8}


@pytest.fixture
def stock_on(monkeypatch):
    monkeypatch.setattr(power_symbols, "STOCK_RAIL_GLYPHS", True)


def test_the_knob_ships_off():
    """The corpus gate (no LETHAL/HARD rise on any sheet) failed ON: solar_charger_full
    LETHAL 20 → 32. Until the glyph placer sees the neighbouring glyph, the census
    rails stay labels and today's goldens stay byte-identical."""
    assert power_symbols.STOCK_RAIL_GLYPHS is False
    for net in _CORPUS:
        assert power_symbol_for(net) is None, net


@pytest.mark.usefixtures("stock_on")
@pytest.mark.parametrize("net", sorted(_CORPUS))
def test_the_corpus_rails_get_their_stock_glyph(net):
    assert power_symbol_for(net) == f"power:{net}"


@pytest.mark.parametrize("net", ["+VSYS", "+3V0_Display", "AVDD", "VBAT", "VSYS", "VIN",
                                 "VOUT", "PVIN1", "SW", "BST"])
@pytest.mark.usefixtures("stock_on")
def test_a_rail_with_no_stock_glyph_is_still_a_label(net):
    assert power_symbol_for(net) is None


@pytest.mark.parametrize("net", ["PWR_FLAG", "AC", "LINE", "NEUT", "HT", "PRI_HI", "VAC",
                                 "VD", "Vdrive", "Earth_Clean", "Earth_Protective"])
@pytest.mark.usefixtures("stock_on")
def test_stock_names_the_rail_vocabulary_declines_stay_out(net):
    """A stock symbol is not enough: the shared vocabulary must also call the name a
    supply or a return, or a guard migrated between the two tables would lose nets."""
    assert net not in STOCK_POWER_NAMES
    assert power_symbol_for(net) is None


@pytest.mark.usefixtures("stock_on")
def test_the_aliases_still_win():
    """``+3.3V`` has a stock symbol of its own now; the alias keeps today's fixtures
    byte-identical."""
    assert power_symbol_for("+3.3V") == "power:+3V3"
    for net, lib in POWER_SYMBOLS.items():
        assert power_symbol_for(net) == lib


@pytest.mark.usefixtures("stock_on")
def test_lookup_is_case_insensitive_like_the_aliases():
    assert power_symbol_for("vbus") == "power:VBUS"
    assert power_symbol_for(" +3v0 ") == "power:+3V0"


def test_every_stock_name_is_a_rail_the_vocabulary_knows():
    assert len(STOCK_POWER_NAMES) == 88
    for net in STOCK_POWER_NAMES:
        assert is_power_net(net) or is_ground_net(net), net


def test_every_stock_name_loads_from_the_library():
    """The emitter inlines the ``lib_symbols`` block from the stock library: a name
    this table answers for must be one the catalog can fetch."""
    cat = SymbolCatalog()
    for net in sorted(STOCK_POWER_NAMES):
        block = cat.block(f"power:{net}")
        assert block and f'(symbol "power:{net}"' in block, net
