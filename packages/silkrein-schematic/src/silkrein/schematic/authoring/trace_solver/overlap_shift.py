"""Phase 4d-trace-3 — Parallel-segment overlap shift.

Detects pairs of axis-aligned segments that share an axis +
range; shifts the lower-priority one orthogonally until they're
separated. Per Decision #5 of the trace-solver strategy:
iterate up to MAX_OVERLAP_SHIFT_ITERS; emit warning + best
effort on non-convergence.

# Ported in spirit from tscircuit/schematic-trace-solver (MIT —
# see THIRD_PARTY_NOTICES.md). Their solver does a similar
# per-axis grouping + nudge pass; we keep the algorithm idea but
# write the implementation from scratch against our
# ``WireSegment`` dataclass.

Endpoint preservation: when a segment is shifted, its original
endpoints would be left dangling — they previously bonded to
pin tips or to neighboring segments in a polyline. To keep ERC
happy, the shift inserts perpendicular reconnect-stubs at both
endpoints so the wire becomes a Z-shape that still terminates
on the original anchor coords.

Polyline-interior skip: a segment whose BOTH endpoints are
already shared with another segment is a middle piece of an L-
or Z-shaped polyline. Shifting it would dangle the polyline,
and the stub reconnect would create new perpendicular overlaps.
We skip these — the residual sweep marks them
``is_crossing=True`` so downstream rendering can flag the
crossing.
"""
from __future__ import annotations

import warnings
from dataclasses import replace

from .trace_lines_emitter import _perpendicular_crosses
from .types import WireSegment

# Shift step in mm; one KiCad grid increment (50 mil = 1.27 mm)
# matches the rest of the schematic emission pipeline.
PARALLEL_SHIFT_MM = 1.27

# Phase 4d-trace-tighten-11 (Path A): per-crossing penalty in the
# orthogonal-sign picker. When ``_pick_shift_sign`` evaluates +1/-1,
# each prospective shifted-body-plus-stub crossing against an
# already-emitted segment on a DIFFERENT net costs this many
# density-equivalent units against the candidate.
#
# Rationale for 3.0 (don't change without an empirical eyeball):
# density is integer "co-tenant count" on the resulting bucket;
# crossings are integer "other-net wires we'd slice through" if we
# place here. A rendered wire crossing is visually more annoying
# than a couple of co-located parallel neighbors (which read as a
# bus), so weight crossings higher per-unit. But not so high they
# dominate density entirely — that risks shifting onto an empty
# axis far from the original position. 3.0 means we'll accept up
# to ~3 parallel co-tenants to avoid a single crossing.
#
# Distinct from ``WIRE_CROSSING_PENALTY_MM = 5.0`` in
# ``trace_lines_emitter`` — different magnitude regime: that one
# is mm-of-length-equivalent in an elbow score; this one is
# density-bucket-count-equivalent in a sign vote.
SHIFT_CROSSING_PENALTY_MM = 3.0

# Two segments are considered "on the same axis coord" when their
# shared coordinate is within this tolerance. Smaller than half a
# grid step so a real shift always escapes the tolerance band.
PARALLEL_SHIFT_TOLERANCE_MM = 0.1

# Cap on the iterative resolution loop. Per Decision #5: iterate,
# don't optimize. Six passes handle a wide spread of fixtures
# while keeping run time bounded.
MAX_OVERLAP_SHIFT_ITERS = 6

# Per-pair shift cap inside one outer iteration. When trying to
# nudge a single loser into the clear, we increment the shift
# distance up to this many grid steps before giving up. With a
# 6-iteration outer cap and 8-step inner cap, a stack of up to ~48
# colliding segments can resolve in the worst case.
MAX_INNER_SHIFT_STEPS = 8


def _classify_axis(seg: WireSegment) -> str:
    """Return ``"horizontal"``, ``"vertical"`` or ``"diagonal"``.

    Horizontal: ``|a.y - b.y| < tol``. Vertical: ``|a.x - b.x| <
    tol``. Anything else is diagonal — the MST emitter never
    produces these (Decision #1: orthogonal-only), but we pass
    diagonals through unchanged rather than crash.
    """
    ax, ay = seg.a
    bx, by = seg.b
    if abs(ay - by) < PARALLEL_SHIFT_TOLERANCE_MM:
        return "horizontal"
    if abs(ax - bx) < PARALLEL_SHIFT_TOLERANCE_MM:
        return "vertical"
    return "diagonal"


def _seg_length(seg: WireSegment) -> float:
    return abs(seg.a[0] - seg.b[0]) + abs(seg.a[1] - seg.b[1])


def _seg_axis_coord(seg: WireSegment, axis: str) -> float:
    """For a horizontal segment, the constant Y; for vertical, X."""
    if axis == "horizontal":
        return seg.a[1]
    return seg.a[0]


def _seg_range(seg: WireSegment, axis: str) -> tuple[float, float]:
    """Return the segment's extent along its non-constant axis."""
    if axis == "horizontal":
        return (min(seg.a[0], seg.b[0]), max(seg.a[0], seg.b[0]))
    return (min(seg.a[1], seg.b[1]), max(seg.a[1], seg.b[1]))


def _ranges_overlap(
    a_min: float, a_max: float,
    b_min: float, b_max: float,
    tol: float = PARALLEL_SHIFT_TOLERANCE_MM,
) -> bool:
    """True iff ``[a_min, a_max]`` and ``[b_min, b_max]`` overlap.

    Endpoint-touch (``a_max == b_min``) does NOT count as an
    overlap — two segments meeting head-to-tail at a single point
    visually read as one continuous line, not two stacked ones.
    """
    return a_max > b_min + tol and b_max > a_min + tol


def _pick_loser(a_idx: int, b_idx: int, segs: list[WireSegment]) -> int:
    """Return the index of the segment to shift.

    Loser: the shorter segment (longer wins priority); ties broken
    so that the lexicographically-greater net name shifts (so the
    earlier-named net stays put — stable, deterministic). On
    identical length + identical net name, the higher-indexed
    segment loses (stable, deterministic).
    """
    sa = segs[a_idx]
    sb = segs[b_idx]
    la = _seg_length(sa)
    lb = _seg_length(sb)
    if la > lb:
        return b_idx
    if lb > la:
        return a_idx
    if sa.net_name < sb.net_name:
        return b_idx
    if sb.net_name < sa.net_name:
        return a_idx
    # Same length, same net — fall back to index order.
    return b_idx


def _shift_segment_with_stubs(
    seg: WireSegment, axis: str, *, steps: int = 1,
) -> list[WireSegment]:
    """Shift ``seg`` orthogonally and add reconnect stubs.

    A naive shift orphans the original endpoints. To preserve
    every prior endpoint, replace ``seg`` with a Z-shape: shifted
    body + two perpendicular short stubs that re-anchor the
    original coords. The shifted body is always returned at
    index 0.

    ``steps`` may be negative — its sign is the orthogonal shift
    direction (positive = +Y for horizontal / +X for vertical).
    The Z-shape is preserved either way; only the orthogonal
    sign of ``delta`` flips.

    Diagonal: returned unchanged (passes through).
    Zero-step shift: returned unchanged (no stubs).
    """
    if steps == 0 or axis == "diagonal":
        return [seg]
    delta = steps * PARALLEL_SHIFT_MM
    ax, ay = seg.a
    bx, by = seg.b
    if axis == "horizontal":
        body = replace(seg, a=(ax, ay + delta), b=(bx, by + delta))
        out_segs = [body]
        if abs(delta) > PARALLEL_SHIFT_TOLERANCE_MM:
            stub_a = replace(seg, a=(ax, ay), b=(ax, ay + delta))
            stub_b = replace(seg, a=(bx, by + delta), b=(bx, by))
            if abs(stub_a.a[1] - stub_a.b[1]) > 1e-6:
                out_segs.append(stub_a)
            if abs(stub_b.a[1] - stub_b.b[1]) > 1e-6:
                out_segs.append(stub_b)
        return out_segs
    if axis == "vertical":
        body = replace(seg, a=(ax + delta, ay), b=(bx + delta, by))
        out_segs = [body]
        if abs(delta) > PARALLEL_SHIFT_TOLERANCE_MM:
            stub_a = replace(seg, a=(ax, ay), b=(ax + delta, ay))
            stub_b = replace(seg, a=(bx + delta, by), b=(bx, by))
            if abs(stub_a.a[0] - stub_a.b[0]) > 1e-6:
                out_segs.append(stub_a)
            if abs(stub_b.a[0] - stub_b.b[0]) > 1e-6:
                out_segs.append(stub_b)
        return out_segs
    return [seg]


def _round_coord(c: tuple[float, float]) -> tuple[float, float]:
    """Round to a stable bucket for endpoint-share lookup."""
    return (round(c[0], 4), round(c[1], 4))


def _build_endpoint_count(segs: list[WireSegment]) -> dict:
    """Return a dict ``coord → number of segment endpoints landing
    on that coord``.

    A coord touched by more than one segment endpoint signals that
    multiple segments meet there — i.e. it's a polyline join, not
    a free pin tip. Used to detect interior segments cheaply.
    """
    count: dict = {}
    for s in segs:
        for ep in (s.a, s.b):
            key = _round_coord(ep)
            count[key] = count.get(key, 0) + 1
    return count


def _is_interior_polyline_seg(
    seg: WireSegment, count: dict,
    *,
    ignore_partner_endpoints: tuple[tuple[float, float], ...] = (),
) -> bool:
    """True when ``seg``'s endpoints are both shared with another
    segment.

    ``count`` is the dict from :func:`_build_endpoint_count`
    (pre-incremented to include ``seg`` itself, so an endpoint
    unique to ``seg`` shows ``count==1``). A "shared" endpoint
    is one with ``count >= 2``.

    ``ignore_partner_endpoints`` is the set of coords belonging to
    the overlap partner. Endpoints shared *only* with the
    partner aren't really polyline-interior — they're degenerate
    duplicate-segment cases. Subtract those from the count
    before testing.
    """
    a_key = _round_coord(seg.a)
    b_key = _round_coord(seg.b)
    a_count = count.get(a_key, 0)
    b_count = count.get(b_key, 0)
    for pep in ignore_partner_endpoints:
        pkey = _round_coord(pep)
        if pkey == a_key:
            a_count -= 1
        if pkey == b_key:
            b_count -= 1
    # ``count`` includes seg itself: subtract 1 to get "other
    # segments touching this coord".
    return (a_count - 1) >= 1 and (b_count - 1) >= 1


def _has_overlap_at(
    cand: WireSegment, axis: str, segs: list[WireSegment], skip_idx: int,
) -> bool:
    """Would ``cand`` (replacing ``segs[skip_idx]``) overlap any other?"""
    cand_coord = _seg_axis_coord(cand, axis)
    cand_min, cand_max = _seg_range(cand, axis)
    for k, other in enumerate(segs):
        if k == skip_idx:
            continue
        if _classify_axis(other) != axis:
            continue
        if abs(_seg_axis_coord(other, axis) - cand_coord) >= PARALLEL_SHIFT_TOLERANCE_MM:
            continue
        o_min, o_max = _seg_range(other, axis)
        if _ranges_overlap(cand_min, cand_max, o_min, o_max):
            return True
    return False


def _density_bucket(coord: float) -> float:
    """Quantize an axis coord to a one-grid-step bucket for density
    lookup. Two parallel segments at visually-adjacent rest
    positions map to the same bucket."""
    return round(coord / PARALLEL_SHIFT_MM, 4)


def _build_density_maps(
    segs: list[WireSegment],
) -> tuple[dict[float, int], dict[float, int]]:
    """``(h_density, v_density)``: per-axis count of segments at
    each density bucket. Diagonal segments don't contribute."""
    h_density: dict[float, int] = {}
    v_density: dict[float, int] = {}
    for s in segs:
        axis = _classify_axis(s)
        if axis == "horizontal":
            k = _density_bucket(s.a[1])
            h_density[k] = h_density.get(k, 0) + 1
        elif axis == "vertical":
            k = _density_bucket(s.a[0])
            v_density[k] = v_density.get(k, 0) + 1
    return h_density, v_density


def _count_shift_crossings(
    seg: WireSegment,
    axis: str,
    steps: int,
    other_segments: list[WireSegment],
) -> int:
    """Phase 4d-trace-tighten-11 (Path A): count perpendicular crossings
    that would be introduced by shifting ``seg`` by ``steps`` along
    ``axis`` (Z-shape: shifted body + two perpendicular reconnect
    stubs).

    Each segment in ``other_segments`` whose ``net_name`` matches
    ``seg.net_name`` is filtered out (own-net junctions are not
    crossings). The remaining segments are compared against the
    shifted body and both reconnect stubs via
    :func:`trace_lines_emitter._perpendicular_crosses`.

    Passing ``out`` (the in-progress list) is the simple call; the
    seg-itself check is covered by the same-net filter (any stub or
    body will share ``net_name`` with the loser seg and be skipped).
    """
    if not other_segments or steps == 0 or axis == "diagonal":
        return 0
    cand = _shift_segment_with_stubs(seg, axis, steps=steps)
    n = 0
    for cs in cand:
        cs_pts = (cs.a, cs.b)
        for o in other_segments:
            if o.net_name == seg.net_name:
                continue
            if _perpendicular_crosses(cs_pts, (o.a, o.b)):
                n += 1
    return n


def _pick_shift_sign(
    seg: WireSegment, axis: str, magnitude: int,
    h_density: dict[float, int], v_density: dict[float, int],
    other_segments: list[WireSegment] | None = None,
) -> int:
    """Choose +1/-1 for the shift orthogonal direction.

    Phase 4d-trace-tighten-5: score each candidate sign by the
    density at the resulting coord (lower = better — fewer
    parallel-bus neighbors means fewer stub-on-bus crossings).

    Phase 4d-trace-tighten-11 (Path A): when ``other_segments`` is
    provided, add a second score term — the number of perpendicular
    crossings the resulting Z-shape (shifted body + reconnect stubs)
    would introduce against OTHER nets' already-emitted segments,
    weighted by ``SHIFT_CROSSING_PENALTY_MM``. The total score is
    ``density_count + SHIFT_CROSSING_PENALTY_MM * crossing_count``;
    lower wins.

    When ``other_segments`` is ``None`` (legacy callers / synthetic
    fixtures), behavior is byte-identical to tighten-5: density
    alone decides.

    Tie-break: +1 (preserves prior behavior on uniform fixtures).
    """
    density = h_density if axis == "horizontal" else v_density
    base_coord = seg.a[1] if axis == "horizontal" else seg.a[0]
    pos_key = _density_bucket(base_coord + magnitude * PARALLEL_SHIFT_MM)
    neg_key = _density_bucket(base_coord - magnitude * PARALLEL_SHIFT_MM)
    pos_score: float = density.get(pos_key, 0)
    neg_score: float = density.get(neg_key, 0)
    if other_segments is not None:
        pos_cross = _count_shift_crossings(
            seg, axis, +magnitude, other_segments,
        )
        neg_cross = _count_shift_crossings(
            seg, axis, -magnitude, other_segments,
        )
        pos_score += SHIFT_CROSSING_PENALTY_MM * pos_cross
        neg_score += SHIFT_CROSSING_PENALTY_MM * neg_cross
    return -1 if neg_score < pos_score else +1


def _find_first_overlap(
    segs: list[WireSegment],
    *,
    skip_pairs: set[tuple[int, int]] | None = None,
) -> tuple[int, int, str] | None:
    """Find the first overlapping pair in scan order, ``(i, j, axis)``.

    Pairs in ``skip_pairs`` (keyed by ``(i, j)`` with ``i < j``)
    are ignored — used to step past pairs the algorithm has
    already given up on resolving so the loop can find the next
    actionable pair.
    """
    skip = skip_pairs or set()
    n = len(segs)
    for i in range(n):
        ai = _classify_axis(segs[i])
        if ai == "diagonal":
            continue
        si = segs[i]
        i_coord = _seg_axis_coord(si, ai)
        i_min, i_max = _seg_range(si, ai)
        for j in range(i + 1, n):
            if (i, j) in skip:
                continue
            aj = _classify_axis(segs[j])
            if aj != ai:
                continue
            sj = segs[j]
            if abs(_seg_axis_coord(sj, ai) - i_coord) >= PARALLEL_SHIFT_TOLERANCE_MM:
                continue
            j_min, j_max = _seg_range(sj, ai)
            if _ranges_overlap(i_min, i_max, j_min, j_max):
                return (i, j, ai)
    return None


def shift_parallel_overlaps(
    segments: list[WireSegment],
) -> list[WireSegment]:
    """Iteratively nudge parallel-overlapping wire segments apart.

    Pure function: returns a new list, never mutates the input.

    Algorithm:
        1. Up to ``MAX_OVERLAP_SHIFT_ITERS`` outer passes. Each
           pass scans for overlapping pairs and shifts the
           lower-priority segment.
        2. Polyline-interior segments (both endpoints shared with
           other segments) are skipped — shifting them would
           dangle. Those pairs fall through to the residual sweep.
        3. The shift increases the step count from 1 grid up to
           ``MAX_INNER_SHIFT_STEPS`` until the candidate position
           is clear of every other segment. The shifted body is
           spliced in along with two perpendicular reconnect-stubs
           that preserve the original endpoints.
        4. After the cap, any pair still overlapping has its
           lower-priority segment marked ``is_crossing=True`` and
           a ``UserWarning`` fires.

    Returns:
        New list (not necessarily the input length — stub
        reconnects can grow the list) with shifts +
        ``is_crossing`` flags applied.
    """
    out = list(segments)
    # Track every segment we've inserted via shift+stub so the
    # algorithm never tries to shift its own bookkeeping. Using
    # ``id()`` is safe because the input dataclass is frozen and
    # we replace + splice rather than mutate.
    do_not_shift: set[int] = set()

    for _ in range(MAX_OVERLAP_SHIFT_ITERS):
        # Refresh endpoint-count map at the start of each outer
        # pass. Splicing in stubs invalidates per-call indexing
        # but the count map is recomputable in O(N).
        endpoint_count = _build_endpoint_count(out)
        # Phase 4d-trace-tighten-5: per-axis density of segments at
        # each quantized coord bucket. Used to pick which orthogonal
        # sign to shift toward — prefer the clearer side so the
        # reconnect-stubs don't cross other buses.
        h_density, v_density = _build_density_maps(out)

        pair = _find_first_overlap(out)
        if pair is None:
            break
        moved_any = False
        already_shifted: set[int] = set()  # id(seg) values
        skipped_pairs: set[tuple[int, int]] = set()
        while pair is not None:
            i, j, axis = pair
            loser_idx = _pick_loser(i, j, out)
            loser_seg = out[loser_idx]
            if id(loser_seg) in already_shifted:
                break
            partner_idx = j if loser_idx == i else i
            partner_seg = out[partner_idx]
            partner_eps = (partner_seg.a, partner_seg.b)
            # Don't shift our own bookkeeping (shifted bodies +
            # reconnect stubs from earlier passes).
            loser_locked = id(loser_seg) in do_not_shift
            partner_locked = id(partner_seg) in do_not_shift
            # Polyline-interior detection: don't shift segments
            # whose both endpoints are shared with other segments.
            loser_interior = _is_interior_polyline_seg(
                loser_seg, endpoint_count,
                ignore_partner_endpoints=partner_eps,
            )
            partner_interior = _is_interior_polyline_seg(
                partner_seg, endpoint_count,
                ignore_partner_endpoints=(loser_seg.a, loser_seg.b),
            )
            loser_blocked = loser_locked or loser_interior
            partner_blocked = partner_locked or partner_interior
            if loser_blocked and not partner_blocked:
                loser_idx = partner_idx
                loser_seg = partner_seg
                partner_idx = j if loser_idx == i else i
                partner_seg = out[partner_idx]
            elif loser_blocked and partner_blocked:
                # Neither segment is safe to shift — skip the pair
                # and let the residual sweep flag it crossing.
                skipped_pairs.add((i, j))
                pair = _find_first_overlap(out, skip_pairs=skipped_pairs)
                continue
            # Phase 4d-trace-tighten-5: pick the orthogonal sign
            # (+1 / -1) by scoring the prospective new coord
            # against the per-axis density map. Lower density wins
            # so stubs land in clearer zones. Tie-break: +1
            # (preserves prior behavior on uniform fixtures).
            placed_steps = 0
            for magnitude in range(1, MAX_INNER_SHIFT_STEPS + 1):
                # Phase 4d-trace-tighten-11 (Path A): pass ``out`` as
                # the obstacle pool. ``_pick_shift_sign``'s same-net
                # filter skips ``loser_seg`` and its own future
                # stubs, so passing the full list (including the
                # loser slot) is correct + simpler than slicing.
                sign = _pick_shift_sign(
                    loser_seg, axis, magnitude, h_density, v_density,
                    other_segments=out,
                )
                steps_signed = sign * magnitude
                cand_segs = _shift_segment_with_stubs(
                    loser_seg, axis, steps=steps_signed,
                )
                if not _has_overlap_at(
                    cand_segs[0], axis, out, skip_idx=loser_idx,
                ):
                    placed_steps = steps_signed
                    break
                # Same-magnitude opposite sign — if the chosen side
                # collided, try the other (the score-picker would
                # have preferred it if it was clearer for placement,
                # but density != overlap, so check both before
                # bumping magnitude).
                alt_steps = -steps_signed
                alt_cand = _shift_segment_with_stubs(
                    loser_seg, axis, steps=alt_steps,
                )
                if not _has_overlap_at(
                    alt_cand[0], axis, out, skip_idx=loser_idx,
                ):
                    placed_steps = alt_steps
                    cand_segs = alt_cand
                    break
            if placed_steps == 0:
                # Cap hit — fall back to the positive-direction
                # max-step placement (matches pre-tighten-5
                # behavior on the unresolvable path so the residual
                # sweep flags it the same way).
                placed_steps = MAX_INNER_SHIFT_STEPS
            cand_segs = _shift_segment_with_stubs(
                loser_seg, axis, steps=placed_steps,
            )
            # Splice loser slot with cand_segs.
            out[loser_idx:loser_idx + 1] = cand_segs
            already_shifted.add(id(cand_segs[0]))
            # Lock all spliced segments — they're either the
            # shifted body or a reconnect stub. Neither should
            # itself be shifted by a later iteration.
            for s in cand_segs:
                do_not_shift.add(id(s))
            # Update endpoint_count incrementally: subtract the
            # old loser's endpoints, add the new spliced
            # endpoints.
            for ep in (loser_seg.a, loser_seg.b):
                key = _round_coord(ep)
                endpoint_count[key] = max(0, endpoint_count.get(key, 0) - 1)
            for s in cand_segs:
                for ep in (s.a, s.b):
                    key = _round_coord(ep)
                    endpoint_count[key] = endpoint_count.get(key, 0) + 1
            # Update density maps incrementally so the next
            # pair's sign-pick reflects the just-shifted body
            # plus its stubs. Strip the old loser, add every
            # spliced segment.
            old_axis = _classify_axis(loser_seg)
            if old_axis == "horizontal":
                k = _density_bucket(loser_seg.a[1])
                h_density[k] = max(0, h_density.get(k, 0) - 1)
            elif old_axis == "vertical":
                k = _density_bucket(loser_seg.a[0])
                v_density[k] = max(0, v_density.get(k, 0) - 1)
            for s in cand_segs:
                s_axis = _classify_axis(s)
                if s_axis == "horizontal":
                    k = _density_bucket(s.a[1])
                    h_density[k] = h_density.get(k, 0) + 1
                elif s_axis == "vertical":
                    k = _density_bucket(s.a[0])
                    v_density[k] = v_density.get(k, 0) + 1
            # Splicing invalidates (i, j) indices in skipped_pairs.
            skipped_pairs.clear()
            moved_any = True
            pair = _find_first_overlap(out, skip_pairs=skipped_pairs)
        if not moved_any:
            break

    # Final residual sweep. Mark anything still overlapping with
    # is_crossing=True. Mark both segments per residual pair so
    # the next scan returns a different pair (or nothing) — that
    # avoids an infinite loop on a fixture the algorithm can't
    # resolve.
    residual_count = 0
    seen_pairs: set[tuple[int, int]] = set()
    while True:
        pair = _find_first_overlap(out)
        if pair is None:
            break
        i, j, _axis = pair
        key = (i, j)
        if key in seen_pairs:
            break
        seen_pairs.add(key)
        loser = _pick_loser(i, j, out)
        if not out[loser].is_crossing:
            out[loser] = replace(out[loser], is_crossing=True)
            residual_count += 1
        winner = i if loser == j else j
        if not out[winner].is_crossing:
            out[winner] = replace(out[winner], is_crossing=True)

    if residual_count > 0:
        warnings.warn(
            f"could not shift {residual_count} parallel-overlapping "
            f"segments after {MAX_OVERLAP_SHIFT_ITERS} passes",
            stacklevel=2,
        )

    return out


__all__ = [
    "MAX_INNER_SHIFT_STEPS",
    "MAX_OVERLAP_SHIFT_ITERS",
    "PARALLEL_SHIFT_MM",
    "PARALLEL_SHIFT_TOLERANCE_MM",
    "SHIFT_CROSSING_PENALTY_MM",
    "shift_parallel_overlaps",
]
