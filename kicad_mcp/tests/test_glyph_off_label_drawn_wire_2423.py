"""SR-2423 — a re-stubbed glyph may not land where an already-drawn wire runs through it.

SR-2045 (PR SR-2404) gave each ``refine_glyph_off_label`` candidate the rotation its
own stub calls for and refused a spot whose OWN stub pierces the glyph. It never
asked about the wires already on the sheet. On tps61088 under
``{connection_aware_orient, pin_anchor, port_labels}`` the GND glyph on the pin
at (151.13, 114.30) took the L ``-> (148.59, 114.30) -> (148.59, 119.38)`` and,
turned to its stub's rotation (triangle down), sat on the corner of the
neighbouring GND glyph's stub ``(151.13, 119.38) -> (148.59, 119.38) ->
(148.59, 124.46)``, which ran on through it: a ``wire_through_own_power_body``
the old rotation had refused. The rescue then composed
``power_glyph_avoid_pierce`` onto that combo, the SR-126 guard passed it, and the
fixture's production pick moved off its recorded combo (a sheet the blind judge
ranked below the recorded one). The candidate filter now holds every spot to the
drawn segments as well.
"""
from __future__ import annotations

from itertools import pairwise
from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import glyph_off_label as gol
from kicad_mcp.authoring.sch_gd.layer1_geometry.power_glyph_refine import _own_stub_pierces

_PIN = (151.13, 114.30)
_SPOT = (148.59, 119.38)                       # where SR-2404 put the GND triangle
_NEIGHBOUR_STUB = [(151.13, 119.38), (148.59, 119.38), (148.59, 124.46)]


def _gnd() -> PowerSym:
    return PowerSym(at=_PIN, net="GND", rotation=90.0, outward=(-1.0, 0.0),
                    sym_at=_PIN, stub=[])


def _segs(path):
    return list(pairwise(path))


def test_the_neighbour_stub_pierces_the_glyph_at_the_tps61088_spot():
    """The defect: at the rotation its own L calls for, the spot is pierced by
    the neighbouring stub — and SR-2045's own-stub check alone lets it through."""
    path = [_PIN, (148.59, 114.30), _SPOT]
    rot = gol.stub_rotation("GND", path)
    assert not _own_stub_pierces("GND", _SPOT, rot, _segs(path))
    assert _own_stub_pierces("GND", _SPOT, rot, _segs(_NEIGHBOUR_STUB))
    offered = [(s, r) for s, _p, r in gol._candidates(_gnd(), [], [], [])]
    assert (_SPOT, rot) in offered             # the spot SR-2404 could take


def test_a_drawn_wire_through_the_glyph_refuses_the_spot():
    wires = _segs(_NEIGHBOUR_STUB)
    cands = list(gol._candidates(_gnd(), [], [], [], wires))
    assert cands                               # other spots stay on offer
    for sym, _path, rot in cands:
        assert not _own_stub_pierces("GND", sym, rot, wires), (sym, rot)
    assert _SPOT not in [s for s, _p, _r in cands]


def test_restub_offers_the_sheet_wires_and_the_other_glyphs_stubs(monkeypatch):
    """``_Sheet.restub`` hands ``_candidates`` every drawn segment: the sheet's
    wires plus the OTHER glyphs' stubs and flag stubs (never the moving glyph's
    own old stub, which goes with it)."""
    ps, other = _gnd(), PowerSym(at=(151.13, 119.38), net="GND", rotation=0.0,
                                 outward=(-1.0, 0.0), sym_at=(148.59, 124.46),
                                 stub=list(_NEIGHBOUR_STUB))
    ps.stub = [_PIN, (149.86, 114.30)]
    sheet = gol._Sheet.__new__(gol._Sheet)
    sheet.syms, sheet.zones, sheet.bodies = [ps, other], [], []
    sheet.carriers, sheet.pin_tips = set(), []
    wire = SimpleNamespace(a=(100.0, 100.0), b=(110.0, 100.0), net="VIN")
    monkeypatch.setattr(gol, "contacts", lambda *a, **k: frozenset())
    sheet.geometry = SimpleNamespace(wires=[wire])
    seen = {}

    def fake(ps_, zones, bodies, glyphs, wires=(), **_tiers):   # SR-3286: + half-pitch call
        seen["wires"] = list(wires)
        return iter(())
    monkeypatch.setattr(gol, "_candidates", fake)
    assert sheet.restub(ps, {gol._KIND: 1}) is None
    assert seen["wires"] == [(wire.a, wire.b), *_segs(_NEIGHBOUR_STUB)]
