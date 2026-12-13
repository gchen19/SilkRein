"""Divergence guard for the force-directed placement solver (issue SR-195).

The explicit-Euler spring integration in ``solve_layout`` is unbounded at large
N / large body half-extents: on the held-out corpus the 160-part kit board drove
coordinates to NaN (crashing ``_snap_grid``'s ``round(NaN)``) and the 120-pin
``interf_u`` synthesized symbol drove them past ~1e154 (``math.hypot`` /
squared-distance ``OverflowError`` in the scorer). ``solve_layout`` must now be
TOTAL — it never returns a non-finite or absurdly-large coordinate; when the
solve diverges it falls back to the structured seed placement.
"""
from __future__ import annotations

import math
import random

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import (
    _DIVERGE_MM,
    PlaceNode,
    _all_finite_bounded,
    solve_layout,
)


def _finite(res: dict) -> bool:
    return all(math.isfinite(x) and math.isfinite(y) for x, y in res.values())


def test_all_finite_bounded_predicate():
    ok = {"a": [0.0, 0.0], "b": [100.0, -50.0]}
    assert _all_finite_bounded(ok, list(ok))
    for bad in ([float("nan"), 0.0], [float("inf"), 0.0],
                [0.0, -float("inf")], [_DIVERGE_MM * 2, 0.0]):
        d = {"a": [0.0, 0.0], "b": bad}
        assert not _all_finite_bounded(d, list(d))


def test_convergent_case_is_finite_and_unchanged_by_guard():
    """A normal small placement stays finite and modest — the guard is inert."""
    rng = random.Random(1)
    nodes = {f"U{i}": PlaceNode(pos=(rng.uniform(-40, 40), rng.uniform(-40, 40)))
             for i in range(6)}
    refs = list(nodes)
    edges = [(refs[i], refs[i + 1], 1.0) for i in range(len(refs) - 1)]
    res = solve_layout(nodes, edges, [])
    assert _finite(res)
    assert max(max(abs(x), abs(y)) for x, y in res.values()) < _DIVERGE_MM


def test_divergent_solve_falls_back_to_seed():
    """An overshooting integration (huge k_spring) would run to inf/NaN without
    the guard. The guard must catch it, keep the result finite and bounded, and
    record the fallback in the diagnostics stream."""
    rng = random.Random(2)
    seed = {f"U{i}": (rng.uniform(-40, 40), rng.uniform(-40, 40))
            for i in range(6)}
    nodes = {r: PlaceNode(pos=p) for r, p in seed.items()}
    refs = list(nodes)
    edges = [(refs[i], refs[j], 1.0)
             for i in range(len(refs)) for j in range(i + 1, len(refs))]
    diag = Diagnostics()
    res = solve_layout(nodes, edges, [], k_spring=50.0, diag=diag)

    assert _finite(res)
    assert _all_finite_bounded({r: list(xy) for r, xy in res.items()}, refs)
    # Fell back to the seed neighbourhood (springs abandoned), not flung to 1e5.
    assert max(max(abs(x), abs(y)) for x, y in res.values()) < 1000.0
    recs = [r for r in diag.records
            if getattr(r, "rule", "") == "solve_layout_stability"]
    assert recs, "divergence fallback should be recorded in diagnostics"


def test_solve_layout_is_total_under_extreme_inputs():
    """Belt-and-suspenders: no combination of scale + huge half-extents yields a
    non-finite coordinate out of solve_layout."""
    rng = random.Random(3)
    nodes = {}
    for i in range(30):
        half = (200.0, 200.0) if i % 7 == 0 else (3.0, 3.0)
        nodes[f"U{i}"] = PlaceNode(pos=(rng.uniform(-60, 60), rng.uniform(-60, 60)),
                                   half=half)
    refs = list(nodes)
    edges = [(refs[i], refs[j], 2.0)
             for i in range(len(refs)) for j in range(i + 1, len(refs))]
    res = solve_layout(nodes, edges, [], k_spring=25.0)
    assert _finite(res)
