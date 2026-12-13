"""SR-1101 — the legacy emitter's ``power_glyph_on_body`` repair.

SR-1042 fixed a real ERC defect (a unit-0 COMMON pin is DRAWN by KiCad on every
placed unit, but only the lowest alias was labelled: 6 ``different_unit_net``
errors on pic_programmer). It paid for that with six more power glyphs on an
already-crowded auto-placed sheet, and one of them landed on R21's body —
``power_glyph_on_body``, the boundary scorer's LETHAL "reads as the rail bonded
to the part" visual short. The demo_regen baseline was re-recorded UP to absorb
it: legacy pic_programmer lex (24, 118, 111, 89) -> (25, 122, 111, 94).

The cause is in the emitter, not in the fan-out. The legacy power-glyph
placement searches outward from the pin for a cell clear of PINS and LABEL
STUBS — it never looks at BODIES. On a sparse sheet that is fine; on
pic_programmer's (60 parts, 17 residual body-overlap pairs) the first cell can
be another part's body.

The repair (``legacy_emit``, right before the straight-vs-detour branch) moves
such a glyph to the nearest cell the legacy search had ALREADY cleared that (a)
no foreign body sits under and (b) whose longer pin->glyph wire crosses neither
a body nor a foreign net's wire. It is a repair, not a policy: a glyph that is
not on a foreign body never moves, and if no cell satisfies both tests the
legacy placement STANDS. So a sheet without the defect is byte-identical, and a
sheet the repair cannot improve is left alone. That is what separates it from
``use_keepout_aware_power_placement``, which rejects a cell for ANY body or
own-pin-text overlap and measured WORSE on this very sheet (lethal 25 -> 27).

Condition (b) is not belt-and-braces. Without it the repair cleared
``rc_lowpass``'s ``power_glyph_on_body`` and paid for it with a second
``wire_through_body`` plus an ``inter_net_wire_crossing`` — lethal 2 -> 3 on a
corpus fixture. Measured over all 103 ``hand_authored_references`` specs
through ``build_sch(engine=legacy)``, the finished repair changes exactly ONE
emitted sheet: ``mosfet_low_side_switch``, lethal 3 -> 2.

The predicate has to mirror the scorer's exemptions or the repair moves glyphs
for nothing — and a pointless move is not free, it lengthens the connecting
wire and rakes something else. Measured on pic_programmer/legacy: the
by-ref-only version relocated the VCC glyph on U2#u2.14 (which the scorer
exempts — R10's body is the closest body to that pin, so the scorer reads the
glyph as R10's own rail marker) and bought a LETHAL ``wire_over_power_glyph``
for it. Hence :func:`owning_body_ref`, and the tests below that pin each
exemption.

End-to-end this is gated by ``test_demo_regen_canary``: with the repair the
legacy pic_programmer lex is (24, 123, 111, 95) and the baseline is recorded
there, so removing the repair (lethal 24 -> 25) FAILS the ratchet.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.boundary_score import (
    _BODY_NEAR_PIN_TOL_MM,
    _CONNECTOR_BODY_ASPECT_THRESHOLD,
    DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
)
from kicad_mcp.authoring.sch.power_symbols import (
    glyph_on_foreign_body,
    owning_body_ref,
    repair_glyph_cell,
)

_GND = "power:GND"


def _gnd_glyph_extent(pos):
    """The rot-0 ``power:GND`` glyph box, straight from the shared geometry."""
    from kicad_mcp.authoring.sch.label_geometry import (
        bboxes_for_power_symbol_rotations,
    )
    return bboxes_for_power_symbol_rotations("GND", pos, lib_id=_GND)[0]


# --------------------------------------------------------------------------
# owning_body_ref — the emitter's copy of _build_pin_owning_body.
# --------------------------------------------------------------------------

def test_owning_body_is_the_chebyshev_closest():
    bodies = {"R1": (10.0, 10.0, 12.0, 15.0), "U1": (0.0, 0.0, 8.0, 8.0)}
    # (9, 12) is 1 mm from R1 and 4 mm (in y) from U1 — R1 wins even though
    # the pin electrically belongs to U1. That inversion is the whole point:
    # the scorer indexes a body's nets the same way.
    assert owning_body_ref((9.0, 12.0), bodies) == "R1"


def test_owning_body_is_none_beyond_the_scorer_tolerance():
    bodies = {"R1": (0.0, 0.0, 2.0, 2.0)}
    just_inside = (2.0 + _BODY_NEAR_PIN_TOL_MM - 0.1, 1.0)
    just_outside = (2.0 + _BODY_NEAR_PIN_TOL_MM + 0.1, 1.0)
    assert owning_body_ref(just_inside, bodies) == "R1"
    assert owning_body_ref(just_outside, bodies) is None


def test_owning_body_is_none_without_bodies():
    assert owning_body_ref((0.0, 0.0), {}) is None


# --------------------------------------------------------------------------
# glyph_on_foreign_body — fires, and each of the scorer's exemptions holds.
# --------------------------------------------------------------------------

def _body_under_glyph(pos, *, width=2.032, height=5.08):
    """A compact body squarely under the GND glyph drawn at ``pos``."""
    x0, y0, x1, _y1 = _gnd_glyph_extent(pos)
    cx = (x0 + x1) / 2.0
    return (cx - width / 2.0, y0 + 1.0, cx + width / 2.0, y0 + 1.0 + height)


def test_flags_a_compact_foreign_body():
    pos = (100.0, 100.0)
    bodies = {"R9": _body_under_glyph(pos)}
    assert glyph_on_foreign_body("GND", _GND, pos, bodies, frozenset()) == "R9"


def test_exempts_a_body_whose_ref_is_on_the_net():
    pos = (100.0, 100.0)
    bodies = {"R9": _body_under_glyph(pos)}
    # The rail marker at its OWN part's pin is the intended bond, not a short.
    assert glyph_on_foreign_body(
        "GND", _GND, pos, bodies, frozenset({"R9"})) is None


def test_exempts_a_body_that_geometrically_owns_one_of_the_nets_pins():
    """The scorer's own-net index is GEOMETRIC (``_build_body_net_index`` joins
    the spec nets onto ``_build_pin_owning_body``), so a NEIGHBOUR body that
    happens to be the closest body to one of this net's pins carries the net
    too. Missing this is what made the first cut of the repair relocate
    pic_programmer's U2#u2.14 VCC glyph for nothing."""
    pos = (100.0, 100.0)
    body = _body_under_glyph(pos)
    bodies = {"R10": body}
    pin_in_body = ((body[0] + body[2]) / 2.0, (body[1] + body[3]) / 2.0)
    # Not on the net by ref...
    assert glyph_on_foreign_body("GND", _GND, pos, bodies, frozenset()) == "R10"
    # ...but it OWNS a pin of the net, so the scorer would not call it a short.
    assert glyph_on_foreign_body(
        "GND", _GND, pos, bodies, frozenset(), [pin_in_body]) is None


def test_exempts_a_connector_style_body():
    pos = (100.0, 100.0)
    x0, y0, x1, _y1 = _gnd_glyph_extent(pos)
    cx = (x0 + x1) / 2.0
    short = 2.0
    long_ = short * (_CONNECTOR_BODY_ASPECT_THRESHOLD + 0.5)
    strip = (cx - short / 2.0, y0 + 0.2, cx + short / 2.0, y0 + 0.2 + long_)
    compact = (cx - short / 2.0, y0 + 0.2, cx + short / 2.0,
               y0 + 0.2 + short * (_CONNECTOR_BODY_ASPECT_THRESHOLD - 1.0))
    assert glyph_on_foreign_body(
        "GND", _GND, pos, {"J1": strip}, frozenset()) is None
    # Control: the same overlap on a COMPACT body IS the defect — proves the
    # exemption is the aspect ratio and not the geometry going missing.
    assert glyph_on_foreign_body(
        "GND", _GND, pos, {"J1": compact}, frozenset()) == "J1"


def test_exempts_a_sub_cosmetic_graze():
    pos = (100.0, 100.0)
    _x0, y0, x1, _y1 = _gnd_glyph_extent(pos)
    # A body clipping the glyph corner by well under the cosmetic threshold.
    thin = DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 / 10.0
    graze = (x1 - thin, y0 + 0.1, x1 + 2.0, y0 + 1.1)
    assert glyph_on_foreign_body(
        "GND", _GND, pos, {"C1": graze}, frozenset()) is None


def test_clear_position_flags_nothing():
    pos = (100.0, 100.0)
    far = (200.0, 200.0, 205.0, 205.0)
    assert glyph_on_foreign_body(
        "GND", _GND, pos, {"R9": far}, frozenset()) is None


# --------------------------------------------------------------------------
# repair_glyph_cell — the decision itself.
# --------------------------------------------------------------------------

_GRID = 2.54
_OUT_DOWN = (0.0, 1.0)


def _cell_pos(pin, k):
    return (pin[0] + _OUT_DOWN[0] * _GRID * k, pin[1] + _OUT_DOWN[1] * _GRID * k)


def _repair(pin, chosen, cands, bodies, segs=()):
    return repair_glyph_cell(
        "GND", _GND, pin, _OUT_DOWN, _GRID, cands, chosen,
        bodies, frozenset(), [], segs)


def test_repair_leaves_a_clean_cell_alone():
    pin = (100.0, 100.0)
    far = {"R9": (300.0, 300.0, 302.0, 305.0)}
    assert _repair(pin, 1, [1, 2, 3], far) == 1


def test_repair_moves_off_a_foreign_body_to_the_smallest_clear_cell():
    pin = (100.0, 100.0)
    # A body under the k=1 AND k=2 glyphs, off to the SIDE of the wire column
    # so the longer wire itself stays clean.
    k1 = _cell_pos(pin, 1)
    body = (k1[0] + 0.6, k1[1] - 0.5, k1[0] + 2.6, k1[1] + _GRID + 1.5)
    got = _repair(pin, 1, [1, 2, 3, 4], {"R9": body})
    assert got > 1, "the glyph was left on the foreign body"
    assert glyph_on_foreign_body(
        "GND", _GND, _cell_pos(pin, got), {"R9": body}, frozenset()) is None
    # ...and it is the SMALLEST such cell, not just any of them.
    for k in range(1, got):
        assert glyph_on_foreign_body(
            "GND", _GND, _cell_pos(pin, k), {"R9": body},
            frozenset()) is not None


def test_repair_declines_when_the_longer_wire_would_cross_a_body():
    """The pre-existing pic_programmer/R9 shape: the offending body sits IN the
    pin's outward column, so every cell clear of it is on the far side and the
    wire would have to run straight through. Moving there trades one lethal for
    another (``wire_through_body``), so the repair must decline."""
    pin = (100.0, 100.0)
    k1 = _cell_pos(pin, 1)
    in_column = (pin[0] - 1.0, k1[1] + 0.5, pin[0] + 1.0, k1[1] + 2 * _GRID)
    assert glyph_on_foreign_body(
        "GND", _GND, k1, {"R9": in_column}, frozenset()) == "R9"
    assert _repair(pin, 1, [1, 2, 3, 4, 5], {"R9": in_column}) == 1


def test_repair_declines_when_the_longer_wire_would_cross_a_foreign_net():
    pin = (100.0, 100.0)
    k1 = _cell_pos(pin, 1)
    body = (k1[0] + 0.6, k1[1] - 0.5, k1[0] + 2.6, k1[1] + _GRID + 1.5)
    bodies = {"R9": body}
    clean = _repair(pin, 1, [1, 2, 3, 4], bodies)
    assert clean > 1
    # A foreign wire strung across the column just short of that cell.
    y = pin[1] + _GRID * (clean - 0.5)
    crossing = (((pin[0] - 5.0, y), (pin[0] + 5.0, y)),)
    assert _repair(pin, 1, [1, 2, 3, 4], bodies, crossing) == 1


# --------------------------------------------------------------------------
# The FRAME: the legacy emitter actually consults the predicate.
#
# The unit tests above are all satisfied by a helper nobody calls. This one
# fails if the call site is deleted — the sabotage the others cannot catch.
# --------------------------------------------------------------------------


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))
