"""SR-2179 — a stacked PWR_FLAG with no free side is moved along its own net.

SR-2167 turns a driver flag that overprints its own rail glyph to a free side of
the same anchor, and declines when every side is taken (rs485_node's +12V on a
J1 pin row, ``ferrite_bead_pi``, the large-tier +5V stacks).
``place_coincident_flag`` then moves the flag to the nearest point of its own
net's written wiring where it lands on nothing — same node, so ERC's
``power_pin_not_driven`` is untouched, and no wire or junction is added.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.pwr_flag_unstack import (
    flag_overprints_glyph,
    place_coincident_flag,
)

A = (100.0, 100.0)
PIN = (100.0, 105.08)
FAR = (110.0, 105.08)


def _geom(wires=(), syms=(), labels=()):
    return SimpleNamespace(wires=list(wires), power_symbols=list(syms),
                           labels=list(labels))


def _blocked_scene(labels=(), extra=()):
    """+3V3 glyph at A on a stub from its pin below; foreign wires 2 mm either
    side and the stub below take every side of the anchor. The net continues
    from the pin to the right, to FAR; a third foreign wire runs under both."""
    ps = PowerSym(at=PIN, net="+3V3", sym_at=A, outward=(0.0, -1.0), stub=[PIN, A])
    ws = [WireSeg(a=(102.0, 95.0), b=(102.0, 103.0), net="SIG"),
          WireSeg(a=(98.0, 95.0), b=(98.0, 103.0), net="SIG2"),
          WireSeg(a=PIN, b=FAR, net="+3V3"),
          WireSeg(a=(95.0, 107.0), b=(115.0, 107.0), net="SIG3"), *extra]
    return ps, _geom(ws, [ps], labels)


def _place(ps, g, **kw):
    pts = [PIN, A, PIN, FAR]
    pos, rot, stub = place_coincident_flag(ps, "power:+3V3", A, 0, {}, None, g,
                                           points=pts, **kw)
    assert stub == [], "a point of the net cleared: no new wire"
    return pos, rot


def test_a_turnable_flag_stays_on_its_anchor():
    """Nothing to relocate when the SR-2167 turn finds a side."""
    ps = PowerSym(at=A, net="+3V3", sym_at=A)
    assert place_coincident_flag(ps, "power:+3V3", A, 0, {}, None, _geom([], [ps]),
                                 points=[(120.0, 120.0)]) == (A, 270, [])


def test_a_flag_that_does_not_overprint_is_untouched():
    # SR-2800: on a stub — a stubless GND under its own pin has its flag turned.
    ps = PowerSym(at=(100.0, 97.46), net="GND", sym_at=A, stub=[(100.0, 97.46), A])
    assert place_coincident_flag(ps, "power:GND", A, 0, {}, None, _geom([], [ps]),
                                 points=[(120.0, 120.0)]) == (A, 0, [])


def test_blocked_flag_moves_to_the_nearest_clear_point_of_its_net():
    """At the pin the stub (up) and the net's own wire (right) would run into
    the flag; left is clear, so it hangs left off the pin."""
    ps, g = _blocked_scene()
    pos, rot = _place(ps, g)
    assert pos == PIN and rot == 90


def test_a_label_on_the_near_point_sends_it_further_along_the_net():
    ps, g = _blocked_scene(labels=[LabelGlyph(at=(97.0, 105.08), net="X")])
    assert _place(ps, g) == (FAR, 0)


def test_nothing_clear_keeps_the_stack():
    """No net point and no stub clears (the glyph above, its stub below, a
    foreign wire either side): rot 0 on the anchor, as before."""
    ps, g = _blocked_scene()
    assert place_coincident_flag(ps, "power:+3V3", A, 0, {}, None, g,
                                 points=[]) == (A, 0, [])


def test_a_net_with_no_free_point_gets_a_short_stub():
    """solar_mcu_display's +5V: a glyph-drawn net with no wire to move to. The
    flag goes on a 2.54 mm stub off the anchor, growing on along it."""
    ps = PowerSym(at=A, net="+3V3", sym_at=A, outward=(0.0, -1.0))
    g = _geom([WireSeg(a=(98.0, 95.0), b=(98.0, 103.0), net="SIG")], [ps],
              [LabelGlyph(at=(101.0, 101.6), net="X")])
    pos, rot, stub = place_coincident_flag(ps, "power:+3V3", A, 0, {}, None, g,
                                           points=[])
    assert stub == [A, (102.54, 100.0)] and pos == (102.54, 100.0) and rot == 270


def test_two_relocated_flags_never_share_a_spot():
    ps, g = _blocked_scene()
    taken: list = []
    first = _place(ps, g, taken=taken)
    second = _place(ps, g, taken=taken)
    assert first == (PIN, 90) and second != first
    assert len(taken) == 2


def test_part_field_text_blocks_a_point():
    """A visible Reference / Value (``fields``) is an obstacle like a label."""
    ps, g = _blocked_scene()
    boxes = [(96.5, 104.5, 99.5, 105.6)]
    assert _place(ps, g, fields=lambda: boxes) == (FAR, 0)


def test_ferrite_bead_pi_ships_the_flag_off_the_arrow_on_its_net():
    """End to end on the golden SR-2167 left stacked: the +3V3 flag no longer
    rides the glyph's anchor, and where it went is a written wire end."""
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    txt = (gh.GOLDEN_DIR / "ferrite_bead_pi.canon.sch").read_text()
    pat = re.compile(r'\(lib_id "(power:[^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) (\d+)\)')
    syms = [(lib, float(x), float(y), int(r)) for lib, x, y, r in pat.findall(txt)]
    rails = [s for s in syms if s[0] == "power:+3V3"]
    flags = [s for s in syms if s[0] == "power:PWR_FLAG"]
    assert rails and flags
    for f in flags:
        for g in rails:
            if (f[1], f[2]) == (g[1], g[2]):
                assert not flag_overprints_glyph(g[0], g[3], f[3]), (f, g)
    ends = {(round(float(x), 2), round(float(y), 2))
            for x, y in re.findall(r"\(xy ([-\d.]+) ([-\d.]+)\)", txt)}
    moved = [f for f in flags if all((f[1], f[2]) != (g[1], g[2]) for g in syms
                                     if g[0] != "power:PWR_FLAG")]
    assert moved, "the +3V3 flag still shares a glyph anchor"
    assert all((round(f[1], 2), round(f[2], 2)) in ends for f in moved)


def test_a_flag_stacked_on_something_else_too_is_moved_off_it():
    """SR-2167 leaves a stack that is ALREADY tangled (here a label under the
    rot-0 flag) alone — turning only changes what the flag sits beside. A move
    along the net to a clear point takes it off both."""
    ps = PowerSym(at=A, net="+5V", sym_at=A)
    g = _geom([WireSeg(a=A, b=(100.0, 120.0), net="+5V")], [ps],
              [LabelGlyph(at=(99.0, 98.0), net="LD_DET_N")])
    pos, rot, stub = place_coincident_flag(ps, "power:+5V", A, 0, {}, None, g,
                                           points=[A, (100.0, 120.0)])
    assert (pos, rot, stub) == ((100.0, 120.0), 270, [])


def test_a_glyph_drawn_net_takes_a_stub_beside_another_of_its_glyphs():
    """Nothing clears at the anchor and the net has no wire point: the flag
    goes on a stub off the net's NEXT glyph (same node, by the rail name)."""
    ps, g = _blocked_scene()
    g.wires = [w for w in g.wires if w.net != "+3V3"]
    other = PowerSym(at=(150.0, 150.0), net="+3V3", sym_at=(150.0, 150.0))
    g.power_symbols.append(other)
    pos, rot, stub = place_coincident_flag(ps, "power:+3V3", A, 0, {}, None, g,
                                           points=[A])
    assert stub and stub[0] == (150.0, 150.0) and pos == stub[1]
    assert (pos, rot) == ((152.54, 150.0), 270)
