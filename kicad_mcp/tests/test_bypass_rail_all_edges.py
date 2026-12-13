"""bypass_rail_all_edges lever — edge-agnostic gold-row cap placement.

The BypassCapRail motif lays a consumer IC's bypass-cap banks as gold-style cap
ROWS off a supply rail. V1 fired only on RIGHT-edge banks (bq25622). The
``bypass_rail_all_edges`` lever extends it to LEFT-edge banks (dual_ldo's
input-side VIN/VDD decaps), mirrored in x.

It is a LEVER ONLY — deliberately NOT in ``_AUTO_LEVER_CANDIDATES`` — because the
corpus's only left-edge case (dual_ldo) has its left side occupied by the SHARED
``VDD_3V3`` caps (C3/C4), which ``detect_bypass_banks`` structurally cannot own (a
net with two consumer pins is not a bank), so the row collides → LETHAL. A clean
default needs multi-consumer cap-cluster coordination. These tests pin (a) the
lever still fires + lays the left-edge row, and (b) it stays out of the auto
selector so it can't silently regress dual_ldo, and (c) the right-edge default
path is unperturbed.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import _AUTO_LEVER_CANDIDATES, _run_once

_BASE = Path(__file__).parent / "datasets" / "hand_authored_references"


def _spec(name: str) -> dict:
    p = _BASE / name / "spec.json"
    if not p.exists():
        pytest.skip("hand_authored_references corpus not available")
    return json.loads(p.read_text())


def test_all_edges_lever_lays_left_edge_cap_row():
    """With the lever on, dual_ldo's VIN bank caps (C1/C2) land in a row to the
    LEFT of their consumer U1 (the mirrored gold row)."""
    res = _run_once(_spec("dual_ldo_power_tree"), bypass_rail_all_edges=True)
    u1x = res.parts["U1"].at_mm[0]
    # Both VIN decaps sit left of U1 and share a row (same y, distinct x).
    c1, c2 = res.parts["C1"].at_mm, res.parts["C2"].at_mm
    assert c1[0] < u1x and c2[0] < u1x, f"C1/C2 not left of U1 ({c1}, {c2}, U1x={u1x})"
    assert abs(c1[1] - c2[1]) < 1e-6, f"C1/C2 not on the same row ({c1[1]} vs {c2[1]})"
    assert abs(c1[0] - c2[0]) > 1.0, "C1/C2 collapsed to the same column"


def test_all_edges_is_lever_only_not_auto_selected():
    """Guard: the lever must NOT be an auto-candidate (it regresses dual_ldo to a
    LETHAL via the shared-net C3/C4 collision — see module docstring)."""
    for combo in _AUTO_LEVER_CANDIDATES:
        assert "bypass_rail_all_edges" not in combo, (
            "bypass_rail_all_edges must stay lever-only until multi-consumer cap "
            "coordination lands — it regresses dual_ldo as an auto-candidate")


def test_right_edge_default_unperturbed_by_refactor():
    """The edge-generalization refactor must leave the RIGHT-edge default path
    byte-identical: bq25622 (right-edge bank) with the lever OFF equals the plain
    default emit."""
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    spec = _spec("bq25622_charger")
    a = _run_once(spec)
    b = _run_once(spec, bypass_rail_all_edges=False)
    ta = serialize(a.geometry, a.parts, a.catalog, driven_power_nets=a.driven_power_nets)
    tb = serialize(b.geometry, b.parts, b.catalog, driven_power_nets=b.driven_power_nets)
    assert ta == tb
