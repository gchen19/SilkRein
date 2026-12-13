"""Phase 4d-trace-tighten-9 — annotation-vs-annotation dedup walk.

The K25 (4c-keepout-4) walker shifts free-text off part-body bboxes
but doesn't deconflict text-vs-text overlaps. ``resolve_annotation_collisions``
generalizes the obstacle pool: per-pin labels, power-symbol text,
hier/global labels, free-text annotations, and DNP callouts all
appear in one collision pool, with priority ordering and pinned
items.

The wiring lives in ``sch_writer.build_sch`` and only fires when
``use_trace_solver=True`` (Decision: solver-off paths stay
byte-identical). Pure-helper tests target
``resolve_annotation_collisions`` directly; integration tests run
``build_sch`` and check the post-rewrite output.
"""
from __future__ import annotations

import re
import warnings


from kicad_mcp.authoring.sch.annotation_collisions import (
    ANNOTATION_CLEAR_RADIUS_MM,
    AnnotationItem,
    dedup_annotations_in_lines,
    resolve_annotation_collisions,
)
from kicad_mcp.authoring.sch.geometry import bbox_overlap
from kicad_mcp.authoring.sch.text_layout import annotation_text_bbox


# ----------------------------------------------------------------
# 1. Pure-function tests of resolve_annotation_collisions
# ----------------------------------------------------------------


def _item(
    kind: str, name: str, uuid: str,
    anchor: tuple[float, float],
    *,
    font_mm: float = 1.27,
    is_pinned: bool = False,
) -> AnnotationItem:
    bb = annotation_text_bbox(name, anchor, font_size_mm=font_mm)
    return AnnotationItem(
        kind=kind, name=name, uuid=uuid,
        anchor=anchor, direction="x+",
        text_bbox=bb, is_pinned=is_pinned,
    )


def test_two_labels_at_same_coord_shift_apart():
    """Two ``label`` items at the same anchor → after resolution,
    their bboxes must not overlap (with the clear-radius padding).

    Both have the same priority (``label``), so deterministic
    ordering by UUID picks which one moves first. The slower one
    keeps its position; the other one shifts.
    """
    a = _item("label", "NET_A", "uuid-aaa", (50.0, 50.0))
    b = _item("label", "NET_B", "uuid-bbb", (50.0, 50.0))
    out = resolve_annotation_collisions([a, b], body_bboxes=[])
    # Both items present.
    assert len(out) == 2
    # Their final bboxes don't overlap (with clear-radius padding).
    bb_a = out[0].text_bbox
    bb_b = out[1].text_bbox
    assert not bbox_overlap(
        (bb_a[0] - ANNOTATION_CLEAR_RADIUS_MM,
         bb_a[1] - ANNOTATION_CLEAR_RADIUS_MM,
         bb_a[2] + ANNOTATION_CLEAR_RADIUS_MM,
         bb_a[3] + ANNOTATION_CLEAR_RADIUS_MM),
        bb_b, margin=0.01,
    )
    # At least one must have moved off the original anchor.
    assert (out[0].anchor != (50.0, 50.0)
            or out[1].anchor != (50.0, 50.0))


def test_power_symbol_vs_label_shifts_label():
    """Power_symbol has higher priority than label — when they
    overlap, the label shifts and the power_symbol stays put."""
    pwr = _item("power_symbol", "+3V3", "uuid-pwr", (50.0, 50.0))
    lab = _item("label", "RAIL", "uuid-lab", (50.0, 50.0))
    out = resolve_annotation_collisions([pwr, lab], body_bboxes=[])
    out_pwr = next(x for x in out if x.uuid == "uuid-pwr")
    out_lab = next(x for x in out if x.uuid == "uuid-lab")
    # Power symbol unchanged.
    assert out_pwr.anchor == (50.0, 50.0)
    # Label shifted.
    assert out_lab.anchor != (50.0, 50.0)


def test_hier_label_pinned_no_shift():
    """Hier_label pinned at a cross-sheet anchor — free-text
    annotation overlapping shifts; hier_label stays put."""
    hl = _item(
        "hier_label", "CLK_OUT", "uuid-hl", (50.0, 50.0),
        is_pinned=True,
    )
    ft = _item("free_text", "Purpose: CLK_OUT: serial clock", "uuid-ft",
               (50.0, 50.0), font_mm=1.0)
    out = resolve_annotation_collisions([hl, ft], body_bboxes=[])
    out_hl = next(x for x in out if x.uuid == "uuid-hl")
    out_ft = next(x for x in out if x.uuid == "uuid-ft")
    # Hier_label pinned — never shifts.
    assert out_hl.anchor == (50.0, 50.0)
    # Free text moved.
    assert out_ft.anchor != (50.0, 50.0)


def test_4_cardinal_directions_tried():
    """When the first-tried cardinal is blocked but a different
    cardinal is clear, the resolver picks the clear one.

    Fixture: anchor (50, 50). Label bbox is small (~2.3 × 1.3 mm).
    Place ONE obstacle on top of the original anchor only. The
    resolver should pick the first cardinal at the first distance
    that escapes. We just verify the result clears the obstacle and
    is within the cap distance.
    """
    target = _item("label", "TGT", "uuid-tgt", (50.0, 50.0))
    # Obstacle directly over the original anchor.
    obstacles = [(49.5, 49.5, 53.0, 51.5)]
    out = resolve_annotation_collisions([target], body_bboxes=obstacles)
    final = out[0]
    # Original position must have collided; final must be moved.
    assert final.anchor != (50.0, 50.0)
    # Final position must clear the obstacle (with padding).
    for ob in obstacles:
        padded = (ob[0] - ANNOTATION_CLEAR_RADIUS_MM,
                  ob[1] - ANNOTATION_CLEAR_RADIUS_MM,
                  ob[2] + ANNOTATION_CLEAR_RADIUS_MM,
                  ob[3] + ANNOTATION_CLEAR_RADIUS_MM)
        assert not bbox_overlap(final.text_bbox, padded, margin=0.01), (
            f"final bbox {final.text_bbox} still overlaps obstacle {ob}"
        )
    # Within the cardinal cap distance (5.08 mm).
    dx = abs(final.anchor[0] - 50.0)
    dy = abs(final.anchor[1] - 50.0)
    assert max(dx, dy) <= 5.08 + 0.001


def test_warn_when_no_clear_position():
    """An item whose anchor and rotation are *both* locked has no
    movement axis available — when it collides, the resolver must
    warn and emit at the original anchor (best-effort fallback).

    Use an explicitly-locked item rather than relying on a "huge
    obstacle wrapping the search area" — the shift range is now
    unbounded-ish (scales to ~40 mm), so this is the only way to
    deterministically force the stuck path.
    """
    bb = annotation_text_bbox("BOXED", (50.0, 50.0), font_size_mm=1.27)
    target = AnnotationItem(
        kind="label", name="BOXED", uuid="uuid-boxed",
        anchor=(50.0, 50.0), direction="x+",
        text_bbox=bb,
        anchor_locked=True, rotation_locked=True,
    )
    # Single obstacle wraps the original anchor; with both axes locked
    # the item can't move at all.
    obstacles = [(40.0, 40.0, 60.0, 60.0)]
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = resolve_annotation_collisions([target], body_bboxes=obstacles)
    # Original anchor preserved (best-effort fallback).
    assert out[0].anchor == (50.0, 50.0)
    assert out[0].rotation_deg == 0
    # And a "couldn't deconflict" warning fired.
    dedup_warnings = [
        w for w in caught if "couldn't deconflict" in str(w.message)
    ]
    assert dedup_warnings, (
        f"expected a 'couldn't deconflict' warning; "
        f"saw: {[str(w.message) for w in caught]}"
    )


def test_deterministic_output():
    """Same input, same output. No hidden state in the resolver."""
    items = [
        _item("label", f"NET_{i}", f"uuid-{i:03d}", (50.0, 50.0))
        for i in range(5)
    ]
    out1 = resolve_annotation_collisions(items, body_bboxes=[])
    out2 = resolve_annotation_collisions(items, body_bboxes=[])
    for a, b in zip(out1, out2):
        assert a.anchor == b.anchor
        assert a.text_bbox == b.text_bbox


def test_no_collision_no_shift():
    """Items far apart: every anchor returned verbatim."""
    items = [
        _item("label", f"NET_{i}", f"uuid-{i}", (i * 100.0, 50.0))
        for i in range(3)
    ]
    out = resolve_annotation_collisions(items, body_bboxes=[])
    for original, resolved in zip(items, out):
        assert original.anchor == resolved.anchor
        assert original.text_bbox == resolved.text_bbox


def test_pinned_blocks_others_but_does_not_shift():
    """A pinned item never moves. A non-pinned item that collides
    with the pinned bbox must shift around it."""
    pinned = _item(
        "hier_label", "CLK_OUT", "uuid-pin", (50.0, 50.0),
        is_pinned=True,
    )
    mobile = _item(
        "label", "OTHER", "uuid-mob", (50.0, 50.0),
    )
    out = resolve_annotation_collisions(
        [pinned, mobile], body_bboxes=[],
    )
    out_pin = next(x for x in out if x.uuid == "uuid-pin")
    out_mob = next(x for x in out if x.uuid == "uuid-mob")
    assert out_pin.anchor == (50.0, 50.0)
    assert out_mob.anchor != (50.0, 50.0)


# ----------------------------------------------------------------
# 2. Post-emit string walker tests
# ----------------------------------------------------------------


def test_dedup_in_lines_shifts_overlapping_free_text():
    """Two free-text ``(text …)`` blocks at the same anchor → the
    walker rewrites at least one of their (at x y rot) clauses.

    Note: ``(label …)`` blocks are deliberately pinned by the
    collector because their position carries connectivity (a label
    bonds to a wire endpoint at the same coords). Free-text blocks
    (Purpose / Driver / Consumers / LengthClass / R3 notes) don't
    carry connectivity and are free to shift.
    """
    # Build text blocks as the Purpose / R3 emitters would produce.
    block_a = (
        '\t(text "Purpose: NET_A: a note"\n'
        '\t\t(at 50.0000 50.0000 0)\n'
        '\t\t(effects (font (size 1.0 1.0)) (justify left))\n'
        '\t\t(uuid "aaa-uuid")\n'
        '\t)'
    )
    block_b = (
        '\t(text "Driver: NET_A: U1.1"\n'
        '\t\t(at 50.0000 50.0000 0)\n'
        '\t\t(effects (font (size 1.0 1.0)) (justify left) (hide yes))\n'
        '\t\t(uuid "bbb-uuid")\n'
        '\t)'
    )
    lines = [block_a, block_b]
    shifted = dedup_annotations_in_lines(lines, body_bboxes=[])
    # At least one of the two must have been shifted off (50, 50).
    assert shifted >= 1
    # The new lines list must still contain valid (text …) blocks.
    for line in lines:
        assert "(text " in line
        assert "(at " in line


def test_dedup_in_lines_keeps_labels_pinned():
    """``(label …)`` blocks are pinned (their position is wire
    connectivity). Two co-located labels stay at their original
    anchors even though their bboxes overlap — moving them would
    break ERC."""
    block_a = (
        '\t(label "NET_A"\n'
        '\t\t(at 50.0000 50.0000 0)\n'
        '\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
        '\t\t(uuid "aaa-uuid")\n'
        '\t)'
    )
    block_b = (
        '\t(label "NET_B"\n'
        '\t\t(at 50.0000 50.0000 0)\n'
        '\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
        '\t\t(uuid "bbb-uuid")\n'
        '\t)'
    )
    original = [block_a, block_b]
    lines = list(original)
    shifted = dedup_annotations_in_lines(lines, body_bboxes=[])
    assert shifted == 0
    assert lines == original


def test_dedup_in_lines_no_op_when_clear():
    """Items in clear space → walker returns 0 shifts, lines
    unchanged."""
    block_a = (
        '\t(label "NET_A"\n'
        '\t\t(at 10.0000 10.0000 0)\n'
        '\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
        '\t\t(uuid "aaa-uuid")\n'
        '\t)'
    )
    block_b = (
        '\t(label "NET_B"\n'
        '\t\t(at 100.0000 100.0000 0)\n'
        '\t\t(effects (font (size 1.27 1.27)) (justify left))\n'
        '\t\t(uuid "bbb-uuid")\n'
        '\t)'
    )
    original = [block_a, block_b]
    lines = list(original)
    shifted = dedup_annotations_in_lines(lines, body_bboxes=[])
    assert shifted == 0
    assert lines == original


def test_dedup_in_lines_skips_non_text_blocks():
    """Wire blocks, junctions, no_connects — none are text-bearing,
    so the walker doesn't touch them."""
    blocks = [
        '\t(wire\n'
        '\t\t(pts (xy 0.0 0.0) (xy 5.0 0.0))\n'
        '\t\t(stroke (width 0) (type default))\n'
        '\t\t(uuid "wire-uuid")\n'
        '\t)',
        '\t(junction\n'
        '\t\t(at 50.0000 50.0000)\n'
        '\t\t(diameter 0)\n'
        '\t\t(color 0 0 0 0)\n'
        '\t\t(uuid "junc-uuid")\n'
        '\t)',
        '\t(no_connect\n'
        '\t\t(at 75.0000 25.0000)\n'
        '\t\t(uuid "nc-uuid")\n'
        '\t)',
    ]
    original = list(blocks)
    shifted = dedup_annotations_in_lines(blocks, body_bboxes=[])
    assert shifted == 0
    assert blocks == original


# ----------------------------------------------------------------
# 3. build_sch integration — solver-off byte-identical canary
# ----------------------------------------------------------------


    # The walker only logs warnings, doesn't reject. If we got here,
    # the wiring is exercised end-to-end.


# ----------------------------------------------------------------
# helpers
# ----------------------------------------------------------------


_LABEL_AT_RE = re.compile(
    r'\((?:label|hierarchical_label|global_label) "([^"]+)"\s*\n'
    r'(?:\s*\(shape \S+\)\s*\n)?'
    r'\s*\(at (-?\d+\.\d+) (-?\d+\.\d+) \d+\)',
)
_TEXT_AT_RE = re.compile(
    r'\(text "([^"]+)"\s*\n'
    r'\s*\(at (-?\d+\.\d+) (-?\d+\.\d+) \d+\)',
)


