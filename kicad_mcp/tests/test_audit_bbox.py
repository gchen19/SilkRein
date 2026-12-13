"""Audit suite — Bbox-vs-glyph correctness (Suite C from
``design/phase_4_toy_test_fixtures_scope.md``).

For each fixture under ``tests/datasets/bbox/``:

  1. ``build_project`` with the current (sch_gd) engine. Until SR-2277 this
     copied a frozen legacy-writer build (SR-1732), but these four specs
     were never frozen; the audit is of the obstacle-pool parser, which
     any engine's output exercises.
  2. Render the emitted ``.kicad_sch`` to PNG.
  3. Overlay each obstacle's bbox onto the PNG using
     :func:`tests.util.bbox_overlay.render_with_bbox_overlay`.
  4. Save the overlay PNG under
     ``kicad_mcp/renders/schematic/<YYYY-MM-DD>/<datetimed>_bbox_correctness/``
     so the user can eyeball whether each computed bbox actually
     matches the rendered glyph extent.
  5. Lightweight numeric assertion: bbox area must be non-zero AND
     contained within the A4 sheet (sanity — catches obvious math
     mistakes like negative widths or coordinates outside the
     page). The pixel-level "bbox ⊇ glyph" assertion is left to
     visual review — automating it would need OpenCV-level shape
     matching and gives no signal Phase 4d's sandbox didn't.

Gated behind ``@pytest.mark.bbox`` per the scope doc — Suite C is
the most expensive (Pillow + kicad-cli + pdftoppm) and lower
urgency than Suite A/B since Phase 4d already swept these bugs
once. The value here is catching regressions, not the initial
audit. Run with ``pytest -m bbox`` to invoke.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.render_dir import category_render_dir, datetimed_label

from .util.bbox_overlay import render_with_bbox_overlay
from .util.fixture_pool import build_sch_gd_and_pool
from .util.pool_audit import count_hard_erc_violations

_FIXTURE_DIR = Path(__file__).parent / "datasets" / "bbox"
_RENDER_LABEL = "bbox_correctness"

# A4 in mm — used for the "bbox in-bounds" sanity check.
_SHEET_W_MM = 297.0
_SHEET_H_MM = 210.0


@pytest.fixture(scope="module")
def render_root() -> Path:
    """One dated render folder per session for grouped review."""
    return category_render_dir("schematic", datetimed_label(_RENDER_LABEL))


@pytest.mark.bbox
@pytest.mark.parametrize(
    "fixture_name",
    [
        # C1: 8 global_labels (4 rotations × 2 justify settings).
        "glabel_4rot_2justify",
        # C2: diverse pin-name shapes (USB-C: VBUS / GND / D+ / SHIELD …).
        "pin_text_all_pin_types",
        # C3: rail (+3V3) AND GND power-symbol glyphs side by side, both
        # rot=0 + PWR_FLAG rot=180 candidate-search winner.
        "power_symbols_rail_vs_gnd",
        # C4: rectangle / polyline / arc / circle body geometries.
        "body_geometries",
        # C5 (free_text_rotations): DEFERRED — needs a spec-format
        # ``_free_text`` field (`(text "Hello" (at x y rot))`) and an
        # emitter path that doesn't go through CircuitSpec. Out of
        # scope for the Suite C scaffold; the resolver path that
        # uses free_text bboxes already gets coverage from the
        # other fixtures' label-vs-text dedup.
    ],
)
def test_bbox_overlay_clean(
    fixture_name: str, tmp_path: Path, render_root: Path,
) -> None:
    """Every obstacle's bbox must have non-zero area and sit within
    the A4 sheet bounds. Visual verification of bbox-vs-glyph
    overlap is done by reviewing the overlay PNG output.
    """
    spec_path = _FIXTURE_DIR / f"{fixture_name}.spec.json"
    base_png = render_root / f"{fixture_name}.png"
    overlay_png = render_root / f"{fixture_name}_overlay.png"

    sch_path, pool = build_sch_gd_and_pool(
        spec_path,
        project_name=fixture_name,
        out_dir=tmp_path,
        render_to=base_png,
    )

    if not base_png.exists():
        pytest.skip(
            "render skipped (kicad-cli / pdftoppm unavailable) — "
            "can't produce bbox overlay without a base PNG"
        )

    render_with_bbox_overlay(pool, base_png, overlay_png, dpi=200)

    failures: list[str] = []
    for ob in pool.iter_obstacles():
        x0, y0, x1, y1 = ob.bbox
        if x1 <= x0 or y1 <= y0:
            failures.append(
                f"  {ob.kind.value} {ob.name!r}: non-positive bbox "
                f"({x0:.2f}, {y0:.2f}, {x1:.2f}, {y1:.2f})"
            )
            continue
        if x0 < -1 or y0 < -1 or x1 > _SHEET_W_MM + 1 or y1 > _SHEET_H_MM + 1:
            failures.append(
                f"  {ob.kind.value} {ob.name!r}: bbox outside A4 sheet "
                f"({x0:.2f}, {y0:.2f}, {x1:.2f}, {y1:.2f})"
            )

    erc_violations = count_hard_erc_violations(sch_path)
    if erc_violations:
        failures.append(
            f"  {len(erc_violations)} hard ERC violation(s):"
        )
        for vtype, desc in erc_violations[:5]:
            failures.append(f"    [{vtype}] {desc}")
        if len(erc_violations) > 5:
            failures.append(f"    … and {len(erc_violations) - 5} more")

    if failures:
        pytest.fail(
            f"{fixture_name}: bbox sanity checks failed.\n"
            + "\n".join(failures)
            + f"\nOverlay PNG for review: {overlay_png}"
        )
