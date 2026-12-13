"""Phase 4c-keepout-4 K25 — annotation/text-callout vs body collision walk.

Closes K25 from `design/phase_4c_known_issues.md`. The placer can pack
parts so tightly that R3/R15/R21/R24/R25 free-text annotation anchors
land inside another part's body bbox. ``_collision_shift_annotation``
detects the overlap and shifts the anchor along a cardinal axis until
clear (or up to ``MAX_ANNOTATION_DETOUR_MM``).

Decision invariants honored here:

* #1 — body bbox is the lib_symbol body in world coords (same convention
  as ``_body_world_bbox``).
* #2 — pinned refs win over keepout (the part doesn't move; the
  annotation about it can).
* #5 — iterate, don't optimize (cardinal cap at 10 mm; no global
  optimization).
* #6 — annotation collision is a warning, not an error. The helper
  best-efforts and ``warnings.warn``s on non-convergence.
"""
from __future__ import annotations

import warnings


from kicad_mcp.authoring.sch.geometry import (
    bbox_overlap as _bbox_overlap,
)
from kicad_mcp.authoring.sch.text_layout import (
    MAX_ANNOTATION_DETOUR_MM,
    annotation_text_bbox as _annotation_text_bbox,
    collision_shift_annotation as _collision_shift_annotation,
)


# --- 1. Pure-function helper tests ------------------------------------------


def test_clear_position_unchanged():
    """Anchor with no nearby obstacles emits at the original (x, y)
    verbatim. The shifter must be a no-op when nothing is in the way."""
    obstacles: list[tuple[float, float, float, float]] = []
    out = _collision_shift_annotation(
        "Some annotation", (100.0, 50.0, 0.0), obstacles,
    )
    assert out == (100.0, 50.0)


def test_clear_far_obstacle_unchanged():
    """An obstacle on the other side of the page doesn't shift the
    annotation. The text bbox must actually overlap to trigger a shift."""
    obstacles = [(200.0, 200.0, 220.0, 220.0)]
    out = _collision_shift_annotation(
        "Note", (100.0, 50.0, 0.0), obstacles, font_size_mm=1.27,
    )
    assert out == (100.0, 50.0)


def test_shift_off_part_body():
    """Anchor proposed inside an obstacle bbox shifts to a clear
    cardinal-axis position. Distance from original ≤ MAX_DETOUR."""
    # Big SOIC-sized obstacle covering the proposed anchor area.
    obstacles = [(95.0, 45.0, 110.0, 60.0)]
    proposed = (100.0, 50.0, 0.0)  # inside the bbox
    out = _collision_shift_annotation(
        "annotation here", proposed, obstacles, font_size_mm=1.27,
    )
    # Must have moved.
    assert out != (100.0, 50.0)
    # Must not exceed the cardinal max-detour budget.
    dx = abs(out[0] - 100.0)
    dy = abs(out[1] - 50.0)
    assert max(dx, dy) <= MAX_ANNOTATION_DETOUR_MM + 0.001
    # Result must clear the obstacle.
    bb = _annotation_text_bbox(
        "annotation here", out, font_size_mm=1.27,
    )
    assert not _bbox_overlap(bb, obstacles[0], margin=0.01)


def test_warning_on_no_clear_position():
    """Construct a fixture where every cardinal shift collides — a 5×5
    grid of bboxes around the proposed anchor with sufficient density
    that no 2/4/6/8/10 mm step lands clear. Helper warns + emits at
    original anchor (best-effort, Decision #6)."""
    # Surround (100, 50) with a dense grid of 8×8 mm bboxes spaced 4 mm
    # apart so every cardinal shift up to 10 mm still hits one of them.
    obstacles: list[tuple[float, float, float, float]] = []
    for ix in range(-2, 3):
        for iy in range(-2, 3):
            cx = 100.0 + ix * 6.0
            cy = 50.0 + iy * 6.0
            obstacles.append((cx - 3.0, cy - 3.0, cx + 3.0, cy + 3.0))

    proposed = (100.0, 50.0, 0.0)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = _collision_shift_annotation(
            "boxed-in note", proposed, obstacles, font_size_mm=1.27,
        )
    # Best-effort fallback: emit at the original anchor.
    assert out == (100.0, 50.0)
    # And the warning must have fired.
    detour_warnings = [
        w for w in caught if "could not detour" in str(w.message)
    ]
    assert len(detour_warnings) >= 1, (
        f"expected a 'could not detour' warning; saw: "
        f"{[str(w.message) for w in caught]}"
    )


def test_deterministic_same_inputs_same_output():
    """Same inputs → same output across calls. The helper has no
    hidden state; reproducibility is required for stable diffs."""
    obstacles = [(95.0, 45.0, 110.0, 60.0)]
    out1 = _collision_shift_annotation(
        "tag", (100.0, 50.0, 0.0), obstacles, font_size_mm=1.0,
    )
    out2 = _collision_shift_annotation(
        "tag", (100.0, 50.0, 0.0), obstacles, font_size_mm=1.0,
    )
    assert out1 == out2


def test_explicit_size_for_text_box():
    """``(text_box …)`` callouts have a fixed (size w h); helper must
    use it instead of the heuristic text-width estimate."""
    # An obstacle at the proposed anchor's *right* would only collide if
    # the text grew rightward more than 1 mm. With explicit_size=(20,5)
    # the text box clearly hits it; with the default heuristic for a
    # 3-char string it might not.
    obstacles = [(105.0, 49.0, 115.0, 56.0)]
    proposed = (100.0, 50.0, 0.0)
    # With the explicit text_box size of (20 × 5), the bbox spans
    # x ∈ [100, 120], so it definitely hits the obstacle.
    out = _collision_shift_annotation(
        "DNP", proposed, obstacles,
        font_size_mm=1.5, explicit_size_mm=(20.0, 5.0),
    )
    assert out != (100.0, 50.0)


# --- 2. Build-time integration tests ----------------------------------------


