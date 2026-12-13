"""paper="auto" + subsystem row-wrap (SR-279 follow-ups).

Two halves of the sheet-overflow fix, both shaped so boards that already fit
are byte-identical:

- ``serialize(paper="auto")`` resolves to the smallest A-series page whose
  usable area holds the content bbox — "A4" for anything that fits A4.
- Block packing (glue) wraps subsystem rows once a row would exceed
  ``max(widest block, A4 usable width, sqrt(area * A4 aspect))``; row-0
  blocks keep dy=0 and the legacy dx sequence, so no-wrap layouts are
  untouched by construction.
"""
from kicad_mcp.authoring.sch_gd.glue import _BLOCK_GAP_MM, _pack_block_offsets
from kicad_mcp.authoring.sch_gd.serialize import (
    _PAGE_DIMS,
    _PAGE_MARGIN_MM,
    _paper_for_content,
)


# --- paper ladder -------------------------------------------------------------

def test_fits_a4_resolves_a4() -> None:
    # Anything inside A4 usable (267 x 180) stays on the default page —
    # the byte-identity contract for every corpus fixture.
    assert _paper_for_content((250.0, 179.0)) == "A4"
    assert _paper_for_content((10.0, 10.0)) == "A4"
    assert _paper_for_content(None) == "A4"


def test_ladder_escalates_by_usable_area_not_page_area() -> None:
    m2 = 2 * _PAGE_MARGIN_MM
    # 1mm past A4 usable width -> A3, even though it fits the raw A4 page.
    assert _paper_for_content((_PAGE_DIMS["A4"][0] - m2 + 1.0, 100.0)) == "A3"
    # The measured held-out extents (post-merge sweep):
    assert _paper_for_content((437.0, 197.0)) == "A2"    # interf_u
    assert _paper_for_content((928.0, 183.0)) == "A0"    # tigard (A1 usable 811 < 928)


def test_beyond_a0_saturates_at_a0() -> None:
    assert _paper_for_content((1163.0, 296.0)) == "A0"   # kit pre-row-wrap
    assert _paper_for_content((5000.0, 5000.0)) == "A0"


def test_height_escalates_too() -> None:
    assert _paper_for_content((100.0, _PAGE_DIMS["A4"][1] - 2 * _PAGE_MARGIN_MM + 1.0)) == "A3"


# --- row wrap -----------------------------------------------------------------

def _legacy_offsets(bboxes, gap):
    """The pre-SR-279 single-row tiling, verbatim."""
    out, run_x = [], 0.0
    for x0, x1, _y0, _y1 in bboxes:
        out.append((run_x - x0, 0.0))
        run_x += (x1 - x0) + gap
    return out


def test_no_wrap_matches_legacy_exactly() -> None:
    bboxes = [(3.0, 90.0, 12.0, 60.0), (140.0, 250.0, -5.0, 66.0), (0.0, 55.0, 30.0, 80.0)]
    assert (_pack_block_offsets(bboxes, _BLOCK_GAP_MM, 1e9)
            == _legacy_offsets(bboxes, _BLOCK_GAP_MM))


def test_wrap_starts_new_row_below_deepest_bottom() -> None:
    bboxes = [(0.0, 100.0, 0.0, 50.0), (100.0, 220.0, 0.0, 60.0), (220.0, 300.0, 0.0, 40.0)]
    offs = _pack_block_offsets(bboxes, 20.0, 200.0)
    # Block 1: row 0, untouched vertically.
    assert offs[0] == (0.0, 0.0)
    # Block 2 wraps: x back to 0, y to below block 1's bottom (50) + gap.
    assert offs[1] == (-100.0, 70.0)
    # Block 3 wraps again below block 2's shifted bottom (60+70=130) + gap.
    assert offs[2] == (-220.0, 150.0)


def test_row_zero_dy_is_always_zero() -> None:
    # Even with wildly different solver y's, row-0 blocks are never moved
    # vertically — the byte-identity guarantee for single-row boards.
    bboxes = [(0.0, 50.0, -40.0, 10.0), (60.0, 110.0, 100.0, 180.0)]
    offs = _pack_block_offsets(bboxes, 20.0, 1e9)
    assert all(dy == 0.0 for _, dy in offs)


def test_oversized_block_never_wraps_alone() -> None:
    # target_w below a block's own width: the block still lands (rows always
    # accept at least one block; only the NEXT block wraps).
    bboxes = [(0.0, 300.0, 0.0, 50.0), (300.0, 340.0, 0.0, 30.0)]
    offs = _pack_block_offsets(bboxes, 20.0, 200.0)
    assert offs[0] == (0.0, 0.0)
    assert offs[1] == (-300.0, 70.0)


def test_wrapped_rows_reduce_aspect_ratio() -> None:
    # Ten 100x50 blocks: single row = 1180mm ribbon; wrapping at ~380 must
    # land the extent near the A-series aspect instead of 10:1.
    bboxes = [(i * 100.0, i * 100.0 + 100.0, 0.0, 50.0) for i in range(10)]
    offs = _pack_block_offsets(bboxes, 20.0, 380.0)
    xs = [x + dx for (x0, x1, *_), (dx, _) in zip(bboxes, offs) for x in (x0, x1)]
    ys = [y + dy for (*_, y0, y1), (_, dy) in zip(bboxes, offs) for y in (y0, y1)]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    assert w <= 380.0
    assert w / h < 2.0  # vs 23.6 for the unwrapped ribbon
