"""SR-408: the power-rail router must never SNAKE a rail down a dense part's
pin-name column. Unit-tests ``_rail_rides_pin_band`` directly on the measured
signal_bus_crossing geometry; the fixture-level ratchet lives in
``test_sch_gd_scaffold.py`` (``_WIRE_OVER_PIN_TEXT_CEIL['signal_bus_crossing']``,
walked 16 → 12 by this fix).

The veto is deliberately a MULTI-ROW test (>= 2 pin rows crossed by a
non-terminal in-band segment): a single-row elbow corner is a normal rail
shape, and vetoing it was measured to flip diff_pair_mirror's /
qspi_flash_bootsel's production selection (their per-pin fallback perturbs the
registry guard dims). Only the true pin-column snake fires it.
"""

from __future__ import annotations

from kicad_mcp.authoring.sch_gd._util import _snap_grid
from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import (
    Route,
    _rail_rides_pin_band,
)

# The measured SR-408 scene (pre-centering frame): U1 = Conn_01x08 (mirror y,
# pins facing right, tips at x=115.57), Cmcu below at the tip column. Body
# bbox from the live emit; band = body + 2.54 on each side.
_U1_BODY = (109.22, 93.98, 111.76, 114.30)
_REF_BBOXES = {"U1": _U1_BODY, "Cmcu": (114.808, 119.888, 116.332, 123.952)}
_PIN_COUNT = {"U1": 8, "Cmcu": 2}
# U1 pin tips (right-facing column, 2.54 pitch) as the caller's tip-keepout
# map — (ref, pad) -> tip bbox, mirroring glue's pin_keepout construction.
_KEEP = 1.0
_U1_TIPS = {
    ("U1", str(n)): (115.57 - _KEEP, y - _KEEP, 115.57 + _KEEP, y + _KEEP)
    for n, y in zip(range(1, 9),
                    (95.25, 96.52, 99.06, 101.60, 105.41, 107.95, 110.49,
                     113.03), strict=True)
}

_PIN5 = (115.57, 105.41)      # U1.5 (GND) tip
_CAP2 = (113.665, 121.92)     # Cmcu.2 pad tip
_GRP = [("Cmcu", "2", _CAP2), ("U1", "5", _PIN5)]


def _route(points):
    return Route(points=points, bends=0, length=0.0, clear=True)


def _veto(routes, grp=_GRP, bbs=_REF_BBOXES, counts=_PIN_COUNT, keep=_U1_TIPS):
    return _rail_rides_pin_band(routes, grp, bbs, counts, _snap_grid, keep)


def test_snake_riser_inside_band_is_vetoed():
    """The shipped SR-408 defect: L-corner at the cap-pad x drops the riser
    inside U1's pin band, crossing pins 6/7/8's rows (raking their pin-name
    text the whole way down). Must be vetoed."""
    rt = _route([_CAP2, (113.665, 105.41), _PIN5])
    assert _veto([rt])


def test_single_row_elbow_is_not_vetoed():
    """A short in-band corner crossing only ONE pin row is the normal rail
    elbow (the diff_pair_mirror VCC shape) — vetoing it was measured-harmful
    (selection flip), so it must NOT fire."""
    # Riser from just below pin 4's row to pin 5's, inside the band.
    rt = _route([(113.665, 103.5), (113.665, 105.41), _PIN5])
    grp = [("Cmcu", "2", (113.665, 103.5)), ("U1", "5", _PIN5)]
    assert not _veto([rt], grp=grp)


def test_terminal_approach_through_own_row_is_allowed():
    """A rail whose ONLY band contact is the terminal segment ending at U1's
    own grouped pin is the inevitable approach — not a snake."""
    # Riser outside the band (x=119.38 > band right edge 114.30), then
    # approach the pin along its own row.
    rt = _route([_CAP2, (119.38, 121.92), (119.38, 105.41), _PIN5])
    assert not _veto([rt])


def test_rail_clear_of_all_bands_is_allowed():
    """The U2-side shape (riser far from the band) must keep railing."""
    rt = _route([(172.72, 113.03), (172.72, 105.41), (184.15, 105.41)])
    grp = [("Cdac", "2", (172.72, 113.03)), ("U2", "5", (184.15, 105.41))]
    bbs = {"U2": (187.96, 93.98, 190.5, 114.30),
           "Cdac": (174.498, 110.998, 176.022, 115.062)}
    keep = {("U2", str(n)): (184.15 - _KEEP, y - _KEEP, 184.15 + _KEEP, y + _KEEP)
            for n, y in zip(range(1, 9),
                            (95.25, 96.52, 99.06, 101.60, 105.41, 107.95,
                             110.49, 113.03), strict=True)}
    assert not _veto([rt], grp=grp, bbs=bbs, counts={"U2": 8, "Cdac": 2},
                     keep=keep)


def test_no_dense_parts_never_vetoes():
    rt = _route([_CAP2, (113.665, 105.41), _PIN5])
    assert not _veto([rt], counts={"U1": 2, "Cmcu": 2})


def test_no_pin_info_never_vetoes():
    """With avoid_foreign_pins off the caller has no tip map — legacy railing
    behaviour is preserved verbatim."""
    rt = _route([_CAP2, (113.665, 105.41), _PIN5])
    assert not _veto([rt], keep={})


# --- SR-2013: the band must reach the pin tips ---------------------------------
# The measured rs485_node scene (pre-centering frame): J2 = Conn_02x03_Odd_Even
# (pins 3.81 mm long, tips at x=254.00 and x=266.70), L1 = FerriteBead below
# with pad 1 at x=265.43 — one grid step INSIDE J2's right tip column.
_J2_BODY = (257.81, 74.93, 262.89, 82.55)
_J2_TIPS = {
    ("J2", str(n)): (x - _KEEP, y - _KEEP, x + _KEEP, y + _KEEP)
    for n, (x, y) in zip(range(1, 7),
                         ((254.0, 76.2), (266.7, 76.2), (254.0, 78.74),
                          (266.7, 78.74), (254.0, 81.28), (266.7, 81.28)),
                         strict=True)
}
_J2_PIN2 = (266.7, 76.2)
_L1_PAD1 = (265.43, 90.17)
_J2_GRP = [("L1", "1", _L1_PAD1), ("J2", "2", _J2_PIN2)]
_J2_BBS = {"J2": _J2_BODY, "L1": (264.4, 91.4, 266.4, 96.5)}
_J2_COUNT = {"J2": 6, "L1": 2}


def test_riser_one_grid_inside_long_pin_tips_is_vetoed():
    """SR-2013: body + 2.54 mm ends exactly at x=265.43 on a 3.81 mm-pin
    connector, so the riser at 265.43 sat ON the band edge and was called
    outside it — the rail was drawn down through the stubs of J2.4 and J2.6
    (2 LETHAL wire_over_pin_stub; build_project refused the sheet)."""
    rt = _route([_L1_PAD1, (265.43, 76.2), _J2_PIN2])
    assert _veto([rt], grp=_J2_GRP, bbs=_J2_BBS, counts=_J2_COUNT, keep=_J2_TIPS)


def test_riser_beyond_long_pin_tips_is_allowed():
    """The same pair with the riser one grid step OUTSIDE the tip column is
    the correct rail (it leaves the pin outward and turns beyond the tips)."""
    rt = _route([(267.97, 90.17), (267.97, 76.2), _J2_PIN2])
    grp = [("L1", "1", (267.97, 90.17)), ("J2", "2", _J2_PIN2)]
    assert not _veto([rt], grp=grp, bbs=_J2_BBS, counts=_J2_COUNT, keep=_J2_TIPS)


def test_rail_arriving_along_the_tip_line_is_allowed_despite_float_noise():
    """The measured crystal_load_caps scene (``decap_anchor`` candidate): the
    rail runs above the connector and comes down the tip column to U1.1. The
    tips sit at 138.42999999999998, the rail snaps to 138.43 — the band must
    not call that 2e-14 "inside", or a clean rail falls back to glyphs and the
    selector's pick moves (it did: the registry gate went red)."""
    tip_x = 138.42999999999998
    keep = {("U1", str(n)): (tip_x - _KEEP, y - _KEEP, tip_x + _KEEP, y + _KEEP)
            for n, y in zip(range(1, 9),
                            (101.6, 104.14, 106.68, 109.22, 111.76, 114.3,
                             116.84, 119.38), strict=True)}
    cap = (130.81, 97.78999999999999)
    grp = [("Cvcc", "1", cap), ("U1", "1", (tip_x, 101.6))]
    rt = _route([(130.81, 97.79), (138.43, 97.79), (138.43, 101.6)])
    bbs = {"U1": (142.23999999999998, 100.33, 144.78, 120.65),
           "Cvcc": (129.8, 98.8, 131.8, 103.9)}
    assert not _veto([rt], grp=grp, bbs=bbs, counts={"U1": 8, "Cvcc": 2}, keep=keep)
