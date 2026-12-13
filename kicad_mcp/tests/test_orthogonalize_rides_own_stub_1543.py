"""SR-1543 — the diagonal-to-dogleg rewrite may ride its OWN net's power stub.

`orthogonalize_wires` tagged every power stub in ``avoid_segs`` with net
``None``, so a dogleg leg collinear with the glyph's own same-net stub scored
as a "foreign-net doubling" (``diff_overlap``) and the L that crossed the stub
scored a crossing. On bus_with_third_consumer's LOJ pick (SR-1503) that left a
1.27 mm diagonal between Cmcu's VCC pin and the trunk with both near corners
rejected, and the 15.24 mm detour won on ``cross == 0`` — a 30 mm round trip
to bridge 1.27 mm, which no ruler prices.

The caller now passes ``(a, b, net)`` for each stub; a 2-tuple keeps the old
``None``. The measured geometry, reduced: pin at (0, 1.27), trunk corner at
(5.08, 0), the glyph's stub running (0, 1.27) → (2.54, 1.27) → (2.54, −1.27).
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import (
    orthogonalize_wires,
)

_PIN = (0.0, 1.27)
_CORNER = (5.08, 0.0)
_STUB = [((0.0, 1.27), (2.54, 1.27)), ((2.54, 1.27), (2.54, -1.27))]


def _total_len(geometry) -> float:
    return sum(abs(w.a[0] - w.b[0]) + abs(w.a[1] - w.b[1]) for w in geometry.wires)


def _dogleg(avoid_segs):
    g = Geometry(wires=[WireSeg(a=_PIN, b=_CORNER, net="VCC")])
    n = orthogonalize_wires(g, obstacles=[], avoid_segs=avoid_segs)
    assert n == 1
    assert all(abs(w.a[0] - w.b[0]) < 1e-6 or abs(w.a[1] - w.b[1]) < 1e-6
               for w in g.wires), "a diagonal survived"
    return g


def test_an_untagged_stub_forces_the_detour():
    """The behaviour being fixed, kept as the control: with the stub tagged
    ``None`` both near corners are rejected and the rewrite detours."""
    g = _dogleg([(a, b) for a, b in _STUB])
    assert _total_len(g) > 6.35 + 1e-6, [(w.a, w.b) for w in g.wires]


def test_a_same_net_stub_is_ridden_not_detoured():
    """With the stub carrying its net the L via (5.08, 1.27) is a same-net
    collinear, and the 6.35 mm L wins over any detour."""
    g = _dogleg([(a, b, "VCC") for a, b in _STUB])
    assert abs(_total_len(g) - 6.35) < 1e-6, [(w.a, w.b) for w in g.wires]
    pts = {w.a for w in g.wires} | {w.b for w in g.wires}
    assert _PIN in pts and _CORNER in pts


def test_a_foreign_net_stub_is_still_avoided():
    """Net-tagging must not weaken the guard for a stub of ANOTHER net."""
    g = _dogleg([(a, b, "GND") for a, b in _STUB])
    assert _total_len(g) > 6.35 + 1e-6, [(w.a, w.b) for w in g.wires]
