"""SR-3138 — the feedback divider's lane arrangement beside a fine-pitch pin column.

``fb_divider`` used to pick its column from four taps against a pool that read
the pre-pass placement. Beside a 2.54 mm pin column the rows either side of FB
carry their own two-pin parts, stood VERTICALLY across those rows by
``pin_anchor`` and the decoupler, and no tap could be clear:

  * tps56a37 shipped the PG wire across the divider's R2 lead (SR-3140): R4, the
    PG pull-up, stood outboard of the column;
  * tps7h4012's column stood on the SS_TR / COMP rows.

``fb_lane`` seats each row neighbour in line on its own row first, then
chooses the column past them, outward, against the live pool. These tests pin
that on the two carriers, and that a fixture whose first tap was already clear
enough (tps61235) keeps it.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.layer1_geometry import orient
from kicad_mcp.authoring.sch_gd.layer2_templates import fb_lane, pose_corridor
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

#: tps56a37's recorded combo.
_TPS56A37 = {"decap_anchor": True, "fb_divider": True, "pin_anchor": True}


@pytest.fixture(scope="module")
def tps56a37():
    return _run_once(load_spec("tps56a37"), **_TPS56A37)


def _pin(res, ref, pad):
    x, y = pin_world_position(res.parts[ref], pad, res.catalog)
    return round(x, 2), round(y, 2)


def _touch(a, b, c, d) -> bool:
    """Two axis-aligned segments share a point."""
    ax0, ax1 = sorted((a[0], b[0]))
    ay0, ay1 = sorted((a[1], b[1]))
    cx0, cx1 = sorted((c[0], d[0]))
    cy0, cy1 = sorted((c[1], d[1]))
    eps = 1e-6
    return (ax0 <= cx1 + eps and cx0 <= ax1 + eps
            and ay0 <= cy1 + eps and cy0 <= ay1 + eps)


# --- the search family ---------------------------------------------------------

def test_the_tap_family_starts_where_the_corridor_search_did_and_reaches_outward():
    taps = fb_lane.tap_lengths()
    assert taps[:4] == pose_corridor._TAP_LENGTHS
    assert taps == tuple(sorted(taps)) and taps[-1] == pytest.approx(44.45)


def test_a_glyph_pins_ray_is_cut_back_to_its_glyph():
    """``pose_corridor`` reserves a 15.24 mm ray for every pin; a ground pin
    gets a glyph beside it and nothing further."""
    tip = (8.73, 18.73, 11.27, 21.27)            # keepout box of a pin at (10, 20)
    ray = (9.95, 19.95, 10.05, 35.29)            # 15.24 mm, downward
    clipped = fb_lane._clip_ray(ray, tip)
    assert clipped == pytest.approx((9.95, 19.95, 10.05, 20.0 + fb_lane._GLYPH_STUB))


# --- tps56a37: one lane per row ------------------------------------------------

@pytest.mark.parametrize("ref, pad, ic_pad", [("R4", "1", "4"), ("C6", "1", "5"),
                                               ("C2", "1", "1")])
def test_tps56a37_row_neighbours_sit_in_line_on_their_own_rows(tps56a37, ref, pad, ic_pad):
    """R4 (PG pull-up), C6 (soft-start) and C2 (VIN bypass) each lie on the row
    of the pin they serve, pin-side pad facing it, between the pin tips and
    the divider column."""
    res = tps56a37
    tip = _pin(res, "U1", ic_pad)
    near = _pin(res, ref, pad)
    far = _pin(res, ref, "2" if pad == "1" else "1")
    assert near[1] == tip[1] == far[1], f"{ref} is not in line on U1.{ic_pad}'s row"
    col_x = res.parts["R2"].at_mm[0]
    assert col_x < far[0] < near[0] < tip[0], (
        f"{ref} does not stand between the pin tips and the column: "
        f"column {col_x}, far pad {far}, near pad {near}, pin {tip}")


def test_tps56a37_pg_does_not_touch_the_feedback_net(tps56a37):
    """SR-3140: the PG wire crossed the divider's R2 lead, split at the crossing
    point so no scorer counted it. With R4 on the pin side of the column no PG
    wire shares a point with any FB wire."""
    wires = tps56a37.geometry.wires
    pg = [w for w in wires if w.net == "PG"]
    fb = [w for w in wires if w.net == "FB"]
    assert pg and fb
    hits = [(p.a, p.b, f.a, f.b) for p in pg for f in fb if _touch(p.a, p.b, f.a, f.b)]
    assert not hits, f"PG touches FB at {hits}"


def test_tps56a37_the_tap_is_one_straight_run_to_a_column_past_the_seats(tps56a37):
    res = tps56a37
    fb_tip = _pin(res, "U1", "2")
    r1, r2 = res.parts["R1"].at_mm, res.parts["R2"].at_mm
    assert r1[0] == r2[0], "R1 and R2 are not one column"
    assert r1[1] < fb_tip[1] < r2[1], "the column does not straddle the FB row"
    for ref in ("R4", "C6", "C2"):
        xs = [_pin(res, ref, p)[0] for p in ("1", "2")]
        assert r1[0] < min(xs), f"the column stands inside {ref}'s lane"


def test_tps56a37_seated_caps_are_held_against_the_cap_movers(tps56a37):
    """A seated cap is drawn with a wire to its pin; the decap spread, the
    pin-field eviction and the legibility refine move a cap without its wire.
    The seats join ``lane_owned``, which all three respect."""
    assert {"C6", "C2"} <= set(tps56a37.lane_owned)


# --- a first tap that was clear enough stays ------------------------------------

def test_tps61235_keeps_the_shortest_tap():
    """The outward family has a fully clear tap 41.9 mm out on tps61235; the
    first one grazes (cost 0.67). A graze is not worth a longer tap: the
    column stays one ``_TAP_LENGTHS[0]`` past the FB pin, as shipped."""
    res = _run_once(load_spec("tps61235"), fb_divider=True, power_glyph_avoid_pierce=True)
    tip = _pin(res, "U1", "6")
    assert res.parts["R5"].at_mm[0] == pytest.approx(tip[0] + pose_corridor._TAP_LENGTHS[0])
    assert res.parts["R6"].at_mm[0] == pytest.approx(tip[0] + pose_corridor._TAP_LENGTHS[0])


# --- the orient gate's caption metric --------------------------------------------

def test_the_caption_metric_is_only_added_under_fb_divider():
    """Without the column the gate's metric tuple is the six it was."""
    assert orient.own_body_metric({})(object()) == ()
    assert orient.own_body_metric({"fb_divider": False})(object()) == ()
    # with it, one count is appended; an unmeasurable build counts 0
    assert orient.own_body_metric({"fb_divider": True})(object()) == (0,)
