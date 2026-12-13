"""SR-1690 — the SR-1632 re-face must not buy a defect worse than the one it clears.

SR-1632 flips a STUBLESS power glyph that the emitter would otherwise draw INTO
its own part (the placer faced it away under a stale direction model). The flip
swings the glyph to the other side of its anchor — which is empty as far as its
OWN body is concerned, and may be full of everything else.

On ``mcu_quad_decoupling`` it was: the re-faced VDD flag landed under the GND
flag's stub (``wire_over_power_glyph``, "reads as a short"), and once that was
blocked the next rotation landed on the GND glyph itself
(``inter_net_power_symbol_overlap``, "rail-to-rail short"). Both are LETHAL to
the production reader, so the repair traded a HARD for a LETHAL and re-split the
cross-consumer lethal definition (the SR-1688/SR-1690 red on `main`).

These pin the guard directly on the repair, so a future rotation-picker change
cannot quietly drop it: the *clearing* rotation is only taken when it lands on
nothing.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch_gd.glyph_reface import (
    repair_glyph_drawn_into_own_body as _repair_glyph_drawn_into_own_body,
)

_LIB = "power:VDD"
_NET = "VDD"
#: A pin at the body's own coordinate, so the rot-0 glyph is drawn into the part
#: — the SR-1632 shape. rot 0 is the unrepaired direction here.
_SYM = (139.70, 130.81)


class _Part:
    """The minimum ``serialize`` reads off a part for the body bbox."""

    def __init__(self, ref, at, symbol):
        self.ref, self.at_mm, self.symbol, self.footprint = ref, at, symbol, None
        self.rotation_deg, self.mirror, self.unit = 0, None, 1
        self.unit_offsets = {}


class _Catalog:
    """A body box centred on the part, sized so the rot-0 glyph sits inside it."""

    def __init__(self, w=6.0, h=6.0):
        self._w, self._h = w, h

    def body_bbox(self, _lib):
        return (-self._w / 2, -self._h / 2, self._w / 2, self._h / 2)


def _ps(net=_NET, stub=()):
    return SimpleNamespace(net=net, stub=list(stub), flag_stub=[], lib=None,
                           rotation=0, sym_at=None, at=_SYM)


def _geometry(*, wires=(), power_symbols=()):
    return SimpleNamespace(wires=list(wires), power_symbols=list(power_symbols))


def _wire(a, b, net=None):
    return SimpleNamespace(a=a, b=b, net=net)


#: The part sits ABOVE the anchor, so the rot-0 glyph (a rail extends −Y) is
#: drawn into it while the far side is clear — the SR-1632 shape. A body centred
#: ON the anchor would overlap every rotation equally and the repair would
#: correctly decline, which is not what these pin.
_BODY_AT = (139.70, 127.80)


@pytest.fixture
def own_body_parts():
    """One part whose body swallows the glyph at its unrepaired rotation."""
    return {"U1": _Part("U1", _BODY_AT, "Device:R")}, _Catalog()


def test_the_repair_fires_when_the_flip_lands_on_nothing(own_body_parts):
    parts, catalog = own_body_parts
    got = _repair_glyph_drawn_into_own_body(
        _LIB, _ps(), _SYM, 0, parts, catalog, _geometry())
    assert got != 0, "a glyph drawn into its own body with a free flip must re-face"


def test_a_foreign_wire_across_the_cleared_box_blocks_that_rotation(own_body_parts):
    """``wire_over_power_glyph`` — the mcu_quad_decoupling LETHAL. The repair may
    still take a DIFFERENT clear rotation; what it may not do is take this one."""
    parts, catalog = own_body_parts
    blocked = _repair_glyph_drawn_into_own_body(
        _LIB, _ps(), _SYM, 0, parts, catalog,
        _geometry(wires=[_wire((130.0, 133.0), (150.0, 133.0), "GND")]))
    assert blocked != 180, "a wire crossing the 180 box must rule that rotation out"


def test_it_declines_when_every_clear_rotation_lands_on_a_wire(own_body_parts):
    """Nothing free ⇒ the original placement stands, defect and all. A repair
    that must move is a policy; this one may always decline."""
    parts, catalog = own_body_parts
    fence = [_wire((130.0, 133.0), (150.0, 133.0), "GND"),      # under rot 180
             _wire((136.0, 120.0), (136.0, 140.0), "GND"),      # through rot 90
             _wire((143.0, 120.0), (143.0, 140.0), "GND")]      # through rot 270
    got = _repair_glyph_drawn_into_own_body(
        _LIB, _ps(), _SYM, 0, parts, catalog, _geometry(wires=fence))
    assert got == 0


def test_another_symbols_stub_blocks_it_too(own_body_parts):
    """The wire that bit was a neighbouring symbol's STUB, which no routed-wire
    list carries — it is emitted by this very function. A bare stub reaches the
    scorer with net '', foreign to every glyph, so it blocks whatever net it
    serves."""
    parts, catalog = own_body_parts
    neighbour = _ps(net="GND", stub=[(139.7, 133.0), (137.16, 133.0),
                                     (137.16, 135.0)])
    got = _repair_glyph_drawn_into_own_body(
        _LIB, _ps(), _SYM, 0, parts, catalog,
        _geometry(power_symbols=[neighbour]))
    assert got != 180, "a neighbour's stub across the 180 box must rule it out"


def test_another_glyph_under_the_cleared_box_blocks_that_rotation(own_body_parts):
    """``inter_net_power_symbol_overlap`` — what the FIRST fix uncovered once the
    stub was blocked: the next rotation swung VDD onto the GND flag itself."""
    parts, catalog = own_body_parts
    neighbour = _ps(net="GND")
    neighbour.sym_at = (139.70, 133.5)          # just below, where rot 180 lands
    neighbour.lib = "power:GND"
    got = _repair_glyph_drawn_into_own_body(
        _LIB, _ps(), _SYM, 0, parts, catalog,
        _geometry(power_symbols=[neighbour]))
    assert got != 180, "a neighbouring glyph under the 180 box must rule it out"


def test_a_glyph_with_a_stub_is_never_touched(own_body_parts):
    """The SR-1632 scope: with a stub there is an incoming leg, and flipping the
    body across the anchor is how you buy a ``wire_through_own_power_body``."""
    parts, catalog = own_body_parts
    ps = _ps(stub=[(139.7, 120.0), _SYM])
    assert _repair_glyph_drawn_into_own_body(
        _LIB, ps, _SYM, 0, parts, catalog, _geometry()) == 0


def test_a_glyph_clear_of_its_body_is_never_touched():
    """A sheet without the defect is byte-identical (the SR-1101 rule)."""
    far = {"U1": _Part("U1", (50.0, 50.0), "Device:R")}
    assert _repair_glyph_drawn_into_own_body(
        _LIB, _ps(), _SYM, 0, far, _Catalog(), _geometry()) == 0
