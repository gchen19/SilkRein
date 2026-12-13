"""Cluster-first sheet placer (Seam C).

The existing two-phase placer (:mod:`.placement.two_phase`) packs the
sheet into per-subsystem *slots* whose dimensions are chosen *up front*
by area-share — total body area scaled to fit the sheet. Each slot then
holds whatever FR + K-series converges to inside it. That works on toy
sheets but at solar_charger density the slot frequently doesn't match
the cluster's natural shape, so the K23/K30 fallbacks push parts past
slot edges and the boundary tier system has nothing principled to do
about wires crossing between clusters.

The Seam-C reformulation flips the order. First we **probe-pack each
cluster** in a private sqrt-area slot just to learn its natural
converged dimensions — what shape does the FR settle on when each
cluster is alone? Then we **shelf-pack the sheet by those actual
dimensions** rather than by area share, and translate every cluster to
its assigned origin. The cluster's internal layout is preserved
verbatim; only its location on the page changes.

This produces tighter cluster bboxes and — paired with Seam D's
topology-driven label strategy — turns cross-cluster wires into
labels by construction. See the design plan at
~/.claude/plans/investigation-design-a-spicy-moonbeam.md.

**Scope of this seam:** the cluster-first path ships behind
``use_cluster_first=False`` on :func:`~.placement.place_parts` and
falls back to the two-phase path on any of these conditions:

- fewer than two named clusters on the sheet (nothing to pack),
- any pinned positions present (pinned refs anchor a layout the
  cluster packer is not yet aware of; deferred to a follow-up),
- only one cluster has more than one part (degenerate; two_phase
  handles it better today).

Solar_charger benchmark numbers and unit tests live alongside this
module — :mod:`tests.test_cluster_first_placement` and
``scripts/benchmark_cluster_first.py``.
"""
from __future__ import annotations

import math
from copy import deepcopy
from typing import Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .cluster import Cluster, PortSpec
from .cluster_topology import cross_cluster_nets
from .placement.decoupler_snap import snap_decouplers_to_consumers
from .placement.finalize import build_output_partspecs
from .placement.separation import (
    separate_globally,
    separate_subsystem_bboxes,
)
from .placement.two_phase import (
    Slot,
    _build_subsys_to_refs,
    compute_subsystem_area_shares,
    pack_subsystems,
    place_in_slot_grid,
)

# Gap between cluster rectangles on the sheet. Must exceed
# ``2 * SUBSYSTEM_PIN_ALLOWANCE`` (= 15 mm) so K13's subsystem-union
# bbox model doesn't see adjacent shelf-packed clusters as overlapping
# and undo the layout. 18 mm gives a small buffer beyond the K13
# threshold while still keeping cluster packing tight.
CLUSTER_GAP_MM = 18.0

# Margin reserved on cluster edges that touch the sheet boundary. Cluster
# parts can have outward-facing pin labels on these edges; without
# explicit room, those labels either land off-sheet (clipped) or get
# flipped inward into the body (the U1.42 LABEL_INSIDE_BODY case on
# mcu_touch_display). 30 mm covers PIN_STUB_LENGTH (5 mm) + the widest
# net-label text bbox we typically emit (~25 mm for names like
# ``TPS25810_CHG_HI_EN``).
SHEET_EDGE_MARGIN_MM = 30.0

# KiCad's default title block dimensions. The title block lives in the
# bottom-right corner of every paper size and the default page layout
# file (``pagelayout_default.cpp`` in the KiCad source) bakes in
# ~105 × 38 mm for it. We treat 110 × 40 mm as keepout (small safety
# margin over the actual glyph extent). Cluster bboxes that would
# overlap this zone get pushed to the next shelf or clamped sideways
# so the rendered title block stays unobstructed.
TITLE_BLOCK_W_MM = 110.0
TITLE_BLOCK_H_MM = 40.0


def _title_block_rect(
    sheet_origin: tuple[float, float], sheet_size: tuple[float, float],
) -> tuple[float, float, float, float]:
    """Bottom-right title-block keepout in absolute sheet coords."""
    x_right = sheet_origin[0] + sheet_size[0]
    y_bottom = sheet_origin[1] + sheet_size[1]
    return (
        x_right - TITLE_BLOCK_W_MM,
        y_bottom - TITLE_BLOCK_H_MM,
        x_right,
        y_bottom,
    )


def _overlaps_title_block(
    cluster_rect: tuple[float, float, float, float],
    title_rect: tuple[float, float, float, float],
) -> bool:
    """Standard rect intersection. Returns True if cluster_rect and
    title_rect share any interior."""
    cx0, cy0, cx1, cy1 = cluster_rect
    tx0, ty0, tx1, ty1 = title_rect
    return not (cx1 <= tx0 or cx0 >= tx1 or cy1 <= ty0 or cy0 >= ty1)


def can_use_cluster_first(
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    pinned_positions: dict,
) -> tuple[bool, str]:
    """Decide whether the cluster-first path is safe for this sheet.

    Returns ``(eligible, reason)``. ``reason`` is a human-readable
    string when ``eligible is False`` — printed by the placer when it
    falls back to two_phase, so the operator can see why.
    """
    if pinned_positions:
        return False, "pinned positions present (Seam C-followup)"

    subsys_to_refs = _build_subsys_to_refs(refs, parts_by_ref)
    named = [
        key for key in subsys_to_refs
        if not key.startswith("_residual/")
    ]
    if len(named) < 2:
        return False, f"only {len(named)} named cluster(s) on this sheet"

    multipart = sum(
        1 for sub_refs in subsys_to_refs.values() if len(sub_refs) >= 2
    )
    if multipart < 2:
        return False, "fewer than two multi-part clusters"

    return True, ""


def pack_clusters_by_dims(
    items: list[tuple[str, tuple[float, float]]],
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
    *,
    gap: float = CLUSTER_GAP_MM,
) -> tuple[dict[str, tuple[float, float]], bool]:
    """Shelf-pack clusters into the sheet by their actual ``(w, h)``.

    Returns ``(origins, fit_ok)``.

    Sort by height descending; place left-to-right on shelves; start a
    new shelf when the current one runs out of width. ``origins`` is
    ``{name: (x, y)}`` for the top-left corner each cluster should
    occupy. ``fit_ok`` is True iff every placed cluster's bottom edge
    falls inside the sheet's usable area (sheet_origin.y + sheet_size.y
    minus the SHEET_EDGE_MARGIN_MM bottom margin). The sheet planner
    uses ``fit_ok=False`` as the decisive signal to split into
    additional sheets — area math alone is insufficient because a
    single tall cluster can force a shelf split that pushes
    subsequent clusters off-page even when total area would fit.

    Adjacent clusters get ``gap`` mm of breathing room; sheet-edge
    sides get the larger SHEET_EDGE_MARGIN_MM. If a single cluster is
    wider than the sheet, it lands at the sheet origin and overflows;
    the caller's audit pass reports the issue.
    """
    x_sheet, y_sheet = sheet_origin
    w_sheet, h_sheet = sheet_size
    sheet_bottom = y_sheet + h_sheet - SHEET_EDGE_MARGIN_MM
    title_rect = _title_block_rect(sheet_origin, sheet_size)

    items_sorted = sorted(items, key=lambda kv: (-kv[1][1], kv[0]))
    origins: dict[str, tuple[float, float]] = {}

    # Leading gap on sheet-edge sides accounts for label-escape: outward
    # pin labels on the cluster's left/top edge need ~30 mm of room. The
    # gap BETWEEN clusters keeps the smaller cluster-to-cluster value.
    shelf_x = x_sheet + SHEET_EDGE_MARGIN_MM
    shelf_y = y_sheet + SHEET_EDGE_MARGIN_MM
    shelf_h = 0.0

    fit_ok = True

    for name, (w, h) in items_sorted:
        if shelf_x + w > x_sheet + w_sheet - SHEET_EDGE_MARGIN_MM and shelf_x > x_sheet + SHEET_EDGE_MARGIN_MM:
            # Next shelf.
            shelf_y += shelf_h + gap
            shelf_x = x_sheet + SHEET_EDGE_MARGIN_MM
            shelf_h = 0.0
        # Title-block keepout: if this position would overlap the
        # bottom-right title block, advance the shelf cursor past the
        # title block's left edge (or start a new shelf if pushing
        # would also overrun the right margin).
        cluster_rect = (shelf_x, shelf_y, shelf_x + w, shelf_y + h)
        if _overlaps_title_block(cluster_rect, title_rect):
            push_to = title_rect[2] - w if shelf_x + w > title_rect[0] else shelf_x
            # Can we slide the cluster to the right of the title block
            # (only possible if title block doesn't fill to the right
            # edge — which it does, so this branch is mostly a no-op
            # placeholder). Practical action: jump to next shelf.
            if (title_rect[0] - shelf_x) < w:
                # Cluster too wide to fit left of title block at
                # current shelf y. Start a new shelf below.
                shelf_y += shelf_h + gap
                shelf_x = x_sheet + SHEET_EDGE_MARGIN_MM
                shelf_h = 0.0
                cluster_rect = (shelf_x, shelf_y, shelf_x + w, shelf_y + h)
                if _overlaps_title_block(cluster_rect, title_rect):
                    # Cluster still overlaps even on the new shelf
                    # (the new shelf y itself is inside the title-
                    # block zone). Mark unfit; the placer's clamp
                    # will handle.
                    fit_ok = False
        origins[name] = (shelf_x, shelf_y)
        shelf_x += w + gap
        shelf_h = max(shelf_h, h)
        if shelf_y + h > sheet_bottom:
            fit_ok = False

    return origins, fit_ok


def _assign_port_edge(
    cluster: Cluster, pin_ref: str,
) -> tuple[str, float]:
    """Pick the cluster bbox edge (N/S/E/W) closest to ``pin_ref``'s
    anchor and return ``(edge, offset_mm)`` where offset is the
    distance along the edge from the bbox top-left.

    The chosen edge is the one whose perpendicular distance from the
    pin anchor is smallest. The offset is the pin anchor's coord
    along the edge axis, normalised so 0 is the top-left corner of
    the cluster bbox.
    """
    x_lo, y_lo, x_hi, y_hi = cluster.bbox
    ax, ay = cluster.parts[pin_ref].at_mm
    # Perpendicular distance to each edge.
    d_n = ay - y_lo   # distance to top edge (N)
    d_s = y_hi - ay
    d_w = ax - x_lo
    d_e = x_hi - ax
    edges = (("N", d_n), ("S", d_s), ("W", d_w), ("E", d_e))
    edge, _ = min(edges, key=lambda kv: kv[1])
    if edge in ("N", "S"):
        return edge, ax - x_lo
    return edge, ay - y_lo


def _compute_cluster_ports(
    clusters: dict[str, Cluster],
    nets: list,
    parts_by_ref: dict[str, PartSpec],
) -> dict[str, tuple[PortSpec, ...]]:
    """For every cluster, build the list of perimeter PortSpecs from
    the cross-cluster nets that enter or leave it.

    One port per (cluster, net, pin_in_this_cluster) triple. The pin
    chosen is the one closest to the bbox edge — the natural anchor
    for the perimeter label. Seam D's deferred follow-up will use
    these to position labels exactly on the assigned edge; today the
    port list is informational metadata travelling with the Cluster.
    """
    # Build the part_cluster_map for cross_cluster_nets.
    part_cluster: dict[str, Optional[str]] = {}
    for cname, c in clusters.items():
        for ref in c.refs:
            part_cluster[ref] = cname

    # Need a CircuitSpec-shaped object for cross_cluster_nets. Build
    # a tiny shim that exposes ``.nets`` only.
    class _Shim:
        def __init__(self, nets):
            self.nets = nets
    x_nets = cross_cluster_nets(_Shim(nets), part_cluster)

    ports_by_cluster: dict[str, list[PortSpec]] = {
        name: [] for name in clusters
    }
    for net in nets:
        if net.name not in x_nets:
            continue
        # For each cluster that has at least one node on this net,
        # pick the node whose anchor is closest to a cluster edge and
        # emit one PortSpec.
        cluster_to_nodes: dict[str, list[str]] = {}
        for ref, _pad in net.nodes:
            cname = part_cluster.get(ref)
            if cname is None:
                continue
            cluster_to_nodes.setdefault(cname, []).append(ref)
        for cname, candidate_refs in cluster_to_nodes.items():
            cluster = clusters[cname]
            # Pick the candidate ref whose anchor is closest to ANY
            # edge — the smallest of the four perpendicular distances.
            best_ref = min(
                candidate_refs,
                key=lambda r: min(_assign_port_edge(cluster, r)[1:]),
            )
            edge, offset = _assign_port_edge(cluster, best_ref)
            ports_by_cluster[cname].append(PortSpec(
                net_name=net.name,
                pin_ref=best_ref,
                edge=edge,            # type: ignore[arg-type]
                offset_mm=offset,
                label_kind="label",   # topology classifier sets this
            ))
    return {n: tuple(ports) for n, ports in ports_by_cluster.items()}


def _probe_slot_size(area: float) -> tuple[float, float]:
    """Square slot whose area matches the cluster's body-area target.

    Used as a fallback when BSP-derived dims are unavailable. The
    primary path computes aspect-aware probe dims via
    :func:`pack_subsystems` — empirically a square slot lets FR
    centralize the cluster's IC anchor with peers on all four sides,
    which is exactly the topology the trace solver can't route
    cleanly. See the charger_and_usb_pd regression diagnostic in the
    Seam D follow-up.
    """
    side = math.sqrt(max(area, 1.0))
    return (side, side)


def place_parts_cluster_first(
    *,
    parts: list[PartSpec],
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    nets: list,
    catalog: SymbolCatalog,
    sheet_origin: tuple[float, float],
    sheet_size: tuple[float, float],
    seeded,
    edges: list[tuple[str, str, float]],
    half_extents: dict[str, tuple[float, float]],
    hard_constraints_by_ref,
    pads_per_ref,
    pin_aware_decouplers: bool = False,
) -> dict[str, PartSpec]:
    """Cluster-first sheet placement. Same shape as
    :func:`~.placement.two_phase.place_parts_two_phase` so callers
    swap implementations behind a feature flag.

    Pipeline:

    1. Partition refs by subsystem/role (existing
       ``_build_subsys_to_refs`` from two_phase).
    2. For each cluster, build a private sqrt-area probe slot at the
       origin and run ``Cluster.pack`` to learn its converged dims.
    3. Shelf-pack cluster rectangles onto the sheet using their actual
       dims (not area share).
    4. ``Cluster.translated`` shifts each cluster's internal layout to
       its assigned origin. No second FR pass — the per-cluster
       converged layout is preserved verbatim.
    5. Merge per-cluster PartSpecs into the final ``{ref: PartSpec}``
       dict.
    """
    high_crit_refs = {
        r for r in refs if parts_by_ref[r].criticality == "high"
    }

    cluster_to_refs = _build_subsys_to_refs(refs, parts_by_ref)
    area_shares = compute_subsystem_area_shares(
        cluster_to_refs, half_extents, sheet_size,
    )

    # Compute aspect-aware probe dims via the two-phase BSP packer.
    # Square probe slots produce centered-IC layouts that trap intra-
    # cluster wires through the IC's pin column (the
    # charger_and_usb_pd regression diagnosed in the Seam D
    # follow-up). BSP gives variable aspect ratios that nudge the
    # cluster's IC anchor toward one edge instead. We discard the BSP
    # origins — only the dims feed forward; final origins come from
    # the shelf packer below.
    bsp_slots, _bsp_fit_ok = pack_subsystems(
        cluster_to_refs, half_extents, sheet_origin, sheet_size,
    )

    # 1+2. Probe each cluster at its BSP-derived slot dims (or sqrt-
    # area fallback). Origin (0, 0) is arbitrary — Cluster.translated
    # moves the cluster later. Each probe is independent: Cluster.pack
    # deep-copies positions, so the global seeded.positions dict stays
    # untouched and the next probe sees a clean slate.
    probed: dict[str, Cluster] = {}
    for cluster_name, cluster_refs in cluster_to_refs.items():
        if not cluster_refs:
            continue
        bsp_slot = bsp_slots.get(cluster_name)
        if bsp_slot is not None:
            probe_size = bsp_slot.size
        else:
            probe_size = _probe_slot_size(area_shares.get(cluster_name, 0.0))
        probe_slot = Slot(
            name=cluster_name,
            origin=(0.0, 0.0),
            size=probe_size,
            refs=list(cluster_refs),
        )
        # Grid-seed the probe positions (place_in_slot_grid expects a
        # slots dict, so wrap one slot in a singleton).
        probe_positions = place_in_slot_grid(
            {cluster_name: probe_slot}, half_extents, pinned_positions={}
        )
        cluster = Cluster.pack(
            name=cluster_name,
            slot=probe_slot,
            positions=probe_positions,
            parts_by_ref=parts_by_ref,
            nets=nets,
            catalog=catalog,
            edges=edges,
            half_extents=half_extents,
            pinned_positions={},
            high_crit_refs=high_crit_refs,
        )
        probed[cluster_name] = cluster

    # Seam D: compute per-cluster perimeter ports from cross-cluster
    # nets. Done BEFORE translation so port offsets are in cluster-
    # local coords (Cluster.translated will translate the bbox to
    # the new origin; offsets stay valid).
    ports_by_cluster = _compute_cluster_ports(probed, nets, parts_by_ref)
    probed = {
        name: c.with_ports(ports_by_cluster.get(name, ()))
        for name, c in probed.items()
    }

    # 3. Shelf-pack cluster rectangles onto the sheet.
    cluster_origins, shelf_fit_ok = pack_clusters_by_dims(
        [(name, c.dims) for name, c in probed.items()],
        sheet_origin=sheet_origin,
        sheet_size=sheet_size,
    )

    # 3a. END-OF-PAGE ENFORCEMENT (all four sides). The planner is
    # supposed to split overflowing sheets, but its dim estimates are
    # approximate. The placer enforces the invariant as a hard
    # constraint here: NO cluster may extend past any of
    #   right:  x + w > sheet_right - SHEET_EDGE_MARGIN_MM
    #   bottom: y + h > sheet_bottom - SHEET_EDGE_MARGIN_MM
    #   left:   x     < sheet_left + SHEET_EDGE_MARGIN_MM
    #   top:    y     < sheet_top  + SHEET_EDGE_MARGIN_MM
    # When out of bounds on any side, clamp into bounds. Clamping
    # can push clusters into each other (overlap) — the audit reports
    # that and the operator sees the warning below; better an obvious
    # overlap than silent off-page parts. Real fix is upstream in
    # cluster_sheet_planner.plan_sheet_assignments (split harder).
    # Always runs the all-sides check (not just on shelf_fit_ok=False)
    # because shelf-pack only catches Y-overflow on stacking; a wide
    # cluster on the first shelf can extend past the right edge even
    # when shelf-pack thinks it fits.
    sheet_left = sheet_origin[0] + SHEET_EDGE_MARGIN_MM
    sheet_top = sheet_origin[1] + SHEET_EDGE_MARGIN_MM
    sheet_right = sheet_origin[0] + sheet_size[0] - SHEET_EDGE_MARGIN_MM
    sheet_bottom = sheet_origin[1] + sheet_size[1] - SHEET_EDGE_MARGIN_MM
    title_rect = _title_block_rect(sheet_origin, sheet_size)
    clamped_count = 0
    for cluster_name, cluster in probed.items():
        x0, y0 = cluster_origins[cluster_name]
        w, h = cluster.dims
        new_x, new_y = x0, y0
        # Right / bottom: shift left/up if too far right/down.
        if x0 + w > sheet_right:
            new_x = sheet_right - w
            clamped_count += 1
        if y0 + h > sheet_bottom:
            new_y = sheet_bottom - h
            clamped_count += 1
        # Title-block keepout: if cluster would still overlap the
        # bottom-right title block after the right/bottom clamp,
        # shift it UP above the title block (preferring vertical
        # displacement over horizontal — most layouts have horizontal
        # room scarcer than vertical on landscape).
        rect = (new_x, new_y, new_x + w, new_y + h)
        if _overlaps_title_block(rect, title_rect):
            # Try shifting up so cluster bottom = title block top.
            new_y = title_rect[1] - h
            clamped_count += 1
        # Left / top: shift right/down if too far left/up. Applied
        # LAST because clamping right or title-block-up can put origin
        # past the opposite edge for clusters bigger than the sheet.
        if new_x < sheet_left:
            new_x = sheet_left
            clamped_count += 1
        if new_y < sheet_top:
            new_y = sheet_top
            clamped_count += 1
        if (new_x, new_y) != (x0, y0):
            cluster_origins[cluster_name] = (new_x, new_y)
    if clamped_count > 0:
        import warnings as _warnings
        _warnings.warn(
            f"cluster_placer: clamped {clamped_count} cluster origin(s) "
            f"onto the page (cluster extended past sheet edge — could "
            f"be top, bottom, left, or right). This produces body "
            f"overlaps the audit will report. The sheet planner should "
            f"have split this sheet earlier — check that "
            f"use_cluster_architecture and the auto-split planner are "
            f"running.",
            stacklevel=2,
        )

    # 4+5. Translate each cluster to its assigned origin and merge into
    # one positions dict.
    placed_positions: dict[str, list[float]] = {}
    for cluster_name, cluster in probed.items():
        target_x, target_y = cluster_origins[cluster_name]
        dx = target_x - cluster.bbox[0]
        dy = target_y - cluster.bbox[1]
        translated = cluster.translated(dx, dy)
        for ref, partspec in translated.parts.items():
            placed_positions[ref] = [partspec.at_mm[0], partspec.at_mm[1]]

    # 6. Cross-cluster cleanup. Each cluster was probed in isolation —
    # the per-cluster layout has no awareness of neighbouring clusters
    # on the sheet. Run K11 (decoupler-snap to consumer IC, possibly
    # across cluster boundaries) and K30 (global all-pairs body
    # separation) to clean up any residuals. We deliberately SKIP K13
    # ``separate_subsystem_bboxes`` here — it uses a larger bbox model
    # than ``CLUSTER_GAP_MM`` accounts for, so running it would undo
    # the shelf-pack layout. Inter-cluster wires are Seam D's job, not
    # this seam's.
    # Pin-aware decoupler snap (Y- and side-aware: one cap per Vcc pin at
    # its own pin) is OPT-IN. It's a clear win on sparse single-IC sheets
    # (mcu_quad_decoupling, four_sided_chip) but tightens caps onto pin
    # tips, which on dense multi-IC sheets like solar_charger's
    # charger_and_usb_pd produces wire-through-foreign-pin LETHALs
    # (regression 26→61). Default-off keeps that sheet byte-identical.
    snap_decouplers_to_consumers(
        placed_positions, refs, parts_by_ref, nets, pinned_positions={},
        catalog=catalog if pin_aware_decouplers else None,
    )
    separate_globally(
        placed_positions, refs, half_extents,
        pinned_positions={}, high_crit_refs=high_crit_refs,
    )

    # Fall through ``build_output_partspecs`` so the return shape is
    # byte-equivalent to the two-phase path (same recenter/snap policy
    # — Seam C deliberately stays in absolute coords like two_phase).
    return build_output_partspecs(
        parts, placed_positions, pinned_positions={},
        hard_constrained=set(), offset_x=0.0, offset_y=0.0,
    )
