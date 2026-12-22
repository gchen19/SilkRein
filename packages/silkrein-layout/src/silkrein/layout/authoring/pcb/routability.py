"""Phase 15: route-free routability proxies for board placement.

The board placer's objective is ``(lex_tuple, hpwl)`` — HPWL is the only
routing-path signal and it merely breaks ties. Phase 14c proved two things that
constrain this whole module:

1. **HPWL is treacherous.** Minimising it compresses the board and *erodes*
   routability; an HPWL-greedy refine produced a board that routed with a stable
   6 clearance violations. Wirelength is *a* term, never *the* term.
2. **The predictor is the minimum cross-net pad gap, not courtyard overlap.**
   Rotated-courtyard AABBs are too loose; the gap between pads of *different*
   nets is what the router actually runs out of.

This module collects *candidate* route-free proxies so the place→route→DRC
oracle can tell us which ones actually predict routed outcomes (Spearman ρ)
**before** any of them is promoted into the placer's objective. The discipline
is carried straight from the schematic side, where a position-only forward proxy
was killed at ρ=0.059 for not predicting the gold gap. Nothing here is trusted
until validated against the oracle — see ``tests/test_board_routability.py`` and
the Phase 15 correlation study.

Every function is pure and fast (no KiCad, no routing). Pad/courtyard geometry
goes through :mod:`footprint_geom` so it matches what ``pcb_writer`` emits.
Positions/rotations are passed explicitly. Units are millimetres throughout.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from . import footprint_geom as geom
from .board_score import board_hpwl

# Cross-net pad gaps below this are treated as touching/overlap noise, not a
# channel the router could ever use.
_GAP_EPS_MM = 1e-6


@dataclass(frozen=True)
class _Pad:
    """One placed pad in world coordinates, tagged with its net (or ``None``)."""
    ref: str
    num: str
    x: float
    y: float
    net: Optional[str]


def pad_net_map(nets) -> dict[tuple[str, str], str]:
    """``(ref, pad) -> net name`` for every node (public lift of the placer's
    private ``_pad_net_map``). Pads absent from this map carry no net."""
    m: dict[tuple[str, str], str] = {}
    for net in nets or ():
        for (ref, pad) in net.nodes:
            m[(ref, str(pad))] = net.name
    return m


def placed_pads(parts, positions, rotations, net_of_pad) -> list[_Pad]:
    """World positions of every pad of every placed part, net-tagged.

    ``net_of_pad`` is the :func:`pad_net_map` for the circuit. A part missing
    from ``positions`` is skipped (it has no board pose to measure).
    """
    pads: list[_Pad] = []
    for p in parts:
        at = positions.get(p.ref)
        if at is None:
            continue
        rot = rotations.get(p.ref, p.rotation_deg)
        for num, (x, y) in geom.pad_world_positions(p, at=at, rot_deg=rot).items():
            pads.append(_Pad(p.ref, num, x, y, net_of_pad.get((p.ref, num))))
    return pads


def _cross_net(a: _Pad, b: _Pad) -> bool:
    """True iff ``a`` and ``b`` sit on *different* parts and *different* nets —
    i.e. a routing channel has to separate them."""
    if a.ref == b.ref:
        return False
    if a.net is not None and a.net == b.net:
        return False
    return True


# --- pad-gap family (the 14c predictor, in several aggregations) ------------

def pad_gap_stats(parts, positions, rotations, nets, *, channel_mm: float) -> dict:
    """Cross-net pad-gap statistics — the 14c routability predictor, promoted
    from a single guard floor to a family of aggregations.

    A "channel" must fit between pads of different nets on different parts;
    ``channel_mm`` is the net-class channel width (``clearance + track +
    clearance``). Returns:

    - ``min_gap``    — tightest cross-net pad gap (``inf`` if none). Lower = worse.
    - ``pairs_below``— count of cross-net pad pairs closer than ``channel_mm``.
    - ``deficit_sum``— Σ ``max(0, channel_mm - gap)`` over those pairs (a smooth,
      differentiable-in-spirit penalty; the natural objective term).
    - ``deficit_max``— worst single deficit.

    The single ``min_gap`` is what 14c's refine guarded on; ``pairs_below`` /
    ``deficit_sum`` capture *how many* channels are tight, which a single min
    can't (a board with one tight channel routes differently from one with ten).
    """
    net_of = pad_net_map(nets)
    pads = placed_pads(parts, positions, rotations, net_of)
    min_gap = math.inf
    pairs_below = 0
    deficit_sum = 0.0
    deficit_max = 0.0
    n = len(pads)
    for i in range(n):
        a = pads[i]
        for j in range(i + 1, n):
            b = pads[j]
            if not _cross_net(a, b):
                continue
            d = math.hypot(a.x - b.x, a.y - b.y)
            if d < min_gap:
                min_gap = d
            if d < channel_mm:
                pairs_below += 1
                deficit = channel_mm - d
                deficit_sum += deficit
                if deficit > deficit_max:
                    deficit_max = deficit
    return {
        "min_gap": min_gap,
        "pairs_below": pairs_below,
        "deficit_sum": deficit_sum,
        "deficit_max": deficit_max,
    }


def min_cross_net_pad_gap(parts, positions, rotations, nets) -> float:
    """Tightest cross-net pad gap (``inf`` if no cross-net pad pair). Thin
    wrapper over :func:`pad_gap_stats` for callers that only want the scalar
    the 14c refine guarded on."""
    return pad_gap_stats(parts, positions, rotations, nets,
                         channel_mm=0.0)["min_gap"]


# --- net-bbox crossing estimate (2-layer via proxy) -------------------------

def _net_bboxes(parts, positions, rotations, nets) -> dict[str, tuple[float, float, float, float]]:
    """Per-net pad bounding box ``(x0, y0, x1, y1)`` for nets with ≥2 placed
    pads (a 1-pad net spans nothing). Keyed by net name."""
    net_of = pad_net_map(nets)
    xs: dict[str, list[float]] = {}
    ys: dict[str, list[float]] = {}
    for pad in placed_pads(parts, positions, rotations, net_of):
        if pad.net is None:
            continue
        xs.setdefault(pad.net, []).append(pad.x)
        ys.setdefault(pad.net, []).append(pad.y)
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for name, xl in xs.items():
        if len(xl) < 2:
            continue
        yl = ys[name]
        boxes[name] = (min(xl), min(yl), max(xl), max(yl))
    return boxes


def net_crossing_estimate(parts, positions, rotations, nets) -> dict:
    """2-layer crossing proxy: count net pairs whose pad bounding boxes overlap.

    On two copper layers, every pair of nets that must cross forces a via. Two
    nets whose bounding boxes overlap are *candidates* to cross (a cheap
    planarity proxy — not every overlap is a real crossing, but no overlap means
    no crossing). Returns ``overlap_pairs`` (count) and ``overlap_area`` (Σ mm²
    of pairwise bbox intersection).
    """
    boxes = list(_net_bboxes(parts, positions, rotations, nets).values())
    pairs = 0
    area = 0.0
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            ov = geom.aabb_overlap_area(boxes[i], boxes[j])
            if ov > 0.0:
                pairs += 1
                area += ov
    return {"overlap_pairs": pairs, "overlap_area": area}


# --- RUDY congestion (the headline route-free congestion proxy) -------------

def rudy(
    parts, positions, rotations, nets, outline_bbox,
    *, cell_mm: float = 1.0, max_bins: int = 64, capacity: float = 1.0,
) -> dict:
    """Rectangular Uniform wire DensitY congestion map (Spindler & Johannes 2007).

    Each multi-pad net smears a uniform wire-demand density over its pad
    bounding box: ``D = (w + h) / (w * h)`` (HPWL ``w+h`` spread over bbox area
    ``w*h``), accumulated into every grid bin the bbox covers. The summed map's
    hot bins predict where the router runs out of channel — the standard
    analytic-placement congestion proxy.

    Grid: a coarse raster over ``outline_bbox`` with ~``cell_mm`` cells, capped
    at ``max_bins`` per axis. Net bboxes are clamped to ≥ one cell on each axis
    so a near-degenerate (collinear) net still deposits demand without dividing
    by zero. Returns ``peak`` / ``mean`` / ``p95`` density and ``overflow``
    (Σ over bins of ``max(0, density - capacity)`` — congestion past a nominal
    per-bin capacity). All zero when fewer than one multi-pad net is present.
    """
    x0, y0, x1, y1 = outline_bbox
    bx0, bx1 = min(x0, x1), max(x0, x1)
    by0, by1 = min(y0, y1), max(y0, y1)
    span_x = max(bx1 - bx0, cell_mm)
    span_y = max(by1 - by0, cell_mm)
    nx = max(1, min(max_bins, math.ceil(span_x / cell_mm)))
    ny = max(1, min(max_bins, math.ceil(span_y / cell_mm)))
    cw = span_x / nx
    ch = span_y / ny

    grid = [0.0] * (nx * ny)
    boxes = _net_bboxes(parts, positions, rotations, nets)
    for (nx0, ny0, nx1, ny1) in boxes.values():
        w = max(nx1 - nx0, cw)
        h = max(ny1 - ny0, ch)
        density = (w + h) / (w * h)
        # Bin index range the (clamped) bbox covers. Centre the clamp so a
        # collinear net still lands on the bins around its pads.
        cx = (nx0 + nx1) / 2.0
        cy = (ny0 + ny1) / 2.0
        lo_x, hi_x = cx - w / 2.0, cx + w / 2.0
        lo_y, hi_y = cy - h / 2.0, cy + h / 2.0
        i0 = max(0, int((lo_x - bx0) / cw))
        i1 = min(nx - 1, int((hi_x - bx0) / cw))
        j0 = max(0, int((lo_y - by0) / ch))
        j1 = min(ny - 1, int((hi_y - by0) / ch))
        for j in range(j0, j1 + 1):
            row = j * nx
            for i in range(i0, i1 + 1):
                grid[row + i] += density

    if not boxes:
        return {"peak": 0.0, "mean": 0.0, "p95": 0.0, "overflow": 0.0}
    peak = max(grid)
    mean = sum(grid) / len(grid)
    ordered = sorted(grid)
    p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
    overflow = sum(v - capacity for v in grid if v > capacity)
    return {"peak": peak, "mean": mean, "p95": p95, "overflow": overflow}


# --- pin-escape congestion (local, per-pad) ---------------------------------

def nearest_foreign_dist(parts, positions, rotations, nets) -> list[float]:
    """For every placed pad, the distance to its nearest *foreign* (cross-net,
    cross-part) pad. ``inf`` for a pad with no foreign pad at all. The per-pad
    primitive shared by :func:`pin_escape_congestion` and
    :func:`escape_deficit` — the validated routability signal in continuous,
    per-pad form (Phase 15 slice 1: ρ≈−0.56 with routed failure, robust)."""
    net_of = pad_net_map(nets)
    pads = placed_pads(parts, positions, rotations, net_of)
    n = len(pads)
    nearest = [math.inf] * n
    for i in range(n):
        a = pads[i]
        for j in range(i + 1, n):
            b = pads[j]
            if not _cross_net(a, b):
                continue
            d = math.hypot(a.x - b.x, a.y - b.y)
            if d < nearest[i]:
                nearest[i] = d
            if d < nearest[j]:
                nearest[j] = d
    return nearest


def pin_escape_congestion(parts, positions, rotations, nets, *, channel_mm: float) -> dict:
    """Local escape-lane congestion: per pad, how close is the nearest *foreign*
    (cross-net, cross-part) pad?

    Generalises the single min-gap to a per-pad census. A pad whose nearest
    foreign pad is within ``channel_mm`` has no clear escape lane on at least one
    side. Returns ``blocked`` (count of such pads) and ``mean_nearest`` (mean
    nearest-foreign distance over all pads; ``inf`` contributions from isolated
    pads are dropped). Complements :func:`pad_gap_stats`: pad-gap counts tight
    *pairs*, this counts tight *pads* (a pad crowded on several sides is one
    blocked escape, not several).
    """
    finite = [d for d in nearest_foreign_dist(parts, positions, rotations, nets)
              if math.isfinite(d)]
    blocked = sum(1 for d in finite if d < channel_mm)
    mean_nearest = sum(finite) / len(finite) if finite else math.inf
    return {"blocked": blocked, "mean_nearest": mean_nearest}


# --- the validated objective (Phase 15 slice 2) -----------------------------

def escape_deficit(parts, positions, rotations, nets, *, target_mm: float) -> float:
    """Σ over pads of ``max(0, target_mm − nearest_foreign_dist)`` — the
    continuous, **saturating** routability penalty.

    This is the slice-1 verdict made into an objective term. The correlation
    study killed the hard-threshold pad-gap terms (hinged at the 0.5 mm trace
    channel they were *inert* — bare courtyards keep cross-net pads ≳0.7 mm
    apart) and validated the **continuous** pad-proximity distance instead. So
    the hinge sits at a **soft comfort target** ``target_mm`` well above the
    trace width (≈2 mm): every pad crowded closer than ``target_mm`` to a foreign
    pad is penalised by its deficit, and the penalty **saturates** once a pad has
    ``target_mm`` of breathing room (no reward for spreading further). That
    saturation is what stops the term from spreading the board to infinity — the
    mirror of HPWL's collapse-to-a-point. Lower is better; 0 ⇒ every pad has
    ≥ ``target_mm`` foreign clearance. Pads with no foreign pad contribute 0.
    """
    return sum(max(0.0, target_mm - d)
               for d in nearest_foreign_dist(parts, positions, rotations, nets)
               if math.isfinite(d))


def routability_cost(parts, positions, rotations, nets, *,
                     target_mm: float = 2.0, w_route: float = 1.0,
                     w_len: float = 0.25) -> float:
    """The Phase 15 placer objective tie-breaker: a routability-predictive cost
    that *replaces* the bare HPWL tie-break under the HARD ``lex_tuple`` tiers.

    ``w_route · escape_deficit(target_mm) + w_len · hpwl``:

    - ``escape_deficit`` is the **validated** routability force (slice-1 ρ≈−0.56
      with routed failure, robust across all fixtures) — it spreads crowded pads
      up to ``target_mm`` and saturates. This is the anti-compaction term HPWL
      lacks (14c had to bolt it on as a guard floor).
    - ``hpwl`` stays, **demoted** (``w_len`` small), as the length regulariser —
      slice 1 showed HPWL predicts routed *length* (ρ=+0.71) but not *failure*
      (ρ=−0.32), so it keeps routes short *subject to* routability, never the
      reverse. The balance puts the optimum at "spread enough to route, tight
      enough to stay short".

    RUDY and the hard-threshold pad-gap terms are deliberately absent — slice 1
    refuted them. Lower is better.
    """
    return (w_route * escape_deficit(parts, positions, rotations, nets, target_mm=target_mm)
            + w_len * board_hpwl(parts, positions, rotations, nets))


# --- aggregate feature vector for the correlation study ---------------------

def routability_features(
    parts, positions, rotations, nets, outline_bbox, *, channel_mm: float,
) -> dict:
    """Flat ``{name: scalar}`` of every candidate proxy term, for the
    proxy-vs-oracle correlation harness. Names are prefixed by family so the
    study can group them (``gap_*``, ``cross_*``, ``rudy_*``, ``escape_*``,
    plus ``hpwl`` and the control ``area``). ``inf`` mins are left as ``inf``;
    the harness drops/handles them per metric.
    """
    gap = pad_gap_stats(parts, positions, rotations, nets, channel_mm=channel_mm)
    cross = net_crossing_estimate(parts, positions, rotations, nets)
    cong = rudy(parts, positions, rotations, nets, outline_bbox)
    esc = pin_escape_congestion(parts, positions, rotations, nets, channel_mm=channel_mm)
    x0, y0, x1, y1 = outline_bbox
    area = abs(x1 - x0) * abs(y1 - y0)
    feats = {
        "hpwl": board_hpwl(parts, positions, rotations, nets),
        "area": area,
        "gap_min": gap["min_gap"],
        "gap_pairs_below": float(gap["pairs_below"]),
        "gap_deficit_sum": gap["deficit_sum"],
        "gap_deficit_max": gap["deficit_max"],
        "cross_overlap_pairs": float(cross["overlap_pairs"]),
        "cross_overlap_area": cross["overlap_area"],
        "rudy_peak": cong["peak"],
        "rudy_mean": cong["mean"],
        "rudy_p95": cong["p95"],
        "rudy_overflow": cong["overflow"],
        "escape_blocked": float(esc["blocked"]),
        "escape_mean_nearest": esc["mean_nearest"],
    }
    return feats
