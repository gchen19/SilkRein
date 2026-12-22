"""SR-3516 / SR-3496 — two geometric refusals no lens prices.

* ``sch_gd/seat_text``: a lane move may not put the moved part's own text
  (reference, value, the labels on its pads) on an IC's pin names. tps61088
  with the honest crossing count on: R4 seated in U1's pin-name column.
* ``sch_gd/lead_clear``: the comb is no improvement when it stands one cap's
  lead in its neighbour's body. tps546c25: C10 and C11 in one column a row
  apart; ams1117 is the small carrier of the same pose.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkroute.parts.authoring.pcb.spec_parse import parse_spec
from silkroute.schematic.authoring.sch_gd import lead_clear, open_lanes, seat_text
from silkroute.schematic.authoring.sch_gd import registry_levers as rl
from silkroute.schematic.authoring.sch_gd.layer1_geometry import same_ink
from silkroute.schematic.authoring.sch_gd.verification import golden
from silkroute.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once

# --- seat_text ---------------------------------------------------------------

#: The pick the lane search works from on tps61088 with the honest count on,
#: and the seat it kept before SR-3516 (R4 at U1's FSW pin).
_PICK = {"decap_anchor": True, "port_labels": True, "derake_body_ride": True}
_SEAT = "R4:-33.02,-35.56"


def test_the_moved_parts_are_the_ones_whose_seed_changes():
    cur = {"open_lanes": "C3:0,2.54;R5:2.54,0"}
    assert seat_text.moved_refs({"open_lanes": "C3:0,2.54;R5:5.08,0;R9:0,-2.54"}, cur) \
        == {"R5", "R9"}
    assert seat_text.moved_refs({"open_lanes": "0"}, cur) == {"C3", "R5"}
    assert seat_text.moved_refs(cur, dict(cur)) == frozenset()
    assert seat_text.moved_refs({}, {"open_lanes": "0"}) == frozenset()


def test_a_name_is_grown_along_its_reading_direction_only():
    name = (10.0, 10.0, 14.0, 11.8)
    assert seat_text._hit((14.5, 10.2, 17.0, 11.5), name, 0)        # runs on from its end
    assert not seat_text._hit((14.0 + seat_text.CLEAR_MM + 0.1, 10.2, 18.0, 11.5), name, 0)
    assert not seat_text._hit((10.0, 12.3, 14.0, 14.1), name, 0)    # the next row up
    assert seat_text._hit((10.5, 12.3, 11.5, 14.1), (10.0, 6.0, 11.8, 12.0), 90)


@pytest.fixture
def honest_count(monkeypatch):
    monkeypatch.setattr(same_ink, "COUNT_ON_DRAWN_LINE", True)


def _tps61088():
    spec = golden.load_spec("tps61088")
    return spec, parse_spec(spec, strict=False)


def test_r4_seated_in_the_pin_name_column_is_found_and_refused(honest_count, monkeypatch):
    spec, circuit = _tps61088()
    seated, bare = {**_PICK, "open_lanes": _SEAT}, {**_PICK, "open_lanes": "0"}
    hits = seat_text.on_pin_names(golden.emit_fixed("tps61088", seated), {"U1"}, {"R4"})
    # #443: R4's Reference no longer counts — the ship-frame strip caption repair
    # moves it out of U1's name column; its body and FSW label are still seated there.
    assert sorted(hits) == [("R4", "FSW", "VIN"), ("R4", "SW", "SW")]
    assert seat_text.on_pin_names(golden.emit_fixed("tps61088", bare), {"U1"}, {"R4"}) == []
    assert seat_text.refuses(spec, circuit, seated, bare)
    assert not seat_text.refuses(spec, circuit, bare, bare)         # nothing moved
    monkeypatch.setattr(seat_text, "ENABLED", False)
    assert not seat_text.refuses(spec, circuit, seated, bare)


def test_the_step_refusal_names_the_text_when_every_other_check_passes(honest_count,
                                                                         monkeypatch):
    spec, circuit = _tps61088()
    seated, bare = {**_PICK, "open_lanes": _SEAT}, {**_PICK, "open_lanes": "0"}
    trial = (seated, open_lanes.shipped(spec, seated))
    current = (bare, open_lanes.shipped(spec, bare))
    ctx = SimpleNamespace(spec=spec, circuit=circuit)
    area = open_lanes.ink_area(current[1])
    assert open_lanes.step_refusal(ctx, trial, current, area) \
        == "puts the moved part's text on an IC's pin names"
    monkeypatch.setattr(seat_text, "ENABLED", False)
    assert open_lanes.step_refusal(ctx, trial, current, area) is None


@pytest.mark.parametrize("fx,combo", [
    # the lane moves main ships today: none of them puts text on a pin name
    ("i2c_bidir_ports", {"open_lanes": "R1:-24.13,24.13", "port_labels": True}),
    ("tps25810", {"decap_anchor": True, "derake_body_ride": True, "label_outward_justify": True,
                  "open_lanes": "R2:0,-2.54", "port_labels": True,
                  "power_glyph_avoid_pierce": True}),
])
def test_the_lane_moves_main_ships_are_not_refused(fx, combo):
    spec = golden.load_spec(fx)
    # refuses() reads an emit it cannot make as a refusal; emit first, so a vendor
    # symbol this checkout does not redistribute skips here (conftest, #131).
    golden.emit_shipped(spec, combo)
    assert not seat_text.refuses(spec, parse_spec(spec, strict=False), combo,
                                 {**combo, "open_lanes": "0"})


# --- lead_clear ----------------------------------------------------------------

def test_a_lead_beside_a_body_is_not_through_it():
    box = (10.0, 10.0, 14.0, 12.0)
    assert lead_clear._crosses((12.0, 6.0), (12.0, 16.0), box)
    assert not lead_clear._crosses((14.0, 6.0), (14.0, 16.0), box)   # along the edge
    assert not lead_clear._crosses((12.0, 6.0), (12.0, 10.0), box)   # ends on the edge
    assert not lead_clear._crosses((16.0, 6.0), (16.0, 16.0), box)


def test_the_comb_that_stacks_two_caps_is_no_improvement(monkeypatch):
    spec = golden.load_spec("ams1117")
    base = ({}, cached_run_once(spec, {}))
    comb = ({"comb_planner": True}, cached_run_once(spec, {"comb_planner": True}))
    assert lead_clear.leads_through_bodies(base[1]) == []
    assert lead_clear.leads_through_bodies(comb[1]) == [("C1", "C2"), ("C2", "C1")]
    assert lead_clear.comb_stacks(comb, base) and not lead_clear.comb_stacks(base, comb)
    # the lever's improvement: the short count falls (slots 5 and 6), and still no
    cand = (*comb, 0.0, (0, 0, 0, 0), None, 0, 0)
    chosen = (*base, 0.0, (1, 0, 0, 0), None, 1, 0)
    assert rl._comb_improves(SimpleNamespace(), cand, chosen) is False
    monkeypatch.setattr(lead_clear, "ENABLED", False)
    assert rl._comb_improves(SimpleNamespace(), cand, chosen) is True
