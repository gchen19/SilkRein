"""SR-2845 — the legibility refine does not nudge a decoupler into the first stub tier
of another part's placed power glyph.

solar_charger_full ``sheet_p1``: U5 (TPS25810) has ``+5V`` on IN pins 2, 3, 4 and 6
of its left edge, pin tips at x = 193.04. The power placer put their glyphs down
with C15 at (189.23, -149.86), above the rows. The refine then moved C15 by
``spread_y (+0.00, +3.81)`` and ``drop_x (-1.27, +0.00)`` to (187.96, -146.05),
between the rows of pins 2 and 3. Its gate accepted both on cost; the glyph passes
that run next redrew the chip's arrows around the cap.

The full sheet takes minutes to build, so these are the decision on the sheet's
own numbers (in-memory frame, mm); the sheet's before/after is in the PR.
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import legibility_refine as lr
from kicad_mcp.authoring.sch_gd.layer1_geometry import refine_stub_zone as rsz

# U5's four +5V glyph pins, as the placer left them.
_U5 = [
    PowerSym(at=(193.04, -147.32), net="+5V", outward=(-1.0, 0.0),
             sym_at=(190.5, -147.32), stub=[(193.04, -147.32), (190.5, -147.32)]),
    PowerSym(at=(193.04, -144.78), net="+5V", outward=(-1.0, 0.0),
             sym_at=(190.5, -142.24),
             stub=[(193.04, -144.78), (190.5, -144.78), (190.5, -142.24)]),
    PowerSym(at=(193.04, -139.7), net="+5V", outward=(-1.0, 0.0),
             sym_at=(193.04, -139.7), stub=[]),
    PowerSym(at=(193.04, -129.54), net="+5V", outward=(-1.0, 0.0),
             sym_at=(190.5, -129.54), stub=[(193.04, -129.54), (190.5, -129.54)]),
]
_HALF_W, _HALF_H = 2.032, 0.762          # Device:C plates, rot 0


def _c15_body(at):
    return (at[0] - _HALF_W, at[1] - _HALF_H, at[0] + _HALF_W, at[1] + _HALF_H)


def test_zone_is_the_first_tier_outward_of_the_pin():
    assert rsz.stub_zone(_U5[0]) == (193.04 - 3.81, -147.32 - 1.27, 193.04, -147.32 + 1.27)
    up = PowerSym(at=(10.0, 20.0), net="GND", outward=(0.0, 1.0))
    assert rsz.stub_zone(up) == (10.0 - 1.27, 20.0, 10.0 + 1.27, 20.0 + 3.81)
    assert rsz.stub_zone(PowerSym(at=(0.0, 0.0), net="GND", outward=(0.0, 0.0))) is None


def test_solar_c15_where_the_placer_saw_it_is_in_no_zone():
    assert rsz.zones_under(_c15_body((189.23, -149.86)), _U5) == 0


def test_solar_c15_first_nudge_enters_the_zones_of_pins_2_and_3():
    assert rsz.zones_under(_c15_body((189.23, -146.05)), _U5) == 2
    # where the refine left it on main
    assert rsz.zones_under(_c15_body((187.96, -146.05)), _U5) == 2


def test_a_shared_edge_is_not_inside():
    zone = rsz.stub_zone(_U5[0])
    left_of = (zone[0] - 4.0, zone[1], zone[0], zone[3])
    assert rsz.zones_under(left_of, _U5[:1]) == 0


def test_the_parts_own_glyphs_are_skipped():
    body = _c15_body((189.23, -146.05))
    assert rsz.zones_under(body, _U5, skip=frozenset({id(_U5[0])})) == 1


# --- through the pass's own two calls ---------------------------------------------


def _pass(at, monkeypatch, own=()):
    """A ``_RefinePass`` over U5's glyphs (+ ``own``, glyphs on the cap's pins) with
    the cap body at ``state['at']``."""
    geo = Geometry()
    geo.power_symbols = [*_U5, *own]
    state = {"at": at}
    r = lr._RefinePass(geo, {}, None, SimpleNamespace(nets=[]), None, frozenset(), None,
                       2.54, 2.54, 40, frozenset(), False, (), Diagnostics())
    monkeypatch.setattr(r, "body_bbox", lambda ref: _c15_body(state["at"]))
    monkeypatch.setattr(r, "cap_pins_with_net", lambda ref: [
        ((state["at"][0], state["at"][1] - 3.81), "+5V"),
        ((state["at"][0], state["at"][1] + 3.81), "GND")])
    return r, state


def test_the_nudge_main_took_is_refused(monkeypatch):
    r, state = _pass((189.23, -149.86), monkeypatch)
    base = r._stub_zone_baseline("C15")
    assert base[1] == 0
    state["at"] = (189.23, -146.05)                       # spread_y (+0.00, +3.81)
    assert r._enters_stub_zone("C15", base, "spread_y", (0.0, 3.81))
    assert r.n_zone_vetoes == 1
    recs = [d for d in r.diag.records if d.rule == "power_stub_zone"]
    assert len(recs) == 1 and recs[0].subject == "C15" and recs[0].decision == "vetoed"
    # the same candidate offered again on a later iteration: counted, recorded once
    assert r._enters_stub_zone("C15", base, "spread_y", (0.0, 3.81))
    assert r.n_zone_vetoes == 2
    assert len([d for d in r.diag.records if d.rule == "power_stub_zone"]) == 1


def test_a_nudge_that_stays_clear_is_allowed(monkeypatch):
    r, state = _pass((189.23, -149.86), monkeypatch)
    base = r._stub_zone_baseline("C15")
    state["at"] = (186.69, -149.86)                       # spread_x (-2.54, +0.00)
    assert not r._enters_stub_zone("C15", base, "spread_x", (-2.54, 0.0))
    assert r.n_zone_vetoes == 0


def test_a_cap_placed_in_a_zone_may_move_within_it_or_out(monkeypatch):
    r, state = _pass((187.96, -146.05), monkeypatch)
    base = r._stub_zone_baseline("C15")
    assert base[1] == 2
    state["at"] = (189.23, -146.05)                       # still the same two zones
    assert not r._enters_stub_zone("C15", base, "drop_x", (1.27, 0.0))
    state["at"] = (189.23, -149.86)                       # out
    assert not r._enters_stub_zone("C15", base, "spread_y", (0.0, -3.81))


def test_the_caps_own_glyph_zone_does_not_count(monkeypatch):
    """A glyph on the cap's own pin rides the nudge; its zone is the cap's."""
    own = PowerSym(at=(189.23, -146.05), net="GND", outward=(1.0, 0.0))
    r, _ = _pass((189.23, -149.86), monkeypatch, own=[own])
    riders, zones0 = r._stub_zone_baseline("C15")
    assert id(own) in riders and zones0 == 0
    foreign = PowerSym(at=(189.23, -146.05), net="+3V3", outward=(1.0, 0.0))
    r2, _ = _pass((189.23, -149.86), monkeypatch, own=[foreign])
    assert id(foreign) not in r2._stub_zone_baseline("C15")[0]


def test_the_switch_restores_the_old_gate(monkeypatch):
    monkeypatch.setattr(rsz, "ENABLED", False)
    r, state = _pass((189.23, -149.86), monkeypatch)
    base = r._stub_zone_baseline("C15")
    state["at"] = (189.23, -146.05)
    assert not r._enters_stub_zone("C15", base, "spread_y", (0.0, 3.81))
