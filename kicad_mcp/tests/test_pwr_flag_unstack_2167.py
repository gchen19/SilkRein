"""SR-2167 — a coincident PWR_FLAG must not be drawn over its own rail glyph.

When the driver flag cannot de-stack onto a lateral stub it is emitted on its
glyph's anchor. At rot 0 it grows UP, the same way a rot-0 rail arrow (+3V3,
VCC, ...) or a rot-180 GND grows, so its diamond overprints the glyph and the
mark reads as a smudge (13 stacks in 13 of the 101 goldens on 3e29aae0, e.g.
``boot_strap_pullup``). ``coincident_flag_rotation`` keeps the flag on the
SAME anchor (same node, so ERC is untouched) and turns it perpendicular, when
that side is clear; otherwise rot 0 stands.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch_gd.ir import PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.pwr_flag_unstack import (
    coincident_flag_rotation,
    flag_overprints_glyph,
)

A = (100.0, 100.0)


def _geom(wires=(), syms=()):
    return SimpleNamespace(wires=list(wires), power_symbols=list(syms), labels=[])


@pytest.mark.parametrize("lib,rot,want", [
    ("power:+3V3", 0, True),       # arrow up, flag up
    ("power:VCC", 0, True),
    ("power:GND", 180, True),      # triangle turned up (four_sided_chip)
    ("power:GND", 0, False),       # triangle down, flag up: opposite, legible
    ("power:GND", 270, False),     # perpendicular
    ("power:+3V3", 90, False),
    ("power:+3V3", 180, False),
    ("power:PWR_FLAG", 0, False),  # an explicit flag IS the glyph
])
def test_overprint_is_same_direction_only(lib, rot, want):
    assert flag_overprints_glyph(lib, rot, 0) is want


def test_not_overprinting_is_byte_identical_rot0():
    # SR-2800: on a stub, as most GND glyphs are. A stubless one hanging under its own
    # pin is the one case that is turned (the rot-0 flag would run back up the pin).
    pin = (100.0, 97.46)
    ps = PowerSym(at=pin, net="GND", sym_at=A, stub=[pin, A])
    assert coincident_flag_rotation(ps, "power:GND", A, 0, {}, None, _geom([], [ps])) == 0


def test_clear_sheet_turns_the_flag_sideways():
    ps = PowerSym(at=(100.0, 105.08), net="+3V3", sym_at=A, outward=(0.0, -1.0),
                  stub=[(100.0, 105.08), A])
    # The glyph's OWN stub comes up into the anchor — it grazes, never blocks.
    r = coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None, _geom([], [ps]))
    assert r == 270


def test_blocked_side_takes_the_other():
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    # A foreign wire runs vertically 2 mm to the RIGHT of the anchor: the
    # rot-270 flag (growing right) would sit on it; rot 90 (left) is clear.
    w = WireSeg(a=(102.0, 95.0), b=(102.0, 105.0), net="SIG")
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom([w], [ps])) == 90


def test_both_sides_blocked_takes_the_opposite_side():
    """Both perpendicular sides are refused (a signal wire 2 mm either side), so
    the flag points opposite the arrow. SR-2509: this used to keep rot 0 because the
    placer modelled the rail's name 3 mm along ``outward`` — here the default,
    straight DOWN — where nothing is drawn; ``emit_power_symbol`` draws it above
    the arrow tip."""
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    ws = [WireSeg(a=(102.0, 95.0), b=(102.0, 105.0), net="SIG"),
          WireSeg(a=(98.0, 95.0), b=(98.0, 105.0), net="SIG2")]
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom(ws, [ps])) == 180


def test_every_side_blocked_keeps_rot0():
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    ws = [WireSeg(a=(102.0, 95.0), b=(102.0, 105.0), net="SIG"),
          WireSeg(a=(98.0, 95.0), b=(98.0, 105.0), net="SIG2"),
          WireSeg(a=(95.0, 102.0), b=(105.0, 102.0), net="SIG3")]
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom(ws, [ps])) == 0


def test_other_glyph_beside_blocks_that_side():
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    other = PowerSym(at=(102.54, 100.0), net="GND", sym_at=(102.54, 100.0))
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom([], [ps, other])) == 90


def test_same_net_wire_through_the_side_blocks_it():
    """A same-net wire running INTO the turned flag past the anchor graze is a
    ``wire_through_own_power_body`` pierce — that side is refused."""
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    w = WireSeg(a=A, b=(110.0, 100.0), net="+3V3")    # leaves the node to the right
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom([w], [ps])) == 90


def test_boot_strap_pullup_ships_the_flag_off_the_arrow():
    """End to end on the corpus fixture the issue names: the +3V3 glyph and its
    flag still share one anchor (one node: ERC unchanged), but the flag no longer
    points the way the arrow does."""
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    txt = (gh.GOLDEN_DIR / "boot_strap_pullup.canon.sch").read_text()
    pat = re.compile(r'\(lib_id "(power:[^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) (\d+)\)')
    syms = pat.findall(txt)
    flags = [(x, y, int(r)) for lib, x, y, r in syms if lib == "power:PWR_FLAG"]
    rails = [(x, y, int(r)) for lib, x, y, r in syms if lib == "power:+3V3"]
    stacked = [(f, g) for f in flags for g in rails if f[:2] == g[:2]]
    assert stacked, "the +3V3 flag no longer shares the glyph's anchor"
    for f, g in stacked:
        assert not flag_overprints_glyph("power:+3V3", g[2], f[2]), (f, g)


def test_own_value_text_beside_a_lateral_pin_blocks_that_side():
    """mcu_quad_decoupling: a lateral VDD pin puts the glyph's own "VDD" Value
    3 mm along outward (here LEFT of the anchor). The first turned flag landed
    the diamond on that text; it must take the other side."""
    ps = PowerSym(at=(103.81, 100.0), net="VDD", sym_at=A, outward=(-1.0, 0.0))
    assert coincident_flag_rotation(ps, "power:VDD", A, 0, {}, None,
                                    _geom([], [ps])) == 270


def test_net_label_beside_blocks_that_side():
    from kicad_mcp.authoring.sch_gd.ir import LabelGlyph
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    g = _geom([], [ps])
    g.labels = [LabelGlyph(at=(102.0, 100.5), net="BOOT")]
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None, g) == 90


def test_lateral_stub_leaves_the_far_side():
    """usb_front_end_micro: the +3V3 glyph sits 2.54 mm LEFT of its pin on a
    horizontal stub (the right side is the stub). Its own Value is drawn above the
    arrow tip, so the left side is clear. SR-2509: the placer used to put that name
    3 mm along the pin's outward — to the LEFT of the anchor, where nothing is
    drawn — and sent the flag down instead."""
    ps = PowerSym(at=(102.54, 100.0), net="+3V3", sym_at=A, outward=(-1.0, 0.0),
                  stub=[(102.54, 100.0), A])
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom([], [ps])) == 90


def test_stub_from_below_refuses_the_opposite_side():
    ps = PowerSym(at=(100.0, 105.08), net="+3V3", sym_at=A,
                  stub=[(100.0, 105.08), A])
    ws = [WireSeg(a=(102.0, 95.0), b=(102.0, 105.0), net="SIG"),
          WireSeg(a=(98.0, 95.0), b=(98.0, 105.0), net="SIG2")]
    assert coincident_flag_rotation(ps, "power:+3V3", A, 0, {}, None,
                                    _geom(ws, [ps])) == 0


def test_a_stacked_flag_already_on_something_is_left_alone():
    """A stack already tangled with something else (here a label under the rot-0
    flag) is a different defect: the flag is left where it is."""
    from kicad_mcp.authoring.sch_gd.ir import LabelGlyph
    ps = PowerSym(at=A, net="+5V", sym_at=A)
    g = _geom([], [ps])
    g.labels = [LabelGlyph(at=(99.0, 98.0), net="LD_DET_N")]   # under the rot-0 flag
    assert coincident_flag_rotation(ps, "power:+5V", A, 0, {}, None, g) == 0


def test_the_turn_is_ship_frame_only():
    """``serialize()`` defaults the turn OFF, so every candidate / selection frame
    (and ``build_pool_from_geometry``, which mirrors that serialize) still draws
    the stacked flag at rot 0; only the shipped writer turns it."""
    import json

    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    fx = "boot_strap_pullup"
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    pat = re.compile(r'\(lib_id "power:PWR_FLAG"\)\s*\(at [-\d.]+ [-\d.]+ (\d+)\)')

    res = cached_run_once(gh.load_spec(fx), combo)
    internal = serialize(res.geometry, res.parts, res.catalog, paper="A4",
                         driven_power_nets=res.driven_power_nets)
    shipped = gh.serialize_shipped(cached_run_once(gh.load_spec(fx), combo),
                                   turn_stacked_flags=True)
    assert pat.findall(internal) and all(r == "0" for r in pat.findall(internal))
    assert any(r != "0" for r in pat.findall(shipped))
