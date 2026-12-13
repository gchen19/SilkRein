"""Phase 4d-trace-5 — Cleanup pass on emitted segments.

Runs after MST emit + parallel-shift + label-placement. Polishes
cosmetic artifacts:
  - Z-shape recentering (mid-segment moves to midpoint when both
    ends are free)
  - Co-linear segment merging (two segments with shared endpoint
    + same direction → one)
  - Duplicate segment removal

Pure function. Per Decision #5 of the trace-solver strategy:
iterate at most ``MAX_CLEANUP_ITERS`` passes; bail out otherwise.

# Ported in spirit from tscircuit/schematic-trace-solver (MIT —
# see THIRD_PARTY_NOTICES.md). Their ``TraceCleanupSolver`` does
# the same three operations (``balanceZShapes`` + duplicate-drop
# + co-linear merge) plus a ``countTurns`` metric for QA.
# Original: lib/solvers/TraceCleanupSolver/balanceZShapes.ts
#           + countTurns.ts.

Algorithm contract (Decision #6 — pure + deterministic):
- Input list is never mutated.
- Iteration order is segment-index stable.
- Float coords are rounded to ``_COORD_QUANT`` for endpoint
  matching only — emitted coords stay at full precision.
"""
from __future__ import annotations

from dataclasses import replace

from ..sch.geometry import segment_crosses_bbox as _segment_crosses_bbox
from .types import WireSegment

# Cap on the iterative balance-Z loop. Per Decision #5 (iterate,
# don't optimize) — six passes resolves the practical fixtures
# while keeping run time bounded. Mirrors
# ``MAX_OVERLAP_SHIFT_ITERS`` in ``overlap_shift.py``.
MAX_CLEANUP_ITERS = 6

# Endpoint-match quantization. 4 decimals = 0.0001 mm — well
# under any KiCad-meaningful resolution but fine enough that two
# segments produced by the same elbow chooser still bucket
# together.
_COORD_QUANT = 4

# Phase 4d-trace-tighten-2 inline follow-up: when Z-balance moves the
# leg to the midpoint of the two H pieces, the raw midpoint can land
# off the 1.27 mm KiCad grid (e.g. endpoints at 50.8 and 52.07 give
# midpoint 51.435). KiCad ERC then flags endpoint_off_grid. Snap the
# midpoint to the standard grid ONLY when both free endpoints are
# already on-grid; if the inputs are off-grid (synthetic test
# fixtures), leave the midpoint at its raw value so existing test
# expectations stay valid. The on-grid path is what fires on real
# solar_charger wires.
_GRID_MM = 1.27
_GRID_EPS = 1e-6


def _is_on_grid(v: float) -> bool:
    return abs(v - round(v / _GRID_MM) * _GRID_MM) < _GRID_EPS


def _snap_grid(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _q(p: tuple[float, float]) -> tuple[float, float]:
    """Quantized coord for endpoint-equality lookup."""
    return (round(p[0], _COORD_QUANT), round(p[1], _COORD_QUANT))


def _seg_axis(seg: WireSegment) -> str:
    """Return ``"horizontal"``, ``"vertical"``, or ``"degenerate"``.

    Degenerate covers zero-length segments (both endpoints equal)
    and diagonals (the MST emitter doesn't produce diagonals, but
    parallel-shift can compose stubs that aren't perfectly
    axis-aligned in pathological cases).
    """
    ax, ay = seg.a
    bx, by = seg.b
    if abs(ax - bx) < 1e-6 and abs(ay - by) < 1e-6:
        return "degenerate"
    if abs(ay - by) < 1e-6:
        return "horizontal"
    if abs(ax - bx) < 1e-6:
        return "vertical"
    return "degenerate"


def _drop_duplicates(segs: list[WireSegment]) -> list[WireSegment]:
    """Remove duplicate segments.

    Two segments are duplicates when they share the same net_name
    and either ``(a, b)`` or ``(b, a)`` (reverse endpoints — same
    line, opposite drawing direction). The first occurrence wins.
    """
    seen: set[tuple[str, tuple[float, float], tuple[float, float]]] = set()
    out: list[WireSegment] = []
    for seg in segs:
        ka = _q(seg.a)
        kb = _q(seg.b)
        # Canonicalize endpoint order so (a→b) and (b→a) collide.
        if ka <= kb:
            key = (seg.net_name, ka, kb)
        else:
            key = (seg.net_name, kb, ka)
        if key in seen:
            continue
        seen.add(key)
        out.append(seg)
    return out


def _try_merge_pair(
    s1: WireSegment, s2: WireSegment,
    endpoint_count: dict | None = None,
    pin_positions: frozenset[tuple[float, float]] = frozenset(),
) -> WireSegment | None:
    """If ``s1`` + ``s2`` are co-linear + share an endpoint + go
    in the same direction, return the merged segment. Else
    ``None``.

    Same direction means both are on the same axis at the same
    constant coord, AND their non-constant ranges meet
    head-to-tail without overlap (overlap-and-merge is left to
    the dedupe pass — co-linear merge is strictly the
    end-to-end case).

    ``endpoint_count``: optional ``coord → seg-endpoint count``
    map. When provided, the merge bails if the shared endpoint
    has count > 2 — i.e. another segment also terminates there
    (T-junction at a pin tip or a polyline branch). Merging
    through such a junction would orphan the third segment's
    endpoint, since KiCad wires only connect at literal
    endpoints. This is a CORRECTNESS guard: without it, cleanup
    introduces ``pin_not_connected`` ERC errors.
    """
    if s1.net_name != s2.net_name:
        return None
    ax1 = _seg_axis(s1)
    ax2 = _seg_axis(s2)
    if ax1 != ax2 or ax1 == "degenerate":
        return None

    def _junction_clear(joint: tuple[float, float]) -> bool:
        joint_q = _q(joint)
        # Pin-tip guard: a pin sitting at the merge joint would be
        # orphaned by the merge (the pin connects via wire endpoint;
        # the joint disappears after merge).
        if joint_q in pin_positions:
            return False
        if endpoint_count is None:
            return True
        return endpoint_count.get(joint_q, 0) <= 2

    if ax1 == "horizontal":
        # Same Y?
        if abs(s1.a[1] - s2.a[1]) > 1e-6:
            return None
        x1_lo = min(s1.a[0], s1.b[0])
        x1_hi = max(s1.a[0], s1.b[0])
        x2_lo = min(s2.a[0], s2.b[0])
        x2_hi = max(s2.a[0], s2.b[0])
        if abs(x1_hi - x2_lo) < 1e-6:
            joint = (x1_hi, s1.a[1])
            if not _junction_clear(joint):
                return None
            return replace(s1, a=(x1_lo, s1.a[1]), b=(x2_hi, s1.a[1]))
        if abs(x2_hi - x1_lo) < 1e-6:
            joint = (x2_hi, s1.a[1])
            if not _junction_clear(joint):
                return None
            return replace(s1, a=(x2_lo, s1.a[1]), b=(x1_hi, s1.a[1]))
        return None
    # vertical
    if abs(s1.a[0] - s2.a[0]) > 1e-6:
        return None
    y1_lo = min(s1.a[1], s1.b[1])
    y1_hi = max(s1.a[1], s1.b[1])
    y2_lo = min(s2.a[1], s2.b[1])
    y2_hi = max(s2.a[1], s2.b[1])
    if abs(y1_hi - y2_lo) < 1e-6:
        joint = (s1.a[0], y1_hi)
        if not _junction_clear(joint):
            return None
        return replace(s1, a=(s1.a[0], y1_lo), b=(s1.a[0], y2_hi))
    if abs(y2_hi - y1_lo) < 1e-6:
        joint = (s1.a[0], y2_hi)
        if not _junction_clear(joint):
            return None
        return replace(s1, a=(s1.a[0], y2_lo), b=(s1.a[0], y1_hi))
    return None


def _merge_collinear(
    segs: list[WireSegment],
    pin_positions: frozenset[tuple[float, float]] = frozenset(),
) -> list[WireSegment]:
    """Merge co-linear adjacent segments.

    Iterates in scan order: for each segment, look for a later
    segment that's mergeable; if found, replace the pair with
    the merged segment and rescan from the merge point. Bounded
    by O(N²) per pass but capped via the outer iteration loop.

    Refreshes the endpoint-count map after each successful merge
    so subsequent merges see the updated junction counts (the
    merged segment's two new endpoints take the place of the
    two old segments' four endpoints, with the shared joint
    removed).
    """
    out = list(segs)
    endpoint_count = _build_endpoint_count(out)
    i = 0
    while i < len(out):
        merged_any = False
        j = i + 1
        while j < len(out):
            m = _try_merge_pair(out[i], out[j], endpoint_count, pin_positions)
            if m is not None:
                # Update endpoint_count: subtract the four old
                # endpoints, add the two new merged endpoints.
                for ep in (out[i].a, out[i].b, out[j].a, out[j].b):
                    key = _q(ep)
                    endpoint_count[key] = max(0, endpoint_count.get(key, 0) - 1)
                for ep in (m.a, m.b):
                    key = _q(ep)
                    endpoint_count[key] = endpoint_count.get(key, 0) + 1
                out[i] = m
                out.pop(j)
                merged_any = True
                continue
            j += 1
        if not merged_any:
            i += 1
    return out


def _build_endpoint_count(segs: list[WireSegment]) -> dict:
    """Map quantized coord → number of segment endpoints touching it.

    Used to detect "free" endpoints (count == 1) vs polyline-
    interior junctions (count >= 2). A leg is safe to recenter
    only when both its endpoints have count == 2 (touching the
    A and C horizontal pieces of a Z and nothing else).
    """
    count: dict = {}
    for s in segs:
        for ep in (s.a, s.b):
            key = _q(ep)
            count[key] = count.get(key, 0) + 1
    return count


def _try_balance_z(
    segs: list[WireSegment],
    body_bboxes: list[tuple[float, float, float, float]],
    pin_positions: frozenset[tuple[float, float]] = frozenset(),
) -> tuple[list[WireSegment], bool]:
    """One pass of Z-shape balancing.

    Returns ``(new_segs, moved)``. ``moved=True`` signals the
    caller should iterate.

    Z-shape recipe (horizontal-leg variant):
        A: (ax, y1)→(lx, y1)              # horizontal
        B: (lx, y1)→(lx, y2)              # vertical leg
        C: (lx, y2)→(cx, y2)              # horizontal
    The leg X = lx sits between ax and cx. Balanced position is
    midpoint = (ax + cx) / 2. Moving the leg requires:
      - both endpoints of B touch only A and C (count == 2 each)
      - moved leg + retracted A + extended C don't cross any
        non-self body bbox
      - NEITHER leg endpoint coincides with a part-pin tip — pins
        are wire anchors that don't appear in the endpoint count
        (only segment endpoints do). Moving the leg away from a
        pin would orphan its connection (KiCad wires bond at
        endpoints only). This is the same correctness guard as
        the co-linear merge's junction check, just for the
        balance op.

    Mirrored for vertical-A / vertical-C variant (V-H-V leg).

    On the first balanceable Z found, return the updated list +
    True. Otherwise return the input + False. Per-pass single-
    move keeps iteration bounded + deterministic.
    """
    endpoint_count = _build_endpoint_count(segs)
    n = len(segs)

    # Bucket segments by axis for cheap pairing.
    horizontal_idx: list[int] = []
    vertical_idx: list[int] = []
    for k in range(n):
        ax = _seg_axis(segs[k])
        if ax == "horizontal":
            horizontal_idx.append(k)
        elif ax == "vertical":
            vertical_idx.append(k)

    # H-V-H Z: A and C horizontal, B vertical.
    # The leg's two endpoints touch one horizontal each; recenter to
    # the midpoint between the H pieces' free endpoints.
    for v_idx in vertical_idx:
        b_seg = segs[v_idx]
        bx = b_seg.a[0]
        b_y_lo = min(b_seg.a[1], b_seg.b[1])
        b_y_hi = max(b_seg.a[1], b_seg.b[1])
        top_key = _q((bx, b_y_hi))
        bot_key = _q((bx, b_y_lo))
        if endpoint_count.get(top_key, 0) != 2:
            continue
        if endpoint_count.get(bot_key, 0) != 2:
            continue
        # Pin-tip guard: don't move a leg whose endpoints are at a
        # part pin (KiCad wire bonds happen only at endpoints).
        if top_key in pin_positions or bot_key in pin_positions:
            continue
        # Find the H neighbor at each leg endpoint. ``top_idx`` is
        # the H attached at y=b_y_hi; ``bot_idx`` is the H attached
        # at y=b_y_lo. We re-attach each to the midpoint X at its
        # OWN y, not the leg's a/b ordering (which can flip).
        top_idx = _find_neighbor(segs, horizontal_idx, v_idx, (bx, b_y_hi))
        bot_idx = _find_neighbor(segs, horizontal_idx, v_idx, (bx, b_y_lo))
        if top_idx is None or bot_idx is None:
            continue
        top_seg = segs[top_idx]
        bot_seg = segs[bot_idx]
        if (
            top_seg.net_name != b_seg.net_name
            or bot_seg.net_name != b_seg.net_name
        ):
            continue
        top_free = _other_endpoint(top_seg, (bx, b_y_hi))
        bot_free = _other_endpoint(bot_seg, (bx, b_y_lo))
        if top_free is None or bot_free is None:
            continue
        raw_mid_x = (top_free[0] + bot_free[0]) / 2.0
        if _is_on_grid(top_free[0]) and _is_on_grid(bot_free[0]):
            midpoint_x = _snap_grid(raw_mid_x)
            lo_x = min(top_free[0], bot_free[0])
            hi_x = max(top_free[0], bot_free[0])
            if not (lo_x < midpoint_x < hi_x):
                continue
        else:
            midpoint_x = raw_mid_x
        if abs(midpoint_x - bx) < 1e-6:
            continue  # already balanced
        new_top = replace(top_seg, a=top_free, b=(midpoint_x, b_y_hi))
        new_bot = replace(bot_seg, a=(midpoint_x, b_y_lo), b=bot_free)
        new_leg = replace(
            b_seg,
            a=(midpoint_x, b_y_lo),
            b=(midpoint_x, b_y_hi),
        )
        if _any_segment_crosses(new_top, body_bboxes):
            continue
        if _any_segment_crosses(new_bot, body_bboxes):
            continue
        if _any_segment_crosses(new_leg, body_bboxes):
            continue
        new_segs = list(segs)
        new_segs[top_idx] = new_top
        new_segs[bot_idx] = new_bot
        new_segs[v_idx] = new_leg
        return (new_segs, True)

    # V-H-V Z: A and C vertical, B horizontal.
    for h_idx in horizontal_idx:
        b_seg = segs[h_idx]
        by = b_seg.a[1]
        b_x_lo = min(b_seg.a[0], b_seg.b[0])
        b_x_hi = max(b_seg.a[0], b_seg.b[0])
        left_key = _q((b_x_lo, by))
        right_key = _q((b_x_hi, by))
        if endpoint_count.get(left_key, 0) != 2:
            continue
        if endpoint_count.get(right_key, 0) != 2:
            continue
        # Pin-tip guard (see H-V-H block above).
        if left_key in pin_positions or right_key in pin_positions:
            continue
        left_idx = _find_neighbor(segs, vertical_idx, h_idx, (b_x_lo, by))
        right_idx = _find_neighbor(segs, vertical_idx, h_idx, (b_x_hi, by))
        if left_idx is None or right_idx is None:
            continue
        left_seg = segs[left_idx]
        right_seg = segs[right_idx]
        if (
            left_seg.net_name != b_seg.net_name
            or right_seg.net_name != b_seg.net_name
        ):
            continue
        left_free = _other_endpoint(left_seg, (b_x_lo, by))
        right_free = _other_endpoint(right_seg, (b_x_hi, by))
        if left_free is None or right_free is None:
            continue
        raw_mid_y = (left_free[1] + right_free[1]) / 2.0
        if _is_on_grid(left_free[1]) and _is_on_grid(right_free[1]):
            midpoint_y = _snap_grid(raw_mid_y)
            lo_y = min(left_free[1], right_free[1])
            hi_y = max(left_free[1], right_free[1])
            if not (lo_y < midpoint_y < hi_y):
                continue
        else:
            midpoint_y = raw_mid_y
        if abs(midpoint_y - by) < 1e-6:
            continue
        new_left = replace(left_seg, a=left_free, b=(b_x_lo, midpoint_y))
        new_right = replace(right_seg, a=(b_x_hi, midpoint_y), b=right_free)
        new_leg = replace(
            b_seg,
            a=(b_x_lo, midpoint_y),
            b=(b_x_hi, midpoint_y),
        )
        if _any_segment_crosses(new_left, body_bboxes):
            continue
        if _any_segment_crosses(new_right, body_bboxes):
            continue
        if _any_segment_crosses(new_leg, body_bboxes):
            continue
        new_segs = list(segs)
        new_segs[left_idx] = new_left
        new_segs[right_idx] = new_right
        new_segs[h_idx] = new_leg
        return (new_segs, True)

    return (segs, False)


def _find_neighbor(
    segs: list[WireSegment], indices: list[int],
    skip_idx: int, target: tuple[float, float],
) -> int | None:
    """Index of the segment in ``indices`` with an endpoint at ``target``.

    Used by Z-balance to locate the H or V neighbors at each leg
    endpoint. Caller pre-buckets the index list by axis.
    """
    qt = _q(target)
    for k in indices:
        if k == skip_idx:
            continue
        s = segs[k]
        if _q(s.a) == qt or _q(s.b) == qt:
            return k
    return None


def _other_endpoint(
    seg: WireSegment, ep: tuple[float, float],
) -> tuple[float, float] | None:
    """Return the seg endpoint that's NOT ``ep``. ``None`` if neither matches."""
    qe = _q(ep)
    if _q(seg.a) == qe:
        return seg.b
    if _q(seg.b) == qe:
        return seg.a
    return None


def _any_segment_crosses(
    seg: WireSegment,
    body_bboxes: list[tuple[float, float, float, float]],
) -> bool:
    for bb in body_bboxes:
        if _segment_crosses_bbox(seg.a, seg.b, bb):
            return True
    return False


def cleanup_segments(
    segments: list[WireSegment],
    body_bboxes: list[tuple[float, float, float, float]],
    pin_positions: frozenset[tuple[float, float]] | None = None,
) -> list[WireSegment]:
    """Polish ``segments``: dedupe, merge co-linear, balance Z-shapes.

    Pure function — input list is not mutated; caller gets a new list.

    Algorithm (per the strategy doc § 4d-trace-5):
      1. Drop duplicates (same endpoints + same net, or reversed endpoints).
      2. Merge co-linear adjacent segments (shared endpoint + same axis +
         same constant coord, head-to-tail).
      3. Iterate up to ``MAX_CLEANUP_ITERS``: balance one Z-shape per
         pass by moving the leg to the midpoint between the outer
         segments' free endpoints, IFF the move doesn't introduce a
         body-bbox crossing. Stop early when a pass moves nothing.
      4. Re-drop duplicates (a balanced Z can co-linearize with a
         pre-existing segment in degenerate cases).

    Args:
        segments: input list (not mutated).
        body_bboxes: every part body bbox in world coords. Used by
            the Z-balance step to reject moves that would push a wire
            through a part body. Pass an empty list for synthetic
            tests that don't model bodies.
        pin_positions: every part pin tip in world coords. Merge +
            balance ops bail when they would orphan a pin endpoint
            (KiCad wires only bond at literal endpoints, so a merge
            *through* a pin tip silently breaks connectivity). Pass
            ``None`` (or omit) for synthetic tests that don't model
            pins; those exercise the geometric ops only.

    Returns:
        New list of WireSegment.
    """
    pins = pin_positions or frozenset()
    out = _drop_duplicates(list(segments))
    out = _merge_collinear(out, pin_positions=pins)

    for _ in range(MAX_CLEANUP_ITERS):
        out, moved = _try_balance_z(out, body_bboxes, pin_positions=pins)
        if not moved:
            break

    out = _drop_duplicates(out)
    return out


def count_turns(segments: list[WireSegment]) -> dict[str, int]:
    """Per-net bend count.

    A "turn" is a pair of consecutive segments on the same net that
    meet at an endpoint AND change axis (one horizontal, one
    vertical). For QA logging — feeds the post-cleanup ratio metric
    in ``measure_trace_solver.py``.

    Returned dict has every net_name in ``segments`` (zero-bend
    nets included).
    """
    by_net: dict[str, list[WireSegment]] = {}
    for s in segments:
        by_net.setdefault(s.net_name, []).append(s)

    out: dict[str, int] = {}
    for net_name, net_segs in by_net.items():
        # Build endpoint → list of (seg_idx, axis) for this net.
        endpoint_segs: dict = {}
        for k, s in enumerate(net_segs):
            ax = _seg_axis(s)
            if ax == "degenerate":
                continue
            for ep in (s.a, s.b):
                key = _q(ep)
                endpoint_segs.setdefault(key, []).append((k, ax))
        bends = 0
        for _ep, hits in endpoint_segs.items():
            # A bend is any pair of segments meeting at this point
            # whose axes differ. For an L (1 H + 1 V) → 1 bend; for
            # a T-junction (1 H + 2 V) → 2 bends; etc.
            axes = [ax for (_idx, ax) in hits]
            n_h = sum(1 for a in axes if a == "horizontal")
            n_v = sum(1 for a in axes if a == "vertical")
            bends += n_h * n_v
        out[net_name] = bends
    return out


__all__ = [
    "MAX_CLEANUP_ITERS",
    "cleanup_segments",
    "count_turns",
]
