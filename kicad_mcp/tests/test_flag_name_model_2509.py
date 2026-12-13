"""SR-2509 — the PWR_FLAG placer keeps off a rail's name where the emitter draws it.

``pwr_flag_unstack._value_text_box`` modelled the name 3 mm along the pin's
``outward``, upright — the pre-SR-2230 spot. ``emit_power_symbol`` centres it
``POWER_VALUE_OFFSET_MM`` along the glyph's extent (SR-2310) and KiCad turns it with
the glyph, so on a lateral pin the placer guarded empty space beside the anchor and
sent the flag the long way round (usb_front_end_micro, mcu_quad_decoupling).
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.label_geometry import power_value_text_anchor
from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.pwr_flag_unstack import _value_text_box
from kicad_mcp.authoring.sch_gd.rail_value_slot import gap, value_ink

A = (100.0, 100.0)


@pytest.mark.parametrize("rot", (0, 90, 180, 270))
def test_own_name_is_the_box_the_emitter_draws(rot):
    ps = PowerSym(at=A, net="+3V3", sym_at=A, outward=(-1.0, 0.0))
    want = value_ink("+3V3", power_value_text_anchor("+3V3", A, rot, lib_id="power:+3V3"), rot)
    assert _value_text_box(ps, ps, "power:+3V3", A, rot) == pytest.approx(want)


def test_a_neighbours_name_uses_its_own_rotation():
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    other = PowerSym(at=(110.0, 100.0), net="VDD", sym_at=(110.0, 100.0), rotation=90)
    box = _value_text_box(other, ps, "power:+3V3", A, 0)
    want = value_ink("VDD", power_value_text_anchor("VDD", (110.0, 100.0), 90,
                                                    lib_id="power:VDD"), 90)
    assert box == pytest.approx(want)
    assert box[3] - box[1] > box[2] - box[0]          # turned with the glyph: tall


def test_the_name_is_not_beside_a_lateral_anchor():
    """The old model's spot (3 mm left of a left-pointing pin's anchor) is clear of
    the name the emitter draws above the arrow."""
    ps = PowerSym(at=(102.54, 100.0), net="+3V3", sym_at=A, outward=(-1.0, 0.0))
    old_spot = (96.0, 99.4, 98.0, 100.6)
    assert gap(_value_text_box(ps, ps, "power:+3V3", A, 0), old_spot) > 0


def test_hidden_names_are_not_modelled():
    gnd = PowerSym(at=A, net="GND", sym_at=A)
    assert _value_text_box(gnd, gnd, "power:GND", A, 0) is None
    flag = PowerSym(at=A, net="+5V", sym_at=A, lib="power:PWR_FLAG")
    ps = PowerSym(at=(90.0, 90.0), net="+3V3", sym_at=(90.0, 90.0))
    assert _value_text_box(flag, ps, "power:+3V3", (90.0, 90.0), 0) is None


# --- the four-way guard (judge: ferrite_bead_pi's turned flag drew a cross) -----

from types import SimpleNamespace  # noqa: E402

from kicad_mcp.authoring.sch_gd.ir import WireSeg  # noqa: E402
from kicad_mcp.authoring.sch_gd.pwr_flag_unstack import (  # noqa: E402
    _anchor_branches,
    coincident_flag_rotation,
)


def _geom(wires=(), syms=()):
    return SimpleNamespace(wires=list(wires), power_symbols=list(syms), labels=[])


def test_branches_count_ends_and_runs_through():
    ends = [((100.0, 100.0), (100.0, 107.0)), ((104.0, 100.0), (100.0, 100.0))]
    assert _anchor_branches(A, ends) == {(0.0, 1.0), (1.0, 0.0)}
    through = [((95.0, 100.0), (105.0, 100.0))]
    assert _anchor_branches(A, through) == {(1.0, 0.0), (-1.0, 0.0)}
    assert _anchor_branches(A, [((90.0, 90.0), (95.0, 90.0))]) == set()


def test_a_tee_is_not_made_a_cross():
    """Glyph up, own-net wires down and right (ferrite_bead_pi's +3V3 node): the
    left side is clear of ink, but a flag there would be the node's fourth branch."""
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    ws = [WireSeg(a=A, b=(100.0, 107.62), net="+3V3"),
          WireSeg(a=A, b=(103.81, 100.0), net="+3V3")]
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom(ws, [ps])) == 0


def test_a_corner_still_turns():
    """Glyph up, one wire down: two branches, so a side turn makes a tee — allowed."""
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    ws = [WireSeg(a=A, b=(100.0, 107.62), net="+3V3")]
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom(ws, [ps])) == 270
