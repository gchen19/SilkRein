"""SR-3287: the emit's grid snap must never lay one net's run on another net's wire.

The pipeline routes and scores on raw coordinates; ``_snap_endpoint`` rounds each wire
end to the 1.27 mm grid on its own. Two nets' runs a fraction of a grid step apart in
the raw frame could land on one grid line and ship a LETHAL ``inter_net_wire_overlap``.
"""
from __future__ import annotations

from silkroute.schematic.authoring.sch_gd.ir import WireSeg
from silkroute.schematic.authoring.sch_gd.serialize_grid import _snap_endpoint


def _collinear(s, t, eps: float = 0.05) -> bool:
    """Axis-aligned ``s`` and ``t`` on one line, sharing more than ``eps`` mm."""
    (a, b), (c, d) = s, t
    for ax in (0, 1):
        o = 1 - ax
        if abs(a[o] - b[o]) < 1e-6 and abs(c[o] - d[o]) < 1e-6 and abs(a[o] - c[o]) < 1e-6:
            lo = max(min(a[ax], b[ax]), min(c[ax], d[ax]))
            hi = min(max(a[ax], b[ax]), max(c[ax], d[ax]))
            if hi - lo > eps:
                return True
    return False


_TIPS = {(180.34, 134.62), (180.34, 139.7), (196.85, 104.14), (196.85, 109.22)}
# sc16is752 (SR-3000 round 3): R2-3 left RTSB's jog on the off-grid midpoint x = 188.595 of
# pins 6.5 grid steps apart; a later pass put TXB's jog on 187.96, 0.635 mm away raw.
_WIRES = [
    WireSeg((180.34, 134.62), (187.96, 134.62), "TXB"),
    WireSeg((187.96, 134.62), (187.96, 104.14), "TXB"),
    WireSeg((187.96, 104.14), (196.85, 104.14), "TXB"),
    WireSeg((180.34, 139.7), (188.595, 139.7), "RTSB"),
    WireSeg((188.595, 139.7), (188.595, 109.22), "RTSB"),
    WireSeg((188.595, 109.22), (196.85, 109.22), "RTSB"),
]


def test_the_plain_snap_merges_the_sc16is752_jogs():
    """The defect itself: snapping each end on its own lays RTSB's jog on TXB's."""
    plain = [(_snap_endpoint(w.a, _TIPS), _snap_endpoint(w.b, _TIPS)) for w in _WIRES]
    assert _collinear(plain[1], plain[4])


def test_the_snap_never_lays_one_nets_run_on_anothers():
    """The off-grid run takes the grid line on its other side, every end of that net at
    that raw coordinate moves with it, and a sheet the snap merges nothing on is as was."""
    from silkroute.schematic.authoring.sch_gd.serialize_grid import snap_wire_ends

    plain = [(_snap_endpoint(w.a, _TIPS), _snap_endpoint(w.b, _TIPS)) for w in _WIRES]
    ends = snap_wire_ends(_WIRES, _TIPS)
    assert not any(_collinear(ends[i], ends[j]) for i in range(3) for j in range(3, 6))
    assert ends[:3] == plain[:3]
    assert ends[4] == ((189.23, 139.7), (189.23, 109.22))
    assert ends[3][1] == ends[4][0] and ends[4][1] == ends[5][0]     # still one run
    assert ends[3][0] == plain[3][0] and ends[5][1] == plain[5][1]   # pin tips exact
    assert snap_wire_ends(_WIRES[:3], _TIPS) == plain[:3]
    assert snap_wire_ends(_WIRES[3:], _TIPS) == plain[3:]


def test_both_emit_call_sites_use_the_net_aware_snap():
    """The written wires and the SR-2179 flag-attach segments both go through it."""
    import inspect

    from silkroute.schematic.authoring.sch_gd import serialize_emit

    src = inspect.getsource(serialize_emit)
    assert src.count("snap_wire_ends(geometry.wires") == 2
    assert "_snap_endpoint(w.a" not in src
