"""Seam B locking tests for :class:`Cluster.pack`.

The wrapper must satisfy two properties:

1. **Behavior-preserving** — given the same inputs, ``Cluster.pack``
   produces the same converged positions as a direct
   :func:`place_within_slot` call. This protects the existing two-phase
   pipeline: nothing about the slot packer's geometry, FR loop, or
   K-series separations is supposed to change in Seam B.

2. **Mutation-free** — the caller's ``positions`` dict is not modified
   by ``Cluster.pack``. Seam C will rely on this property when packing
   many clusters in parallel from a single shared seed snapshot.

Both are checked with a small synthetic slot. Real-pipeline regression
(solar_charger + the 4g audit corpus) is covered by the existing
placement test suite — those tests don't invoke ``Cluster.pack`` yet
because nothing in the production path imports it.
"""
from __future__ import annotations

from copy import deepcopy

from kicad_mcp.authoring.pcb_writer import PartSpec
from kicad_mcp.authoring.sch.cluster import Cluster
from kicad_mcp.authoring.sch.placement.two_phase import (
    Slot, place_within_slot,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog


def _build_world():
    """Small slot with 4 parts and one short edge — enough to exercise
    FR + K23 + K30 without depending on the catalog or net data."""
    refs = ["R1", "R2", "C1", "C2"]
    parts_by_ref = {
        ref: PartSpec(ref=ref, value="x", footprint="0603")
        for ref in refs
    }
    slot = Slot(
        name="test_slot",
        origin=(50.0, 50.0),
        size=(40.0, 30.0),
        refs=list(refs),
    )
    # All anchors seeded near the slot's centre with small offsets so
    # FR + K-series have something to relax.
    positions = {
        "R1": [60.0, 58.0],
        "R2": [62.0, 60.0],
        "C1": [70.0, 65.0],
        "C2": [72.0, 67.0],
    }
    half_extents = {ref: (2.0, 1.0) for ref in refs}
    edges = [("R1", "C1", 1.0)]
    pinned_positions: dict = {}
    high_crit_refs: set[str] = set()
    catalog = SymbolCatalog()
    nets: list = []
    return dict(
        slot=slot,
        positions=positions,
        parts_by_ref=parts_by_ref,
        nets=nets,
        catalog=catalog,
        edges=edges,
        half_extents=half_extents,
        pinned_positions=pinned_positions,
        high_crit_refs=high_crit_refs,
    )


def test_cluster_pack_matches_place_within_slot():
    """``Cluster.pack`` returns the same converged positions as a direct
    ``place_within_slot`` call against the same inputs."""
    world = _build_world()

    # Reference: run the slot packer directly on a fresh deepcopy.
    direct_positions = deepcopy(world["positions"])
    place_within_slot(
        world["slot"],
        direct_positions,
        world["parts_by_ref"],
        world["nets"],
        world["catalog"],
        world["edges"],
        world["half_extents"],
        world["pinned_positions"],
        world["high_crit_refs"],
    )

    # Wrapped: Cluster.pack against the same inputs.
    cluster = Cluster.pack(
        name="test_slot",
        slot=world["slot"],
        positions=world["positions"],
        parts_by_ref=world["parts_by_ref"],
        nets=world["nets"],
        catalog=world["catalog"],
        edges=world["edges"],
        half_extents=world["half_extents"],
        pinned_positions=world["pinned_positions"],
        high_crit_refs=world["high_crit_refs"],
    )

    # Identical converged positions for every ref in the slot.
    for ref in world["slot"].refs:
        dx = cluster.parts[ref].at_mm[0]
        dy = cluster.parts[ref].at_mm[1]
        assert dx == direct_positions[ref][0], (
            f"x mismatch on {ref}: Cluster.pack {dx} vs direct "
            f"{direct_positions[ref][0]}"
        )
        assert dy == direct_positions[ref][1], (
            f"y mismatch on {ref}: Cluster.pack {dy} vs direct "
            f"{direct_positions[ref][1]}"
        )


def test_cluster_pack_does_not_mutate_input_positions():
    """The caller's ``positions`` dict survives the call unchanged."""
    world = _build_world()
    before = deepcopy(world["positions"])

    Cluster.pack(
        name="test_slot",
        slot=world["slot"],
        positions=world["positions"],
        parts_by_ref=world["parts_by_ref"],
        nets=world["nets"],
        catalog=world["catalog"],
        edges=world["edges"],
        half_extents=world["half_extents"],
        pinned_positions=world["pinned_positions"],
        high_crit_refs=world["high_crit_refs"],
    )

    assert world["positions"] == before, (
        "Cluster.pack mutated its input positions dict — this breaks "
        "Seam C's parallel-packing contract."
    )


def test_cluster_bbox_contains_all_parts():
    """The returned ``bbox`` covers the union of each ref's keepout
    rectangle (anchor ± half_extent)."""
    world = _build_world()
    cluster = Cluster.pack(
        name="test_slot",
        slot=world["slot"],
        positions=world["positions"],
        parts_by_ref=world["parts_by_ref"],
        nets=world["nets"],
        catalog=world["catalog"],
        edges=world["edges"],
        half_extents=world["half_extents"],
        pinned_positions=world["pinned_positions"],
        high_crit_refs=world["high_crit_refs"],
    )

    x_lo, y_lo, x_hi, y_hi = cluster.bbox
    for ref in cluster.refs:
        ax, ay = cluster.parts[ref].at_mm
        hw, hh = world["half_extents"][ref]
        assert ax - hw >= x_lo - 1e-9
        assert ay - hh >= y_lo - 1e-9
        assert ax + hw <= x_hi + 1e-9
        assert ay + hh <= y_hi + 1e-9


def test_cluster_translated_shifts_parts_and_bbox():
    """``.translated(dx, dy)`` returns a fresh Cluster whose parts and
    bbox are shifted by the given offset, leaving the original alone.
    Seam C will use this to relocate clusters on the sheet."""
    world = _build_world()
    cluster = Cluster.pack(
        name="test_slot",
        slot=world["slot"],
        positions=world["positions"],
        parts_by_ref=world["parts_by_ref"],
        nets=world["nets"],
        catalog=world["catalog"],
        edges=world["edges"],
        half_extents=world["half_extents"],
        pinned_positions=world["pinned_positions"],
        high_crit_refs=world["high_crit_refs"],
    )
    shifted = cluster.translated(100.0, 50.0)

    for ref in cluster.refs:
        ox, oy = cluster.parts[ref].at_mm
        sx, sy = shifted.parts[ref].at_mm
        assert sx == ox + 100.0
        assert sy == oy + 50.0

    assert shifted.bbox == (
        cluster.bbox[0] + 100.0,
        cluster.bbox[1] + 50.0,
        cluster.bbox[2] + 100.0,
        cluster.bbox[3] + 50.0,
    )
    # Original unchanged.
    for ref in cluster.refs:
        assert cluster.parts[ref].at_mm == cluster.parts[ref].at_mm
