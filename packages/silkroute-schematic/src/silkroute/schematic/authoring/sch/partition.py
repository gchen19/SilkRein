"""Phase 4c-3a — pack-threshold partitioner + sheet categorization.

Decides which subsystem becomes its own sheet vs. shared sheets, and
categorizes each sub-sheet by majority role for the root-sheet 2D
grammar in :mod:`hierarchy`.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Optional

from silkroute.core.authoring.pcb.spec_model import CircuitSpec, PartSpec

if TYPE_CHECKING:
    # SR-601: named in the return annotation of infer_and_partition below; the
    # runtime import would be circular (subsystem_inference imports partition).
    from ..subsystem_inference import InferenceResult


# Operational thresholds for the partitioner. A subsystem with more than
# ``LARGE_SUBSYSTEM_PARTS`` parts gets its own sheet; smaller subsystems
# co-habit shared sheets capped at ``MAX_PARTS_PER_SHARED_SHEET``. These
# numbers track the 4c-1c observation that legibility starts to break
# down past ~25 parts on a single page (A3 sized).
LARGE_SUBSYSTEM_PARTS = 20
MAX_PARTS_PER_SHARED_SHEET = 25


def partition_subsystems_to_sheets(
    circuit: CircuitSpec,
    *,
    force_own_sheet: Optional[set[str]] = None,
    large_subsystem_threshold: int = LARGE_SUBSYSTEM_PARTS,
    shared_sheet_capacity: int = MAX_PARTS_PER_SHARED_SHEET,
) -> CircuitSpec:
    """Phase 4c-3a partitioner: assign each part to a sheet from its subsystem.

    Walks ``circuit.parts``; for parts that already have ``sheet`` set the
    value is honored (author intent wins). For unassigned parts, groups
    them by ``subsystem`` (a multi-unit ref's units share one subsystem
    after ``multi_unit_sheets.unify_multi_unit_sheets``, so the ref moves
    as one atom, SR-2433), then:

    1. Each subsystem with >``large_subsystem_threshold`` parts (or named
       in ``force_own_sheet``) becomes its own sheet, named after the
       subsystem.
    2. Smaller subsystems greedy-pack into shared sheets, each capped at
       ``shared_sheet_capacity`` parts. Shared-sheet names concatenate
       member-subsystem names joined by ``_and_``, truncated to 40 chars.
    3. Subsystem ``None`` (un-tagged parts) — when no subsystem partitioning
       is possible — leaves ``sheet`` as ``None`` so the single-sheet
       emitter path picks the spec up unchanged.
    4. When the final tally has only one distinct sheet, the function
       returns the input unchanged so flat emission keeps working.

    Returns a new ``CircuitSpec`` with the same parts (mutated copies) and
    the same nets. Side-effect free on the input.
    """
    forced = force_own_sheet or set()

    # Group unassigned parts by subsystem.
    by_subsystem: dict[Optional[str], list[PartSpec]] = {}
    pre_assigned: list[PartSpec] = []
    for p in circuit.parts:
        if p.sheet is not None:
            pre_assigned.append(p)
        else:
            by_subsystem.setdefault(p.subsystem, []).append(p)

    # If nothing got grouped (every part was pre-assigned) just return.
    if not by_subsystem:
        return circuit

    # If the only group is None (no subsystems at all), partitioning has
    # nothing to do — let the flat path handle it.
    if list(by_subsystem.keys()) == [None]:
        return circuit

    # Decide per-subsystem sheet name. None-group is handled separately
    # (it stays as None — the flat path).
    assignments: dict[str, str] = {}  # subsystem name → sheet name

    # Pass 1: subsystems that are large enough or forced get own sheets.
    big_subsystems: list[str] = []
    small_subsystems: list[tuple[str, int]] = []  # (name, part_count)
    for name, parts in by_subsystem.items():
        if name is None:
            continue
        n = len(parts)
        if n > large_subsystem_threshold or name in forced:
            assignments[name] = name
            big_subsystems.append(name)
        else:
            small_subsystems.append((name, n))

    # Pass 2: greedy-pack small subsystems into shared sheets. Sort by
    # decreasing size so the bigger fragments anchor a sheet first.
    small_subsystems.sort(key=lambda x: (-x[1], x[0]))
    shared_buckets: list[list[str]] = []  # each bucket holds subsystem names
    for name, n in small_subsystems:
        # Find the first bucket with enough room.
        for bucket in shared_buckets:
            existing = sum(len(by_subsystem[s]) for s in bucket)
            if existing + n <= shared_sheet_capacity:
                bucket.append(name)
                break
        else:
            shared_buckets.append([name])

    for bucket in shared_buckets:
        if len(bucket) == 1:
            sheet_name = bucket[0]
        else:
            joined = "_and_".join(sorted(bucket))
            sheet_name = joined[:40]
        for member in bucket:
            assignments[member] = sheet_name

    # Build new parts list with sheet assignments applied.
    new_parts: list[PartSpec] = list(pre_assigned)
    for subsys, parts in by_subsystem.items():
        if subsys is None:
            new_parts.extend(parts)
            continue
        sheet_name = assignments[subsys]
        for p in parts:
            # SR-2433: ``replace`` keeps every field — the hand-written copy this
            # was dropped ``unit`` / ``extra_units`` (every unit of a multi-unit
            # ref came out as unit 1) along with the pcb pose, pin labels and
            # isolation fields.
            new_parts.append(replace(p, sheet=sheet_name, properties=dict(p.properties)))

    # If we only ended up with a single distinct sheet (or only None),
    # leave everything flat — multi-sheet emission needs ≥2 sheets.
    distinct = {p.sheet for p in new_parts}
    distinct.discard(None)
    if len(distinct) <= 1:
        return circuit

    return CircuitSpec(
        parts=new_parts, nets=list(circuit.nets),
        metadata=circuit.metadata,
        annotations=list(circuit.annotations),
        junctions=list(circuit.junctions),
    )


def infer_and_partition_subsystems_to_sheets(
    circuit: CircuitSpec,
    *,
    n_subsystems: Optional[int] = None,
    force_own_sheet: Optional[set[str]] = None,
    large_subsystem_threshold: int = LARGE_SUBSYSTEM_PARTS,
    shared_sheet_capacity: int = MAX_PARTS_PER_SHARED_SHEET,
) -> tuple[CircuitSpec, "InferenceResult"]:
    """Phase 4c-text-3 R26: opt-in inference path that runs subsystem
    inference *before* the existing partitioner.

    For specs where the agent didn't populate ``PartSpec.subsystem``
    on every part, this is the closed-loop way to get a multi-sheet
    layout: net-graph Louvain identifies the natural communities,
    assigns each part to one, then the existing
    :func:`partition_subsystems_to_sheets` consumes the enriched spec
    and decides sheet packing.

    Returns ``(enriched_circuit, inference_result)``. The caller sees
    the inference's per-ref confidence + the list of low-confidence
    refs the agent should explicitly annotate.

    Default behavior is unchanged for callers using the existing
    :func:`partition_subsystems_to_sheets` — this is a sibling
    function, not a flag, so existing tests stay byte-identical.

    Closes K20 as a side-effect: with inference, every part has a
    subsystem so ``categorize_sheet`` doesn't collapse to "default".

    Args:
        circuit: spec where ``PartSpec.subsystem`` may be missing on
            some or all parts.
        n_subsystems: target K. ``None`` = let Louvain pick its
            natural K (no greedy merge).
        force_own_sheet, large_subsystem_threshold, shared_sheet_capacity:
            forwarded to :func:`partition_subsystems_to_sheets`.
    """
    from ..role_inference import infer_roles_from_topology
    from ..subsystem_inference import (
        InferenceResult,
        infer_subsystems_from_nets,
    )
    inference = infer_subsystems_from_nets(circuit, n_clusters=n_subsystems)
    role_result = infer_roles_from_topology(circuit)

    # Build a new spec with inferred subsystems + roles folded onto
    # un-tagged parts. Pre-assigned values are preserved (author
    # intent wins). Role inference closes the visual half of K20:
    # without role tags, the placer's K-series passes can't engage,
    # so an inferred 57-part subsystem renders as a tight cramp.
    enriched_parts: list[PartSpec] = []
    for p in circuit.parts:
        new_subsystem = p.subsystem or inference.subsystems.get(p.ref)
        new_role = p.role or role_result.roles.get(p.ref)
        enriched_parts.append(PartSpec(
            ref=p.ref, value=p.value, footprint=p.footprint,
            at_mm=p.at_mm, rotation_deg=p.rotation_deg,
            layer=p.layer, symbol=p.symbol,
            sheet=p.sheet, subsystem=new_subsystem,
            properties=dict(p.properties),
            role=new_role, dnp=p.dnp, purpose=p.purpose,
            placement_hint=p.placement_hint,
            criticality=p.criticality,
            decouples=p.decouples,
            spice=p.spice,
        ))
    enriched = CircuitSpec(
        parts=enriched_parts, nets=list(circuit.nets),
        metadata=circuit.metadata,
        annotations=list(circuit.annotations),
        junctions=list(circuit.junctions),
    )

    partitioned = partition_subsystems_to_sheets(
        enriched,
        force_own_sheet=force_own_sheet,
        large_subsystem_threshold=large_subsystem_threshold,
        shared_sheet_capacity=shared_sheet_capacity,
    )
    return partitioned, inference


def categorize_sheet(part_roles: list[Optional[str]]) -> str:
    """Pick the dominant category for a sub-sheet from its parts' roles.

    Returns one of the keys in ``root_layout.CATEGORY_ORDER`` (the root
    page's category tiebreak after spec order, SR-2435). Heuristic:

    The categorizer treats power_mgmt/power_in/mcu/connector ICs as
    "driver" roles — they're the reason a page exists. Decoupling caps
    and pull-up resistors are supporting cast and shouldn't dominate the
    classification, even though there are usually more of them. Driver
    counts are checked in priority order:

    1. ``mcu`` wins outright if any part is an MCU.
    2. ≥3 ``power_mgmt``/``power_in`` parts → "power" sheet.
    3. ≥3 ``connector`` parts → "connector" sheet (external interface
       hub).
    4. Otherwise fall back to majority among the broader role buckets,
       counting peripherals (sensor/indicator/filter/protection/decoupling/
       passive/digital/analog) and test pads.
    5. ``"default"`` when no roles are populated.
    """
    if any(r == "mcu" for r in part_roles):
        return "mcu"
    driver_counts = {"power": 0, "connector": 0}
    for r in part_roles:
        if r in ("power_mgmt", "power_in"):
            driver_counts["power"] += 1
        elif r == "connector":
            driver_counts["connector"] += 1
    if driver_counts["power"] >= 3:
        return "power"
    if driver_counts["connector"] >= 3:
        return "connector"
    # Fall back to broad-bucket majority.
    counts = {"power": driver_counts["power"], "connector": driver_counts["connector"],
              "peripheral": 0, "test_debug": 0}
    for r in part_roles:
        if r in ("sensor", "indicator", "filter", "protection",
                 "decoupling", "passive", "digital", "analog"):
            counts["peripheral"] += 1
        elif r == "test_pad":
            counts["test_debug"] += 1
    best = max(counts.items(), key=lambda kv: kv[1])
    if best[1] == 0:
        return "default"
    return best[0]
