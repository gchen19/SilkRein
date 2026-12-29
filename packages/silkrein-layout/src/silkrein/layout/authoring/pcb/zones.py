"""Copper-pour (zone) generation, islands, slots and tie segments.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass
from itertools import pairwise
from typing import Optional

from silkrein.core.authoring.board_spec import assign_planes
from silkrein.core.authoring.pcb.spec_model import CircuitSpec
from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG

from .emit_geom import (
    _copper_layer_names,
    _effective_pose,
)
from .sexpr_emit import (
    _deterministic_uuid,
    _escape,
)

# --- Phase 16 B′.2: copper-pour (zone) generation ---------------------------

# Default zone fab geometry. ``min_thickness`` ≥ the JLCPCB 0.25 mm pour floor;
# thermal-relief gap/spoke ease hand-soldering vs a solid tie (set per call).
_ZONE_MIN_THICKNESS_MM = 0.25
_ZONE_THERMAL_GAP_MM = 0.5
_ZONE_THERMAL_BRIDGE_MM = 0.5


@dataclass(frozen=True)
class PourStyle:
    """Per-call zone fill style (SR-310 lane 3) — the knobs that were hardcoded.

    Defaults reproduce the historical emission byte-for-byte. ``fill_mode``
    ``"hatched"`` emits KiCad's hatched fill (grammar pinned against a real
    KiCad demo board): ``hatch_thickness_mm`` copper lines with
    ``hatch_gap_mm`` spacing at ``hatch_orientation_deg``. Thermal gap /
    bridge apply to thermal-relief ties (``thermal=True`` call sites).
    """
    thermal_gap_mm: float = _ZONE_THERMAL_GAP_MM
    thermal_bridge_mm: float = _ZONE_THERMAL_BRIDGE_MM
    min_thickness_mm: float = _ZONE_MIN_THICKNESS_MM
    fill_mode: str = "solid"           # "solid" | "hatched"
    hatch_thickness_mm: float = 1.0    # KiCad's new-zone hatch defaults
    hatch_gap_mm: float = 1.5
    hatch_orientation_deg: float = 0.0
    # The remaining hatch knobs KiCad's zone dialog exposes — peers of the
    # three above, so they live here too (no second hardcoded regime).
    hatch_border_algorithm: str = "hatch_thickness"  # | "min_thickness"
    hatch_min_hole_area_mm2: float = 0.3

    def __post_init__(self):
        if self.fill_mode not in ("solid", "hatched"):
            raise ValueError(
                f"fill_mode must be 'solid' or 'hatched', got {self.fill_mode!r}")
        if self.hatch_border_algorithm not in ("hatch_thickness",
                                               "min_thickness"):
            raise ValueError(
                "hatch_border_algorithm must be 'hatch_thickness' or "
                f"'min_thickness', got {self.hatch_border_algorithm!r}")


_DEFAULT_POUR_STYLE = PourStyle()


def _emit_zone(
    net_id: int,
    net_name: str,
    layer: str,
    pts: list[tuple[float, float]],
    *,
    pad_clearance_mm: float = 0.3,
    thermal: bool = True,
    priority: int = 0,
    style: PourStyle = _DEFAULT_POUR_STYLE,
) -> str:
    """One copper-pour ``(zone …)`` block on ``layer`` filling ``pts`` for the
    given net. Emits the user-drawn ``(polygon (pts …))`` outline + fill rules;
    KiCad computes the ``(filled_polygon …)`` on refill (``kicad-cli`` /
    Pcbnew), and :mod:`analysis.pdn` / :mod:`analysis.ac_pdn` mesh the outline
    directly. ``thermal`` ⇒ thermal-relief pad ties (default); else a solid tie.
    ``style`` (:class:`PourStyle`) carries thermal gap/bridge, min thickness,
    and solid-vs-hatched fill; the default is byte-identical to the historical
    hardcoded block.

    ``priority`` (EXP-C, 2026-06-09): KiCad fills higher-priority zones first
    and lower-priority fills keep clearance from them — give each power-net
    *island* a distinct priority so two abutting islands (VBUS next to REGN)
    fill with proper copper-to-copper clearance instead of a same-priority
    ``clearance``/``zones_intersect`` DRC error. 0 (planes) omits the token —
    byte-identical to the historical zone block.
    """
    uuid = _deterministic_uuid(
        f"zone/{net_name}/{layer}/" + "/".join(f"{x:.4f}:{y:.4f}" for x, y in pts))
    xy = " ".join(f"(xy {x:.4f} {y:.4f})" for x, y in pts)
    # ``island_removal_mode 0`` = always drop fill fragments not connected to the
    # net (KiCad's own new-zone default). Without it a shaped *island* pour leaves
    # small VOUT/SW slivers cut off by foreign pads → ``isolated_copper`` DRC
    # warnings; the meshed *outline* (what the PDN grader sees) is unchanged.
    # Fill-body token order follows KiCad's own save order (pinned against the
    # demo corpus): mode → thermal → hatch_* → island_removal.
    fill_body = ""
    if style.fill_mode == "hatched":
        fill_body += "\t\t\t(mode hatch)\n"
    if thermal:
        connect = (f"\t\t(connect_pads\n\t\t\t(clearance {pad_clearance_mm:g})\n\t\t)\n")
        fill_body += (f"\t\t\t(thermal_gap {style.thermal_gap_mm:g})\n"
                      f"\t\t\t(thermal_bridge_width {style.thermal_bridge_mm:g})\n")
    else:
        connect = (f"\t\t(connect_pads yes\n\t\t\t(clearance {pad_clearance_mm:g})\n\t\t)\n")
    if style.fill_mode == "hatched":
        fill_body += (f"\t\t\t(hatch_thickness {style.hatch_thickness_mm:g})\n"
                      f"\t\t\t(hatch_gap {style.hatch_gap_mm:g})\n"
                      f"\t\t\t(hatch_orientation {style.hatch_orientation_deg:g})\n"
                      f"\t\t\t(hatch_border_algorithm {style.hatch_border_algorithm})\n"
                      f"\t\t\t(hatch_min_hole_area {style.hatch_min_hole_area_mm2:g})\n")
    fill_body += "\t\t\t(island_removal_mode 0)\n"
    fill = f"\t\t(fill yes\n{fill_body}\t\t)\n"
    prio = f"\t\t(priority {priority})\n" if priority else ""
    return (
        f"\t(zone\n"
        f"\t\t(net {net_id})\n"
        f'\t\t(net_name "{_escape(net_name)}")\n'
        f'\t\t(layer "{layer}")\n'
        f'\t\t(uuid "{uuid}")\n'
        f"\t\t(hatch edge 0.5)\n"
        f"{prio}"
        f"{connect}"
        f"\t\t(min_thickness {style.min_thickness_mm:g})\n"
        f"\t\t(filled_areas_thickness no)\n"
        f"{fill}"
        f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t{xy}\n\t\t\t)\n\t\t)\n"
        f"\t)"
    )


_KEEPOUT_FLAGS = ("tracks", "vias", "pads", "copperpour", "footprints")


def _emit_keepout_zone(
    name: str,
    pts: list[tuple[float, float]],
    layers: tuple[str, ...],
    *,
    tracks: str = "not_allowed",
    vias: str = "not_allowed",
    pads: str = "allowed",
    copperpour: str = "allowed",
    footprints: str = "allowed",
) -> str:
    """A named keep-out **rule area** ``(zone …)`` over ``pts`` (Phase 16 C).

    Carries a ``(keepout …)`` block (so the autorouter avoids it for *routed*
    tracks/vias) and a ``(name …)`` so a ``.kicad_dru`` ``A.insideArea('<name>')``
    rule can bar specific (sensitive) nets from it. The DRU rule is what kicad-cli
    DRC actually enforces (see ``test_zone_plus_dru_is_enforced``); the zone flags
    are autorouter / zone-fill hints.

    **The defaults keep copperpour ALLOWED** (Phase 17 E2): the switcher
    keep-out keeps *victim routing* out of the switch-node region, but it must
    NOT delete the GND **return plane** under the switcher — that plane is the
    datasheet's reference *and* the under-IC PGND via field's landing copper
    (Fig 11-2). Voiding the pour here stranded the field (dangling vias, no
    ground under the IC); the per-pour foreign-copper clearance + the DRU
    victim-track rule give the isolation without removing ground.

    A PCB **antenna** needs the exact opposite (SR-496): a meandered monopole only
    radiates if the ground plane stops before it, so flooding copper up to it
    kills the antenna. Hence the four flags are parameters rather than
    hardcoded. Defaults reproduce the switcher emission byte-for-byte."""
    flags = {"tracks": tracks, "vias": vias, "pads": pads,
             "copperpour": copperpour, "footprints": footprints}
    for key, val in flags.items():
        if val not in ("allowed", "not_allowed"):
            raise ValueError(
                f"keepout flag {key}={val!r} must be 'allowed' or 'not_allowed'")
    uuid = _deterministic_uuid(
        f"keepout/{name}/" + "/".join(f"{x:.4f}:{y:.4f}" for x, y in pts))
    layers_str = " ".join(f'"{ly}"' for ly in layers)
    xy = " ".join(f"(xy {x:.4f} {y:.4f})" for x, y in pts)
    keepout_lines = "".join(
        f"\t\t\t({key} {flags[key]})\n" for key in _KEEPOUT_FLAGS)
    return (
        f"\t(zone\n"
        f"\t\t(net 0)\n"
        f'\t\t(net_name "")\n'
        f"\t\t(layers {layers_str})\n"
        f'\t\t(uuid "{uuid}")\n'
        f'\t\t(name "{_escape(name)}")\n'
        f"\t\t(hatch edge 0.5)\n"
        f"\t\t(keepout\n"
        f"{keepout_lines}\t\t)\n"
        f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t{xy}\n\t\t\t)\n\t\t)\n"
        f"\t)"
    )


def _inset_rect(
    rect: tuple[float, float, float, float], clearance_mm: float,
) -> Optional[list[tuple[float, float]]]:
    """Rectangle ``(x0,y0,x1,y1)`` inset by ``clearance_mm`` per side → 4 CCW
    corner points. ``None`` when the board is too small to inset (degenerate)."""
    x0, y0, x1, y1 = rect
    ax0, ay0 = min(x0, x1) + clearance_mm, min(y0, y1) + clearance_mm
    ax1, ay1 = max(x0, x1) - clearance_mm, max(y0, y1) - clearance_mm
    if ax1 - ax0 <= 0.0 or ay1 - ay0 <= 0.0:
        return None
    return [(ax0, ay0), (ax1, ay0), (ax1, ay1), (ax0, ay1)]


def _pour_nets(circuit: CircuitSpec) -> tuple[list[str], list[str]]:
    """``(ground_net_names, power_net_names)`` from the topology classifier
    (the same name-derived net-class ladder the layout-rules use). Power nets are
    ordered by node count (the most-connected rail = the dominant supply, which
    gets the inner power plane). Lazy-imports the analysis stack (numpy)."""
    from silkrein.analysis.analysis.annotate import legacy_emit_annotate
    from silkrein.analysis.authoring.circuit_to_netgraph import circuit_to_netgraph
    graph = circuit_to_netgraph(circuit)
    legacy_emit_annotate(graph)
    ground, power = [], []
    for name, tags in graph.net_tags.items():
        if not name:
            continue
        if tags.kind == "ground":
            ground.append(name)
        elif tags.kind == "power":
            power.append(name)
    counts = {n.name: len(n.nodes) for n in circuit.nets}
    ground.sort()
    power.sort(key=lambda n: (-counts.get(n, 0), n))
    return ground, power


def _generate_pour_zones(
    circuit: CircuitSpec,
    name_to_id: dict[str, int],
    edge_rect: tuple[float, float, float, float],
    *,
    layers: int,
    clearance_mm: float,
    pad_clearance_mm: float,
    thermal: bool,
    power_planes: bool = False,
    ground_all_layers: bool = False,
    style: PourStyle = _DEFAULT_POUR_STYLE,
) -> list[str]:
    """Copper-pour zones for a board (Phase 16 B′.2).

    The **ground return plane(s)** are always poured — the canonical,
    unconditional win (a continuous return for every signal + a low-impedance
    ground). Which layers get planes comes from
    :func:`board_spec.assign_planes` (SR-92 session 2): 2-layer ⇒ GND on
    ``B.Cu``; 4/6-layer ⇒ GND on ``In1.Cu`` (the pre-SR-92 behavior, byte
    identical); N ≥ 8 ⇒ the GND-adjacency policy (symmetric In1/In(N−2) pair
    plus interior planes so every signal layer has an adjacent GND). The pour
    fills the board outline inset by ``clearance_mm``.

    ``power_planes`` (opt-in, ≥4-layer) additionally pours the dominant power
    rail on the policy's power slot (``In2.Cu``, paired with the In1.Cu GND
    plane). ⚠ This is *not* unconditionally beneficial: the interplane
    capacitance it adds can introduce an anti-resonance with the decaps and
    *raise* the PDN |Z| (measured on the default stack, whose GND/PWR planes are
    split by the thick core → small, poorly-coupled plane cap). Grade it with
    ``analyze_ac_pdn`` before relying on it — default-off for that reason.

    ``ground_all_layers`` (Phase 16 B′.3) pours GND on *every* copper layer
    except a power-plane layer — a multi-layer ground for via stitching to tie
    into one node. KiCad's refill clears the foreign-net pads on the outer GND
    fill.

    Empty when the board is too small to inset or has no ground net.
    """
    pts = _inset_rect(edge_rect, clearance_mm)
    if pts is None:
        return []
    ground, power = _pour_nets(circuit)
    zones: list[str] = []
    assignment = assign_planes(layers, want_power=bool(power_planes and power))
    power_layer = (assignment.power_layers[0]
                   if assignment.power_layers else None)
    if ground_all_layers:
        gnd_layers = [ly for ly in _copper_layer_names(layers) if ly != power_layer]
    else:
        gnd_layers = list(assignment.gnd_layers)
    for gname in ground:
        nid = name_to_id.get(gname)
        if not nid:
            continue
        for gly in gnd_layers:
            zones.append(_emit_zone(nid, gname, gly, pts,
                                    pad_clearance_mm=pad_clearance_mm, thermal=thermal,
                                    style=style))
    if power_layer is not None:
        pname = power[0]
        nid = name_to_id.get(pname)
        if nid:
            zones.append(_emit_zone(nid, pname, power_layer, pts,
                                    pad_clearance_mm=pad_clearance_mm, thermal=thermal,
                                    style=style))
    return zones


# Phase 17 T1: default growth margin (per side, mm) for a copper *island* pour
# around its net's pads — a few mm clears the pads + a routing-channel ring while
# still hugging the cluster (vs the board-wide ``"plane"`` pour).
_DEFAULT_ISLAND_MARGIN_MM = 2.0


def _net_pad_world_positions(
    circuit: CircuitSpec, net_name: str, *, layer: Optional[str] = None,
) -> list[tuple[float, float]]:
    """World ``(x, y)`` of every placed pad on ``net_name`` (for island pours).

    KiCad's board frame is **y-down**, so a footprint rotated by ``frot`` lands
    its pads at ``R(-frot)`` of their local offsets — matching
    :func:`analysis.pdn._parse_pads` (verified pad-for-pad against pcbnew) and
    the via array, which reads pads via ``_parse_pads``.
    ``footprint_geom.pad_world_positions`` now applies that same ``R(-frot)``
    directly (F1), so we pass the part's own ``brot`` (no sign flip). For
    un-rotated parts rotation is a no-op. Pads whose footprint isn't in the
    catalog, or whose part has no placement, are skipped.

    ``layer`` (EXP-B, 2026-06-09): when ``"F.Cu"`` / ``"B.Cu"``, only pads of
    parts placed on that SIDE count — the emitter's SMD pads live on the part's
    own copper (``_emit_pad``), so a backside boot cap must not drag a *front*
    island across the board (the BQ25622 SW flood). Inner layers (or ``None``)
    keep every pad: an inner island has no SMD pads of its own — it mirrors the
    net's full footprint and is tied down by the via array.
    """
    from .footprint_geom import pad_world_positions
    parts = {p.ref: p for p in circuit.parts}
    side = layer if layer in ("F.Cu", "B.Cu") else None
    pts: list[tuple[float, float]] = []
    for n in circuit.nets:
        if n.name != net_name:
            continue
        for (ref, pad) in n.nodes:
            part = parts.get(ref)
            if part is None or part.footprint not in FOOTPRINT_CATALOG:
                continue
            if side is not None:
                part_side = ("B.Cu" if str(getattr(part, "layer", "F.Cu")
                                           or "F.Cu").startswith("B.")
                             else "F.Cu")
                if part_side != side:
                    continue
            bx, by, brot = _effective_pose(part)
            world = pad_world_positions(part, at=(bx, by), rot_deg=brot)
            p = world.get(str(pad))
            if p is not None:
                pts.append(p)
    return pts


def _island_outline(
    pts: list[tuple[float, float]],
    margin_mm: float,
    bounds: tuple[float, float, float, float],
) -> Optional[list[tuple[float, float]]]:
    """A copper-island outline: the bbox of ``pts`` grown by ``margin_mm`` per
    side and clipped to ``bounds`` (the board inset rect ``(x0, y0, x1, y1)``).
    4 CCW corners, or ``None`` when there are no pads or the clipped box is
    degenerate (so the caller skips + reports it)."""
    if not pts:
        return None
    xs = [x for x, _ in pts]
    ys = [y for _, y in pts]
    bx0, by0, bx1, by1 = bounds
    x0 = max(min(xs) - margin_mm, bx0)
    y0 = max(min(ys) - margin_mm, by0)
    x1 = min(max(xs) + margin_mm, bx1)
    y1 = min(max(ys) + margin_mm, by1)
    if x1 - x0 <= 0.0 or y1 - y0 <= 0.0:
        return None
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


# EXP-B (datasheet fidelity, 2026-06-09): pads farther apart than this are
# separate copper-island *clusters* — each gets its own compact zone instead of
# one whole-net bbox. The threshold must KEEP an IC pin and its inductor
# terminal in one island (the datasheet's SW polygon, and the strategic-copper
# continuity gate: the pour itself carries pin → inductor): measured hops are
# 5.24 mm (bq25622 default) / 6.98 mm (bq25622_golden), so 4–5 mm splits them.
# 7.5 mm merges those while still separating genuinely remote pad groups; the
# cross-board flood case (the backside boot cap) is handled by the per-side
# pad filter in _net_pad_world_positions, not by the threshold.
_ISLAND_CLUSTER_GAP_MM = 7.5


def _cluster_points(
    pts: list[tuple[float, float]], gap_mm: float,
) -> list[list[tuple[float, float]]]:
    """Single-linkage clusters of ``pts``: two points share a cluster when a
    chain of points links them with every hop ≤ ``gap_mm`` (Euclidean). O(n²)
    union-find — per-net pad counts are tiny. Clusters come back sorted by
    their (min-x, min-y) corner so zone emission order is deterministic."""
    n = len(pts)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    g2 = gap_mm * gap_mm
    for i in range(n):
        for j in range(i + 1, n):
            dx = pts[i][0] - pts[j][0]
            dy = pts[i][1] - pts[j][1]
            if dx * dx + dy * dy <= g2:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri
    groups: dict[int, list[tuple[float, float]]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(pts[i])
    return sorted(groups.values(),
                  key=lambda g: (min(p[0] for p in g), min(p[1] for p in g)))


def _island_outlines(
    pts: list[tuple[float, float]],
    margin_mm: float,
    bounds: tuple[float, float, float, float],
    *,
    cluster_gap_mm: float = _ISLAND_CLUSTER_GAP_MM,
) -> list[list[tuple[float, float]]]:
    """EXP-B compact islands: cluster the net's pads (single-linkage,
    ``cluster_gap_mm``) and return one margin-grown bbox outline PER CLUSTER —
    the datasheet's compact per-cluster power polygons (TI Fig 11-2 / Fig 39)
    instead of one whole-net bbox that swallows the board when the net spans
    distant pads (e.g. BQ25622 SW = IC pin + inductor + backside boot cap).
    Multiple zones on the same net+layer are legal KiCad; track/via routing
    (not the pour) carries the net between clusters.

    Clusters whose margin-GROWN bboxes still overlap are merged (fixed-point):
    KiCad flags two intersecting same-priority zone outlines as a
    ``zones_intersect`` DRC *error* even on the same net — e.g. two pads 4.6 mm
    apart diagonally are separate clusters, but their 2 mm-grown boxes meet."""
    groups = _cluster_points(pts, cluster_gap_mm)

    def _grown(g: list[tuple[float, float]]):
        o = _island_outline(g, margin_mm, bounds)
        return None if o is None else _rect_of(o)

    merged = True
    while merged:
        merged = False
        for i in range(len(groups)):
            ri = _grown(groups[i])
            if ri is None:
                continue
            for j in range(i + 1, len(groups)):
                rj = _grown(groups[j])
                if rj is not None and _rects_overlap(ri, rj):
                    groups[i] = groups[i] + groups[j]
                    del groups[j]
                    merged = True
                    break
            if merged:
                break
    groups.sort(key=lambda g: (min(p[0] for p in g), min(p[1] for p in g)))
    return [o for grp in groups
            if (o := _island_outline(grp, margin_mm, bounds)) is not None]


_DEFAULT_TIE_WIDTH_MM = 0.5
# slot-split geometry — both ≥ the PDN mesh resolution (1.0 mm) so the slot and the
# tie neck actually register in analysis.pdn's grid.
_DEFAULT_SLOT_WIDTH_MM = 1.5
_DEFAULT_NECK_MM = 1.0


def _slot_notch_outline(
    rect: tuple[float, float, float, float],
    iso_c: tuple[float, float], main_c: tuple[float, float],
    slot_w: float, neck_mm: float,
) -> list[tuple[float, float]]:
    """A single plane (``rect`` = x0,y0,x1,y1) with an axis-aligned SLOT cut between
    the isolate-cluster centroid ``iso_c`` and the main-cluster centroid ``main_c``,
    leaving a connecting **neck** of width ``neck_mm`` at one edge (the single-point
    tie). The slot runs perpendicular to the line between the centroids — vertical if
    the clusters separate more in x, horizontal otherwise. Returns a CCW non-convex
    polygon (the mesher / KiCad fill handle the notch)."""
    x0, y0, x1, y1 = rect
    if abs(iso_c[0] - main_c[0]) >= abs(iso_c[1] - main_c[1]):
        xm = min(max((iso_c[0] + main_c[0]) / 2.0, x0 + slot_w), x1 - slot_w)
        a, b = xm - slot_w / 2.0, xm + slot_w / 2.0
        yc = y0 + neck_mm                       # neck strip along the top edge
        return [(x0, y0), (x1, y0), (x1, y1), (b, y1), (b, yc),
                (a, yc), (a, y1), (x0, y1)]
    ym = min(max((iso_c[1] + main_c[1]) / 2.0, y0 + slot_w), y1 - slot_w)
    a, b = ym - slot_w / 2.0, ym + slot_w / 2.0
    xc = x0 + neck_mm                            # neck strip along the left edge
    return [(x0, y0), (x1, y0), (x1, a), (xc, a), (xc, b),
            (x1, b), (x1, y1), (x0, y1)]


def _slot_cut_coord(
    lo_vals: list[float], hi_vals: list[float], mid: float,
    lo_bound: float, hi_bound: float, gap: float,
) -> float:
    """Pick the severance coordinate for a half-plane slot: the middle of the
    EMPTY corridor between the lo-side pad group's max and the hi-side group's
    min, so the cut (± gap/2) never lands on a pad of either region. The
    centroid midpoint alone is NOT safe — a placement change (e.g. 5bb56e0's
    side_hint edge-ring packing) can drag the centroids until their bisector
    crosses the IC's own isolate pad, severing the pad it was meant to fence
    (caught by test_tps61235_split: U1.5 landed inside the notch void).
    Falls back to ``mid`` when the groups interleave (no clean corridor)."""
    if lo_vals and hi_vals:
        lo_edge, hi_edge = max(lo_vals), min(hi_vals)
        if hi_edge - lo_edge > gap:
            return min(max((lo_edge + hi_edge) / 2.0, lo_bound), hi_bound)
    return min(max(mid, lo_bound), hi_bound)


def _half_plane_outlines(
    rect: tuple[float, float, float, float],
    iso_c: tuple[float, float], main_c: tuple[float, float], gap: float,
    iso_pts: Optional[list[tuple[float, float]]] = None,
    main_pts: Optional[list[tuple[float, float]]] = None,
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Split ``rect`` (x0,y0,x1,y1) into two half-plane outlines along a line
    between the main and isolate pad groups, separated by a ``gap``. When the
    pad positions are given, the cut goes through the middle of the empty
    corridor between the groups (pad-safe); otherwise (or when the groups
    interleave) it falls back to the centroid bisector. Returns
    ``(main_outline, iso_outline)`` as two CCW rects on the correct sides.
    Used by the necktie-anchored slot — the plane is fully severed into a
    power half and an analog half joined only by a tie track at the star pad,
    so the analog half is a current-free dead branch (≈0 transfer impedance)."""
    x0, y0, x1, y1 = rect
    iso_pts = iso_pts or []
    main_pts = main_pts or []
    if abs(iso_c[0] - main_c[0]) >= abs(iso_c[1] - main_c[1]):
        main_lo = main_c[0] <= iso_c[0]
        lo_vals = [p[0] for p in (main_pts if main_lo else iso_pts)]
        hi_vals = [p[0] for p in (iso_pts if main_lo else main_pts)]
        xm = _slot_cut_coord(lo_vals, hi_vals, (iso_c[0] + main_c[0]) / 2.0,
                             x0 + gap, x1 - gap, gap)
        lo = [(x0, y0), (xm - gap / 2, y0), (xm - gap / 2, y1), (x0, y1)]
        hi = [(xm + gap / 2, y0), (x1, y0), (x1, y1), (xm + gap / 2, y1)]
        return (lo, hi) if main_lo else (hi, lo)
    main_lo = main_c[1] <= iso_c[1]
    lo_vals = [p[1] for p in (main_pts if main_lo else iso_pts)]
    hi_vals = [p[1] for p in (iso_pts if main_lo else main_pts)]
    ym = _slot_cut_coord(lo_vals, hi_vals, (iso_c[1] + main_c[1]) / 2.0,
                         y0 + gap, y1 - gap, gap)
    lo = [(x0, y0), (x1, y0), (x1, ym - gap / 2), (x0, ym - gap / 2)]
    hi = [(x0, ym + gap / 2), (x1, ym + gap / 2), (x1, y1), (x0, y1)]
    return (lo, hi) if main_lo else (hi, lo)


def _axis_corridor(
    iso_vals: list[float], main_vals: list[float], gap: float,
) -> Optional[tuple[float, bool]]:
    """The pad-safe straight-cut coordinate on one axis: the midpoint of the
    empty corridor between the isolate and main pad groups, plus which side
    the main group sits on (``main_lo``). ``None`` when either group is
    empty, the groups interleave, or the corridor is narrower than ``gap``."""
    if not iso_vals or not main_vals:
        return None
    if max(main_vals) < min(iso_vals):
        lo_edge, hi_edge, main_lo = max(main_vals), min(iso_vals), True
    elif max(iso_vals) < min(main_vals):
        lo_edge, hi_edge, main_lo = max(iso_vals), min(main_vals), False
    else:
        return None
    if hi_edge - lo_edge <= gap:
        return None
    return (lo_edge + hi_edge) / 2.0, main_lo


def _straight_cut_outlines(
    rect: tuple[float, float, float, float], axis: str, cut: float, gap: float,
    main_lo: bool,
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Two half-plane rect outlines severed at ``cut`` (± ``gap``/2) along
    ``axis`` (``"x"`` = vertical cut line, ``"y"`` = horizontal). Returns
    ``(main_outline, iso_outline)``, same point order as
    :func:`_half_plane_outlines` (so ``_rect_of`` stays valid)."""
    x0, y0, x1, y1 = rect
    if axis == "x":
        lo = [(x0, y0), (cut - gap / 2, y0), (cut - gap / 2, y1), (x0, y1)]
        hi = [(cut + gap / 2, y0), (x1, y0), (x1, y1), (cut + gap / 2, y1)]
    else:
        lo = [(x0, y0), (x1, y0), (x1, cut - gap / 2), (x0, cut - gap / 2)]
        hi = [(x0, cut + gap / 2), (x1, cut + gap / 2), (x1, y1), (x0, y1)]
    return (lo, hi) if main_lo else (hi, lo)


def _bay_outlines_at(
    rect: tuple[float, float, float, float], edge: str,
    iso_pts: list[tuple[float, float]], main_pts: list[tuple[float, float]],
    gap: float,
) -> Optional[tuple[list[tuple[float, float]], list[tuple[float, float]]]]:
    """A bay cut anchored at one plane ``edge`` (``"N"/"S"/"E"/"W"``): a
    gap-wide rectangular notch reaching that edge whose interior (the isolate
    region) holds every isolate pad and excludes every main pad, all three cut
    lines through empty pad corridors. Returns ``(main_outline, iso_outline)``
    or ``None`` when no pad-safe bay exists from this edge.

    Works in a (t, d) frame — t tangential to the anchor edge, d the depth
    measured so the anchor edge is at max d — so one solver covers all four
    edges. A main pad whose t falls within the isolate span inflated by
    ``gap`` can only be excluded by the inner (depth) cut; every other main
    pad still depth-side of the inner cut must clear a side cut."""
    x0, y0, x1, y1 = rect
    g2 = gap / 2.0
    vert = edge in ("N", "S")
    if vert:
        t = lambda p: p[0]
        d = (lambda p: p[1]) if edge == "S" else (lambda p: -p[1])
        d_min, d_anchor = (y0, y1) if edge == "S" else (-y1, -y0)
        t_min, t_max = x0, x1
    else:
        t = lambda p: p[1]
        d = (lambda p: p[0]) if edge == "E" else (lambda p: -p[0])
        d_min, d_anchor = (x0, x1) if edge == "E" else (-x1, -x0)
        t_min, t_max = y0, y1
    t_lo_iso, t_hi_iso = min(map(t, iso_pts)), max(map(t, iso_pts))
    d_iso = min(map(d, iso_pts))
    # inner cut — forced below (depth-wise) the main pads no side cut can fence
    blockers = [d(p) for p in main_pts
                if t_lo_iso - gap <= t(p) <= t_hi_iso + gap]
    if blockers:
        if d_iso - max(blockers) <= gap:
            return None                      # interleaved in depth too
        inner = (max(blockers) + d_iso) / 2.0
    else:
        inner = d_iso - gap                  # snug: one gap behind the group
    inner = max(inner, d_min + gap)
    if inner + g2 >= d_iso:
        return None                          # cut would touch an isolate pad
    # side cuts — main pads beside the bay (depth-side of the inner cut; the
    # blockers all sit ≥ gap/2 behind it by construction, so t is outside the
    # inflated isolate span for every pad here)
    beside = [t(p) for p in main_pts if d(p) > inner - g2]
    left = [v for v in beside if v < t_lo_iso]
    right = [v for v in beside if v > t_hi_iso]
    cut_a = (max(left) + t_lo_iso) / 2.0 if left else t_lo_iso - gap
    cut_b = (min(right) + t_hi_iso) / 2.0 if right else t_hi_iso + gap
    # keep a real strip of main copper on both flanks of the notch
    if cut_a - g2 <= t_min + 0.1 or cut_b + g2 >= t_max - 0.1:
        return None
    # (t, d) boxes back to world rects: iso copper + the void it sits in
    def _world(ta, tb, da, db):
        if edge == "S":
            return (ta, da, tb, db)
        if edge == "N":
            return (ta, -db, tb, -da)
        if edge == "E":
            return (da, ta, db, tb)
        return (-db, ta, -da, tb)
    ix0, iy0, ix1, iy1 = _world(cut_a + g2, cut_b - g2, inner + g2, d_anchor)
    vx0, vy0, vx1, vy1 = _world(cut_a - g2, cut_b + g2, inner - g2, d_anchor)
    iso = [(ix0, iy0), (ix1, iy0), (ix1, iy1), (ix0, iy1)]
    if edge == "S":      # void reaches the max-y edge
        main = [(x0, y0), (x1, y0), (x1, y1), (vx1, y1), (vx1, vy0),
                (vx0, vy0), (vx0, y1), (x0, y1)]
    elif edge == "N":    # min-y edge
        main = [(x0, y0), (vx0, y0), (vx0, vy1), (vx1, vy1), (vx1, y0),
                (x1, y0), (x1, y1), (x0, y1)]
    elif edge == "E":    # max-x edge
        main = [(x0, y0), (x1, y0), (x1, vy0), (vx0, vy0), (vx0, vy1),
                (x1, vy1), (x1, y1), (x0, y1)]
    else:                # min-x edge
        main = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, vy1),
                (vx1, vy1), (vx1, vy0), (x0, vy0)]
    return main, iso


def _slot_outlines(
    rect: tuple[float, float, float, float],
    iso_c: tuple[float, float], main_c: tuple[float, float], gap: float,
    iso_pts: list[tuple[float, float]], main_pts: list[tuple[float, float]],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]],
           "str | tuple[str, str]"]:
    """Choose the severance geometry for the necktie slot, in order:

    1. a straight pad-safe cut on the centroid-preferred axis,
    2. a straight pad-safe cut on the other axis,
    3. an edge-anchored **bay** (:func:`_bay_outlines_at`, nearest plane edge
       to the isolate group first) when the groups interleave on both axes —
       e.g. side_hint placement packs a main-net cap between the analog parts
       (test_tps61235_split, the 5bb56e0 quarantine),
    4. the legacy centroid bisector — last resort, may sever a pad; warns.

    Returns ``(main_outline, iso_outline, cut)`` where ``cut`` is ``"x"`` /
    ``"y"`` (straight-cut axis) or ``("bay", edge)``."""
    x0, y0, x1, y1 = rect
    prefer_x = abs(iso_c[0] - main_c[0]) >= abs(iso_c[1] - main_c[1])
    for axis in ("x", "y") if prefer_x else ("y", "x"):
        i, lob, hib = (0, x0, x1) if axis == "x" else (1, y0, y1)
        cor = _axis_corridor([p[i] for p in iso_pts],
                             [p[i] for p in main_pts], gap)
        if cor is not None:
            cut, main_lo = cor
            cut = min(max(cut, lob + gap), hib - gap)
            main_o, iso_o = _straight_cut_outlines(rect, axis, cut, gap, main_lo)
            return main_o, iso_o, axis
    icx = sum(p[0] for p in iso_pts) / len(iso_pts)
    icy = sum(p[1] for p in iso_pts) / len(iso_pts)
    for edge, _dist in sorted(
            [("W", icx - x0), ("E", x1 - icx), ("N", icy - y0), ("S", y1 - icy)],
            key=lambda e: (e[1], e[0])):
        bay = _bay_outlines_at(rect, edge, iso_pts, main_pts, gap)
        if bay is not None:
            return bay[0], bay[1], ("bay", edge)
    warnings.warn(
        "slot severance: pad groups interleave on both axes and no pad-safe "
        "bay exists — falling back to the centroid bisector, which may sever "
        "a pad of either region")
    main_o, iso_o = _half_plane_outlines(rect, iso_c, main_c, gap)
    return main_o, iso_o, ("x" if prefer_x else "y")


def _split_net_pad_positions(
    circuit: CircuitSpec, net_name: str, isolate: set[tuple[str, str]],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """World pad positions on ``net_name`` partitioned into ``(isolated, main)``:
    pads whose ``(ref, pad)`` is in ``isolate`` go to the isolated (analog-ground)
    region, the rest to the main (power-ground) region. Same pad-rotation
    convention as :func:`_net_pad_world_positions`."""
    from .footprint_geom import pad_world_positions
    parts = {p.ref: p for p in circuit.parts}
    iso: list[tuple[float, float]] = []
    main: list[tuple[float, float]] = []
    for n in circuit.nets:
        if n.name != net_name:
            continue
        for (ref, pad) in n.nodes:
            part = parts.get(ref)
            if part is None or part.footprint not in FOOTPRINT_CATALOG:
                continue
            bx, by, brot = _effective_pose(part)
            p = pad_world_positions(part, at=(bx, by), rot_deg=brot).get(str(pad))
            if p is not None:
                (iso if (ref, str(pad)) in isolate else main).append(p)
    return iso, main


def _one_pad_world(
    circuit: CircuitSpec, ref_pad: str,
) -> Optional[tuple[float, float]]:
    """World ``(x, y)`` of a single ``"ref.pad"`` (the split tie anchor), or
    ``None`` if the part/footprint/pad can't be resolved."""
    if "." not in ref_pad:
        return None
    ref, pad = ref_pad.split(".", 1)
    part = next((p for p in circuit.parts if p.ref == ref), None)
    if part is None or part.footprint not in FOOTPRINT_CATALOG:
        return None
    from .footprint_geom import pad_world_positions
    bx, by, brot = _effective_pose(part)
    return pad_world_positions(part, at=(bx, by), rot_deg=brot).get(str(pad))


def _rect_of(outline: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    """``(x0, y0, x1, y1)`` of an axis-aligned CCW island outline."""
    return (outline[0][0], outline[0][1], outline[2][0], outline[2][1])


def _rects_overlap(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float],
) -> bool:
    """Do two axis-aligned rectangles overlap (share interior area)?"""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _rect_point_toward(
    rect: tuple[float, float, float, float], target: tuple[float, float], eps: float,
) -> tuple[float, float]:
    """The point of ``rect`` nearest ``target``, nudged ``eps`` inward so it sits
    strictly inside (a valid stitch point for the tie track)."""
    x0, y0, x1, y1 = rect
    cx = min(max(target[0], x0), x1)
    cy = min(max(target[1], y0), y1)
    if cx <= x0:
        cx = x0 + eps
    elif cx >= x1:
        cx = x1 - eps
    if cy <= y0:
        cy = y0 + eps
    elif cy >= y1:
        cy = y1 - eps
    return (cx, cy)


def _emit_tie_segment(
    net_id: int, layer: str, a: tuple[float, float], b: tuple[float, float],
    width_mm: float,
) -> str:
    """A single-point tie: one locked ``(segment …)`` on ``layer`` bridging the
    two same-net split regions (endpoint ``a`` inside the main region, ``b`` inside
    the isolated region). Locked so a later refill / route keeps the pinch point."""
    x1, y1 = round(a[0], 4), round(a[1], 4)
    x2, y2 = round(b[0], 4), round(b[1], 4)
    uuid = _deterministic_uuid(f"tie/{net_id}/{x1}/{y1}/{x2}/{y2}/{layer}")
    return (
        f"\t(segment\n"
        f"\t\t(start {x1:.4f} {y1:.4f})\n"
        f"\t\t(end {x2:.4f} {y2:.4f})\n"
        f"\t\t(width {width_mm:g})\n"
        f'\t\t(layer "{layer}")\n'
        f"\t\t(locked yes)\n"
        f"\t\t(net {net_id})\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def _necktie_power_halves(
    circuit: CircuitSpec, net: str, tie_pad: str, isolate: set[tuple[str, str]],
    main_outline: list[tuple[float, float]], frame: tuple, layers: list[str], *,
    track_width_mm: float, clearance_mm: float, first: list | None = None,
    lands=None,
) -> tuple[list[tuple[float, float]], dict[str, list[tuple[float, float]]], str | None]:
    """The necktie's tie path and its power-half outline on each layer with the
    tie channel cut out (:mod:`.necktie_channel`): the first candidate path
    (:func:`.necktie_channel.tie_path_candidates`, the historical one first)
    that isolates on every layer. ``([], {}, reason)`` when none does; the
    reason is the historical path's. ``frame`` is ``(tie_a, cut, main_rect,
    iso_rect, slot_w)``. ``first`` paths are tried before the candidates, and a
    path ``lands`` rejects (it does not end on the analog copper) is skipped."""
    from .necktie_channel import (
        carve_tie_channel,
        pad_boxes_on_layer,
        tie_path_candidates,
    )
    per_layer = []
    for ly in layers:
        boxes = pad_boxes_on_layer(circuit, ly)
        star = boxes.pop(tie_pad, (None, None))[1]
        if star is None:
            return [], {}, f"tie pad {tie_pad} has no copper on {ly}"
        main = {k: r for k, (n, r) in boxes.items()
                if n == net and tuple(k.split(".", 1)) not in isolate}
        foreign = {k: r for k, (n, r) in boxes.items() if n != net}
        per_layer.append((ly, star, main, foreign))
    obstacles = [r for _ly, star, main, foreign in per_layer
                 for r in [star, *main.values(), *foreign.values()]]
    first_why = None
    candidates = [*(first or []), *tie_path_candidates(
        *frame, obstacles, track_width_mm / 2.0 + clearance_mm)]
    for path in candidates:
        if lands is not None and not lands(path):
            continue
        out: dict[str, list[tuple[float, float]]] = {}
        for ly, star, main, foreign in per_layer:
            carved, why = carve_tie_channel(
                main_outline, path, track_width_mm=track_width_mm,
                clearance_mm=clearance_mm, star_rect=star, pad_rects=main,
                foreign_rects=foreign)
            if carved is None:
                first_why = first_why or f"{why} ({ly})"
                break
            out[ly] = carved
        else:
            return path, out, None
    return [], {}, first_why or "no tie path"


def _split_tie_at_pad(
    circuit: CircuitSpec, net: str, tie_pad: str, tie_xy: tuple[float, float],
    isolate: set[tuple[str, str]], main_outline: list[tuple[float, float]],
    iso_rect: tuple[float, float, float, float], layers: list[str],
    bounds: tuple[float, float, float, float], *,
    track_width_mm: float, clearance_mm: float,
) -> tuple[list[tuple[float, float]], dict[str, list[tuple[float, float]]], str | None]:
    """#444: the ``shape="split"`` tie from a ``tie_pad`` inside the main region,
    with the main region's pour kept off it (the #391 channel), so the regions
    meet at the tie pad and not where the track leaves the main copper.

    Tries the straight run from the pad to the isolated region first, when it is
    axis-aligned, then the two L-shaped runs, then a run just outside each long
    edge of the main region (inside ``bounds``), then the necktie's edge-strip
    paths; a path must end inside the isolated region. Same return as
    :func:`_necktie_power_halves`."""
    main_rect = _rect_of(main_outline)
    tie_b = _rect_point_toward(iso_rect, tie_xy, 0.05)
    first = [[tie_xy, tie_b]] if (abs(tie_xy[0] - tie_b[0]) < 1e-6
                                  or abs(tie_xy[1] - tie_b[1]) < 1e-6) else [
        [tie_xy, (tie_b[0], tie_xy[1]), tie_b], [tie_xy, (tie_xy[0], tie_b[1]), tie_b]]
    cut = "x" if (iso_rect[0] >= main_rect[2] or iso_rect[2] <= main_rect[0]) else "y"
    gap = (max(iso_rect[0] - main_rect[2], main_rect[0] - iso_rect[2]) if cut == "x"
           else max(iso_rect[1] - main_rect[3], main_rect[1] - iso_rect[3]))
    k = 1 if cut == "x" else 0              # the axis the outside run is offset on
    off = track_width_mm / 2.0 + clearance_mm + 0.05
    for r in (main_rect[k + 2] + off, main_rect[k] - off):
        if not (bounds[k] + off < r < bounds[k + 2] - off):
            continue
        corner, end = list(tie_xy), list(tie_b)
        corner[k] = end[k] = r
        first.append([tie_xy, (corner[0], corner[1]), (end[0], end[1])])

    def lands(path) -> bool:
        x, y = path[-1]
        return iso_rect[0] < x < iso_rect[2] and iso_rect[1] < y < iso_rect[3]

    return _necktie_power_halves(
        circuit, net, tie_pad, isolate, main_outline,
        (tie_xy, cut, main_rect, iso_rect, gap), layers,
        track_width_mm=track_width_mm, clearance_mm=clearance_mm,
        first=first, lands=lands)


def _emit_pour_specs(
    name_to_id: dict[str, int],
    edge_rect: tuple[float, float, float, float],
    pour_specs: list,
    *,
    layers: int,
    clearance_mm: float,
    pad_clearance_mm: float,
    circuit: Optional[CircuitSpec] = None,
) -> tuple[list[str], list[dict]]:
    """Phase 17 D5/T1 — emit explicit per-net / per-layer pour zones.

    Each spec is ``{net, layers:[…], style?, shape?, margin_mm?}`` (or a
    ``PourSpec``-like object); ``style`` is ``"thermal"`` (default, thermal-relief
    connect) or ``"solid"``. ``shape`` selects the outline:

    * ``"plane"`` (default) — the board outline inset by ``clearance_mm`` (PGND on
      a whole inner layer; the datasheet plane stack — PGND on In2 + B.Cu, …).
    * ``"island"`` (Phase 17 T1) — a *local* island shaped to the net's own pads
      (the datasheet VOUT / SW power islands): the bbox of the net's placed pads
      grown by ``margin_mm`` and clipped to the board, so the pour hugs its cluster
      instead of swallowing the board. Needs ``circuit`` to find the pads;
      reported skipped if the net has no placed pads here.

    Returns ``(zones, skipped)``; ``skipped`` records specs dropped because the
    net is unknown, the layer isn't on this board's stack (so a 6-layer recipe
    degrades cleanly on a 4-layer board), or an island has no resolvable pads —
    each ``{net, layer, reason}``.
    """
    plane_pts = _inset_rect(edge_rect, clearance_mm)
    if plane_pts is None:
        return [], []
    bounds = (plane_pts[0][0], plane_pts[0][1], plane_pts[2][0], plane_pts[2][1])
    valid = set(_copper_layer_names(layers))
    zones: list[str] = []
    skipped: list[dict] = []
    # EXP-C: each island zone gets a DISTINCT fill priority (1, 2, …; spec
    # order, deterministic) so abutting different-net islands fill with proper
    # copper clearance instead of a same-priority clearance DRC error. Planes
    # stay at the default priority 0 (and fill last, under everything).
    next_island_priority = 1
    for spec in pour_specs:
        net = spec.get("net") if isinstance(spec, dict) else getattr(spec, "net", None)
        spec_layers = (spec.get("layers") if isinstance(spec, dict)
                       else getattr(spec, "layers", [])) or []
        style = (spec.get("style") if isinstance(spec, dict)
                 else getattr(spec, "style", None)) or "thermal"
        shape = (spec.get("shape") if isinstance(spec, dict)
                 else getattr(spec, "shape", None)) or "plane"
        margin = (spec.get("margin_mm") if isinstance(spec, dict)
                  else getattr(spec, "margin_mm", None))
        nid = name_to_id.get(net)
        if not nid:
            skipped.append({"net": net, "layer": None, "reason": "unknown-net"})
            continue
        if shape == "split":
            # Phase 17 T5a — two same-net regions joined at a single-point tie.
            if circuit is None:
                skipped.append({"net": net, "layer": None,
                                "reason": "split-needs-circuit"})
                continue
            isolate_pads = (spec.get("isolate_pads") if isinstance(spec, dict)
                            else getattr(spec, "isolate_pads", [])) or []
            isolate = set()
            for s in isolate_pads:
                if "." in s:
                    ref, pad = s.split(".", 1)
                    isolate.add((ref, pad))
            iso_pts, main_pts = _split_net_pad_positions(circuit, net, isolate)
            m = _DEFAULT_ISLAND_MARGIN_MM if margin is None else margin
            iso_outline = _island_outline(iso_pts, m, bounds)
            main_outline = _island_outline(main_pts, m, bounds)
            if iso_outline is None or main_outline is None:
                skipped.append({"net": net, "layer": None,
                                "reason": "split-region-no-pads"})
                continue
            iso_rect, main_rect = _rect_of(iso_outline), _rect_of(main_outline)
            if _rects_overlap(main_rect, iso_rect):
                skipped.append({"net": net, "layer": None,
                                "reason": "split-regions-overlap"})
                continue
            mc = ((main_rect[0] + main_rect[2]) / 2.0,
                  (main_rect[1] + main_rect[3]) / 2.0)
            ic = ((iso_rect[0] + iso_rect[2]) / 2.0,
                  (iso_rect[1] + iso_rect[3]) / 2.0)
            # tie_a anchors in the main region: at the declared star pad if given
            # (clamped inside the main island so it stitches), else its edge → iso.
            tie_pad = (spec.get("tie_pad") if isinstance(spec, dict)
                       else getattr(spec, "tie_pad", None))
            tie_pad_xy = _one_pad_world(circuit, tie_pad) if tie_pad else None
            tie_w = (spec.get("tie_width_mm") if isinstance(spec, dict)
                     else getattr(spec, "tie_width_mm", None)) or _DEFAULT_TIE_WIDTH_MM
            path, carved = [], {}
            if tie_pad_xy is not None and (main_rect[0] < tie_pad_xy[0] < main_rect[2]
                                           and main_rect[1] < tie_pad_xy[1] < main_rect[3]):
                # #444: a track from the pad over the main copper would join the
                # regions at the main edge; cut the main pour off it instead.
                path, carved, why = _split_tie_at_pad(
                    circuit, net, tie_pad, tie_pad_xy, isolate, main_outline, iso_rect,
                    [ly for ly in spec_layers if ly in valid], bounds,
                    track_width_mm=tie_w, clearance_mm=pad_clearance_mm)
                if why is not None:
                    # Kept as before (moving the tie to the edge measured worse).
                    skipped.append({"net": net, "layer": None,
                                    "reason": "split-tie-not-isolated", "detail": why,
                                    "fallback": "tie over the main region, not isolated"})
                    path = [tie_pad_xy, _rect_point_toward(iso_rect, tie_pad_xy, 0.05)]
            if not path:
                tie_a = (_rect_point_toward(main_rect, tie_pad_xy, 0.05)
                         if tie_pad_xy is not None
                         else _rect_point_toward(main_rect, ic, 0.05))  # main → iso
                path = [tie_a, _rect_point_toward(iso_rect, tie_a, 0.05)]
            for ly in spec_layers:
                if ly not in valid:
                    skipped.append({"net": net, "layer": ly,
                                    "reason": "layer-not-on-board"})
                    continue
                thermal = (style != "solid")
                zones.append(_emit_zone(nid, net, ly, carved.get(ly, main_outline),
                                        pad_clearance_mm=pad_clearance_mm,
                                        thermal=thermal))
                zones.append(_emit_zone(nid, net, ly, iso_outline,
                                        pad_clearance_mm=pad_clearance_mm,
                                        thermal=thermal))
                zones.extend(_emit_tie_segment(nid, ly, a, b, tie_w)
                             for a, b in pairwise(path)
                             if abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[1]) > 1e-6)
            continue
        if shape == "slot":
            # Phase 17 T5a — single-IC split: ONE plane over all the net's pads with
            # a slot between the isolate cluster and the rest, leaving a tie neck.
            if circuit is None:
                skipped.append({"net": net, "layer": None,
                                "reason": "slot-needs-circuit"})
                continue
            isolate_pads = (spec.get("isolate_pads") if isinstance(spec, dict)
                            else getattr(spec, "isolate_pads", [])) or []
            isolate = set()
            for s in isolate_pads:
                if "." in s:
                    ref, pad = s.split(".", 1)
                    isolate.add((ref, pad))
            iso_pts, main_pts = _split_net_pad_positions(circuit, net, isolate)
            if not iso_pts or not main_pts:
                skipped.append({"net": net, "layer": None,
                                "reason": "slot-region-no-pads"})
                continue
            m = _DEFAULT_ISLAND_MARGIN_MM if margin is None else margin
            outline = _island_outline(iso_pts + main_pts, m, bounds)
            if outline is None:
                skipped.append({"net": net, "layer": None, "reason": "slot-no-pads"})
                continue
            iso_c = (sum(p[0] for p in iso_pts) / len(iso_pts),
                     sum(p[1] for p in iso_pts) / len(iso_pts))
            main_c = (sum(p[0] for p in main_pts) / len(main_pts),
                      sum(p[1] for p in main_pts) / len(main_pts))
            tie_pad = (spec.get("tie_pad") if isinstance(spec, dict)
                       else getattr(spec, "tie_pad", None))
            tie_pad_xy = _one_pad_world(circuit, tie_pad) if tie_pad else None
            tie_w = (spec.get("tie_width_mm") if isinstance(spec, dict)
                     else getattr(spec, "tie_width_mm", None)) or _DEFAULT_TIE_WIDTH_MM
            thermal = (style != "solid")
            if tie_pad_xy is not None:
                # Necktie-anchored slot: fully sever the plane into a power half and
                # an analog half; join them with ONE tie track anchored at the star
                # pad. The analog half is then a current-free dead branch off the
                # grounded tie (≈0 coupling) — far stronger than the notched neck,
                # but it needs a declared tie pad. The severance is pad-aware
                # (_slot_outlines): a straight cut through an empty pad corridor
                # when one exists, else an edge-anchored bay around the isolate
                # group (side_hint placement can interleave the groups on both
                # axes — the 5bb56e0 / test_tps61235_split case).
                slot_w = _DEFAULT_SLOT_WIDTH_MM
                main_outline, iso_outline, cut = _slot_outlines(
                    _rect_of(outline), iso_c, main_c, slot_w, iso_pts, main_pts)
                main_rect, iso_rect = _rect_of(main_outline), _rect_of(iso_outline)
                tie_a = (min(max(tie_pad_xy[0], main_rect[0] + 0.05), main_rect[2] - 0.05),
                         min(max(tie_pad_xy[1], main_rect[1] + 0.05), main_rect[3] - 0.05))
                # The single IC sits on the slot line, so a straight tie would graze
                # its other pads. Route the tie from the star pad to a CLEAR plane
                # edge (inside the pour margin, past every pad) and across the gap;
                # #391: the power half's pour is kept off the tie, or the halves
                # meet where the tie leaves it, not at the star pad.
                path, carved, why = _necktie_power_halves(
                    circuit, net, tie_pad, isolate, main_outline,
                    (tie_a, cut, main_rect, iso_rect, slot_w),
                    [ly for ly in spec_layers if ly in valid],
                    track_width_mm=tie_w, clearance_mm=pad_clearance_mm)
                if why is None:
                    for ly in spec_layers:
                        if ly not in valid:
                            skipped.append({"net": net, "layer": ly,
                                            "reason": "layer-not-on-board"})
                            continue
                        zones.append(_emit_zone(nid, net, ly, carved[ly],
                                                pad_clearance_mm=pad_clearance_mm,
                                                thermal=thermal))
                        zones.append(_emit_zone(nid, net, ly, iso_outline,
                                                pad_clearance_mm=pad_clearance_mm,
                                                thermal=thermal))
                        for a, b in pairwise(path):
                            if abs(a[0] - b[0]) > 1e-6 or abs(a[1] - b[1]) > 1e-6:
                                zones.append(_emit_tie_segment(nid, ly, a, b, tie_w))
                    continue
                skipped.append({"net": net, "layer": None, "reason": "slot-tie-not-isolated",
                                "detail": why, "fallback": "notched slot, no tie"})
            # No tie pad → a single notched plane (milder, neck at the far edge).
            neck = (spec.get("tie_width_mm") if isinstance(spec, dict)
                    else getattr(spec, "tie_width_mm", None)) or _DEFAULT_NECK_MM
            notch = _slot_notch_outline(
                _rect_of(outline), iso_c, main_c, _DEFAULT_SLOT_WIDTH_MM, neck)
            for ly in spec_layers:
                if ly not in valid:
                    skipped.append({"net": net, "layer": ly,
                                    "reason": "layer-not-on-board"})
                    continue
                zones.append(_emit_zone(nid, net, ly, notch,
                                        pad_clearance_mm=pad_clearance_mm,
                                        thermal=thermal))
            continue
        if shape == "island" and circuit is None:
            skipped.append({"net": net, "layer": None,
                            "reason": "island-needs-circuit"})
            continue
        for ly in spec_layers:
            if ly not in valid:
                skipped.append({"net": net, "layer": ly, "reason": "layer-not-on-board"})
                continue
            if shape == "island":
                # EXP-B: one compact zone PER PAD CLUSTER (single-linkage)
                # instead of one whole-net bbox — the datasheet's per-cluster
                # power islands. Pad collection is per-LAYER: an F.Cu/B.Cu
                # island only follows pads on its own side (a backside boot
                # cap no longer drags the front SW island across the board).
                outlines = _island_outlines(
                    _net_pad_world_positions(circuit, net, layer=ly),
                    _DEFAULT_ISLAND_MARGIN_MM if margin is None else margin,
                    bounds)
                if not outlines:
                    skipped.append({"net": net, "layer": ly,
                                    "reason": "island-no-pads"})
                    continue
            else:
                outlines = [plane_pts]
            for outline in outlines:
                prio = 0
                if shape == "island":
                    prio = next_island_priority
                    next_island_priority += 1
                zones.append(_emit_zone(nid, net, ly, outline,
                                        pad_clearance_mm=pad_clearance_mm,
                                        thermal=(style != "solid"),
                                        priority=prio))
    return zones, skipped


