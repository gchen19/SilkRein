"""SR-3279 — on a board with no outline, put the free parts next to the held ones.

The cascade packs its interior clusters (and its connector column) from the
board margin at the origin. An absolute hard anchor is honoured exactly, so a
part held at ``(130, 80)`` and the rest of the board packed at ``(4, 10)`` made
one board 126 mm wide with a hole in the middle — the decouplers snapped to the
held IC, the rest of its circuit did not. With no requested outline nothing
pins the free block to the origin, so it is translated as one rigid block to sit
just LEFT of the held parts, top-aligned with them — left, because the
cascade's connector column is the block's left edge, and it must stay the
board's left edge. The legalizer then clears
any residual overlap as it does on every board.

Only boards with at least one absolute hard anchor and no explicit outline are
touched; every other board is byte-identical.
"""
from __future__ import annotations


def _bbox(refs, positions, box_half, offsets):
    xs0, ys0, xs1, ys1 = [], [], [], []
    for ref in refs:
        x, y = positions[ref]
        ox, oy = offsets.get(ref, (0.0, 0.0))
        hw, hh = box_half.get(ref, (0.0, 0.0))
        cx, cy = x + ox, y + oy
        xs0.append(cx - hw)
        ys0.append(cy - hh)
        xs1.append(cx + hw)
        ys1.append(cy + hh)
    if not xs0:
        return None
    return min(xs0), min(ys0), max(xs1), max(ys1)


def move_free_block_beside_locks(positions: dict, locked: dict, *, box_half: dict,
                                 offsets: dict, gap_mm: float) -> tuple | None:
    """Translate every non-locked entry of ``positions`` so the block sits
    ``gap_mm`` left of the locked parts' bbox, top edges aligned.

    ``positions`` must not yet hold the locked parts. Mutates it in place and
    returns the ``(dx, dy)`` applied, or ``None`` when there is nothing to do.
    """
    free = [r for r in positions if r not in locked]
    if not free or not locked:
        return None
    lock_box = _bbox(locked, locked, box_half, offsets)
    free_box = _bbox(free, positions, box_half, offsets)
    if lock_box is None or free_box is None:
        return None
    dx = round(lock_box[0] - gap_mm - free_box[2], 4)
    dy = round(lock_box[1] - free_box[1], 4)
    for r in free:
        x, y = positions[r]
        positions[r] = (x + dx, y + dy)
    return dx, dy


def seat_column_then_frame(positions: dict, connectors, locked: dict, *, cfg, expl,
                           edge_plan, box_half: dict, offsets: dict) -> tuple | None:
    """The cascade's step A, then the SR-3279 frame move.

    Without an edge plan, the connectors are stacked down the left edge
    (courtyard left edge at x≈0) — the cascade's own column, unchanged. Then, on
    a board with a held part, no explicit outline and no edge plan, the free
    block is moved beside the held parts (:func:`move_free_block_beside_locks`).
    Returns the ``(dx, dy)`` applied, or ``None``.
    """
    cy = cfg.board_margin_mm
    for c in connectors if edge_plan is None else ():
        chw, chh = box_half[c.ref]
        ox, oy = offsets.get(c.ref, (0.0, 0.0))
        positions[c.ref] = (chw - ox, cy + chh - oy)
        cy += 2 * chh + cfg.cluster_gap_mm
    if not (locked and expl is None and edge_plan is None):
        return None
    return move_free_block_beside_locks(positions, locked, box_half=box_half,
                                        offsets=offsets, gap_mm=cfg.inter_cluster_gap_mm)
