"""Locking tests for cluster-dim-aware paper-size selection."""
from __future__ import annotations

from kicad_mcp.authoring.pcb_writer import PartSpec
from kicad_mcp.authoring.sch.placement.sheet import (
    A2_LANDSCAPE_USABLE, A3_LANDSCAPE_USABLE, A4_LANDSCAPE_USABLE,
    paper_for_circuit, sheet_geometry_for,
)


def _parts(n: int, subsystem: str = "X") -> list[PartSpec]:
    return [
        PartSpec(ref=f"R{i}", value="", footprint="0603", subsystem=subsystem)
        for i in range(n)
    ]


def _parts_split(n: int, n_subsystems: int) -> list[PartSpec]:
    """N parts split evenly across n_subsystems clusters."""
    out = []
    for i in range(n):
        sub = f"cluster_{i % n_subsystems}"
        out.append(PartSpec(ref=f"R{i}", value="", footprint="0603", subsystem=sub))
    return out


def test_small_circuit_default_a4():
    parts = _parts(10)
    he = {p.ref: (1.0, 1.0) for p in parts}
    name, geom = paper_for_circuit(parts, he)
    assert name == "A4"
    assert geom == A4_LANDSCAPE_USABLE


def test_part_count_escalation_to_a3():
    """50 parts split across 10 small subsystems → no single cluster
    overflows, base part-count picks A3."""
    parts = _parts_split(50, 10)
    he = {p.ref: (1.0, 1.0) for p in parts}
    name, _ = paper_for_circuit(parts, he)
    assert name == "A3"


def test_part_count_escalation_to_a2():
    parts = _parts_split(150, 20)
    he = {p.ref: (1.0, 1.0) for p in parts}
    name, _ = paper_for_circuit(parts, he)
    assert name == "A2"


def test_many_parts_in_one_subsystem_escalates_via_stack_bound():
    """50 parts ALL in the same subsystem → stack-height bound
    (500mm) forces A2 even with tiny half-extents."""
    parts = _parts(50, subsystem="single_big")
    he = {p.ref: (1.0, 1.0) for p in parts}
    name, _ = paper_for_circuit(parts, he)
    assert name == "A2", (
        f"50 stacked parts should force A2 via stack-height bound, got {name}"
    )


def test_tall_cluster_escalates_paper_above_part_count():
    """19 parts (would be A4 by part count) but each has 100mm
    half-extent, producing a predicted cluster ~261mm tall — must
    escalate past A4 (usable cluster height ~120mm) and past A3
    (usable cluster height ~207mm) to A2."""
    parts = _parts(19, subsystem="big")
    he = {p.ref: (10.0, 50.0) for p in parts}  # 100mm tall per part
    name, _ = paper_for_circuit(parts, he)
    assert name == "A2", f"expected escalation to A2, got {name}"


def test_medium_cluster_escalates_only_to_a3():
    """Cluster predicted ~150mm tall — too tall for A4 (120mm
    usable cluster height) but fits A3 (207mm)."""
    parts = _parts(10, subsystem="medium")
    # 10 × (4×4) × 1.8 = 288 mm², sqrt = 17 mm   <-- too small, A4 fits
    # 10 × (10×20) × 1.8 = 3600 mm², sqrt = 60 mm  <-- A4 fits
    # need cluster predicted ~150mm: 150² = 22500. / 10 / 1.8 = 1250.
    # half-extent 25×25 → body 50×50 = 2500 → 10 × 2500 × 1.8 / 10 = 4500 area, sqrt = 67 mm
    # need bigger: half-extent 50×50 → body 100×100 → area 10000.
    # 10×10000×1.8 = 180000, sqrt = 424. Too much.
    # Try 5 parts at 50×50: 5×10000×1.8 = 90000, sqrt = 300. Still too much.
    # Tune to land ~150: target area 12500. With 5 parts -> per-part 1389.
    # half-extent 18 -> body 36×36 = 1296. 5×1296×1.8 = 11664. sqrt = 108. A4 still fits.
    # 5 parts at half-extent 25 (body 50×50): 5×2500×1.8 = 22500, sqrt = 150. perfect.
    parts = _parts(5, subsystem="medium")
    he = {p.ref: (25.0, 25.0) for p in parts}
    name, _ = paper_for_circuit(parts, he)
    assert name == "A3", f"expected A3, got {name}"


def test_sheet_geometry_for_legacy_path_unchanged():
    """Old (n_parts only) signature still works with part-count logic."""
    assert sheet_geometry_for(10) == A4_LANDSCAPE_USABLE
    assert sheet_geometry_for(50) == A3_LANDSCAPE_USABLE
    assert sheet_geometry_for(150) == A2_LANDSCAPE_USABLE


def test_sheet_geometry_for_with_cluster_escalates():
    """New cluster-aware signature escalates."""
    parts = _parts(19, subsystem="big")
    he = {p.ref: (10.0, 50.0) for p in parts}
    geom = sheet_geometry_for(19, parts=parts, half_extents=he)
    assert geom == A2_LANDSCAPE_USABLE
