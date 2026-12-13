"""Layer 1 — deterministic geometry (clean-math).

Three responsibilities, all deterministic given a `LayoutPlan` + placed templates:

  - placement.py  — constrained placement of residual parts (separation
                    constraints from the plan: flow, non-overlap, grouping).
  - wire_label.py — the unified wire-vs-label decision (one cost model, made
                    ONCE, replacing the fanout-only classifier + post-hoc bail).
  - routing.py    — orthogonal / bend-minimal routing of the drawn nets.

This layer CONSUMES grouping and flow intent; it does not decide them (that's
Layer 3). It is NOT responsible for recognizing sub-circuits (that's Layer 2).
"""

from __future__ import annotations

from .placement import PlaceNode, place_residual, solve_layout
from .routing import (
    DEFAULT_ROUTER,
    BendMinRouter,
    LRouter,
    Route,
    Router,
    make_router,
    route_nets,
)
from .wire_label import (
    DEFAULT_THRESHOLDS,
    NetFeatures,
    NetRender,
    WireLabelThresholds,
    classify_net,
)

__all__ = [
    # Step 4 — wire vs label
    "NetRender",
    "classify_net",
    "NetFeatures",
    "WireLabelThresholds",
    "DEFAULT_THRESHOLDS",
    # Step 6 — placement
    "solve_layout",
    "PlaceNode",
    "place_residual",
    # Step 7 — routing
    "Router",
    "Route",
    "LRouter",
    "BendMinRouter",
    "make_router",
    "DEFAULT_ROUTER",
    "route_nets",
]
