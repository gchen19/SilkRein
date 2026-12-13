"""Regression tests for the obstacle-pool debug OVERLAY geometry.

The overlay (``draw_overlay``) is a work-checking aid: it draws each obstacle's
bbox on the rendered schematic so a human can confirm the keepout boxes match the
glyphs. ``_glyph_bbox_for_overlay`` adjusts the DRAWN rectangle (visualisation
only — the pool/scorer bbox is never mutated).

These lock the two adjustments:
  - LABEL: shrink the wire-side connection pad, extend the text-end overhang.
  - FREE_TEXT: extend the text-end overhang to the physical glyph extent (the
    stored bbox uses the perceptual 0.85 ratio and under-draws wide strings —
    user-flagged 2026-06-19, "BQ25622"'s last glyph poking out of its box).
Non-text kinds must pass through unchanged.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.obstacle_pool import Kind, Mutability, Obstacle
from kicad_mcp.authoring.sch.obstacle_pool_debug import _glyph_bbox_for_overlay


def _free_text(bbox, anchor, name="[Value] BQ25622", rotation_deg=0):
    return Obstacle(uuid="u", kind=Kind.FREE_TEXT, name=name, anchor=anchor,
                    bbox=bbox, rotation_deg=rotation_deg,
                    mutability=Mutability.FULLY_MUTABLE)


def test_free_text_overlay_extends_text_end_edge():
    # left-justified text growing +X from the anchor at the left edge.
    bbox = (120.0, 88.0, 127.5, 90.0)
    drawn = _glyph_bbox_for_overlay(_free_text(bbox, anchor=(120.0, 89.0)))
    # text-end (right) edge extended past the stored bbox; other edges unchanged.
    assert drawn[2] > bbox[2] + 0.3, drawn          # right edge grew
    assert drawn[0] == bbox[0]                       # left (anchor side) unchanged
    assert drawn[1] == bbox[1] and drawn[3] == bbox[3]


def test_free_text_overlay_extends_toward_anchor_side_for_right_justify():
    # text growing -X (anchor at the RIGHT edge): overhang must extend the LEFT edge.
    bbox = (120.0, 88.0, 127.5, 90.0)
    drawn = _glyph_bbox_for_overlay(_free_text(bbox, anchor=(127.5, 89.0)))
    assert drawn[0] < bbox[0] - 0.3, drawn          # left edge grew
    assert drawn[2] == bbox[2]                       # right (anchor side) unchanged


def test_free_text_overlay_vertical_reading_axis():
    # rotated text: reading axis is Y (taller than wide), anchor at the bottom.
    bbox = (118.0, 82.0, 120.0, 90.0)
    drawn = _glyph_bbox_for_overlay(_free_text(bbox, anchor=(119.0, 90.0)))
    assert drawn[1] < bbox[1] - 0.3, drawn          # top edge grew (text reads up)
    assert drawn[3] == bbox[3]                       # bottom (anchor side) unchanged
    assert drawn[0] == bbox[0] and drawn[2] == bbox[2]


def test_free_text_overlay_rot180_reflects_to_rendered_side():
    # rot 180: model bbox sits LEFT of the anchor (reads -X), but KiCad renders
    # upright reading +X. Overlay must reflect across the anchor to the RIGHT.
    ax = 120.0
    bbox = (112.5, 88.0, ax, 90.0)   # left of anchor (wrong side)
    drawn = _glyph_bbox_for_overlay(_free_text(bbox, anchor=(ax, 89.0), rotation_deg=180))
    assert drawn[0] >= ax - 0.01, drawn          # box now starts at/after anchor
    assert drawn[2] > ax + 0.3, drawn            # and extends to the right (+ overhang)


def test_free_text_overlay_rot270_reflects_to_rendered_side():
    # rot 270: model bbox sits BELOW the anchor (reads +Y/down); KiCad renders
    # reading up. Overlay must reflect across the anchor to ABOVE.
    ay = 90.0
    bbox = (118.0, ay, 120.0, 98.0)  # below anchor (wrong side)
    drawn = _glyph_bbox_for_overlay(_free_text(bbox, anchor=(119.0, ay), rotation_deg=270))
    assert drawn[3] <= ay + 0.01, drawn          # box now ends at/before anchor
    assert drawn[1] < ay - 0.3, drawn            # and extends upward (+ overhang)


def test_non_text_kinds_pass_through_unchanged():
    bbox = (10.0, 10.0, 20.0, 20.0)
    for kind in (Kind.BODY, Kind.PIN_TEXT, Kind.WIRE_SEGMENT, Kind.GLOBAL_LABEL):
        ob = Obstacle(uuid="u", kind=kind, name="x", anchor=(10.0, 10.0),
                      bbox=bbox, mutability=Mutability.RIGID)
        assert _glyph_bbox_for_overlay(ob) == bbox, kind


def test_render_bbox_is_drawn_verbatim_when_present():
    # the faithful render_bbox supersedes the perceptual bbox + overhang patch.
    rbx = (100.0, 200.0, 130.0, 205.0)
    ob = Obstacle(uuid="u", kind=Kind.FREE_TEXT, name="[Value] X",
                  anchor=(100.0, 202.0), bbox=(0.0, 0.0, 1.0, 1.0),
                  render_bbox=rbx, mutability=Mutability.FULLY_MUTABLE)
    assert _glyph_bbox_for_overlay(ob) == rbx


def test_faithful_text_bbox_left_justify_covers_and_collapses_rotation():
    from kicad_mcp.authoring.sch.label_geometry import faithful_text_bbox
    F = 1.27
    b0 = faithful_text_bbox((50.0, 50.0), n_chars=7, font_mm=F, rotation_deg=0,
                            justify_h="left")
    # left-justified: starts at/just-before the anchor, extends right by ~7 chars.
    assert b0[0] <= 50.0 + 0.01 and b0[2] >= 50.0 + 7 * F * 0.9, b0
    # KiCad draws 180 upright like 0 -> identical box; 270 like 90.
    b180 = faithful_text_bbox((50.0, 50.0), n_chars=7, font_mm=F,
                              rotation_deg=180, justify_h="left")
    assert b180 == b0
    b90 = faithful_text_bbox((50.0, 50.0), n_chars=7, font_mm=F, rotation_deg=90,
                             justify_h="left")
    b270 = faithful_text_bbox((50.0, 50.0), n_chars=7, font_mm=F,
                              rotation_deg=270, justify_h="left")
    assert b270 == b90
    # rot90 reads upward: the box is taller than wide and rises above the anchor.
    assert (b90[3] - b90[1]) > (b90[2] - b90[0]) and b90[1] < 50.0 - 3 * F
