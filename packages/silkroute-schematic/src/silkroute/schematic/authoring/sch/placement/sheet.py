"""Sheet geometry sizing.

The placer's role-zone math + recenter pass need to know which paper
size the sheet is on. ``build_sch`` chooses paper size based on part
count (A4 ≤ 25 parts, A3 ≤ 100, A2 otherwise); this module mirrors
that choice and returns the *usable* origin + size after subtracting
the standard 15 mm margins on each axis.

**Cluster-dim escalation** (2026-05-19 fix). Pure part count is
insufficient on cluster-architecture sheets. The auto-split planner
can produce sub-sheets where a single tall cluster (e.g. cluster_u3
on solar_charger, 19 parts but 184 mm tall) is the dominant part,
and part count alone picks A4 (≤25). But A4 usable height is 180 mm
minus a 30 mm bottom margin = 150 mm of cluster real estate — too
small for cluster_u3 even though it's only 19 parts. The placer
clamps the cluster onto the page but it visually overlaps the title
block.

``paper_for_circuit`` adds a cluster-height escalation: if any
subsystem on the sheet has a predicted cluster height exceeding the
current paper's usable cluster height (paper usable Y minus 2 ×
SHEET_EDGE_MARGIN_MM), escalate the paper one tier. The prediction
uses the same per-cluster sqrt(body-area × CLUSTER_INFLATION)
estimator the planner uses (kept here as a fallback when full
cluster_placer probing isn't available).

Pure function, no placer state, fully testable in isolation.
"""
from __future__ import annotations

import math
from typing import Optional

from silkroute.core.authoring.pcb.spec_model import layout_group_of

# Sheet origin is the (x, y) of the top-left of the usable area; sheet
# size is (width, height) of that area. Both in millimetres. The 15 mm
# margins match the paper choices in ``build_sch``.
A4_LANDSCAPE_USABLE = ((15.0, 15.0), (270.0, 180.0))   # 297×210 − margins
A3_LANDSCAPE_USABLE = ((15.0, 15.0), (390.0, 267.0))   # 420×297 − margins
A2_LANDSCAPE_USABLE = ((15.0, 15.0), (564.0, 390.0))   # 594×420 − margins

# Per-cluster inflation factor used by the height predictor. Same
# value as cluster_sheet_planner.CLUSTER_INFLATION — body area times
# this gives a reasonable estimate of converged Cluster bbox area.
_CLUSTER_INFLATION = 1.8

# Edge margin around each cluster on the sheet. Same value as
# cluster_placer.SHEET_EDGE_MARGIN_MM. Replicated here to avoid a
# circular import (cluster_placer imports from placement/).
_SHEET_EDGE_MARGIN_MM = 30.0

_PAPERS = [
    ("A4", A4_LANDSCAPE_USABLE),
    ("A3", A3_LANDSCAPE_USABLE),
    ("A2", A2_LANDSCAPE_USABLE),
]


def _usable_cluster_height(paper_usable: tuple[tuple[float, float], tuple[float, float]]) -> float:
    """Useful vertical height for a single cluster on this paper —
    paper usable Y minus 2 × SHEET_EDGE_MARGIN_MM (top + bottom)."""
    _origin, (_w, h) = paper_usable
    return h - 2 * _SHEET_EDGE_MARGIN_MM


# Lower-bound height per part in a cluster. Even a tightly packed
# vertical stack needs at least ~10 mm per part for pin spacing
# (2.54 mm × 3-4 pins typical) + label allowance. This bound catches
# tall narrow clusters that the sqrt(area) prediction undercounts —
# without it, cluster_u3 (19 parts, sqrt-area ~93 mm, actual 184 mm)
# stays on A4 paper and gets clamped through the title block.
_MIN_HEIGHT_PER_PART_MM = 10.0


def _max_cluster_height_predicted(
    parts, half_extents: dict[str, tuple[float, float]],
) -> float:
    """Predict the height of the tallest cluster on this sheet.

    Uses the MAX of two estimators per cluster:
    1. ``sqrt(body_area × CLUSTER_INFLATION)`` — square-cluster
       baseline; accurate for compact clusters.
    2. ``n_parts × _MIN_HEIGHT_PER_PART_MM`` — vertical-stack lower
       bound; captures tall narrow clusters where sqrt-area
       undercounts (solar_charger cluster_u3: sqrt-area predicts
       93 mm, n_parts × 10 predicts 190 mm, actual converged
       184 mm). The max-of-two catches both regimes without
       requiring an FR probe.

    This still doesn't run Cluster.pack — the cluster_placer's
    runtime clamp catches any residuals where prediction is wrong.
    """
    by_cluster: dict[str, list] = {}
    for p in parts:
        key = layout_group_of(p) or "_x"
        by_cluster.setdefault(key, []).append(p.ref)
    if not by_cluster:
        return 0.0
    max_h = 0.0
    for cname, refs in by_cluster.items():
        area = 0.0
        for r in refs:
            hw, hh = half_extents.get(r, (5.0, 5.0))
            area += (2.0 * hw) * (2.0 * hh)
        area *= _CLUSTER_INFLATION
        sqrt_side = math.sqrt(max(area, 1.0))
        stack_h = len(refs) * _MIN_HEIGHT_PER_PART_MM
        cluster_h = max(sqrt_side, stack_h)
        if cluster_h > max_h:
            max_h = cluster_h
    return max_h


def paper_for_circuit(
    parts,
    half_extents: Optional[dict[str, tuple[float, float]]] = None,
) -> tuple[str, tuple[tuple[float, float], tuple[float, float]]]:
    """Pick paper name + usable geometry for this sheet.

    The base choice is part-count-driven (A4 ≤ 25, A3 ≤ 100, A2 else).
    When ``half_extents`` is provided the function ALSO checks the
    predicted height of the tallest cluster against the chosen paper's
    usable cluster height; if it doesn't fit, escalates one tier.
    Repeats until a paper fits or A2 is reached.

    Returns ``(paper_name, ((origin_x, origin_y), (width, height)))``.
    The geometry is the same shape the older ``sheet_geometry_for``
    returns.
    """
    n = len(parts) if hasattr(parts, "__len__") else sum(1 for _ in parts)
    if n <= 25:
        idx = 0
    elif n <= 100:
        idx = 1
    else:
        idx = 2

    if half_extents:
        # Materialize parts (in case it was an iterator).
        parts_list = list(parts) if not isinstance(parts, list) else parts
        max_h = _max_cluster_height_predicted(parts_list, half_extents)
        while idx < len(_PAPERS) - 1:
            paper_name, paper_geom = _PAPERS[idx]
            if max_h <= _usable_cluster_height(paper_geom):
                break
            idx += 1
    return _PAPERS[idx]


def sheet_geometry_for(
    n_parts: int,
    *,
    parts=None,
    half_extents: Optional[dict[str, tuple[float, float]]] = None,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Return ``(sheet_origin, sheet_size)``.

    Backward-compatible signature: callers passing only ``n_parts``
    get the original part-count-based behavior. Callers that pass
    ``parts`` + ``half_extents`` get cluster-dim-aware escalation
    via :func:`paper_for_circuit`. The placer uses the latter form
    when cluster-first placement is on, so its chosen geometry
    matches the paper directive emitted by ``build_sch``.
    """
    if parts is not None and half_extents is not None:
        _name, geom = paper_for_circuit(parts, half_extents)
        return geom
    # Legacy part-count-only path.
    if n_parts <= 25:
        return A4_LANDSCAPE_USABLE
    if n_parts <= 100:
        return A3_LANDSCAPE_USABLE
    return A2_LANDSCAPE_USABLE
