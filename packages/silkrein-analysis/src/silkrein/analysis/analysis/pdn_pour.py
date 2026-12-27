"""How hard a pour's copper works at its narrowest: the pour half of ampacity (#860).

A track has a width; a pour has cuts. Between two neighbouring grid lines of the solved
sheet every unbroken stretch of copper is a straight cut across it, its length is read
off the copper itself, and the current through it is the sum over the grid edges that
cross it. A neck is the cut with too much current for its length.

What this shows is one-sided. A cut that is too hot is a finding: the copper there is no
wider than the cut. That no cut is hot proves nothing, because a neck between two grid
lines, or one that runs at an angle to them, is seen wider than it is.
"""
from __future__ import annotations

import numpy as np
from silkrein.core.analysis.pdn_constants import _IPC2221_AREA_EXP
from silkrein.core.analysis.pdn_parse import zone_copper_polygons

from .pdn_mesh import PourMesh, _Runs

#: A cut shorter than this is an artefact of the outline, not a conductor (mm).
_MIN_CUT_MM = 0.01


def pour_layers(pcb: dict, net_id: int) -> list[str]:
    """The copper layers ``net_id`` has poured copper on. A teardrop is part of its
    track's end, not a pour."""
    return sorted({layer for z in pcb.get("zones") or ()
                   if z.net_id == net_id and not z.teardrop
                   for layer in z.layers if zone_copper_polygons(z, layer)[0]})


def _cuts(mesh: PourMesh, graph, grid: np.ndarray, axis: int):
    """``(width mm, net current A, x, y)`` of every cut across ``axis`` (0: between
    neighbouring columns). A cut the solve did not reach is left out."""
    along = mesh.along_x if axis == 0 else mesh.along_y
    i, j = np.nonzero(along)
    if not len(i):
        return
    di, dj = (1, 0) if axis == 0 else (0, 1)
    drop = grid[i, j] - grid[i + di, j + dj]
    keep = ~np.isnan(drop)
    i, j, drop = i[keep], j[keep], drop[keep]
    if not len(i):
        return
    heads, tails = mesh.ids[i, j].tolist(), mesh.ids[i + di, j + dj].tolist()
    ohms = np.array([graph[mesh.keys[a]][mesh.keys[b]]["resistance"]
                     for a, b in zip(heads, tails, strict=True)])
    lines = mesh.gx if axis == 0 else mesh.gy
    mids = 0.5 * (lines[:-1] + lines[1:])
    line, at = (i, mesh.gy[j]) if axis == 0 else (j, mesh.gx[i])
    runs = _Runs([mesh.poly, *mesh.strips], mids, 1 - axis)
    run = runs.locate(line, at)
    amps = np.bincount(run[run >= 0], weights=(drop / ohms)[run >= 0], minlength=len(runs.line))
    for k in np.unique(run[run >= 0]).tolist():
        width, middle = float(runs.hi[k] - runs.lo[k]), float(runs.hi[k] + runs.lo[k]) / 2
        if width >= _MIN_CUT_MM:
            across = float(mids[runs.line[k]])
            yield (width, abs(float(amps[k])),
                   *((across, middle) if axis == 0 else (middle, across)))


def pour_necks(rail, voltages: dict) -> list[dict]:
    """The hardest-worked cut of each solved pour island: ``{layer, width_mm,
    current_a, at_mm}``."""
    out = []
    for island in rail.graph.graph.get("pour_islands") or ():
        mesh = island["mesh"]
        grid = mesh.volts(voltages)
        cuts = [c for axis in (0, 1) for c in _cuts(mesh, rail.graph, grid, axis)]
        if not cuts:
            continue
        width, amps, x, y = max(cuts, key=lambda c: c[1] / c[0] ** _IPC2221_AREA_EXP)
        out.append({"layer": mesh.layer, "width_mm": round(width, 4), "current_a": amps,
                    "at_mm": [round(x, 3), round(y, 3)]})
    return out
