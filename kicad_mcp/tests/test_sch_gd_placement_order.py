"""SR-832 — Layer-1 geometry's order-independence gate (the registry has one).

``registry.py`` carries an explicit order-independence contract, gated by
``test_registry_order_independent`` + its negative control. The GLUE entry
point is likewise gated (``test_sch_gd_input_order``: ``canonicalize_spec_
order`` at ``_run_once`` maps any spec list order to one canonical spec).
**The solver underneath has no such gate, and it fails the property**: SR-832
measured 720 permutations of one IC + 4 decaps + 1 R through ``solve_layout``
producing 541 distinct layouts, worst positional delta 26.9 mm.

Production is deterministic only because the canonicalizer pins the order the
solver happens to receive — the function's own contract is unasserted, and any
caller or refactor that changes iteration order changes layouts corpus-wide.
That hazard is the SR-827 (declaration-order spring chains), SR-828 (in-place
Gauss-Seidel sweep), SR-829 (discontinuous least-penetration branch) lane; this
gate lands RED with those issues as its exit condition. It was declared in
``.github/ci_deselect.py`` until SR-2161 moved it to a strict ``xfail`` (see the
node-order test): the unscoped nightly runs the ledger's rows anyway, so a
deselect there kept the nightly red, while a strict xfail still runs every
night and reds the day SR-828 makes it pass.

Structure mirrors the registry harness: a positive property test (expected to
go green as SR-827–SR-829 land) and a negative control proving the comparator has
teeth.
"""
from __future__ import annotations

import itertools
import math
import random

import pytest

from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import (
    PlaceNode,
    solve_layout,
)

# The SR-832 evidence shape: one IC, four decaps, one resistor. Seeds CLUSTER
# on the IC (as a real constructive seed does — decaps abut their consumer),
# so the springs pull inward and ``_project_nonoverlap``'s pairwise sweep —
# the SR-828 order-dependent machinery — actually engages; a spread-out seed
# that never makes body contact would assert nothing. Positions are
# asymmetric so ties are real solver behaviour, not synthetic degeneracy.
_TOY = {
    "U1": PlaceNode(pos=(100.0, 100.0), half=(12.0, 9.0)),
    "C1": PlaceNode(pos=(93.0, 96.0), half=(2.5, 3.5)),
    "C2": PlaceNode(pos=(106.0, 95.0), half=(2.5, 3.5)),
    "C3": PlaceNode(pos=(94.0, 105.0), half=(2.5, 3.5)),
    "C4": PlaceNode(pos=(107.0, 106.0), half=(2.5, 3.5)),
    "R1": PlaceNode(pos=(100.0, 92.0), half=(1.5, 4.0)),
}
_EDGES = [
    ("U1", "C1", 1.0), ("U1", "C2", 1.0), ("U1", "C3", 1.0),
    ("U1", "C4", 1.0), ("U1", "R1", 0.6), ("C1", "R1", 0.3),
]


def _solve(node_order, edge_order=None, solver=solve_layout):
    nodes = {r: PlaceNode(pos=_TOY[r].pos, half=_TOY[r].half)
             for r in node_order}
    edges = list(edge_order if edge_order is not None else _EDGES)
    out = solver(nodes, edges, [], iters=120, settle_iters=40)
    return {r: (round(x, 6), round(y, 6)) for r, (x, y) in out.items()}


def _distinct_layouts(results):
    """(distinct_count, worst_pairwise_delta_mm) over a list of layouts."""
    canon = {tuple(sorted(r.items())) for r in results}
    worst = 0.0
    base = results[0]
    for r in results[1:]:
        for ref, (x, y) in r.items():
            bx, by = base[ref]
            worst = max(worst, math.hypot(x - bx, y - by))
    return len(canon), worst


# SR-2161: moved here from `.github/ci_deselect.py`, where its full SR-828
# measurement note still lives. `strict` is the ratchet: when SR-828 makes the
# census pass, XPASS fails and forces this marker off. `raises=AssertionError`
# keeps a crash a red rather than a quiet xfail.
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "SR-828: _project_nonoverlap's Gauss-Seidel sweep iterates dict insertion "
    "order (50 distinct layouts / 34.8 mm on main). The sorted-order fix "
    "clears this census but re-bases the corpus floor (new LETHAL on "
    "tps65263), so it needs a paired floor re-baseline lane"))
def test_solve_layout_node_order_independent():
    """THE SR-832 property: the layout is a function of the node/edge SET, not
    the dict insertion order. Full 720-permutation census at N=6 (the exact
    evidence shape). RED until SR-828 lands — a strict xfail (SR-2161); do not
    delete this test to silence it."""
    results = [_solve(perm) for perm in itertools.permutations(_TOY)]
    distinct, worst = _distinct_layouts(results)
    assert distinct == 1, (
        f"solve_layout is node-order-sensitive: {distinct} distinct layouts "
        f"from 720 permutations (worst positional delta {worst:.1f} mm) — "
        f"the SR-827/SR-828/SR-829 lane's property")


def test_solve_layout_edge_order_independent():
    """Same property for the EDGE list: reordering (and flipping a, b — a
    spring is symmetric) must not change the layout. RED until the lane lands;
    declared in ci_deselect.py."""
    rng = random.Random(832)
    results = [_solve(list(_TOY))]
    for _ in range(24):
        edges = [(b, a, w) if rng.random() < 0.5 else (a, b, w)
                 for (a, b, w) in _EDGES]
        rng.shuffle(edges)
        results.append(_solve(list(_TOY), edge_order=edges))
    distinct, worst = _distinct_layouts(results)
    assert distinct == 1, (
        f"solve_layout is edge-order-sensitive: {distinct} distinct layouts "
        f"from 25 edge orders (worst positional delta {worst:.1f} mm)")


def test_order_harness_detects_a_sensitive_solver():
    """Negative control, mirroring the registry's
    ``test_order_independence_harness_detects_sensitivity``: a solver that
    depends on insertion order must be CAUGHT (else a green census proves
    nothing). The stub nudges whichever ref was handed in first."""
    def sensitive(nodes, edges, sep, **kw):
        first = next(iter(nodes))
        return {r: (n.pos[0] + (5.0 if r == first else 0.0), n.pos[1])
                for r, n in nodes.items()}

    # Rotations, not permutations()[:6] — the first 6 permutations of a
    # 6-set all share the same FIRST element (itertools varies the tail
    # first), which would hand the stub an identical trigger every time.
    refs = list(_TOY)
    orders = [refs[i:] + refs[:i] for i in range(len(refs))]
    results = [_solve(o, solver=sensitive) for o in orders]
    distinct, worst = _distinct_layouts(results)
    assert distinct > 1, "harness failed to detect an order-sensitive solver"
    assert worst >= 5.0
