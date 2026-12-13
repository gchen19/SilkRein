"""SR-3286 — a label flipped outward lands under the next pin's GND glyph, and no
whole-pitch spot can take the glyph off it.

Measured on SR-3000's round-4 tree (eea09f36f), ksz8081's RMII header J1 (a
1x10: +3V3, GND, TXD0, TXD1 ...). The GND glyph on pin 2 sits on an L one pitch
out and one pitch down, on TXD0's row. With the TXD labels reading back into the
connector (struck by their own pin lines) nothing covers them; flipped outward
(``label_outward_justify``, or the ship-time struck flip) TXD1's text lies under
the triangle: a real ``power_glyph_on_label`` LETHAL, so the SR-102 rescue rung is
declined and the labels ship struck.

``refine_glyph_off_label`` is the pass that should move the glyph, and it could
not: every whole-pitch tier (2.54 .. 10.16 mm, lateral 0 / ±2.54 / ±5.08) is on
TXD0 / TXD1's text, on the +3V3 glyph, or pierced by the wire that runs past the
labels 8.89 mm out. The straight 6.35 mm stub, on the sheet's 1.27 mm grid, is
clear of all of them. Geometry below is the pass's own, copied from that build.
"""
from __future__ import annotations

from collections import Counter
from itertools import pairwise
from types import SimpleNamespace

from kicad_mcp.authoring.sch.boundary_score import _POWER_GLYPH_ON_LABEL_LETHAL_MM2
from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import glyph_off_label as gol

_GND_PIN = (176.53, 110.49)                        # J1.2
_SHIPPED_SPOT = (173.99, 113.03)                   # one pitch out, one pitch down
_SHIPPED_STUB = [_GND_PIN, (173.99, 110.49), _SHIPPED_SPOT]
_HALF_PITCH_SPOT = (170.18, 110.49)                # 6.35 mm straight out
_WIRE = SimpleNamespace(a=(167.64, 86.36), b=(167.64, 120.41), net="MDC")


def _labels(justify: str):
    """J1.3 / J1.4's labels at their pin tips. ``right`` reads outward (-x),
    ``left`` back into the connector — the struck pose."""
    return [SimpleNamespace(net="TXD0", at=(176.53, 113.03), rotation=180.0, justify=justify),
            SimpleNamespace(net="TXD1", at=(176.53, 115.57), rotation=180.0, justify=justify)]


def _gnd() -> PowerSym:
    return PowerSym(at=_GND_PIN, net="GND", rotation=0.0, outward=(-1.0, 0.0),
                    sym_at=_SHIPPED_SPOT, stub=list(_SHIPPED_STUB))


def _rail() -> PowerSym:
    """J1.1's +3V3 arrow, one pitch out on its own row."""
    return PowerSym(at=(176.53, 107.95), net="+3V3", rotation=0.0, outward=(-1.0, 0.0),
                    sym_at=(173.99, 107.95), stub=[(176.53, 107.95), (173.99, 107.95)])


def _glyph_boxes(*syms):
    return [gol.power_symbol_bbox(q.net, gol._sym(q), rotation=int(q.rotation)) for q in syms]


def test_the_flip_puts_the_txd1_text_under_the_gnd_glyph():
    """The defect: struck, the labels clear the glyph; flipped outward, TXD1
    carries a LETHAL's worth of its ink."""
    ps = _gnd()
    struck = gol.label_text_zones(_labels("left"))
    flipped = gol.label_text_zones(_labels("right"))
    assert gol.glyph_ink_on_labels("GND", ps.sym_at, 0, struck) == 0.0
    assert gol.glyph_ink_on_labels("GND", ps.sym_at, 0, flipped) >= _POWER_GLYPH_ON_LABEL_LETHAL_MM2
    assert gol.stuck_glyphs(SimpleNamespace(power_symbols=[ps]), flipped) == [ps]


def test_no_whole_pitch_tier_is_clear():
    """Why the pass left it there: every tier is on a label, on the rail glyph,
    or pierced by the wire 8.89 mm out."""
    zones = gol.label_text_zones(_labels("right"))
    wires = [(_WIRE.a, _WIRE.b), *pairwise(_rail().stub)]
    assert list(gol._candidates(_gnd(), zones, [], _glyph_boxes(_rail()), wires)) == []


def _sheet(monkeypatch, ps, zones):
    sheet = gol._Sheet.__new__(gol._Sheet)
    rail = _rail()
    sheet.syms, sheet.zones, sheet.bodies = [ps, rail], zones, []
    sheet.carriers, sheet.pin_tips = set(), []
    sheet.geometry = SimpleNamespace(wires=[_WIRE])
    monkeypatch.setattr(gol, "contacts", lambda *a, **k: frozenset())

    def counts():                                  # the gate, priced on the one kind
        n = sum(1 for q in sheet.syms if gol.glyph_ink_on_labels(
            q.net, gol._sym(q), int(q.rotation), zones) >= _POWER_GLYPH_ON_LABEL_LETHAL_MM2)
        return Counter({gol._KIND: n, f"L:{gol._KIND}": n, "#L": n})
    sheet.counts = counts
    return sheet


def test_the_half_pitch_stub_is_offered(monkeypatch):
    ps = _gnd()
    sheet = _sheet(monkeypatch, ps, gol.label_text_zones(_labels("right")))
    drawn = [(_WIRE.a, _WIRE.b), *pairwise(_rail().stub)]
    spots = [(s, p, r) for s, p, r in sheet.spots(ps, _glyph_boxes(_rail()), drawn)]
    assert (_HALF_PITCH_SPOT, [_GND_PIN, _HALF_PITCH_SPOT], 0) in spots


def test_restub_takes_the_glyph_off_the_flipped_label(monkeypatch):
    ps = _gnd()
    zones = gol.label_text_zones(_labels("right"))
    sheet = _sheet(monkeypatch, ps, zones)
    base = sheet.counts()
    assert base[gol._KIND] == 1
    got = sheet.restub(ps, base)
    assert got is not None and got[gol._KIND] == 0
    assert ps.sym_at == _HALF_PITCH_SPOT and ps.stub == [_GND_PIN, _HALF_PITCH_SPOT]
    assert int(ps.rotation) == 0                   # GND still points down
    assert gol.glyph_ink_on_labels("GND", ps.sym_at, 0, zones) == 0.0
