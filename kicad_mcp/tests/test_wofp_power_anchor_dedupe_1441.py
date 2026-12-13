"""SR-1441 — ``wire_over_foreign_pin`` counts once per VISIBLE pin, not once per
coincident ``PIN_TIP`` obstacle.

A rail glyph and its ``power:PWR_FLAG`` are *required* to sit at the same anchor
(``power:GND`` + ``power:PWR_FLAG`` are required together — ERC's
``power_pin_not_driven`` needs a ``power_out`` pin on each power net), and the pool
names a power pin from its NET rather than its reference, so both register a
``PIN_TIP`` with the IDENTICAL name at the IDENTICAL point. Counting both made one
wire passing one visible pin score **2**.

That number is not diagnostic-only: it is one of the four dimensions of the shared
lever-acceptance guard ``selection._override_holds`` (``(wofp, wops, wtb, wob)``, via
``scoring._orient_override_metrics``), so every power anchor used to be priced at
double an ordinary IC pin.

Measured on ``bus_with_third_consumer`` (shipped combo + ``label_outward_justify``),
serialized in the legibility floor's frame: both ``foreign_pin_locs`` entries were
byte-identical — wire ``(90.17, 109.22) → (95.25, 109.22)`` against ``#PWR_VCC.1`` at
``(92.71, 109.22)`` — from the ``power:VCC`` glyph (``#PWR_2_VCC``) and its
``power:PWR_FLAG`` (``#PWR_flag_VCC``). wofp 2 → 1 under this fix.
"""
from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_pin_tip_obstacle,
)
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
    detect_wire_hygiene,
)

# A wire that passes THROUGH (5.0, 0.0) without terminating there.
_SEGS = [((0.0, 0.0), (10.0, 0.0))]
_ANCHOR = (5.0, 0.0)


def _pool(*tips):
    pool = ObstaclePool()
    for uuid, ref, pin, at in tips:
        pool.add(make_pin_tip_obstacle(uuid, ref, pin, at))
    return pool


def test_coincident_same_name_pin_tips_count_once():
    """The glyph + its mandatory PWR_FLAG at one anchor are ONE visible pin."""
    # Both obstacles carry the same NET-derived name, as the pool builds them.
    pool = _pool(("uuid-glyph/pwrpin", "#PWR_VCC", "1", _ANCHOR),
                 ("uuid-flag/pwrpin", "#PWR_VCC", "1", _ANCHOR))
    rep = detect_wire_hygiene(pool=pool, segs=_SEGS)
    assert rep.wire_over_foreign_pin == 1, (
        f"one wire over one power anchor must count 1, got "
        f"{rep.wire_over_foreign_pin} (locs={rep.foreign_pin_locs})")
    assert len(rep.foreign_pin_locs) == 1


def test_single_pin_still_counts_one():
    """Non-vacuity: the dedupe must not have zeroed the detector. The SAME
    geometry with only the glyph (no flag) is the control, and still counts 1."""
    pool = _pool(("uuid-glyph/pwrpin", "#PWR_VCC", "1", _ANCHOR))
    rep = detect_wire_hygiene(pool=pool, segs=_SEGS)
    assert rep.wire_over_foreign_pin == 1, rep.foreign_pin_locs


def test_distinct_coincident_pins_are_not_collapsed():
    """The dedupe is keyed on (name, point), NOT on point alone. Two DIFFERENT
    pins that happen to be coincident are a real defect — two parts' pins landing
    on the same coordinate — and must stay counted separately."""
    pool = _pool(("uuid-u1/pin", "U1", "3", _ANCHOR),
                 ("uuid-u2/pin", "U2", "7", _ANCHOR))
    rep = detect_wire_hygiene(pool=pool, segs=_SEGS)
    assert rep.wire_over_foreign_pin == 2, (
        f"two distinct pins at one point must both count, got "
        f"{rep.wire_over_foreign_pin} (locs={rep.foreign_pin_locs})")


def test_same_name_at_different_points_are_not_collapsed():
    """The other half of the key: one name appearing at two SEPARATE points is
    two pins, and a wire passing both counts both."""
    pool = _pool(("uuid-a/pwrpin", "#PWR_VCC", "1", (3.0, 0.0)),
                 ("uuid-b/pwrpin", "#PWR_VCC", "1", (7.0, 0.0)))
    rep = detect_wire_hygiene(pool=pool, segs=_SEGS)
    assert rep.wire_over_foreign_pin == 2, (
        f"same-named pins at different points are distinct, got "
        f"{rep.wire_over_foreign_pin} (locs={rep.foreign_pin_locs})")


def test_own_endpoint_exemption_survives_the_dedupe():
    """A wire that legitimately TERMINATES on the anchor is not "over" it — the
    endpoint exemption must still apply after deduping (both coincident tips are
    the wire's own endpoint, so neither may be counted)."""
    pool = _pool(("uuid-glyph/pwrpin", "#PWR_VCC", "1", (10.0, 0.0)),
                 ("uuid-flag/pwrpin", "#PWR_VCC", "1", (10.0, 0.0)))
    rep = detect_wire_hygiene(pool=pool, segs=_SEGS)
    assert rep.wire_over_foreign_pin == 0, rep.foreign_pin_locs
