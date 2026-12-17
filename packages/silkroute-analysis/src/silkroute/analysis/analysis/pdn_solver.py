"""Nodal analysis on the resistor graph: reduced Laplacian, effective resistance, node voltages.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

from typing import Optional

import networkx as nx
import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import splu


def _canonical_order(nodes) -> list:
    """``nodes`` in an order that does not depend on PYTHONHASHSEED (SR-1676).

    Production keys are homogeneous ``(x_um, y_um, layer)`` tuples and sort
    naturally; a mixed-type graph (e.g. a test's named ``"S"``/``"T"`` terminals)
    falls back to ``repr``, which is equally seed-independent.
    """
    try:
        return sorted(nodes)
    except TypeError:
        return sorted(nodes, key=repr)


def _edges_in_order(graph: nx.Graph, ordered: list):
    """Each edge among ``ordered`` exactly once, in ``ordered``'s order.

    ``graph.subgraph(comp).edges`` walks the component set, so its order is
    hash-seed dependent; this walks a canonical node list instead (SR-1676).
    """
    pos = {n: i for i, n in enumerate(ordered)}
    for u in ordered:
        iu = pos[u]
        later = sorted((pos[v], v) for v in graph.adj[u]
                       if pos.get(v, -1) > iu)
        for _, v in later:
            yield u, v, graph.adj[u][v]


def _reduced_laplacian(
    graph: nx.Graph, source: tuple[int, int, str],
) -> tuple[sp.csc_matrix, dict, list]:
    """Build the reduced (grounded-source) conductance Laplacian.

    Returns ``(L_r, index, nodes)`` where ``nodes`` is every node in the
    source's connected component except the source itself, ``index`` maps each
    such node to its row/column, and ``L_r`` is the symmetric positive-definite
    matrix obtained by deleting the grounded source's row + column. Edges
    touching the source contribute only to the diagonal (their other endpoint's
    self-conductance), which is what grounds it. Shared by every nodal solve so
    the matrix is assembled exactly once per call.

    ``L_r`` is **sparse** (CSC, #239): a pour mesh is a 5-point stencil, so a
    row holds ~5 entries and the dense ``N × N`` matrix it replaced was almost
    all zeros — 3.2 GB at the 20 k nodes a 0.5 mm GND plane needs.
    """
    comp = nx.node_connected_component(graph, source)
    # Row order AND edge-accumulation order must not follow set iteration: the
    # keys hold a ``str``, so a set's order moves with PYTHONHASHSEED and the
    # LU round-off moves with it (SR-1676). Sorting gives one canonical matrix.
    ordered = _canonical_order(comp)
    nodes = [n for n in ordered if n != source]
    index = {n: i for i, n in enumerate(nodes)}
    n = len(nodes)
    diag = np.zeros(n)
    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    for u, v, data in _edges_in_order(graph, ordered):
        r = data.get("resistance", 0.0)
        if r <= 0:
            r = 1e-12
        cond = 1.0 / r
        iu = index.get(u)
        iv = index.get(v)
        if iu is not None:
            diag[iu] += cond
        if iv is not None:
            diag[iv] += cond
        if iu is not None and iv is not None:
            rows += (iu, iv)
            cols += (iv, iu)
            vals += (-cond, -cond)
    rows += range(n)
    cols += range(n)
    vals += diag.tolist()
    # COO → CSC sums duplicate (parallel-edge) entries in input order, which
    # is canonical, so the matrix is bit-identical across hash seeds.
    lap = sp.coo_matrix((vals, (rows, cols)), shape=(n, n)).tocsc()
    return lap, index, nodes


def _solve(lap: sp.csc_matrix, rhs: np.ndarray) -> np.ndarray:
    """Solve ``L_r x = rhs`` (one or many columns) with one sparse LU (#239).

    SuperLU with a COLAMD fill-reducing order factors a 2-D grid Laplacian in
    roughly ``O(N^1.5)``; every right-hand side then costs one pair of
    triangular solves. ``L_r`` is SPD, so the factorization never pivots off
    the diagonal for stability's sake.
    """
    if lap.shape[0] == 0:
        return np.zeros_like(rhs)
    return splu(lap).solve(np.asarray(rhs, dtype=float))


def _effective_resistances(
    graph: nx.Graph,
    source: tuple[int, int, str],
    sinks: list[tuple[int, int, str]],
) -> dict[tuple[int, int, str], Optional[float]]:
    """Resistance distance source→each sink through the full conductor graph.

    Unlike a single shortest path, this is the true two-terminal resistance of
    the network — parallel paths (and 2-D current spreading through a pour)
    combine correctly.

    Solved by grounding the source node and factoring the reduced (positive-
    definite) Laplacian once: with the source removed, ``L_r v = e_t`` gives
    the node potentials for unit current injected at sink ``t`` and drawn from
    ground, so ``R(source, t) = v[t]``. All sinks share one sparse LU
    factorization via a multi-RHS solve. For a loop-free (tree) topology this equals the sum
    of edge resistances — the shortest-path result — so track-only nets match.
    """
    out: dict[tuple[int, int, str], Optional[float]] = {
        t: (0.0 if t == source else None) for t in sinks
    }
    lap, index, nodes = _reduced_laplacian(graph, source)
    reachable = [t for t in sinks if t in index]
    if not reachable:
        # Sinks coincident with the source (0) or unreachable (None).
        return out

    rhs = np.zeros((len(nodes), len(reachable)))
    for col, t in enumerate(reachable):
        rhs[index[t], col] = 1.0
    sol = _solve(lap, rhs)
    for col, t in enumerate(reachable):
        out[t] = float(sol[index[t], col])
    return out


def _nodal_analysis(
    graph: nx.Graph,
    source: tuple[int, int, str],
    sink_currents: dict[tuple[int, int, str], float],
) -> dict[tuple[int, int, str], Optional[dict]]:
    """Simultaneous (coupled) multi-sink DC nodal solve.

    Where :func:`_effective_resistances` answers "source→sink resistance in
    isolation", this answers "what voltage does each sink's pad actually see
    when *every* sink draws its real current at once". With the source grounded
    (it's the ideal supply) and current ``I_k`` injected at each sink node,
    ``L_r v = i`` gives the coupled node potentials: a sink's drop is its own
    I·R plus the IR induced by every other sink's current sharing the same
    copper (a real effect on shared planes and shared trunks that the per-sink
    model misses).

    ``sink_currents`` maps each sink *node* to the total current drawn there
    (callers must pre-sum sinks that snap to the same node). Returns
    ``{node: {"drop_v", "self_r_ohm"}}`` — ``drop_v`` is the coupled potential,
    ``self_r_ohm`` the isolated effective resistance from the same
    factorization (so the report can separate self-IR from neighbour coupling).
    Unreachable nodes map to ``None``; the source maps to a zero-drop entry.
    """
    out: dict[tuple[int, int, str], Optional[dict]] = {
        n: ({"drop_v": 0.0, "self_r_ohm": 0.0} if n == source else None)
        for n in sink_currents
    }
    lap, index, nodes = _reduced_laplacian(graph, source)
    targets = [n for n in sink_currents if n in index]
    if not targets:
        return out

    # One column per unique target carries a unit current (recovers the
    # isolated self-resistance from its own diagonal); a final column carries
    # every sink's real injected current at once (the coupled solution). A
    # single factorization serves both.
    uniq = list(dict.fromkeys(targets))
    rhs = np.zeros((len(nodes), len(uniq) + 1))
    for col, n in enumerate(uniq):
        rhs[index[n], col] = 1.0
    for n in targets:
        rhs[index[n], -1] += sink_currents[n]
    sol = _solve(lap, rhs)
    for col, n in enumerate(uniq):
        out[n] = {
            "self_r_ohm": float(sol[index[n], col]),
            "drop_v": float(sol[index[n], -1]),
        }
    return out


def _node_voltages(
    graph: nx.Graph,
    source: tuple[int, int, str],
    sink_currents: dict[tuple[int, int, str], float],
) -> dict[tuple[int, int, str], float]:
    """Full node-voltage map (V, source grounded at 0) for the injected sink
    currents. Same grounded-source Laplacian as :func:`_nodal_analysis`, but
    returns *every* node's potential — the basis for per-segment current."""
    lap, index, nodes = _reduced_laplacian(graph, source)
    voltages = {source: 0.0}
    if not nodes:
        return voltages
    rhs = np.zeros(len(nodes))
    for n, amps in sink_currents.items():
        if n in index:
            rhs[index[n]] += amps
    sol = _solve(lap, rhs)
    for n, i in index.items():
        voltages[n] = float(sol[i])
    return voltages
