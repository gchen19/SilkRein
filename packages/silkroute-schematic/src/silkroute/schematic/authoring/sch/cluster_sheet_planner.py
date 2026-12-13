"""Real-estate-aware sheet planner.

The existing ``partition_subsystems_to_sheets`` (sch/partition.py) splits
sheets by **part count** alone — anything past 25 parts overflows into a
shared sheet, anything past 20 in a single subsystem becomes its own
sheet. That heuristic ignores how much area each cluster actually
occupies; 25 small 0603 passives fit easily, 25 wide-pin ICs absolutely
don't.

With Seam C's ``Cluster.dims`` we can do better. This planner runs
**after** the part-count partition (so we inherit decent sheet names)
and re-checks each sheet's real-estate budget against its paper-size
capacity. If a sheet overflows, the planner greedily splits its
clusters across N sub-sheets, preserving cross-cluster wire locality
where possible (the cluster pair with the most shared nets stays
together when only one of them has to move).

**Always-on.** Per the user direction at session 2026-05-19 PM
([[project_2node_router_and_label_escape_20260519]] "Next session's
intention"), the real-estate check runs unconditionally in
``build_project`` — not gated by ``use_cluster_architecture``. Even if
the cluster-first placer is off, the splitter prevents single-sheet
overflow that today goes undetected and produces dense overlapping
wires.

**Cluster auto-split is at the cluster level.** A cluster is the atomic
unit; we never split a single cluster's parts across sheets (that
would re-introduce cross-cluster wires inside what was supposed to be
one bundle). The planner moves whole clusters between sheets.

**Cross-sheet labels emerge automatically.** Once auto-split rewrites
``PartSpec.sheet``, the existing ``hierarchy._cross_sheet_nets`` +
``cluster_topology.classify_nets`` cascade promotes nets that span
sheets to ``global`` strategy — no extra plumbing needed here.

**Why the decision is still sized on the legacy ``Cluster.pack`` probe
(SR-2407).** ``_probe_real_dims`` packs each cluster with the legacy
``Cluster.pack`` / ``place_in_slot_grid`` path and shelf-packs those dims
against ``_paper_budget`` (A4 up to 25 parts, 30 mm margins,
``DENSITY_FACTOR``). sch_gd, the engine that draws the page today, never
sees those dims: it lays the sheet out itself and picks its paper AFTER
the layout (``serialize_frame._paper_for_content`` under ``paper="auto"``
escalates A4 → A3 → … until the content fits — rp2040_min's 14-part
``mcu_p1`` came out A3), so an "overflow" here is never a fit failure
for sch_gd. It is a density proxy. Sizing the decision on sch_gd's own
packing would mean laying every authored sheet out with sch_gd BEFORE
deciding the partition, and that layout IS the build's cost: the lever
selector sweeps every sheet at or under its 30-part gate, 94 min for
rp2040_min split into 9 pages against 15.3 h unsplit (SR-2389). A pre-pass
cheap enough to run blind would be another proxy, uncalibrated. The
legacy probe stays because its one measured effect is the wanted one:
blind Opus, both orders, preferred the planner's pages to sch_gd's single
unsplit 10–11-part page 2–0–2 (``RESULTS_MULTISHEET_2389.md``, set B).
SR-2407 changed the planner's report, not its ruler, its reach or its
bins: the result's ``auto_split["pages"]`` names every page with its
part count and the authored sheet it came from, so a 1-part page is
visible without a render. Two other changes were built and measured and
did NOT ship. (1) Keeping an authored multi-sheet partition whole by
default: the planner's pages beat it 2–0 (above) and the unsplit build
ran 15.3 h; ``auto_split=False`` already keeps it whole. (2) A
three-part page floor that folded a remainder cluster into its
best-bonded neighbour (rp2040_min flash_debug 5/4/1 -> 5/5, usb_power
6/3/2 -> 6/5): blind Opus, both orders, 4 identical controls clean,
preferred the unfloored pages on BOTH merged sheets (0 wins / 2 ties /
2 losses; the two untouched sheets tied) — sch_gd crowds the fuller
page ("LED_STAT sits on top of the SWCLK label, and the J2 pin-2 ground
wire runs through LED_STAT"; "+3V3 symbol overlapping the VBUS label"),
while J2 alone is "apart and cleanly wired". A small page is not a
defect that sch_gd's layout of the merged page is better at.

SR-2460: on a spec that AUTHORS two or more sheets this planner now only
proposes the pages. ``authoring/authored_split_gate`` lays each authored
sheet it would split out whole with sch_gd and applies the pages only when
that drawing's labels collide (the cost argument above is stale: the
unsplit rp2040_min build is 30 min on today's selector, not 15 h).
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Optional

from silkroute.core.authoring.pcb.spec_model import CircuitSpec, PartSpec

from .placement.sheet import (
    A2_LANDSCAPE_USABLE,
    A3_LANDSCAPE_USABLE,
    A4_LANDSCAPE_USABLE,
)
from .placement.two_phase import (
    _build_subsys_to_refs as _build_subsys_to_refs_two_phase,
)
from .placement.two_phase import (
    pack_subsystems,
)
from .power_symbols import power_symbol_for

# Real-estate budget = paper usable area × density factor × edge-margin
# discount. Matches the placer's own density assumptions so a sheet the
# planner thinks "fits" doesn't blow up at place time. SHEET_EDGE_MARGIN
# matches cluster_placer.SHEET_EDGE_MARGIN_MM (kept inline here to avoid
# a circular import — both modules predict the same value).
DENSITY_FACTOR = 0.92
SHEET_EDGE_MARGIN_MM = 30.0

# Per-cluster inflation: the converged cluster bbox is bigger than
# Σ(part body areas) because FR adds inter-part separation, plus
# perimeter label-stub room. 1.8× empirically matches what
# cluster_placer's converged bboxes report on solar_charger sheets.
CLUSTER_INFLATION = 1.8

# Per-sheet inflation: clusters on a sheet need inter-cluster gaps
# (CLUSTER_GAP_MM = 18) AND shelf-pack wastes ~30-40% of the bounding
# rectangle. Empirically tuned at 1.3 to preserve the cluster_arch
# pipeline's behavior on the solar_charger sheets (~45K mm² cluster
# area on A3 paper stays as one sheet — cluster_arch + label-by-
# construction handles that density on its own). Splitting triggers
# only when raw cluster area genuinely exceeds practical paper
# capacity — empirically that's >100 parts at solar_charger density
# or a single sheet with 10+ dense clusters. Splitting marginal
# sheets makes cluster_arch worse (it adds cross-sheet global_labels
# on nets that cluster-local routing already converted to plain
# labels), so the conservative threshold matters.
SHEET_INFLATION = 1.3

# Don't allow more than this many auto-generated sheets. Beyond ~3,
# users should reconsider the spec rather than have the planner fan out
# indefinitely.
MAX_AUTO_SHEETS = 4


def _probe_real_dims(
    cluster_members: dict[str, set[str]],
    sheet_parts: list[PartSpec],
    nets: list,
    catalog,
    half_extents: dict[str, tuple[float, float]],
    sheet_size: tuple[float, float],
) -> dict[str, tuple[float, float]]:
    """Run Cluster.pack per cluster to learn each one's actual
    converged ``(w, h)``. Same probe the cluster_first placer uses
    at place time, so the planner sees ground-truth dims rather than
    an area-square approximation.

    Cost: one FR convergence per cluster. On solar_charger 8 clusters
    × ~50 ms each = ~400 ms total at build_project startup.
    """
    from .cluster import Cluster
    from .placement.two_phase import (
        Slot,
        place_in_slot_grid,
    )
    parts_by_ref = {p.ref: p for p in sheet_parts}
    subsys_to_refs = {c: list(refs) for c, refs in cluster_members.items()}
    # Use BSP-derived slot dims for the probe slot - aspect-aware so
    # FR converges to a layout matching what the placer will produce.
    # The BSP slot's ORIGIN is discarded; only dims matter for the probe.
    # The probe sheet must be the REAL paper size: cluster_placer's
    # place-time pack_subsystems carves slots from the actual sheet, and
    # an oversized probe sheet (the original 1000×1000) hands a lone
    # 2-part cluster a 1000 mm slot whose grid seed spreads the parts
    # hundreds of mm apart — FR then converges to a degenerately tall
    # cluster that can never pass the fit test (every tiny sheet
    # "overflowed" into a single renamed _p1 bin).
    bsp_slots, _ = pack_subsystems(
        subsys_to_refs, half_extents,
        (0.0, 0.0), sheet_size,
    )
    out: dict[str, tuple[float, float]] = {}
    for cname, refs_list in subsys_to_refs.items():
        if not refs_list:
            continue
        probe_size = bsp_slots[cname].size if cname in bsp_slots else (50.0, 50.0)
        slot = Slot(name=cname, origin=(0.0, 0.0), size=probe_size, refs=refs_list)
        pp = place_in_slot_grid({cname: slot}, half_extents, {})
        try:
            c = Cluster.pack(
                name=cname, slot=slot, positions=pp,
                parts_by_ref=parts_by_ref, nets=nets, catalog=catalog,
                edges=[], half_extents=half_extents,
                pinned_positions={}, high_crit_refs=set(),
            )
            out[cname] = c.dims
        except Exception:
            # Cluster.pack failed - fall back to sqrt-area for this one.
            area = sum(
                (2.0 * half_extents.get(r, (5.0, 5.0))[0])
                * (2.0 * half_extents.get(r, (5.0, 5.0))[1])
                for r in refs_list
            ) * CLUSTER_INFLATION
            side = math.sqrt(max(area, 1.0))
            out[cname] = (side, side)
    return out


def _usable_area(sheet_size: tuple[float, float]) -> float:
    w, h = sheet_size
    w_useful = max(w - 2 * SHEET_EDGE_MARGIN_MM, 1.0)
    h_useful = max(h - 2 * SHEET_EDGE_MARGIN_MM, 1.0)
    return w_useful * h_useful * DENSITY_FACTOR


def _paper_budget(part_count: int) -> tuple[str, float, tuple[float, float]]:
    """Pick paper size for ``part_count`` and return ``(name, area, size)``.

    Mirrors :func:`placement.sheet.sheet_geometry_for` so the planner
    and placer agree on what paper this sheet will be emitted on.
    """
    if part_count <= 25:
        return "A4", _usable_area(A4_LANDSCAPE_USABLE[1]), A4_LANDSCAPE_USABLE[1]
    if part_count <= 100:
        return "A3", _usable_area(A3_LANDSCAPE_USABLE[1]), A3_LANDSCAPE_USABLE[1]
    return "A2", _usable_area(A2_LANDSCAPE_USABLE[1]), A2_LANDSCAPE_USABLE[1]


def _cluster_area_estimate(
    refs: list[str], half_extents: dict[str, tuple[float, float]],
) -> float:
    """Cluster's real-estate budget — sum of part body areas times the
    cluster inflation factor (covers FR slack + label-stub perimeter).

    The estimate is intentionally generous; we'd rather over-predict
    overflow (and split a marginal sheet) than under-predict and ship
    a sheet that overruns its edge at place time.
    """
    total = 0.0
    for r in refs:
        hw, hh = half_extents.get(r, (5.0, 5.0))
        total += (2.0 * hw) * (2.0 * hh)
    return total * CLUSTER_INFLATION


def _cluster_pair_bond(
    nets: list, members_a: set[str], members_b: set[str],
) -> int:
    """Count *signal* nets that touch at least one ref in both clusters.

    Power-symbol nets are excluded — they connect every cluster on the
    sheet to every other cluster through the +3V3 / GND / VBUS rails,
    so counting them swamps the bond-weight signal and forces every
    cluster onto the same bin (the bug diagnosed when the bond-aware
    splitter refused to split solar_charger's charger_and_usb_pd).
    What we actually want is the count of point-to-point + small-bus
    signal nets that benefit from staying intra-sheet.
    """
    count = 0
    for net in nets:
        if power_symbol_for(net.name):
            continue
        refs_on_net = {r for r, _pad in net.nodes}
        if refs_on_net & members_a and refs_on_net & members_b:
            count += 1
    return count


def _split_clusters(
    cluster_areas: dict[str, float],
    cluster_members: dict[str, set[str]],
    nets: list,
    sheet_budget: float,
    n_bins: int,
) -> list[set[str]]:
    """Greedy 1D bin-packing keyed by bond-weight.

    Sorts clusters by area descending; opens ``n_bins`` empty bins; for
    each cluster picks the bin (from those with remaining capacity)
    whose existing members have the highest bond-weight with this
    cluster. Ties break by least-loaded bin. If no bin can fit a
    cluster, the smallest bin gets it and overflows (the planner
    reports overflow via ``MAX_AUTO_SHEETS``).
    """
    sorted_clusters = sorted(
        cluster_areas.items(), key=lambda kv: (-kv[1], kv[0]),
    )

    bins: list[set[str]] = [set() for _ in range(n_bins)]
    bin_loads = [0.0] * n_bins

    for cname, area in sorted_clusters:
        best_bin = None
        best_bond = -1
        for i in range(n_bins):
            if bin_loads[i] + area > sheet_budget and any(bin_loads):
                # Bin would overflow AND there's at least one other
                # populated bin — skip this bin.
                continue
            bond = sum(
                _cluster_pair_bond(
                    nets, cluster_members[cname], cluster_members[m],
                )
                for m in bins[i]
            )
            if bond > best_bond or (
                bond == best_bond
                and (best_bin is None or bin_loads[i] < bin_loads[best_bin])
            ):
                best_bond = bond
                best_bin = i
        if best_bin is None:
            # Every bin would overflow. Drop into least-loaded.
            best_bin = min(range(n_bins), key=lambda i: bin_loads[i])
        bins[best_bin].add(cname)
        bin_loads[best_bin] += area
    return [b for b in bins if b]


def plan_sheet_assignments(
    circuit: CircuitSpec,
    half_extents: dict[str, tuple[float, float]],
    *,
    catalog=None,
) -> tuple[CircuitSpec, dict[str, list[str]]]:
    """Real-estate-aware sheet planner.

    For every distinct sheet in ``circuit``, compute the total cluster
    real-estate budget against that sheet's paper capacity. If the
    sheet overflows, split its clusters across N sub-sheets named
    ``<orig>_p1``, ``<orig>_p2``, … (N = ⌈total_area / budget⌉,
    capped at :data:`MAX_AUTO_SHEETS`).

    Returns ``(new_circuit, split_report)`` where ``split_report`` maps
    each *original* sheet name to the list of *new* sheet names it
    became (or just ``[orig]`` if it didn't split). Caller can log /
    print this so the operator sees what got auto-split.

    ``half_extents`` is the per-ref keepout dict the placer already
    computes; passing it in avoids a second catalog walk here. If the
    spec has parts not in the dict they fall back to a small default
    extent.
    """
    parts_by_sheet: dict[Optional[str], list[PartSpec]] = {}
    for p in circuit.parts:
        parts_by_sheet.setdefault(p.sheet, []).append(p)

    new_assignments: dict[str, str] = {}  # ref -> new sheet name
    split_report: dict[str, list[str]] = {}

    for sheet_name, sheet_parts in parts_by_sheet.items():
        # Group sheet parts by cluster (subsystem). A part with no
        # subsystem goes into a synthetic ``_unassigned`` bucket so the
        # planner still sees it.
        cluster_members: dict[str, set[str]] = {}
        for p in sheet_parts:
            key = p.subsystem or "_unassigned"
            cluster_members.setdefault(key, set()).add(p.ref)

        # Cluster area estimates.
        cluster_areas = {
            cname: _cluster_area_estimate(list(refs), half_extents)
            for cname, refs in cluster_members.items()
        }

        # Decisive fit test: simulate shelf-pack on this sheet's
        # paper size and check whether every cluster lands inside the
        # usable area. Pure area math (Σ cluster_areas vs paper
        # budget) misses the case where one tall cluster forces a
        # shelf split that pushes subsequent clusters off-page even
        # though total area fits — observed on solar_charger's
        # charger_and_usb_pd where cluster_u3 (184 mm tall) leaves
        # only ~22 mm of vertical room below it but the next shelf
        # needs 76 mm. The previous area-based test silently approved
        # those layouts; this shelf-pack test catches them.
        _paper_name, _paper_budget_val, paper_size = _paper_budget(
            len(sheet_parts),
        )
        # Probe cluster dims: when catalog+nets are available, run
        # the actual Cluster.pack to get REAL converged dims (matches
        # what the cluster_first placer will produce at place time).
        # Without catalog, fall back to sqrt(body_area×CLUSTER_INFLATION)
        # which is approximate but doesn't require library lookups.
        # The real-probe path is preferred because sqrt-area
        # systematically undercounts tall narrow clusters - solar_charger
        # cluster_u3 estimated at 119mm vs actual 184mm, causing the
        # earlier "p1 still fails" bug where shelf-pack approved a
        # layout that the placer then overflowed.
        probed_dims: dict[str, tuple[float, float]] = {}
        if catalog is not None:
            probed_dims = _probe_real_dims(
                cluster_members, sheet_parts, circuit.nets, catalog,
                half_extents, paper_size,
            )
        else:
            for cname, refs_set in cluster_members.items():
                area = cluster_areas[cname]
                side = math.sqrt(max(area, 1.0))
                probed_dims[cname] = (side, side)
        # Run the actual shelf-pack used at place time.
        from .cluster_placer import pack_clusters_by_dims as _shelf_pack
        _origins, single_sheet_fits = _shelf_pack(
            [(name, dims) for name, dims in probed_dims.items()],
            sheet_origin=(0.0, 0.0),
            sheet_size=paper_size,
        )

        report_key = sheet_name if sheet_name is not None else "_flat"

        if single_sheet_fits:
            # Fits — pass through unchanged.
            split_report[report_key] = [report_key]
            for p in sheet_parts:
                new_assignments[p.ref] = sheet_name  # may be None
            continue

        # Overflow — split. n_bins escalates until each bin fits or
        # MAX_AUTO_SHEETS is reached.
        n_bins = 2
        bins: list[set[str]] = []
        while n_bins <= MAX_AUTO_SHEETS:
            bins = _split_clusters(
                cluster_areas, cluster_members, list(circuit.nets),
                sheet_budget=sum(cluster_areas.values()) / n_bins * 1.2,
                n_bins=n_bins,
            )
            # Re-check fit per bin.
            any_overflow = False
            for bin_set in bins:
                bin_dims = [(c, probed_dims[c]) for c in bin_set if c in probed_dims]
                _o, fit = _shelf_pack(
                    bin_dims, sheet_origin=(0.0, 0.0), sheet_size=paper_size,
                )
                if not fit:
                    any_overflow = True
                    break
            if not any_overflow:
                break
            n_bins += 1
        # If we exit with overflow still, use the last attempt at
        # MAX_AUTO_SHEETS — the placer will emit overflowing parts
        # and the audit will report.

        # A 1-bin "split" means the splitter couldn't separate anything
        # (single cluster, or bond-weight kept everything together).
        # Clusters are atomic, so renaming the sheet to <orig>_p1 buys
        # nothing — keep the original name and let the placer emit +
        # the audit report the overflow, same as the MAX_AUTO_SHEETS
        # exhaustion path.
        if len(bins) <= 1:
            split_report[report_key] = [report_key]
            for p in sheet_parts:
                new_assignments[p.ref] = sheet_name
            continue

        # Generate sub-sheet names. If the original sheet was None
        # (flat spec), use "sheet_p1" / "sheet_p2" / …
        base = sheet_name or "sheet"
        new_names = [f"{base}_p{i+1}" for i in range(len(bins))]
        split_report[report_key] = new_names

        for new_name, bin_clusters in zip(new_names, bins):
            for cname in bin_clusters:
                for ref in cluster_members[cname]:
                    new_assignments[ref] = new_name

    # Rewrite circuit with new sheet assignments.
    new_parts = []
    changed = False
    for p in circuit.parts:
        target_sheet = new_assignments.get(p.ref, p.sheet)
        if target_sheet != p.sheet:
            changed = True
        new_parts.append(replace(p, sheet=target_sheet))

    if not changed:
        return circuit, split_report

    return CircuitSpec(
        parts=new_parts, nets=list(circuit.nets),
        metadata=circuit.metadata,
        annotations=list(circuit.annotations),
        junctions=list(circuit.junctions),
    ), split_report
