"""Phase 4g step 2 — :func:`find_pwr_flag_position` unit tests.

The legacy emitter placed every PWR_FLAG at ``rail_anchor + (PIN_STUB_LENGTH, 0)``,
which lands inside the pin_text keepout of any chip whose pins point LEFT.
The candidate-search helper tries outward / perpendicular candidates first,
falling back to +X only when nothing clears.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.constants import PIN_STUB_LENGTH
from kicad_mcp.authoring.sch.power_symbols import find_pwr_flag_position


def test_pwr_flag_no_obstacles_picks_outward_first():
    """With X-axis outward AND nothing in the way, past-arrow-tip
    candidate (1) wins — the connecting wire grazes the rail's bbox
    edge harmlessly. (For Y-axis outward, past-arrow-tip is rejected
    by the bisect-own-glyph check; perpendicular wins instead — see
    :func:`test_pwr_flag_y_axis_outward_picks_perpendicular`.)"""
    rail_anchor = (50.0, 50.0)
    rail_outward = (-1.0, 0.0)  # rail points LEFT (e.g. SOIC-8 pin)
    pos, _rot, cleared = find_pwr_flag_position(
        rail_anchor, rail_outward,
        obstacles=[], body_bboxes=[],
        stub_length=PIN_STUB_LENGTH,
    )
    assert cleared is True
    expected = (50.0 - 2 * PIN_STUB_LENGTH, 50.0)
    assert abs(pos[0] - expected[0]) < 1e-6
    assert abs(pos[1] - expected[1]) < 1e-6


def test_pwr_flag_y_axis_outward_picks_perpendicular():
    """For Y-axis rail_outward (rotated chip), the past-arrow-tip
    wire would run ALONG the rail's glyph extent axis — wire bisects
    the glyph visually. The bisect-own-glyph check rejects this
    candidate; perpendicular wins instead."""
    rail_anchor = (50.0, 50.0)
    rail_outward = (0.0, -1.0)  # rotated chip rail
    pos, _rot, cleared = find_pwr_flag_position(
        rail_anchor, rail_outward,
        obstacles=[], body_bboxes=[],
        stub_length=PIN_STUB_LENGTH,
    )
    assert cleared is True
    # CW of (0, -1) in screen coords: (oy, -ox) = (-1, 0) → flag
    # at rail.x - PIN_STUB_LENGTH (LEFT of rail). Past-arrow-tip
    # would have put it at (50, 50 - 2*stub) = vertically below the
    # rail anchor, bisecting the rail glyph axis.
    assert abs(pos[0] - (50.0 - PIN_STUB_LENGTH)) < 1e-6
    assert abs(pos[1] - 50.0) < 1e-6


def test_pwr_flag_outward_blocked_falls_through_to_perp():
    """X-axis outward with the past-arrow-tip position blocked by a
    body: falls through to perpendicular (CW)."""
    rail_anchor = (50.0, 50.0)
    rail_outward = (-1.0, 0.0)
    # Body sitting where candidate (1) (past arrow tip = LEFT) lands.
    outward_body = (50.0 - 2 * PIN_STUB_LENGTH - 1.0, 49.0,
                    50.0 - 2 * PIN_STUB_LENGTH + 1.0, 51.0)
    pos, _rot, cleared = find_pwr_flag_position(
        rail_anchor, rail_outward,
        obstacles=[outward_body], body_bboxes=[outward_body],
        stub_length=PIN_STUB_LENGTH,
    )
    assert cleared is True
    # CW of (-1, 0) in screen coords (Y-down right-hand rotation):
    # (oy, -ox) = (0, 1) → flag at (50, 50 + stub).
    assert abs(pos[0] - 50.0) < 1e-6
    assert abs(pos[1] - (50.0 + PIN_STUB_LENGTH)) < 1e-6


def test_pwr_flag_wire_crossing_body_rejects_candidate():
    """A candidate whose connecting WIRE (from rail_anchor to flag)
    cuts through a chip body must be rejected even when the flag's
    own bbox is clear. This is the regression that surfaced in
    decoupler_chain during the first Step 2 ship — the candidate
    landed in clear space PAST a body but the wire to it cut the
    body interior."""
    rail_anchor = (50.0, 50.0)
    rail_outward = (-1.0, 0.0)  # rail points LEFT
    # Body sitting between rail_anchor and candidate (1)'s position
    # (which would be at x = 50 - 2 * PIN_STUB_LENGTH = 39.84).
    # Body sits at x in [42, 46] — the connecting wire (horizontal
    # from rail anchor to flag) passes through it.
    blocking_body = (42.0, 49.0, 46.0, 51.0)
    pos, _rot, cleared = find_pwr_flag_position(
        rail_anchor, rail_outward,
        obstacles=[blocking_body], body_bboxes=[blocking_body],
        stub_length=PIN_STUB_LENGTH,
    )
    assert cleared is True
    # Should pick a perpendicular candidate whose wire doesn't cross
    # the body. CW of (-1, 0) = (0, 1) → flag at (50, 50 + stub).
    # CCW of (-1, 0) = (0, -1) → flag at (50, 50 - stub).
    # Either is acceptable as long as the wire doesn't cross the body.
    assert pos[0] == 50.0
    assert pos[1] in (50.0 + PIN_STUB_LENGTH, 50.0 - PIN_STUB_LENGTH)


def test_pwr_flag_all_blocked_falls_back_with_cleared_false():
    """When every candidate collides, return the +X fallback with
    ``cleared=False`` so the caller can warn. The audit will surface
    the visible bug from the resulting render — the fallback is a
    best-effort 'put it somewhere' rather than 'put it nowhere'."""
    rail_anchor = (50.0, 50.0)
    rail_outward = (0.0, -1.0)
    # Big body covering every candidate position.
    huge = (30.0, 30.0, 70.0, 70.0)
    pos, _rot, cleared = find_pwr_flag_position(
        rail_anchor, rail_outward,
        obstacles=[huge], body_bboxes=[huge],
        stub_length=PIN_STUB_LENGTH,
    )
    assert cleared is False
    # Legacy +X fallback position.
    assert abs(pos[0] - (50.0 + PIN_STUB_LENGTH)) < 1e-6
    assert abs(pos[1] - 50.0) < 1e-6


def test_pwr_flag_pin_text_only_obstacle_picks_clear_candidate():
    """Pin_text bboxes are HARD for flag PLACEMENT (the flag bbox
    must not overlap them) but NOT for the wire crossing check (the
    wire may run over pin_text on its way to the flag, since pin
    text isn't a physical body)."""
    rail_anchor = (50.0, 50.0)
    rail_outward = (0.0, -1.0)
    # Pin_text covering candidate (1).
    pin_text = (49.0, 50.0 - 2 * PIN_STUB_LENGTH - 1.0,
                51.0, 50.0 - 2 * PIN_STUB_LENGTH + 1.0)
    pos, _rot, cleared = find_pwr_flag_position(
        rail_anchor, rail_outward,
        obstacles=[pin_text], body_bboxes=[],
        stub_length=PIN_STUB_LENGTH,
    )
    assert cleared is True
    # Should pick a perpendicular candidate (CW: 50 - stub, 50).
    assert pos != (50.0, 50.0 - 2 * PIN_STUB_LENGTH)
