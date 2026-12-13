"""SR-1227 — the parametric passive families above 1206 match the stock KiCad lands.

The table in ``footprint_catalog._PASSIVE_FAMILIES`` is what every ``"1210"``-style
spec footprint becomes on the board, so a typo there ships as copper. Each new
family is checked against the KiCad footprint it was transcribed from (pad size and
pad-centre pitch within 0.01 mm); the check skips when the stock libraries are not
installed rather than asserting on a guess."""
from __future__ import annotations

import re

import pytest

from kicad_mcp.authoring.pcb.footprint_catalog import _PASSIVE_FAMILIES, FOOTPRINT_CATALOG
from kicad_mcp.footprints.kicad_builtin import _footprint_roots, _symbol_roots

STOCK = {
    "1210": ("Capacitor_SMD", "C_1210_3225Metric"),
    "1812": ("Capacitor_SMD", "C_1812_4532Metric"),
    "2220": ("Capacitor_SMD", "C_2220_5750Metric"),
    "2512": ("Resistor_SMD", "R_2512_6332Metric"),
}


def _stock_pad1(lib: str, name: str):
    roots = _footprint_roots(_symbol_roots())
    for r in roots:
        f = r / f"{lib}.pretty" / f"{name}.kicad_mod"
        if f.exists():
            txt = f.read_text()
            m = re.search(r'\(pad "1"[^\n]*\n\s*\(at ([-\d.]+) ([-\d.]+)[^\n]*\n'
                          r'\s*\(size ([\d.]+) ([\d.]+)\)', txt)
            assert m, f"{f}: pad 1 not parsed"
            return abs(float(m.group(1))) * 2, float(m.group(3)), float(m.group(4))
    pytest.skip("stock KiCad footprint libraries not installed")


@pytest.mark.parametrize("family", sorted(STOCK))
def test_large_passive_family_matches_stock_land(family):
    pw, ph, pitch = _PASSIVE_FAMILIES[family]
    s_pitch, s_w, s_h = _stock_pad1(*STOCK[family])
    assert abs(pitch - s_pitch) < 0.01, (family, pitch, s_pitch)
    assert abs(pw - s_w) < 0.01 and abs(ph - s_h) < 0.01, (family, (pw, ph), (s_w, s_h))


@pytest.mark.parametrize("family", sorted(STOCK))
def test_large_passive_family_is_a_catalog_key(family):
    e = FOOTPRINT_CATALOG[family]
    assert [p[0] for p in e["pads"]] == ["1", "2"] and e["attr"] == "smd"
