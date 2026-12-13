"""SR-1676 — a PDN solve must not depend on PYTHONHASHSEED.

``_reduced_laplacian`` ordered its matrix rows (and accumulated its edges) by
iterating a ``set`` of ``(x_um, y_um, layer)`` keys. The ``str`` in the key makes
set order follow the hash seed, so LU round-off, and the last ulp of every drop,
moved from process to process (0.4499999999999997 vs ...9991). That breaks every
byte-identity gate over PDN output.

Each solve runs in its own interpreter with a different seed, and the results are
compared by ``repr``. Nothing less than a fresh process can vary the seed.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent

# A 12x12 two-layer mesh with uneven resistances and via links: large enough
# that a different elimination order lands on different round-off.
_SOLVE = r"""
import networkx as nx
from kicad_mcp.analysis.pdn_solver import _effective_resistances, _node_voltages
g = nx.Graph()
N = 12
for layer in ("F.Cu", "In1.Cu"):
    for i in range(N):
        for j in range(N):
            a = (i * 1000, j * 1000, layer)
            r = 0.001 * (1 + ((i * 7 + j * 13) % 5) / 3.0)
            if i + 1 < N:
                g.add_edge(a, ((i + 1) * 1000, j * 1000, layer), resistance=r)
            if j + 1 < N:
                g.add_edge(a, (i * 1000, (j + 1) * 1000, layer), resistance=r * 1.7)
for i in range(0, N, 3):
    for j in range(0, N, 4):
        g.add_edge((i * 1000, j * 1000, "F.Cu"), (i * 1000, j * 1000, "In1.Cu"),
                   resistance=0.0023)
src = (0, 0, "F.Cu")
sinks = [((N - 1) * 1000, (N - 1) * 1000, "In1.Cu"), (5000, 7000, "F.Cu"),
         (11000, 0, "In1.Cu")]
print(repr(_effective_resistances(g, src, sinks)))
v = _node_voltages(g, src, {s: 0.45 for s in sinks})
print(repr(sorted(v.items()) if isinstance(v, dict) else v))
"""


def _env(seed: str) -> dict:
    return dict(os.environ, PYTHONHASHSEED=seed,
                PYTHONPATH=str(PKG) + os.pathsep + os.environ.get("PYTHONPATH", ""))


def test_a_pdn_solve_is_bit_identical_across_hash_seeds():
    # Run the interpreters concurrently: each spends most of its time importing.
    procs = {seed: subprocess.Popen([sys.executable, "-c", _SOLVE], env=_env(seed),
                                    cwd=PKG, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
             for seed in ("1", "2", "3", "4")}
    runs = {}
    for seed, p in procs.items():
        out, err = p.communicate(timeout=180)
        assert p.returncode == 0, err
        runs[seed] = out
    assert runs["1"].strip(), "the solve printed nothing"
    assert len(set(runs.values())) == 1, (
        "PDN solve output depends on PYTHONHASHSEED:\n"
        + "\n".join(f"seed {s}: {r[:200]}" for s, r in runs.items()))
