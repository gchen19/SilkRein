"""SR-2820 — a power glyph's stub must leave its pin tip outward, not run back up
the pin.

On tps546c23 C2's GND glyph sat at the cap's bottom pin tip and its stub ran UP
C2's own pin 2.54 mm to the plate and then left to the glyph — the
``wire_along_own_pin`` shape (SR-2755), the last golden site after SR-2761. It is no
routed wire: the serializer's glyph movers laid it. ``_relocate_crossing_stubs``
takes the REVERSE exit (back along the pin) second in its fan, and
``_GlyphPass.relocate_one`` (``_relocate_pierced_glyphs``) re-stubbed the glyph
onto the same reverse fan when the 2-point reverse stub it inherited was pierced.

Both fans now sort a candidate whose first leg runs back into its own pin and
then turns off it LAST (stable), read off the LIVE pin pose (``pin_outward_unit``) rather than the
glyph's recorded ``outward``. The corpus ledger is
``test_wire_along_own_pin_2755._KNOWN``.
"""
from __future__ import annotations

from kicad_mcp.authoring.pcb_writer import PartSpec
from kicad_mcp.authoring.sch.geometry import pin_outward_unit, pin_world_position
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.serialize_glyphs import (
    _live_tip_outward,
    _pwr_stub_candidates,
    _stub_retraces,
)

_CAT = SymbolCatalog()


def _cap(rot: float = 0.0):
    return PartSpec(ref="C2", value="1u", footprint="Capacitor_SMD:C_0603_1608Metric",
                    at_mm=(101.6, 50.8), rotation_deg=rot, symbol="Device:C")


def _tips(part):
    return {(part.ref, pad): pin_world_position(part, pad, _CAT) for pad in ("1", "2")}


def test_live_outward_is_the_pin_pose_not_the_recorded_vector():
    part = _cap()
    tips = _tips(part)
    tip = tips[("C2", "2")]
    live = _live_tip_outward({"C2": part}, _CAT, ("C2", "2"), tips, tip)
    assert live == pin_outward_unit(part, "2", _CAT)
    assert live[1] > 0          # Device:C pin 2 at rot 0 hangs DOWN (+y on screen)
    # an anchor off the tip is not that pin's stub
    assert _live_tip_outward({"C2": part}, _CAT, ("C2", "2"), tips,
                             (tip[0] + 1.27, tip[1])) is None
    assert _live_tip_outward({"C2": part}, _CAT, None, tips, tip) is None


def test_the_reverse_exit_that_turns_retraces_and_sorts_last():
    """The tps546c23 shape: GND at C2's bottom tip, the fan's reverse exit up the
    pin and then sideways. Every reverse candidate that turns is a retrace, no
    own-axis or perpendicular one is, and the sort the two movers apply puts the
    turning reverse ones after every other candidate."""
    part = _cap()
    tips = _tips(part)
    tip = tips[("C2", "2")]
    live = _live_tip_outward({"C2": part}, _CAT, ("C2", "2"), tips, tip)
    ps = PowerSym(at=tip, net="GND", outward=live)
    ox, oy = live
    own = list(_pwr_stub_candidates(ps, outward=(ox, oy)))
    rev = list(_pwr_stub_candidates(ps, outward=(-ox, -oy)))
    perp = list(_pwr_stub_candidates(ps, outward=(-oy, ox)))
    assert all(_stub_retraces(p, live) == 0 for _s, p in own + perp)
    turning = [c for c in rev if len(c[1]) == 3]
    straight = [c for c in rev if len(c[1]) == 2]
    assert turning and straight
    assert all(_stub_retraces(p, live) == 1 for _s, p in turning)
    fan = sorted(own + rev + perp, key=lambda c: _stub_retraces(c[1], live))
    assert fan[: len(own)] == own                    # own axis keeps first place
    assert fan[-len(turning):] == turning            # the reporter's shape goes last


def test_a_straight_retrace_is_not_the_reporters_shape():
    """A glyph parked on its own pin (no turn) keeps its place in the fan: ranking
    it last moved lmr33630's U1 GND onto a pierced outward stub, and the pierce
    pass then laid the glyph's bar on the SW wire."""
    part = _cap()
    tips = _tips(part)
    tip = tips[("C2", "2")]
    live = _live_tip_outward({"C2": part}, _CAT, ("C2", "2"), tips, tip)
    up = (tip[0], tip[1] - 2.54)
    assert _stub_retraces([tip, up], live) == 0
    assert _stub_retraces([tip, up, (up[0] - 2.54, up[1])], live) == 1


def test_a_stale_recorded_outward_does_not_fool_the_key():
    """After a flip the glyph's ``outward`` can point INTO the pin. The key reads
    the live pose, so the "own axis" fan of the stale vector is the retrace."""
    part = _cap(rot=180.0)
    tips = _tips(part)
    tip = tips[("C2", "2")]
    live = _live_tip_outward({"C2": part}, _CAT, ("C2", "2"), tips, tip)
    stale = (-live[0], -live[1])
    ps = PowerSym(at=tip, net="GND", outward=stale)
    turning = [p for _s, p in _pwr_stub_candidates(ps) if len(p) == 3]
    assert turning and all(_stub_retraces(p, live) == 1 for p in turning)
    assert all(_stub_retraces(p, None) == 0 for _s, p in _pwr_stub_candidates(ps))


def test_a_destub_has_nothing_to_retrace():
    part = _cap()
    tips = _tips(part)
    tip = tips[("C2", "2")]
    live = _live_tip_outward({"C2": part}, _CAT, ("C2", "2"), tips, tip)
    assert _stub_retraces([tip], live) == 0
