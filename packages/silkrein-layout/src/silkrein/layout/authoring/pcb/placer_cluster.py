"""Cascade passes B-E: clustering, intra-cluster shelf pack, signal-flow order, decoupler
snap.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

import math
from typing import Optional

from ..pcb_writer import PartSpec
from . import footprint_geom as geom
from .placer_types import BoardPlacerConfig

# --- B: clustering ---------------------------------------------------------

def _group_clusters(parts: list[PartSpec]) -> dict[str, list[str]]:
    """Group part refs by ``subsystem`` (then ``role``, then 'misc'). Insertion
    order follows spec order, so the layout is deterministic."""
    clusters: dict[str, list[str]] = {}
    for p in parts:
        key = p.subsystem or p.role or "misc"
        clusters.setdefault(key, []).append(p.ref)
    return clusters


def _cluster_of(clusters: dict[str, list[str]]) -> dict[str, str]:
    return {ref: name for name, refs in clusters.items() for ref in refs}


def _arrange_clusters(
    dims: list[tuple[str, tuple[float, float]]],
    cfg: BoardPlacerConfig,
) -> dict[str, tuple[float, float]]:
    """Place cluster rectangles in reading order (flow order), wrapping onto
    new rows so the board stays roughly square. Returns ``{name: (x, y)}``
    top-left origins. ≤3 clusters stay on one row.
    """
    n = len(dims)
    if n == 0:
        return {}
    gap = cfg.inter_cluster_gap_mm
    single_w = sum(w for _, (w, _h) in dims) + gap * (n - 1)
    n_rows = 1 if n <= 3 else max(1, round((n / cfg.pack_aspect) ** 0.5))
    target_w = single_w / n_rows
    origins: dict[str, tuple[float, float]] = {}
    x = y = shelf_h = 0.0
    for name, (w, h) in dims:
        if x > 0.0 and x + w > target_w:
            y += shelf_h + gap
            x = 0.0
            shelf_h = 0.0
        origins[name] = (x, y)
        x += w + gap
        shelf_h = max(shelf_h, h)
    return origins


# --- C: intra-cluster shelf pack -------------------------------------------



def _pack_sort_key(order: str, half: dict, degree: dict, rank: dict | None = None):
    """Sort key for the shelf-pack SEQUENCE (SR-1013).

    Every key sorts descending on its magnitude and breaks ties by ``ref`` so the
    layout stays deterministic. ``degree`` is the part's connected-net count
    (0 when unknown, which keeps a missing degree map from reordering anything).

    ``rank`` (SR-1015) is the derived power-flow rank per ref
    (:func:`~kicad_mcp.authoring.pcb.power_flow.power_flow`, 0 = input rail,
    1 = output rail) and drives the ``"power_flow"`` key. It is the ONE key
    that sorts *ascending*: the shelf pack fills left→right, so an ascending
    flow rank lays the board out upstream→downstream in reading order. Height
    breaks ties, so parts at the same flow depth still pack tallest-first.
    An empty / missing ``rank`` (no derivable flow) falls back to ``"height"``,
    which keeps such a board byte-identical to the default cascade.
    """
    rank = rank or {}
    def key(r: str):
        hw, hh = half[r]
        area = 4 * hw * hh
        d = degree.get(r, 0)
        if order == "area":
            return (-area, r)
        if order == "width":
            return (-2 * hw, r)
        if order == "nets":
            return (-d, -area, r)
        if order == "area_nets":
            return (-(area * max(d, 1)), r)
        if order == "power_flow" and rank:
            return (rank.get(r, 0.5), -2 * hh, r)
        # "height" — the historical default; identical to the pre-SR-1013 expression.
        return (-2 * hh, r)
    return key


def _pack_cluster(
    refs: list[str],
    half: dict[str, tuple[float, float]],
    cfg: BoardPlacerConfig,
    degree: dict[str, int] | None = None,
    rank: dict[str, float] | None = None,
) -> tuple[dict[str, tuple[float, float]], tuple[float, float]]:
    """Shelf-pack a cluster's courtyards into a tight rectangle.

    Returns ``(centers, (w, h))`` where ``centers[ref]`` is the part centre
    relative to the cluster's top-left origin ``(0, 0)``. Parts are sorted
    tallest-first and wrapped onto a new shelf when the row exceeds a roughly
    square target width. ``rank`` is the SR-1015 power-flow rank, read only by
    ``pack_order="power_flow"``.
    """
    if not refs:
        return {}, (0.0, 0.0)
    order = sorted(refs, key=_pack_sort_key(
        getattr(cfg, "pack_order", "height"), half, degree or {}, rank))
    total_area = sum(4 * half[r][0] * half[r][1] for r in refs)
    widest = max(2 * half[r][0] for r in refs)
    target_w = max(widest, math.sqrt(total_area * cfg.pack_aspect))

    centers: dict[str, tuple[float, float]] = {}
    x = 0.0
    y = 0.0
    shelf_h = 0.0
    max_w = 0.0
    for r in order:
        hw, hh = half[r]
        w, h = 2 * hw, 2 * hh
        if x > 0.0 and x + w > target_w:
            y += shelf_h + cfg.cluster_gap_mm
            x = 0.0
            shelf_h = 0.0
        centers[r] = (x + hw, y + hh)
        x += w + cfg.cluster_gap_mm
        shelf_h = max(shelf_h, h)
        max_w = max(max_w, x - cfg.cluster_gap_mm)
    return centers, (max_w, y + shelf_h)


# --- D: inter-cluster signal-flow order ------------------------------------

def _cluster_order(
    clusters: dict[str, list[str]],
    nets,
    cluster_of: dict[str, str],
) -> list[str]:
    """Order clusters left→right by signal flow.

    Builds a cluster DAG: a net with ``direction == "out"`` and a ``driver``
    in cluster A contributes an edge A→B to every other cluster B it reaches.
    A Kahn topological sort (ties broken by name) puts source clusters first.
    Clusters not touched by any directional net keep name order at the end.
    """
    names = list(clusters.keys())
    indeg = {n: 0 for n in names}
    adj: dict[str, set[str]] = {n: set() for n in names}
    for net in nets or ():
        if getattr(net, "direction", None) != "out" or not getattr(net, "driver", None):
            continue
        src = cluster_of.get(net.driver.split("/", 1)[0])
        if src is None:
            continue
        for (ref, _pad) in net.nodes:
            dst = cluster_of.get(ref)
            if dst and dst != src and dst not in adj[src]:
                adj[src].add(dst)
                indeg[dst] += 1

    ready = sorted(n for n in names if indeg[n] == 0)
    order: list[str] = []
    seen: set[str] = set()
    while ready:
        n = ready.pop(0)
        if n in seen:
            continue
        seen.add(n)
        order.append(n)
        for m in sorted(adj[n]):
            indeg[m] -= 1
            if indeg[m] == 0:
                ready.append(m)
        ready.sort()
    for n in names:  # any cycle remnants
        if n not in seen:
            order.append(n)
    return order


# --- E: decoupler snap -----------------------------------------------------

def _snap_decouplers(
    parts: list[PartSpec],
    by_ref: dict[str, PartSpec],
    positions: dict[str, tuple[float, float]],
    rotations: dict[str, float],
    half: dict[str, tuple[float, float]],
    cfg: BoardPlacerConfig,
    *,
    skip: frozenset[str] = frozenset(),
    outline: Optional[tuple[float, float, float, float]] = None,
    inset_mm: float = 0.0,
    box_half: dict[str, tuple[float, float]] | None = None,
    offsets: dict[str, tuple[float, float]] | None = None,
) -> list[str]:
    """Move each ``decouples`` cap adjacent to its IC's (named) power pad.

    SR-1901: ``box_half`` / ``offsets`` are the placer's real boxes
    (:func:`placer_constraints._placement_boxes`). ``half`` is centred on the
    footprint origin, which is pin 1 on a THT cap or a DIP: with them the cap's
    BODY is what is seated ``decoupler_proximity_mm`` off the pad and clamped
    to the outline, and "outward" is from the IC's courtyard centre (a DIP's
    pin 1 IS its origin — no radial at all). Omitted, or for an origin-centred
    part, the historical arithmetic exactly.

    Places the cap centre just beyond the pad along the outward radial from the
    IC centre, so the cap's near pad sits ~``decoupler_proximity_mm`` from the
    IC pad and the cap body clears the IC courtyard. Returns the moved refs.
    A ref in ``skip`` (a user-locked cap) keeps its pinned pose, never snapped.

    SR-1050: with an explicit board ``outline`` the snapped courtyard is clamped
    to stay inside it (inset by ``inset_mm`` so copper keeps its board-edge
    clearance). The outward radial from an IC packed at the board margin used
    to put its cap centred ON the edge — an ``off_board_parts`` violation on a
    5-part board with nothing the caller could do about it. A cap that already
    lands inside is untouched, so boards that never escaped are byte-identical;
    a clamped cap may overlap its IC and the legalizer resolves that.
    """
    moved: list[str] = []
    for p in parts:
        if not p.decouples or p.ref in skip:
            continue
        tgt = p.decouples.split(".", 1)
        ic = by_ref.get(tgt[0])
        if ic is None or ic.ref not in positions:
            continue
        ic_pos = positions[ic.ref]
        ic_pads = geom.pad_world_positions(
            ic, at=ic_pos, rot_deg=rotations.get(ic.ref, ic.rotation_deg))
        pad_pos = ic_pads.get(tgt[1]) if len(tgt) == 2 else None
        if pad_pos is None:
            # No named pad — aim at the centroid of the IC's pads.
            if ic_pads:
                pad_pos = (sum(x for x, _ in ic_pads.values()) / len(ic_pads),
                           sum(y for _, y in ic_pads.values()) / len(ic_pads))
            else:
                pad_pos = ic_pos
        icx, icy = (offsets or {}).get(ic.ref, (0.0, 0.0))
        dx, dy = pad_pos[0] - (ic_pos[0] + icx), pad_pos[1] - (ic_pos[1] + icy)
        n = math.hypot(dx, dy)
        ux, uy = (0.0, 1.0) if n < 1e-6 else (dx / n, dy / n)
        cap_hw, cap_hh = (box_half or half)[p.ref]
        cox, coy = (offsets or {}).get(p.ref, (0.0, 0.0))
        reach = abs(ux) * cap_hw + abs(uy) * cap_hh
        # (cx, cy) is the cap's courtyard CENTRE until the last line.
        cx = pad_pos[0] + ux * (cfg.decoupler_proximity_mm + reach)
        cy = pad_pos[1] + uy * (cfg.decoupler_proximity_mm + reach)
        if outline is not None:
            ox0, oy0, ox1, oy1 = outline
            lo_x, hi_x = ox0 + inset_mm + cap_hw, ox1 - inset_mm - cap_hw
            lo_y, hi_y = oy0 + inset_mm + cap_hh, oy1 - inset_mm - cap_hh
            if lo_x <= hi_x:
                cx = min(max(cx, lo_x), hi_x)
            if lo_y <= hi_y:
                cy = min(max(cy, lo_y), hi_y)
        positions[p.ref] = (cx - cox, cy - coy)
        moved.append(p.ref)
    return moved

