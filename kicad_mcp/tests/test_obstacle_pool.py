"""Tests for the unified obstacle pool."""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_label_obstacle,
    make_pin_text_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)


# ----------------------------------------------------------------
# Registration
# ----------------------------------------------------------------


def test_add_and_iter_preserves_insertion_order():
    pool = ObstaclePool()
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    pool.add(make_body_obstacle("b", "U2", (20, 0, 30, 10)))
    pool.add(make_body_obstacle("c", "U3", (40, 0, 50, 10)))
    assert [ob.uuid for ob in pool.iter_obstacles()] == ["a", "b", "c"]


def test_duplicate_uuid_raises():
    pool = ObstaclePool()
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    with pytest.raises(ValueError, match="already registered"):
        pool.add(make_body_obstacle("a", "U2", (20, 0, 30, 10)))


def test_remove_is_idempotent():
    pool = ObstaclePool()
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    pool.remove("a")
    pool.remove("a")  # silent no-op
    pool.remove("never-existed")  # silent no-op
    assert len(pool) == 0


def test_update_preserves_order():
    pool = ObstaclePool()
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    pool.add(make_body_obstacle("b", "U2", (20, 0, 30, 10)))
    pool.update(make_body_obstacle("a", "U1", (5, 5, 15, 15)))
    refs = [ob.uuid for ob in pool.iter_obstacles()]
    assert refs == ["a", "b"]
    assert pool.get("a").bbox == (5, 5, 15, 15)


def test_update_unknown_uuid_raises():
    pool = ObstaclePool()
    with pytest.raises(KeyError):
        pool.update(make_body_obstacle("ghost", "GHOST", (0, 0, 1, 1)))


# ----------------------------------------------------------------
# Collision queries
# ----------------------------------------------------------------


def test_would_collide_finds_overlap():
    pool = ObstaclePool(clear_radius_mm=0.0)
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    assert pool.would_collide((5, 5, 15, 15)) is True
    assert pool.would_collide((20, 20, 30, 30)) is False


def test_would_collide_exclude_uuid():
    pool = ObstaclePool(clear_radius_mm=0.0)
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    pool.add(make_body_obstacle("b", "U2", (20, 0, 30, 10)))
    # Asking about U1's own bbox should not flag U1 when excluded.
    assert pool.would_collide((0, 0, 10, 10), exclude_uuid="a") is False
    assert pool.would_collide((0, 0, 10, 10)) is True


def test_would_collide_exclude_kinds():
    pool = ObstaclePool(clear_radius_mm=0.0)
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    pool.add(make_pin_text_obstacle("p", "PA0", (8, 4, 12, 6), (10, 5)))
    # When asking about labels only, exclude bodies & pin-text.
    assert pool.would_collide(
        (9, 4, 11, 6), exclude_kinds=(Kind.BODY, Kind.PIN_TEXT),
    ) is False


def test_iter_overlaps_yields_in_insertion_order():
    pool = ObstaclePool(clear_radius_mm=0.0)
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    pool.add(make_body_obstacle("b", "U2", (5, 5, 15, 15)))
    pool.add(make_body_obstacle("c", "U3", (8, 8, 18, 18)))
    hits = list(pool.iter_overlaps((9, 9, 11, 11)))
    assert [h.uuid for h in hits] == ["a", "b", "c"]


def test_count_overlaps():
    pool = ObstaclePool(clear_radius_mm=0.0)
    pool.add(make_body_obstacle("a", "U1", (0, 0, 10, 10)))
    pool.add(make_body_obstacle("b", "U2", (5, 5, 15, 15)))
    assert pool.count_overlaps((9, 9, 11, 11)) == 2
    assert pool.count_overlaps((20, 20, 25, 25)) == 0


# ----------------------------------------------------------------
# Resolution
# ----------------------------------------------------------------


def _label_bbox_table(
    anchor: tuple[float, float], text_w: float = 3.0, text_h: float = 1.27,
) -> dict[int, tuple[float, float, float, float]]:
    ax, ay = anchor
    return {
        0:   (ax,           ay,             ax + text_w, ay + text_h),
        90:  (ax,           ay - text_w,    ax + text_h, ay),
        180: (ax - text_w,  ay,             ax,          ay + text_h),
        270: (ax,           ay,             ax + text_h, ay + text_w),
    }


def test_resolve_rigid_returns_none_when_collides():
    pool = ObstaclePool(clear_radius_mm=0.0)
    pool.add(make_body_obstacle("blocker", "U1", (0, 0, 10, 10)))
    body = make_body_obstacle("victim", "U2", (5, 5, 15, 15))
    # Rigid victim can't move — should report stuck.
    assert pool.resolve(body) is None


def test_resolve_rigid_clear_returns_unchanged():
    """A RIGID obstacle that doesn't collide is returned as-is."""
    pool = ObstaclePool(clear_radius_mm=0.0)
    pool.add(make_body_obstacle("blocker", "U1", (0, 0, 10, 10)))
    body = make_body_obstacle("ok", "U2", (20, 20, 30, 30))
    out = pool.resolve(body)
    assert out is body  # short-circuit: same object


def test_resolve_anchor_locked_rotates_to_clear():
    """A label whose default (0°) text extends *into* a neighbouring
    body must rotate to a direction that clears.

    Fixture: a body sits east of the anchor. The anchor itself is
    just *outside* the body's west edge so we know a rotation
    pointing west (rot=180) clears, while rotations 0 / 90 / 270 all
    extend into or alongside the body.
    """
    pool = ObstaclePool(clear_radius_mm=0.0)
    # Body extends east of x=10, height ±0.5 mm. Narrow enough that
    # rotation 90 / 270 (which extend along Y from the anchor) clear,
    # but rotation 0 extends east — into the body.
    pool.add(make_body_obstacle("body", "U1", (10.0, -0.5, 25.0, 0.5)))
    # Anchor just west of the body's west edge.
    anchor = (9.9, 0.0)
    label = make_label_obstacle(
        uuid="lbl", text="NETA", anchor=anchor,
        rotation_deg=0,
        bbox_at_rotation=_label_bbox_table(anchor),
    )
    out = pool.resolve(label)
    assert out is not None, (
        "expected to find a clear rotation; resolver returned None"
    )
    # Rotation 0 extended east into body — must have changed.
    assert out.rotation_deg != 0
    # Anchor preserved (anchor-locked).
    assert out.anchor == anchor


def test_resolve_anchor_locked_warns_when_all_rotations_collide():
    """A label boxed in on all 4 sides cannot rotate clear."""
    pool = ObstaclePool(clear_radius_mm=0.0)
    # 4 bodies surrounding the anchor — no rotation finds room.
    pool.add(make_body_obstacle("n", "U1", (-5, -10, 5, -1)))   # north
    pool.add(make_body_obstacle("s", "U2", (-5, 1, 5, 10)))     # south
    pool.add(make_body_obstacle("e", "U3", (1, -5, 10, 5)))     # east
    pool.add(make_body_obstacle("w", "U4", (-10, -5, -1, 5)))   # west
    label = make_label_obstacle(
        uuid="lbl", text="STUCK", anchor=(0.0, 0.0),
        rotation_deg=0,
        bbox_at_rotation=_label_bbox_table((0.0, 0.0), text_w=2.0, text_h=2.0),
    )
    out = pool.resolve(label)
    assert out is None


def test_resolve_fully_mutable_shifts_until_clear():
    """A free-text item can shift along cardinals; the pool walks
    distances until a clear spot is found."""
    pool = ObstaclePool(clear_radius_mm=0.0)
    # Single obstacle covering the original anchor.
    pool.add(make_body_obstacle("body", "U1", (-2, -2, 2, 2)))
    free = Obstacle(
        uuid="ft", kind=Kind.FREE_TEXT, name="note",
        anchor=(0.0, 0.0),
        bbox=(0.0, 0.0, 1.5, 1.27),
        mutability=Mutability.FULLY_MUTABLE,
    )
    out = pool.resolve(free)
    assert out is not None
    # Shifted to a position whose bbox doesn't collide with the body.
    assert out.anchor != (0.0, 0.0)


# ----------------------------------------------------------------
# Convenience constructors
# ----------------------------------------------------------------


def test_body_constructor_defaults_anchor_to_bbox_center():
    ob = make_body_obstacle("u", "U7", (0, 0, 10, 10))
    assert ob.anchor == (5.0, 5.0)
    assert ob.mutability == Mutability.RIGID
    assert ob.kind == Kind.BODY


def test_label_constructor_picks_initial_bbox_from_rotation():
    table = _label_bbox_table((50.0, 50.0))
    ob = make_label_obstacle(
        uuid="l", text="NET", anchor=(50.0, 50.0),
        rotation_deg=90, bbox_at_rotation=table,
    )
    assert ob.bbox == table[90]
    assert ob.rotation_deg == 90
    assert ob.mutability == Mutability.ANCHOR_LOCKED


def test_wire_obstacle_thickens_zero_extent_axis():
    """A perfectly horizontal/vertical wire has 0 thickness on one
    axis — the constructor pads it so the overlap check works."""
    ob = make_wire_obstacle("w", "GND", (0.0, 5.0), (10.0, 5.0))
    x0, y0, x1, y1 = ob.bbox
    assert x0 == 0.0 and x1 == 10.0
    assert y1 - y0 > 0  # thickened


def test_priority_auto_assigned_from_kind():
    body = make_body_obstacle("b", "U1", (0, 0, 1, 1))
    label = make_label_obstacle(
        uuid="l", text="X", anchor=(0, 0),
        rotation_deg=0, bbox_at_rotation=_label_bbox_table((0, 0)),
    )
    # Body has higher priority (lower number) than label.
    assert body.priority < label.priority


# ----------------------------------------------------------------
# Power-symbol rotation specifically (this was the user-visible bug)
# ----------------------------------------------------------------


def test_power_symbol_rotates_when_adjacent_pin_taken():
    """Two power symbols on adjacent pins (2.54 mm apart, both extending
    +Y from their anchor). The second registration collides; resolve()
    must rotate it so the bodies don't overlap.
    """
    pool = ObstaclePool(clear_radius_mm=0.0)
    # Symbol A at x=10, extending up by 4mm body + 3mm text = 7mm.
    table_a = {
        0:   (10 - 1.3, 0, 10 + 1.3, 7),
        90:  (10 - 7,   -1.3, 10,    1.3),
        180: (10 - 1.3, -7, 10 + 1.3, 0),
        270: (10,       -1.3, 10 + 7, 1.3),
    }
    sym_a = make_power_symbol_obstacle(
        uuid="pwr_a", net_name="+3V0", anchor=(10.0, 0.0),
        rotation_deg=0, bbox_at_rotation=table_a,
    )
    pool.add(sym_a)

    # Symbol B at x=12.54 (adjacent pin), same rotation → bbox
    # overlaps A's bbox on the X axis.
    table_b = {
        0:   (12.54 - 1.3, 0, 12.54 + 1.3, 7),
        90:  (12.54 - 7,   -1.3, 12.54,    1.3),
        180: (12.54 - 1.3, -7, 12.54 + 1.3, 0),
        270: (12.54,       -1.3, 12.54 + 7, 1.3),
    }
    sym_b = make_power_symbol_obstacle(
        uuid="pwr_b", net_name="+3V0", anchor=(12.54, 0.0),
        rotation_deg=0, bbox_at_rotation=table_b,
    )
    out = pool.resolve(sym_b)
    assert out is not None
    # rot=0 still collides (overlapping bodies) — must pick another.
    assert out.rotation_deg != 0
    # Anchor unchanged (anchor-locked).
    assert out.anchor == (12.54, 0.0)


# ----------------------------------------------------------------
# _walk_pins pin-number fidelity (obstacle_pool_parser integration)
# ----------------------------------------------------------------


def test_walk_pins_captures_real_pin_number():
    """_walk_pins must emit the ``number`` key from the (number "...") sub-form.

    The historical bug: _walk_pins only captured ``name``, ``at``, and
    ``length``.  PIN_TIP obstacles were then named ``ref.0``, ``ref.1``, …
    (0-based insertion index) rather than ``ref.<actual_pad_number>``.
    Callers (e.g. ``_resolve_pin`` in boundary_score) that map spec pin "2"
    to a world coordinate were silently looking up the wrong pin.

    This test exercises ``_walk_pins`` directly with a synthetic s-expression
    that mirrors the KiCad format: a ``(pin …)`` block containing
    ``(number "A3" (effects …))``.  The yielded dict must carry the exact
    string ``"A3"`` in the ``number`` key.
    """
    from kicad_mcp.authoring.sch.obstacle_pool_parser import _walk_pins
    import sexpdata

    # Minimal (pin passive line …) node matching the .kicad_sch format.
    # sexpdata.Symbol is how the sexpr parser represents bare identifiers.
    S = sexpdata.Symbol
    pin_node = [
        S("pin"), S("passive"), S("line"),
        [S("at"), 5.08, 0.0, 0.0],
        [S("length"), 3.81],
        [S("name"), "~",
         [S("effects"), [S("font"), [S("size"), 1.27, 1.27]]]],
        [S("number"), "A3",
         [S("effects"), [S("font"), [S("size"), 1.27, 1.27]]]],
    ]
    pins = list(_walk_pins(pin_node))
    assert len(pins) == 1, f"expected 1 pin, got {len(pins)}"
    p = pins[0]
    assert "number" in p, (
        "Pin dict missing 'number' key — _walk_pins did not parse (number ...) field"
    )
    assert p["number"] == "A3", (
        f"Expected pin number 'A3', got {p['number']!r}"
    )


def test_walk_pins_no_number_field_absent():
    """When a (pin ...) block has no (number ...) child, the yielded dict
    must NOT contain a 'number' key (callers use .get('number', str(idx))
    to detect missing numbers and fall back to the insertion index)."""
    from kicad_mcp.authoring.sch.obstacle_pool_parser import _walk_pins
    import sexpdata

    S = sexpdata.Symbol
    pin_node = [
        S("pin"), S("passive"), S("line"),
        [S("at"), 0.0, 0.0, 0.0],
        [S("length"), 2.54],
        [S("name"), "IN",
         [S("effects"), [S("font"), [S("size"), 1.27, 1.27]]]],
        # No (number ...) child
    ]
    pins = list(_walk_pins(pin_node))
    assert len(pins) == 1
    assert "number" not in pins[0], (
        "Pin dict should NOT have 'number' key when (number ...) is absent"
    )


def test_build_pool_pin_tips_use_real_pin_numbers():
    """PIN_TIP obstacles in a pool built from a real .kicad_sch must be named
    with the actual pad number (e.g. ``R1.1``, ``R1.2``), NOT the 0-based
    lib-declaration index (e.g. ``R1.0``, ``R1.1``).

    Exercises the full path: build_pool_from_sch → _walk_pins →
    make_pin_tip_obstacle → obstacle name.

    Uses the crystal_rotated hand-wired reference which contains a crystal Y1
    with known pin numbers "1" and "2", and a 2-pin resistor R1 with pins
    "1" and "2".  After the fix, ``Y1.1`` and ``Y1.2`` must appear; the
    old index-based ``Y1.0`` must NOT appear.
    """
    from pathlib import Path
    import pytest
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from kicad_mcp.authoring.sch.obstacle_pool import Kind

    sch = (Path(__file__).parent / "datasets" / "hand_authored_references"
           / "crystal_rotated" / "hand_wired.kicad_sch")
    if not sch.exists():
        pytest.skip("hand_authored_references corpus not available")

    pool = build_pool_from_sch(sch)
    pin_tip_names = {
        ob.name for ob in pool.iter_kind(Kind.PIN_TIP)
        if not ob.name.startswith("#PWR")
    }

    # Y1 is a 2-pin crystal — its pins should be "1" and "2"
    assert "Y1.1" in pin_tip_names, (
        f"Expected 'Y1.1' in PIN_TIP names; got {sorted(pin_tip_names)}"
    )
    assert "Y1.2" in pin_tip_names, (
        f"Expected 'Y1.2' in PIN_TIP names; got {sorted(pin_tip_names)}"
    )
    # The OLD zero-indexed name "Y1.0" must NOT appear
    assert "Y1.0" not in pin_tip_names, (
        "Found 'Y1.0' — pin tips are still using 0-based index instead of real pin number"
    )
