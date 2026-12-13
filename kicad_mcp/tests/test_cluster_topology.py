"""Seam D locking tests for the cluster-topology net classifier."""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb_writer import CircuitSpec, NetSpec, PartSpec
from kicad_mcp.authoring.sch.cluster_topology import (
    classify_nets, cross_cluster_nets, cross_sheet_clusters,
)


def _circuit_two_clusters():
    parts = [
        PartSpec(ref="U1", value="x", footprint="0603", subsystem="A"),
        PartSpec(ref="R1", value="x", footprint="0603", subsystem="A"),
        PartSpec(ref="U2", value="x", footprint="0603", subsystem="B"),
        PartSpec(ref="R2", value="x", footprint="0603", subsystem="B"),
    ]
    nets = [
        NetSpec(name="A_LOCAL", nodes=[("U1", "1"), ("R1", "1")]),
        NetSpec(name="B_LOCAL", nodes=[("U2", "1"), ("R2", "1")]),
        NetSpec(name="CROSS", nodes=[("U1", "2"), ("U2", "2")]),
        NetSpec(name="+3V3", nodes=[("U1", "3"), ("U2", "3")]),
    ]
    return CircuitSpec(parts=parts, nets=nets), {
        "U1": "A", "R1": "A", "U2": "B", "R2": "B",
    }


def test_cross_cluster_nets_finds_inter_cluster_signals():
    circuit, part_cluster = _circuit_two_clusters()
    x = cross_cluster_nets(circuit, part_cluster)
    assert "CROSS" in x
    assert "A_LOCAL" not in x
    assert "B_LOCAL" not in x


def test_cross_cluster_nets_excludes_power():
    """Power-symbol nets get power-symbol glyphs everywhere; they
    never produce a drawn cross-cluster wire and so don't enter the
    inter-cluster net set."""
    circuit, part_cluster = _circuit_two_clusters()
    x = cross_cluster_nets(circuit, part_cluster)
    assert "+3V3" not in x


def test_classify_nets_demotes_wire_to_label_for_cross_cluster():
    circuit, part_cluster = _circuit_two_clusters()
    base = {
        "A_LOCAL": "wire",
        "B_LOCAL": "wire",
        "CROSS": "wire",
        "+3V3": "power",
    }
    new, forced = classify_nets(circuit, part_cluster, base)
    assert new["CROSS"] == "label"
    assert "CROSS" in forced
    # Local nets keep their base strategy.
    assert new["A_LOCAL"] == "wire"
    assert new["B_LOCAL"] == "wire"
    # Power stays power.
    assert new["+3V3"] == "power"


def _pw(coords):
    """pin_world callback from a {(ref, pad): (x, y)} dict."""
    return lambda ref, pad: coords.get((ref, pad))


def test_classify_keeps_short_clean_crossing_as_wire():
    """Step 3 unification: a SHORT, CLEAN 2-pad cross-cluster wire is kept as a
    wire — the same acceptability the boundary scorer uses to NOT flag it.
    Previously the classifier force-labeled every cross-cluster net."""
    circuit, part_cluster = _circuit_two_clusters()
    base = {"A_LOCAL": "wire", "B_LOCAL": "wire", "CROSS": "wire", "+3V3": "power"}
    pw = _pw({("U1", "2"): (0.0, 0.0), ("U2", "2"): (10.0, 0.0)})  # span 10 mm
    new, forced = classify_nets(
        circuit, part_cluster, base, pin_world=pw, body_bboxes=[],
    )
    assert new["CROSS"] == "wire"
    assert "CROSS" not in forced


def test_classify_labels_long_crossing():
    circuit, part_cluster = _circuit_two_clusters()
    base = {"A_LOCAL": "wire", "B_LOCAL": "wire", "CROSS": "wire", "+3V3": "power"}
    pw = _pw({("U1", "2"): (0.0, 0.0), ("U2", "2"): (100.0, 0.0)})  # span 100 mm
    new, forced = classify_nets(
        circuit, part_cluster, base, pin_world=pw, body_bboxes=[],
    )
    assert new["CROSS"] == "label"
    assert "CROSS" in forced


def test_classify_labels_crossing_through_body():
    """Short span but the straight wire would pass through a body interior →
    not clean → label."""
    circuit, part_cluster = _circuit_two_clusters()
    base = {"A_LOCAL": "wire", "B_LOCAL": "wire", "CROSS": "wire", "+3V3": "power"}
    pw = _pw({("U1", "2"): (0.0, 0.0), ("U2", "2"): (10.0, 0.0)})  # span 10 mm
    body = (3.0, -5.0, 7.0, 5.0)  # straddles the y=0 segment
    new, forced = classify_nets(
        circuit, part_cluster, base, pin_world=pw, body_bboxes=[body],
    )
    assert new["CROSS"] == "label"
    assert "CROSS" in forced


def test_classify_without_geometry_still_demotes():
    """Backward-compat: no pin_world → strict 'all cross-cluster → label'."""
    circuit, part_cluster = _circuit_two_clusters()
    base = {"A_LOCAL": "wire", "B_LOCAL": "wire", "CROSS": "wire", "+3V3": "power"}
    new, forced = classify_nets(circuit, part_cluster, base)
    assert new["CROSS"] == "label" and "CROSS" in forced


def test_classify_nets_no_op_on_single_cluster():
    parts = [
        PartSpec(ref="U1", value="x", footprint="0603", subsystem="solo"),
        PartSpec(ref="R1", value="x", footprint="0603", subsystem="solo"),
    ]
    nets = [NetSpec(name="N", nodes=[("U1", "1"), ("R1", "1")])]
    circuit = CircuitSpec(parts=parts, nets=nets)
    part_cluster = {"U1": "solo", "R1": "solo"}
    base = {"N": "wire"}
    new, forced = classify_nets(circuit, part_cluster, base)
    assert new == base
    assert forced == set()


def test_classify_nets_preserves_caller_chosen_global():
    """A net the caller already classified as global must not be
    demoted to label by the topology pass."""
    circuit, part_cluster = _circuit_two_clusters()
    base = {"CROSS": "global", "A_LOCAL": "wire", "B_LOCAL": "wire",
            "+3V3": "power"}
    new, _ = classify_nets(circuit, part_cluster, base)
    assert new["CROSS"] == "global"


def test_cross_sheet_clusters_finds_multi_sheet_groups():
    cluster_sheets = {
        "cluster_x": {"sheet_a", "sheet_b"},
        "cluster_y": {"sheet_a"},
        "cluster_z": {"sheet_b", None},   # None is dropped
    }
    out = cross_sheet_clusters(cluster_sheets)
    assert out == {"cluster_x"}


def test_classify_nets_promotes_multi_sheet_cluster_to_global():
    """A cluster appearing on multiple sheets has cross-sheet reach
    by definition; intra-cluster nets get promoted to global."""
    circuit, part_cluster = _circuit_two_clusters()
    cluster_sheets = {"A": {"sheet_a", "sheet_b"}, "B": {"sheet_b"}}
    base = {"A_LOCAL": "wire", "B_LOCAL": "wire", "CROSS": "wire",
            "+3V3": "power"}
    new, _ = classify_nets(
        circuit, part_cluster, base, cluster_sheets=cluster_sheets,
    )
    # A_LOCAL fully inside multi-sheet cluster A → global.
    assert new["A_LOCAL"] == "global"
    # B_LOCAL fully inside single-sheet cluster B → unchanged.
    assert new["B_LOCAL"] == "wire"
    # CROSS spans clusters → demoted to label (not global, because the
    # cross-sheet promotion only fires for intra-cluster nets).
    assert new["CROSS"] == "label"
