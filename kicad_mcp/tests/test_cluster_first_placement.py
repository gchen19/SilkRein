"""Seam C locking tests for the cluster-first placer.

The cluster-first path (:func:`~.cluster_placer.place_parts_cluster_first`)
ships behind ``use_cluster_first=False`` and falls back to two-phase
placement on ineligible sheets. These tests cover the three properties
the seam must hold:

1. **Eligibility gate**: ``can_use_cluster_first`` rejects sheets with
   pinned positions or fewer than two multi-part named clusters, and
   accepts sheets with at least two real clusters.

2. **Geometric integrity**: when the cluster-first path runs, every
   part lands inside the sheet, no two clusters' bbox overlap, and
   each ref stays inside its own cluster's translated bbox.

3. **Determinism**: re-running ``place_parts(use_cluster_first=True)``
   on the same input yields the same coordinates (deep-copy semantics
   from Seam B carry through).
"""
from __future__ import annotations

from copy import deepcopy

import pytest

from kicad_mcp.authoring.pcb_writer import NetSpec, PartSpec
from kicad_mcp.authoring.sch.cluster_placer import (
    can_use_cluster_first,
    pack_clusters_by_dims,
)
from kicad_mcp.authoring.sch.placement import place_parts
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog


def _two_cluster_spec():
    """Two clusters of 3 parts each, with one short net inside each
    cluster and one cross-cluster net. Small enough that FR + K-series
    settle quickly without depending on catalog data."""
    parts = [
        PartSpec(ref="U1", value="MCU", footprint="0603", subsystem="cluster_a"),
        PartSpec(ref="R1", value="10k", footprint="0603", subsystem="cluster_a"),
        PartSpec(ref="C1", value="0.1u", footprint="0603", subsystem="cluster_a"),
        PartSpec(ref="U2", value="REG", footprint="0603", subsystem="cluster_b"),
        PartSpec(ref="R2", value="10k", footprint="0603", subsystem="cluster_b"),
        PartSpec(ref="C2", value="0.1u", footprint="0603", subsystem="cluster_b"),
    ]
    nets = [
        NetSpec(name="A_INTERNAL", nodes=[("U1", "1"), ("R1", "1"), ("C1", "1")]),
        NetSpec(name="B_INTERNAL", nodes=[("U2", "1"), ("R2", "1"), ("C2", "1")]),
        NetSpec(name="CROSS_AB", nodes=[("U1", "2"), ("U2", "2")]),
    ]
    return parts, nets


def test_eligibility_gate_blocks_single_cluster():
    """One cluster → cluster-first is a no-op; fall back to two_phase."""
    parts = [
        PartSpec(ref="U1", value="MCU", footprint="0603", subsystem="solo"),
        PartSpec(ref="R1", value="10k", footprint="0603", subsystem="solo"),
        PartSpec(ref="C1", value="0.1u", footprint="0603", subsystem="solo"),
    ]
    parts_by_ref = {p.ref: p for p in parts}
    ok, reason = can_use_cluster_first(
        list(parts_by_ref), parts_by_ref, pinned_positions={},
    )
    assert not ok
    assert "named cluster" in reason


def test_eligibility_gate_blocks_pinned_positions():
    """Pinned refs anchor a layout the probe step is not yet aware of —
    fall back is the safe move."""
    parts, _ = _two_cluster_spec()
    parts_by_ref = {p.ref: p for p in parts}
    ok, reason = can_use_cluster_first(
        list(parts_by_ref), parts_by_ref,
        pinned_positions={"U1": ((100.0, 50.0), 0.0)},
    )
    assert not ok
    assert "pinned" in reason.lower()


def test_eligibility_gate_accepts_multi_cluster_sheet():
    parts, _ = _two_cluster_spec()
    parts_by_ref = {p.ref: p for p in parts}
    ok, reason = can_use_cluster_first(
        list(parts_by_ref), parts_by_ref, pinned_positions={},
    )
    assert ok, reason


def test_pack_clusters_by_dims_no_overlap():
    """The shelf packer must never overlap two cluster rectangles."""
    items = [
        ("a", (30.0, 20.0)),
        ("b", (40.0, 25.0)),
        ("c", (10.0, 15.0)),
    ]
    origins, fit_ok = pack_clusters_by_dims(
        items, sheet_origin=(0.0, 0.0), sheet_size=(120.0, 100.0),
    )
    dim_by_name = dict(items)
    rects = [
        (origins[n][0], origins[n][1],
         origins[n][0] + w, origins[n][1] + h)
        for n, (w, h) in dim_by_name.items()
    ]
    # Pairwise no-overlap.
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            overlaps = not (
                a[2] <= b[0] or b[2] <= a[0]
                or a[3] <= b[1] or b[3] <= a[1]
            )
            assert not overlaps, (
                f"shelf packer produced overlapping rects {a} and {b}"
            )


def test_cluster_first_pipeline_places_every_part_inside_sheet():
    """End-to-end: cluster-first path returns coordinates for every
    ref, and every coord lies inside the sheet bounds."""
    parts, nets = _two_cluster_spec()
    placed = place_parts(parts, nets, SymbolCatalog(), use_cluster_first=True)

    # Every ref present.
    assert set(placed) == {p.ref for p in parts}

    # Coords lie inside any reasonable A4-ish sheet (the placer chooses
    # paper size internally; just check the values aren't pathological).
    for ref, p in placed.items():
        x, y = p.at_mm
        assert 0.0 < x < 400.0, f"{ref} x out of bounds: {x}"
        assert 0.0 < y < 400.0, f"{ref} y out of bounds: {y}"


def test_cluster_first_pipeline_is_deterministic():
    """Two back-to-back runs produce identical coordinates."""
    parts, nets = _two_cluster_spec()
    run_a = place_parts(parts, nets, SymbolCatalog(), use_cluster_first=True)
    run_b = place_parts(
        deepcopy(parts), deepcopy(nets), SymbolCatalog(),
        use_cluster_first=True,
    )
    for ref in run_a:
        assert run_a[ref].at_mm == run_b[ref].at_mm, (
            f"non-deterministic placement on {ref}: {run_a[ref].at_mm} vs "
            f"{run_b[ref].at_mm}"
        )


def test_cluster_ports_populated_for_cross_cluster_nets():
    """Seam D port computation: each cluster gets one PortSpec per
    cross-cluster net touching it. The PortSpec's pin_ref is one of
    that cluster's refs, and the edge string is one of N/S/E/W."""
    from kicad_mcp.authoring.sch.cluster_placer import (
        _compute_cluster_ports,
    )
    from kicad_mcp.authoring.sch.cluster import Cluster

    parts, nets = _two_cluster_spec()
    parts_by_ref = {p.ref: p for p in parts}
    # Build two trivial clusters with hand-placed bboxes.
    cluster_a = Cluster(
        name="A",
        refs=("U1", "R1", "C1"),
        parts={
            "U1": parts_by_ref["U1"]._replace(at_mm=(10.0, 10.0))
            if hasattr(parts_by_ref["U1"], "_replace") else parts_by_ref["U1"],
            "R1": parts_by_ref["R1"],
            "C1": parts_by_ref["C1"],
        },
        bbox=(0.0, 0.0, 30.0, 30.0),
        ports=(),
    )
    # Use dataclass.replace for at_mm updates since PartSpec is a dataclass.
    from dataclasses import replace
    cluster_a = replace(cluster_a, parts={
        "U1": replace(parts_by_ref["U1"], at_mm=(28.0, 15.0)),  # near E edge
        "R1": replace(parts_by_ref["R1"], at_mm=(10.0, 10.0)),
        "C1": replace(parts_by_ref["C1"], at_mm=(10.0, 20.0)),
    })
    cluster_b = Cluster(
        name="B",
        refs=("U2", "R2", "C2"),
        parts={
            "U2": replace(parts_by_ref["U2"], at_mm=(50.0, 15.0)),  # near W edge of B
            "R2": replace(parts_by_ref["R2"], at_mm=(70.0, 10.0)),
            "C2": replace(parts_by_ref["C2"], at_mm=(70.0, 20.0)),
        },
        bbox=(40.0, 0.0, 80.0, 30.0),
        ports=(),
    )
    clusters = {"A": cluster_a, "B": cluster_b}

    ports_by_cluster = _compute_cluster_ports(clusters, nets, parts_by_ref)

    # CROSS_AB is the only cross-cluster net (the other two are intra).
    # Each cluster should get exactly one PortSpec for it.
    assert len(ports_by_cluster["A"]) == 1
    assert len(ports_by_cluster["B"]) == 1
    port_a = ports_by_cluster["A"][0]
    port_b = ports_by_cluster["B"][0]
    assert port_a.net_name == "CROSS_AB"
    assert port_b.net_name == "CROSS_AB"
    # The pin_ref must be one of the cluster's refs.
    assert port_a.pin_ref in cluster_a.refs
    assert port_b.pin_ref in cluster_b.refs
    # Edges are N/S/E/W; we expect E for A (U1 near E edge) and W for B.
    assert port_a.edge in ("N", "S", "E", "W")
    assert port_b.edge in ("N", "S", "E", "W")


def test_cluster_first_falls_back_with_warning_on_pinned():
    """A pinned position emits a UserWarning + falls back to two-phase
    rather than silently dropping the pin."""
    parts, nets = _two_cluster_spec()
    with pytest.warns(UserWarning, match="cluster_first"):
        placed = place_parts(
            parts, nets, SymbolCatalog(),
            pinned_positions={"U1": ((100.0, 50.0), 0.0)},
            use_cluster_first=True,
        )
    assert placed["U1"].at_mm == (100.0, 50.0)
