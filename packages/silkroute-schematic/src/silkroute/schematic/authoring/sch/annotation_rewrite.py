"""Writing shifts back: ``rewrite_anchor``, ``dedup_annotations_in_lines`` and the wire splits at
pin tips it performs.

Split out of :mod:`annotation_collisions` (SR-1815); re-exported there.
"""
from __future__ import annotations

import re
from typing import Optional

from .annotation_parse import (
    collect_items_from_lines,
)
from .annotation_resolve import (
    resolve_annotation_collisions,
)

# Match (at x y rot) inside a top-level form's first child clause.
# Anchored on a leading tab + double-tab so we don't accidentally
# rewrite property (at …) clauses inside a nested symbol block
# (those have triple-tab indentation). Captures the rotation
# trailing-digit so the rewriter can also update it.
_AT_RE = re.compile(
    r'(\n\t\t\(at )(-?\d+\.\d+)( )(-?\d+\.\d+)( \d+\)|\))',
)


def rewrite_anchor(
    block: str, new_anchor: tuple[float, float],
    *, new_rotation: Optional[int] = None,
) -> str:
    """Rewrite the *first* ``(at x y …)`` clause in ``block``.

    Always updates the (x, y); if ``new_rotation`` is provided, also
    replaces the trailing rotation digit. ``(at x y)`` blocks without
    a rotation slot (some KiCad forms) are left as-is on rotation.

    The first ``(at …)`` is always the top-level anchor for the
    enclosing form (label / hier_label / text / text_box). Subsequent
    ``(at …)`` clauses are nested properties / effects that we
    deliberately don't touch.
    """
    nx, ny = new_anchor

    def _sub(m: re.Match) -> str:
        rot_tail = m.group(5)
        if new_rotation is not None and rot_tail.startswith(" "):
            rot_tail = f" {int(new_rotation)})"
        return f"{m.group(1)}{nx:.4f}{m.group(3)}{ny:.4f}{rot_tail}"

    return _AT_RE.sub(_sub, block, count=1)


def dedup_annotations_in_lines(
    lines: list[str],
    body_bboxes: list[tuple[float, float, float, float]],
    *,
    hard_body_bboxes: list[tuple[float, float, float, float]] | None = None,
    pin_tip_positions: set[tuple[float, float]] | None = None,
    pinned_uuids: set[str] | None = None,
) -> int:
    """Run :func:`resolve_annotation_collisions` over the text-bearing
    blocks in ``lines`` and rewrite their anchor clauses in place.

    Returns the number of blocks whose anchor was shifted (informational
    — primarily for debugging / benchmark logging).

    Mutates ``lines`` in place. Non-text blocks are skipped. Pinned
    text blocks (hier_label / global_label) appear as obstacles but
    are never shifted; their bboxes still contribute to the collision
    pool so lower-priority items navigate around them.

    ``body_bboxes`` is the SOFT obstacle list (pin_text + free
    annotations); ``hard_body_bboxes`` is the HARD list (component
    bodies). Splitting them lets the resolver score body overlaps
    strictly above pin-text overlaps — a label that grazes a few
    pin-text bboxes outside the body always beats a label that cuts
    through the body interior. Callers that haven't been updated
    can still pass everything via ``body_bboxes`` (treated as soft).
    """
    # Build (line_idx, block) pairs and parse each.
    line_blocks = list(enumerate(lines))
    items_with_idx = collect_items_from_lines(
        line_blocks, pin_tip_positions=pin_tip_positions,
        pinned_uuids=pinned_uuids,
    )
    if not items_with_idx:
        return 0

    items = [it for _i, it in items_with_idx]
    resolved = resolve_annotation_collisions(
        items, body_bboxes, hard_body_bboxes=hard_body_bboxes,
    )

    shifted_count = 0
    # Wire-interior label shifts can't rewrite the existing wire's
    # endpoint (the original anchor was an interior point, not an
    # endpoint) — connectivity instead bonds via a junction at the
    # old anchor + a new short stub wire from old → new. Collected
    # here, appended to ``lines`` after the in-place rewrite loop so
    # we don't disturb live ``line_idx`` references.
    interior_stubs: list[tuple[tuple[float, float], tuple[float, float]]] = []

    # Pending wire splits — applied AFTER the writeback loop. Inline
    # splits would invalidate every subsequent item's parse-time
    # ``line_idx`` (a known bug: e.g. SWDIO@(77.47,38.1) silently
    # overwritten by TPS25810_CHG_HI_EN's writeback because
    # _split_wire_at_pin_tips_through shifted indices mid-iteration).
    pending_splits: list[int] = []
    for (line_idx, original), new_item in zip(items_with_idx, resolved):
        anchor_changed = new_item.anchor != original.anchor
        rotation_changed = new_item.rotation_deg != original.rotation_deg
        if not (anchor_changed or rotation_changed):
            continue
        if new_item.is_pinned:
            continue
        new_rotation: Optional[int] = (
            new_item.rotation_deg if rotation_changed else None
        )
        lines[line_idx] = rewrite_anchor(
            lines[line_idx], new_item.anchor, new_rotation=new_rotation,
        )
        shifted_count += 1
        # If the anchor moved AND the item has a bonded wire, restore
        # connectivity. Endpoint-attached labels rewrite the wire's
        # matching endpoint (existing). Interior-attached labels add
        # a junction + new stub at the original anchor (Slice 3).
        # Pin-bonded labels (no wire bond but anchor at pin tip; SINGLE_LABEL
        # fallback emission) emit a new stub wire from the pin tip
        # to the new anchor — KiCad's connect-by-coord bonds at the
        # pin end, and the wire carries the bond to the shifted label.
        if anchor_changed and new_item.wire_line_idx is not None:
            old_anchor = original.anchor
            if new_item.wire_attachment == "interior":
                interior_stubs.append((old_anchor, new_item.anchor))
            else:
                wire_idx = new_item.wire_line_idx
                lines[wire_idx] = _rewrite_wire_endpoint(
                    lines[wire_idx], old_anchor, new_item.anchor,
                )
                # Suite C follow-up — if the wire extension now
                # passes through a part pin tip, split the wire at
                # each pin so KiCad's connect-by-endpoint rule bonds
                # them. DEFERRED to a post-loop pass — splits insert
                # blocks into ``lines`` and invalidate every
                # subsequent item's parse-time ``line_idx``, which
                # silently overwrites unrelated labels (e.g.
                # SWDIO/R20.2 clobbered by TPS25810_CHG_HI_EN's
                # writeback when its index was reused by the
                # post-split shift).
                if pin_tip_positions:
                    pending_splits.append(wire_idx)
        elif anchor_changed and new_item.pin_tip_bond is not None:
            # Pin-bonded label shifted: emit a new wire stub from the
            # pin tip to the new anchor so KiCad's connect-by-coord
            # rule preserves the electrical bond. Reuse the interior-
            # stub emitter; the junction it adds at the pin coord is
            # visually a normal connection dot on the pin, not an
            # artifact.
            interior_stubs.append((new_item.pin_tip_bond, new_item.anchor))

    # Emit the collected interior-attachment fixups. Insert BEFORE the
    # closing ``)`` of the ``(kicad_sch …)`` form — appending after it
    # would break the top-level s-expression structure.
    # Apply deferred wire splits AFTER the writeback loop completes,
    # in REVERSE index order so each insert doesn't invalidate the
    # next pending wire_idx (a higher index is still valid as long as
    # we haven't touched anything past it).
    if pending_splits and pin_tip_positions is not None:
        for wire_idx in sorted(set(pending_splits), reverse=True):
            _split_wire_at_pin_tips_through(
                lines, wire_idx, pin_tip_positions,
            )

    if interior_stubs:
        new_blocks = _emit_interior_stub_blocks(interior_stubs)
        if lines and lines[-1].rstrip() == ")":
            lines[-1:-1] = new_blocks
        else:
            lines.extend(new_blocks)
    return shifted_count


def _emit_interior_stub_blocks(
    stubs: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[str]:
    """Render junction + wire blocks for each interior-shift fixup.

    For an interior-attached label that moved from ``old`` to ``new``,
    we add:
      - one ``(junction)`` at ``old`` so the original wire (passing
        through ``old``) bonds to anything else meeting there, and
      - one ``(wire)`` from ``old`` to ``new`` so the label's new
        position is electrically connected back to the bus.

    UUIDs are deterministic (derived from coords) so re-emits with
    the same spec stay byte-identical.
    """
    import hashlib

    out: list[str] = []
    for (ox, oy), (nx, ny) in stubs:
        seed = f"interior-stub:{ox:.4f},{oy:.4f}->{nx:.4f},{ny:.4f}"
        h = hashlib.sha1(seed.encode()).hexdigest()
        # 8-4-4-4-12 UUID-shape from the SHA-1 prefix.
        junc_uuid = f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"
        wire_seed = f"{seed}#wire"
        wh = hashlib.sha1(wire_seed.encode()).hexdigest()
        wire_uuid = (
            f"{wh[0:8]}-{wh[8:12]}-{wh[12:16]}-{wh[16:20]}-{wh[20:32]}"
        )
        out.append(
            f'\t(junction\n'
            f'\t\t(at {ox:.4f} {oy:.4f})\n'
            f'\t\t(diameter 0)\n'
            f'\t\t(color 0 0 0 0)\n'
            f'\t\t(uuid "{junc_uuid}")\n'
            f'\t)'
        )
        out.append(
            f'\t(wire\n'
            f'\t\t(pts (xy {ox:.4f} {oy:.4f}) (xy {nx:.4f} {ny:.4f}))\n'
            f'\t\t(stroke (width 0) (type default))\n'
            f'\t\t(uuid "{wire_uuid}")\n'
            f'\t)'
        )
    return out


_WIRE_PTS_RE = re.compile(
    r"\(pts\s+\(xy\s+(?P<x1>-?\d+\.?\d*)\s+(?P<y1>-?\d+\.?\d*)\)"
    r"\s+\(xy\s+(?P<x2>-?\d+\.?\d*)\s+(?P<y2>-?\d+\.?\d*)\)\)"
)


def _split_wire_at_pin_tips_through(
    lines: list[str],
    wire_idx: int,
    pin_tip_positions: set[tuple[float, float]],
    *,
    tol: float = 0.01,
) -> None:
    """If the wire at ``lines[wire_idx]`` passes through any pin tip
    coord on its interior (i.e. the pin sits strictly between the
    wire's two endpoints on the same axis), replace the single wire
    block with multiple wire blocks split at each crossed pin coord.

    KiCad bonds pin tips to wires only at wire ENDPOINTS — a pin
    sitting on a wire's interior is silently disconnected. The
    annotation-collision resolver can rewrite a wire's endpoint to
    follow a shifted label, extending the wire past intermediate
    pins. This helper restores connectivity by splitting.

    Mutates ``lines`` in place; on no-op cases (no pins on path)
    the original block stays.
    """
    block = lines[wire_idx]
    m = _WIRE_PTS_RE.search(block)
    if m is None:
        return
    ax = round(float(m.group("x1")), 4)
    ay = round(float(m.group("y1")), 4)
    bx = round(float(m.group("x2")), 4)
    by = round(float(m.group("y2")), 4)

    # Manhattan-only: vertical (same x) or horizontal (same y).
    if abs(ax - bx) < tol:
        # Vertical wire at x=ax, y range [min, max].
        x = ax
        lo, hi = (ay, by) if ay <= by else (by, ay)
        crossings = sorted({
            round(py, 4)
            for (px, py) in pin_tip_positions
            if abs(px - x) < tol and lo + tol < py < hi - tol
        })
        if not crossings:
            return
        # Walk from the original 'a' endpoint to 'b', splitting in
        # the SAME a→b direction so wire UUIDs we generate per-split
        # come out deterministic.
        path_y = [ay] + (crossings if ay < by else list(reversed(crossings))) + [by]
        new_pts = [(x, y) for y in path_y]
    elif abs(ay - by) < tol:
        y = ay
        lo, hi = (ax, bx) if ax <= bx else (bx, ax)
        crossings = sorted({
            round(px, 4)
            for (px, py) in pin_tip_positions
            if abs(py - y) < tol and lo + tol < px < hi - tol
        })
        if not crossings:
            return
        path_x = [ax] + (crossings if ax < bx else list(reversed(crossings))) + [bx]
        new_pts = [(x, y) for x in path_x]
    else:
        # Diagonal — outside the Manhattan emitter's output. Skip.
        return

    # Compose replacement blocks: rewrite the existing block to be
    # the FIRST segment, append fresh blocks for the rest. The new
    # blocks reuse the existing block's metadata (stroke / uuid /
    # etc.) except for the (pts ...) clause — uuid stays only on
    # the first block (KiCad accepts wires without a unique uuid
    # but for cleanliness we just reuse it).
    first_a, first_b = new_pts[0], new_pts[1]
    new_first = _WIRE_PTS_RE.sub(
        f"(pts (xy {first_a[0]:.4f} {first_a[1]:.4f}) "
        f"(xy {first_b[0]:.4f} {first_b[1]:.4f}))",
        block, count=1,
    )
    extra_blocks: list[str] = []
    for i in range(1, len(new_pts) - 1):
        seg_a, seg_b = new_pts[i], new_pts[i + 1]
        # Replace the uuid in the extra blocks so KiCad doesn't
        # see duplicate uuids. Append the seg index to the original.
        new_block = _WIRE_PTS_RE.sub(
            f"(pts (xy {seg_a[0]:.4f} {seg_a[1]:.4f}) "
            f"(xy {seg_b[0]:.4f} {seg_b[1]:.4f}))",
            block, count=1,
        )
        new_block = re.sub(
            r'\(uuid\s+"([^"]+)"\)',
            lambda mm, i=i: f'(uuid "{mm.group(1)}-split-{i}")',
            new_block,
            count=1,
        )
        extra_blocks.append(new_block)
    lines[wire_idx] = new_first
    if extra_blocks:
        # Insert AFTER the rewritten first block.
        lines[wire_idx + 1:wire_idx + 1] = extra_blocks


def split_all_wires_through_pin_tips(
    lines: list[str],
    pin_tip_positions: set[tuple[float, float]],
) -> int:
    """Walk every emitted wire in ``lines`` and split any whose
    interior passes through a pin tip. Returns the number of wires
    that were split.

    Same semantics as :func:`_split_wire_at_pin_tips_through` but
    applied to ALL wires, not just resolver-rewritten ones. The
    trace solver can emit a single long wire that happens to align
    with a column of pins (visible failure: a vertical wire crossing
    8 consecutive BQ25622 pins on solar_charger's charge sheet — none
    of those pins bond because KiCad's connect-by-endpoint rule fires
    only at wire endpoints).

    Walk indices in REVERSE so each split's inserted blocks don't
    invalidate the indices of unprocessed earlier wires.
    """
    if not pin_tip_positions:
        return 0
    # Snapshot wire indices first; the split shifts subsequent indices.
    wire_indices = [
        i for i, ln in enumerate(lines)
        if _WIRE_PTS_RE.search(ln) and "(wire" in ln
    ]
    split_count = 0
    for wire_idx in reversed(wire_indices):
        before = len(lines)
        _split_wire_at_pin_tips_through(lines, wire_idx, pin_tip_positions)
        if len(lines) > before:
            split_count += 1
    return split_count


def _rewrite_wire_endpoint(
    wire_block: str,
    old_endpoint: tuple[float, float],
    new_endpoint: tuple[float, float],
) -> str:
    """Replace the ``(xy ox oy)`` clause matching ``old_endpoint`` with
    ``(xy nx ny)``. The other ``(xy …)`` clause is left untouched (it's
    the pin tip we shouldn't move).

    Matches by rounding both coords to 4 decimal places — the emitter
    prints with that precision. If neither (xy) matches, returns the
    block unchanged (caller will see a dangling label on ERC, which is
    the right diagnostic).
    """
    ox = f"{old_endpoint[0]:.4f}"
    oy = f"{old_endpoint[1]:.4f}"
    nx = f"{new_endpoint[0]:.4f}"
    ny = f"{new_endpoint[1]:.4f}"
    # Only rewrite the FIRST matching (xy ox oy) — if both xy clauses
    # somehow coincide (degenerate zero-length wire) we shouldn't
    # rewrite both.
    return wire_block.replace(f"(xy {ox} {oy})", f"(xy {nx} {ny})", 1)
