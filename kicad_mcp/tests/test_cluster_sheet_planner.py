"""Locking tests for the real-estate-aware sheet planner."""
from __future__ import annotations

from kicad_mcp.authoring.pcb_writer import CircuitSpec, NetSpec, PartSpec
from kicad_mcp.authoring.sch.cluster_sheet_planner import (
    _cluster_area_estimate,
    _cluster_pair_bond,
    _paper_budget,
    _split_clusters,
    plan_sheet_assignments,
)


def _make_part(ref, subsystem, sheet=None):
    return PartSpec(
        ref=ref, value="x", footprint="0603",
        subsystem=subsystem, sheet=sheet,
    )


def test_small_circuit_fits_single_sheet_no_split():
    """A 6-part 2-cluster spec on a flat (None-sheet) circuit must NOT
    be split — there's plenty of A4 room."""
    parts = [
        _make_part("U1", "A"), _make_part("R1", "A"), _make_part("C1", "A"),
        _make_part("U2", "B"), _make_part("R2", "B"), _make_part("C2", "B"),
    ]
    circuit = CircuitSpec(parts=parts, nets=[])
    # Tiny half-extents → tiny cluster area → fits A4 trivially.
    half_extents = {p.ref: (1.0, 1.0) for p in parts}
    new_circuit, report = plan_sheet_assignments(circuit, half_extents)
    # No-split: every part keeps its original sheet (None here).
    for p in new_circuit.parts:
        assert p.sheet is None
    assert report["_flat"] == ["_flat"]


def test_overflowing_sheet_splits_into_multiple_sub_sheets():
    """Big half-extents → cluster area exceeds even A2 → planner
    must produce >1 sub-sheet."""
    # 10 huge clusters that each consume ~50000 mm² with inflation.
    # 10 × 50000 = 500K mm² >> A2 budget (~153K).
    parts = []
    for ci in range(10):
        parts.append(_make_part(f"U{ci}", f"cluster_{ci}"))
    circuit = CircuitSpec(parts=parts, nets=[])
    half_extents = {p.ref: (80.0, 80.0) for p in parts}  # 25600 mm² each
    new_circuit, report = plan_sheet_assignments(circuit, half_extents)
    sheets = {p.sheet for p in new_circuit.parts}
    assert len(sheets) >= 2, f"expected split, got {sheets!r}"
    # Every new sheet name should derive from the planner's auto-split
    # convention (suffix _p<n>).
    for s in sheets:
        assert s.startswith("sheet_p"), f"unexpected sheet name {s!r}"


def test_bond_weight_keeps_connected_clusters_together():
    """When forced to split, clusters that share many nets should
    end up on the same sub-sheet."""
    parts = [
        _make_part("U1", "A"), _make_part("U2", "B"),
        _make_part("U3", "C"), _make_part("U4", "D"),
    ]
    # A and B share 5 nets; A and C share 0; B and D share 0;
    # C and D share 5 nets.
    nets = []
    for i in range(5):
        nets.append(NetSpec(name=f"AB{i}", nodes=[("U1", "1"), ("U2", "1")]))
    for i in range(5):
        nets.append(NetSpec(name=f"CD{i}", nodes=[("U3", "1"), ("U4", "1")]))
    circuit = CircuitSpec(parts=parts, nets=nets)
    # Each cluster big enough that two-per-sheet is the natural fit.
    half_extents = {p.ref: (60.0, 60.0) for p in parts}

    # Force overflow + a 2-bin split via direct call.
    cluster_members = {c: {f"U{i+1}"} for i, c in enumerate(["A", "B", "C", "D"])}
    cluster_areas = {
        c: _cluster_area_estimate(list(refs), half_extents)
        for c, refs in cluster_members.items()
    }
    bins = _split_clusters(
        cluster_areas, cluster_members, nets,
        sheet_budget=cluster_areas["A"] * 2.0,
        n_bins=2,
    )
    # Find which bin A landed in. B (its strongly-bonded peer) must be
    # in the same bin. Likewise for C and D.
    bin_of = {c: i for i, b in enumerate(bins) for c in b}
    assert bin_of["A"] == bin_of["B"], (
        f"A and B (bond=5) ended up apart: {bins}"
    )
    assert bin_of["C"] == bin_of["D"], (
        f"C and D (bond=5) ended up apart: {bins}"
    )
    assert bin_of["A"] != bin_of["C"], (
        f"A and C (bond=0) ended up together: {bins}"
    )


def test_pair_bond_counts_shared_nets():
    nets = [
        NetSpec(name="N1", nodes=[("U1", "1"), ("U2", "1")]),
        NetSpec(name="N2", nodes=[("U1", "2"), ("U3", "1")]),
        NetSpec(name="N3", nodes=[("U2", "2"), ("U3", "2")]),
    ]
    assert _cluster_pair_bond(nets, {"U1"}, {"U2"}) == 1
    assert _cluster_pair_bond(nets, {"U1"}, {"U3"}) == 1
    assert _cluster_pair_bond(nets, {"U2"}, {"U3"}) == 1
    assert _cluster_pair_bond(nets, {"U1", "U2"}, {"U3"}) == 2


def test_paper_budget_thresholds():
    """Planner's paper-size thresholds must match
    placement.sheet.sheet_geometry_for so the chosen budget matches
    the paper the placer will emit on."""
    assert _paper_budget(10)[0] == "A4"
    assert _paper_budget(25)[0] == "A4"
    assert _paper_budget(26)[0] == "A3"
    assert _paper_budget(100)[0] == "A3"
    assert _paper_budget(101)[0] == "A2"


def test_existing_sheet_assignment_honored_when_fits():
    """A spec with explicit sheet names + small parts must not be
    rewritten by the planner."""
    parts = [
        _make_part("U1", "A", sheet="sheet_x"),
        _make_part("U2", "B", sheet="sheet_y"),
    ]
    circuit = CircuitSpec(parts=parts, nets=[])
    half_extents = {p.ref: (1.0, 1.0) for p in parts}
    new_circuit, report = plan_sheet_assignments(circuit, half_extents)
    sheets = {p.sheet for p in new_circuit.parts}
    assert sheets == {"sheet_x", "sheet_y"}, sheets
    assert report["sheet_x"] == ["sheet_x"]
    assert report["sheet_y"] == ["sheet_y"]
