"""SR-3005 — the placer and the fanout share one box test for a back-side cap.

``decap_underside_assign._Ctx.fanout_sees`` (the placer's model of the box
``fanout_caps.backside_caps`` searches) accepted a pad centre on the box edge
with a 1e-6 mm tolerance; ``backside_caps`` had none. On fixture b
(TFBGA-216, ref-order plan) C31's pads sit on the edge, 6e-15 mm past it after
rounding, so the placer kept C31 under the array and the fanout never
connected it (the SR-2949 strict xfail blamed the courtyard margin). Both now
call :func:`bga_escape.in_cap_box`.

Synthetic, milliseconds. The fixture-level check is
``test_bga_decap_pitch_2947::test_the_fanout_finds_every_placed_cap``.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.pcb import decap_underside as du
from kicad_mcp.authoring.pcb import decap_underside_assign as da
from kicad_mcp.authoring.pcb.bga_escape import CAP_BOX_TOL, in_cap_box
from kicad_mcp.autorouter import fanout_caps

# b's ball field: -5.6 .. 5.6, pitch 0.8. 5.6 + 0.8 rounds to 6.3999999999999995,
# so a pad at the lattice point 6.4 is "past" the edge by one ulp.
_BOX, _P = (-5.6, -5.6, 5.6, 5.6), 0.8
_EDGE = 6.4
assert _BOX[3] + _P < _EDGE                       # the rounding this is about


def test_a_pad_on_the_edge_is_inside():
    assert in_cap_box(_BOX, _P, [(0.0, _EDGE), (0.0, _EDGE - 1.0)])
    assert in_cap_box(_BOX, _P, [(-_EDGE, -_EDGE)])


@pytest.mark.parametrize("pt", [(0.0, _EDGE + 1e-3), (_EDGE + 1e-3, 0.0),
                                (0.0, -_EDGE - 1e-3), (-_EDGE - 1e-3, 0.0)])
def test_a_pad_past_the_edge_is_outside(pt):
    assert not in_cap_box(_BOX, _P, [(0.0, 0.0), pt])


def test_the_tolerance_is_far_below_any_lattice_step():
    assert 0 < CAP_BOX_TOL <= 1e-5


def _part(ref, side, pads, to_local=lambda x, y: (x, y)):
    return SimpleNamespace(ref=ref, side=side, pads=pads, to_local=to_local)


def _pad(at, kind="smd"):
    return SimpleNamespace(at=at, kind=kind)


def test_backside_caps_takes_a_cap_on_the_edge():
    ic = _part("U1", "F", [])
    on_edge = _part("C31", "B", [_pad((0.0, _EDGE)), _pad((0.0, _EDGE - 1.0))])
    past = _part("C32", "B", [_pad((1.0, _EDGE + 0.4)), _pad((1.0, _EDGE - 0.6))])
    board = SimpleNamespace(parts={p.ref: p for p in (ic, on_edge, past)})
    found = [c.ref for c in fanout_caps.backside_caps(board, {"part": ic, "box": _BOX}, _P)]
    assert found == ["C31"]                          # main: []


def test_fanout_sees_and_backside_caps_agree_at_the_edge(monkeypatch):
    """The placer's ``fanout_sees`` and the fanout's ``backside_caps`` give
    the same verdict on poses straddling the edge."""
    corners = {"A1": (-5.6, -5.6), "T16": (5.6, 5.6)}
    monkeypatch.setattr(du, "_pads_local", lambda ic: corners)
    ctx = da._Ctx(by_ref={"C": SimpleNamespace(decouples="U1.A1"), "U1": object()},
                  net_of={}, sites={}, wanted={"C": _P}, gap=0.05, far=3.0)
    ic = _part("U1", "F", [])
    for dy in (-1e-3, -1e-12, 0.0, 1e-12, 1e-7, 1e-3, 0.4):
        lands = [(0.0, _EDGE + dy), (0.0, _EDGE + dy - 1.0)]
        monkeypatch.setattr(ctx, "_lands", lambda ref, pose, ls=lands: [
            SimpleNamespace(local_at=xy) for xy in ls])
        cap = _part("C", "B", [_pad(xy) for xy in lands])
        board = SimpleNamespace(parts={"U1": ic, "C": cap})
        seen = ctx.fanout_sees("C", None)
        found = bool(fanout_caps.backside_caps(board, {"part": ic, "box": _BOX}, _P))
        assert seen == found == (dy < 1e-6), dy
