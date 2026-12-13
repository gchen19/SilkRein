"""SR-2045 — ``refine_glyph_off_label`` re-stubs a glyph; the glyph must turn with it.

The pass rewrote ``sym_at`` / ``stub`` only, so the glyph kept the rotation it
had on its OLD stub, and nothing in the candidate filter asked whether the new
stub ran through the glyph's own body. Measured on rs485_node (default build,
origin/main d1836262): the ``+5V`` glyph on the pin at (307.34, 59.69) sat on
the bare pin at rotation 270 (a rail arrow drawn +x). The pass took the L
``(307.34, 59.69) -> (307.34, 57.15) -> (304.8, 57.15)`` and kept 270, so the
arrow pointed back along the stub's last leg and the stub ran through it —
``wire_through_own_power_body`` created by the move. Now each candidate carries
the rotation its own stub calls for (the placer's ``rotation_for_outward`` on
the last leg), and a candidate whose stub still pierces the glyph is refused.
"""
from __future__ import annotations

from itertools import pairwise

import pytest

from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import glyph_off_label as gol
from kicad_mcp.authoring.sch_gd.layer1_geometry.power_glyph_refine import _own_stub_pierces

_PIN = (307.34, 59.69)
_L_END = (304.8, 57.15)            # the rs485_node move: up one pitch, then -x


def _rs485_5v() -> PowerSym:
    return PowerSym(at=_PIN, net="+5V", rotation=270.0, outward=(0.0, -1.0),
                    sym_at=_PIN, stub=[])


def test_the_kept_rotation_pierces_the_rs485_l_stub():
    """The defect itself: the L the pass took, at the rotation it kept."""
    path = [_PIN, (307.34, 57.15), _L_END]
    assert _own_stub_pierces("+5V", _L_END, 270, list(pairwise(path)))
    rot = gol.stub_rotation("+5V", path)
    assert rot == 0                                 # the arrow up, off the -x leg
    assert not _own_stub_pierces("+5V", _L_END, rot, list(pairwise(path)))


@pytest.mark.parametrize(("net", "outward", "old_rot"), [
    ("+5V", (0.0, -1.0), 270.0),                    # the rs485_node glyph
    ("GND", (-1.0, 0.0), 90.0),                     # the issue's J3.5: GND, pin facing left
    ("GND", (0.0, 1.0), 180.0),
    ("+3V3", (1.0, 0.0), 90.0),
])
def test_every_candidate_carries_its_stubs_rotation_and_no_pierce(net, outward, old_rot):
    ps = PowerSym(at=_PIN, net=net, rotation=old_rot, outward=outward, sym_at=_PIN)
    cands = list(gol._candidates(ps, [], [], []))
    assert cands
    for sym, path, rot in cands:
        assert path[0] == _PIN and path[-1] == sym
        assert rot == gol.stub_rotation(net, path)
        assert not _own_stub_pierces(net, sym, rot, list(pairwise(path))), (sym, path, rot)
    assert ps.rotation == old_rot                   # offering candidates moves nothing


def test_a_straight_stub_takes_the_placers_own_rotation():
    """On a straight stub the last leg IS ``outward``, so the moved glyph gets
    exactly what ``_place_power_keepout`` would have given it there."""
    from kicad_mcp.authoring.sch_gd.occupancy import rotation_for_outward
    for net, out in (("GND", (-1.0, 0.0)), ("GND", (0.0, -1.0)), ("+5V", (0.0, 1.0))):
        path = [_PIN, (_PIN[0] + out[0] * 2.54, _PIN[1] + out[1] * 2.54)]
        assert gol.stub_rotation(net, path) == rotation_for_outward(net, out)


def test_restub_restores_the_rotation_when_nothing_is_taken(monkeypatch):
    """A refused glyph is left exactly as it was — rotation included."""
    ps = _rs485_5v()
    sheet = gol._Sheet.__new__(gol._Sheet)
    sheet.syms, sheet.zones, sheet.bodies = [ps], [], []
    sheet.carriers, sheet.pin_tips = set(), []
    sheet.geometry = None
    monkeypatch.setattr(gol, "contacts", lambda *a, **k: frozenset())
    base = {gol._KIND: 1}
    monkeypatch.setattr(gol._Sheet, "counts", lambda self: dict(base))   # never drops
    assert sheet.restub(ps, base) is None
    assert (ps.sym_at, ps.stub, ps.rotation) == (_PIN, [], 270.0)


@pytest.mark.slow
def test_rs485_node_moves_ship_no_own_stub_pierce():
    """End to end on the measured sheet: every glyph the pass moves sits at the
    rotation its stub calls for, and none of their stubs runs through it."""
    import json
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    spec = json.loads((Path(__file__).parent / "datasets" / "wire_defects_2013"
                       / "rs485_node.spec.json").read_text())
    moved = []
    orig = gol._Sheet.restub

    def spy(self, ps, base):
        got = orig(self, ps, base)
        if got is not None:
            moved.append((ps.net, ps.sym_at, list(ps.stub), int(ps.rotation)))
        return got

    mp = pytest.MonkeyPatch()
    mp.setattr(gol._Sheet, "restub", spy)
    try:
        _run_once(spec, diag=Diagnostics())
    finally:
        mp.undo()
    assert moved, "the pass no longer moves a glyph on rs485_node — re-measure"
    for net, sym, stub, rot in moved:
        assert rot == gol.stub_rotation(net, stub), (net, sym, stub, rot)
        assert not _own_stub_pierces(net, sym, rot, list(pairwise(stub))), (net, sym, stub, rot)
