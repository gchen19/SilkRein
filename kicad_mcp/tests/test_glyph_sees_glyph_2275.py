"""SR-2275 — the power-glyph placer sees the glyphs already on the sheet by their ink.

``_place_power_keepout`` models a rot-0 glyph with the legacy ``_pwr_footprint``
(text fanned along the pin's outward). On a LATERAL pin that box is a strip beside
the anchor, but KiCad draws a rail arrow 5.3 mm UP from it (a GND triangle down),
so the placer called a spot "clear" that drew the arrow straight into the glyph
above it — solar_charger_full's ``inter_net_power_symbol_overlap`` LETHALs under
``STOCK_RAIL_GLYPHS`` (SR-2263). The placer now also checks each candidate's drawn
ink (the scorer's glyph ink box + name-text zone) against every glyph already
placed, inside the stub tier the legacy pick took, and repairs the order case
(a glyph placed before a later one that fell back to its bare pin).
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
from kicad_mcp.authoring.sch_gd.occupancy import Occupancy


def _ink_overlap(a: PowerSym, b: PowerSym) -> float:
    ra, _ = pgr._glyph_ink_rects(a.net, a.sym_at, int(a.rotation))
    rb, _ = pgr._glyph_ink_rects(b.net, b.sym_at, int(b.rotation))
    tot = 0.0
    for x in ra:
        for y in rb:
            w = min(x[2], y[2]) - max(x[0], y[0])
            h = min(x[3], y[3]) - max(x[1], y[1])
            if w > 0 and h > 0:
                tot += w * h
    return tot


@pytest.fixture
def ink_on(monkeypatch):
    def _set(flag: bool):
        monkeypatch.setattr(pgr, "GLYPH_INK_AVOID", flag)
    return _set


def _place(syms, occ=None):
    occ = occ if occ is not None else Occupancy()
    owner = {id(p): ("U1", str(i)) for i, p in enumerate(syms)}
    pgr._place_power_keepout(syms, occ, owner)
    return syms


def _gnd_above_rail():
    """A GND triangle already drawn at (100, 100), and a +3V3 pin 6 mm below it
    facing right: the legacy first-clear spot draws the arrow up into the
    triangle."""
    gnd = PowerSym(at=(100.0, 100.0), net="GND", outward=(1.0, 0.0),
                   sym_at=(100.0, 100.0), stub=[])
    rail = PowerSym(at=(100.0, 106.0), net="+3V3", outward=(1.0, 0.0))
    return gnd, rail



def test_legacy_pick_draws_the_rail_arrow_into_the_glyph_above(ink_on):
    ink_on(False)
    gnd, rail = _place(list(_gnd_above_rail()))
    assert _ink_overlap(gnd, rail) > 0.5          # the LETHAL the scorer reports


def test_the_placer_takes_an_ink_clear_lateral_on_the_same_tier(ink_on):
    ink_on(False)
    _, legacy = _place(list(_gnd_above_rail()))
    ink_on(True)
    gnd, rail = _place(list(_gnd_above_rail()))
    assert rail.sym_at != pytest.approx(legacy.sym_at)
    assert rail.sym_at[0] == pytest.approx(legacy.sym_at[0])   # same stub tier
    assert _ink_overlap(gnd, rail) <= pgr._INK_TOL_MM2


def _tier0_candidates(ps):
    ox, oy = ps.outward
    g = pgr._GRID_MM
    base = (ps.at[0] + ox * pgr._PWR_STUBS_MM[0], ps.at[1] + oy * pgr._PWR_STUBS_MM[0])
    return [(round((base[0] - oy * lat) / g) * g, round((base[1] + ox * lat) / g) * g)
            for lat in pgr._PWR_LATS_MM]


def test_never_a_longer_stub_for_ink(ink_on):
    """No ink-clear lateral on the legacy tier ⇒ the legacy pick stands (a longer
    stub would take the room the next pin's glyph needs — SR-2015's J3)."""
    ink_on(False)
    _, legacy = _place(list(_gnd_above_rail()))

    def walled():
        gnd, rail = _gnd_above_rail()
        occ = Occupancy()
        for x, y in _tier0_candidates(rail):           # every other tier-0 lateral
            if (x, y) != pytest.approx(legacy.sym_at):
                occ.add((x + 2.4, y - 0.1, x + 2.6, y + 0.1), kind="title")
        _place([gnd, rail], occ)
        return rail

    assert walled().sym_at == pytest.approx(legacy.sym_at)
    ink_on(True)
    assert walled().sym_at == pytest.approx(legacy.sym_at)


def test_an_earlier_glyph_is_repaired_off_a_later_fallback(ink_on):
    """The rail is placed first; the GND after it has no clear spot (a title over
    its fan, the rail's own footprint below) and falls back to its bare pin, under
    the rail's arrow. The repair sweep moves the rail, not the fallback."""
    def run():
        rail = PowerSym(at=(100.0, 106.0), net="+3V3", outward=(1.0, 0.0))
        gnd = PowerSym(at=(100.0, 100.0), net="GND", outward=(1.0, 0.0))
        occ = Occupancy()
        occ.add((101.5, 90.0, 120.0, 103.3), kind="title")
        _place([rail, gnd], occ)
        return rail, gnd

    ink_on(False)
    legacy, gnd = run()
    assert gnd.sym_at == gnd.at and not gnd.stub        # the fallback
    assert _ink_overlap(gnd, legacy) > 0.5

    ink_on(True)
    rail, gnd = run()
    assert gnd.sym_at == gnd.at and not gnd.stub
    assert rail.sym_at[0] == pytest.approx(legacy.sym_at[0])
    assert _ink_overlap(gnd, rail) <= pgr._INK_TOL_MM2


def test_the_ink_is_the_drawn_glyph_not_the_keepout_box():
    """SR-1954: a +3V3 arrow's ink is clipped to ±1.6 mm across its axis and to
    3.4 mm of depth; its name text is a separate zone beyond the glyph."""
    rects, gbox = pgr._glyph_ink_rects("+3V3", (50.0, 50.0), 0)
    glyph = rects[0]
    assert glyph[2] - glyph[0] <= 3.2 + 1e-9
    assert gbox[1] >= 50.0 - 3.4 - 1e-9
    assert len(rects) == 2 and rects[1][3] <= glyph[1] + 1e-9


def test_the_knob_ships_off():
    """Measured collateral on the corpus (see ``GLYPH_INK_AVOID``): OFF keeps the
    placer byte-identical to main."""
    assert pgr.GLYPH_INK_AVOID is False
