"""Layer 3 — judgment (taste-laden, LLM-eligible).

Decides functional grouping, block-level relative placement + signal-flow
intent, and sheet boundaries. Emits a `LayoutPlan` (structure + constraints, NO
coordinates) for the lower layers to realize.

Today's deterministic substrate already exists and works well:
``subsystem_inference.infer_subsystems_from_nets`` (Louvain) +
``role_inference.infer_roles_from_topology`` + the sheet planner. Step 8 makes
them emit a `LayoutPlan`; an LLM grouping override (opt-in) emits the SAME IR, so
the lower layers never know which produced it.

This layer is NOT responsible for geometry correctness — it only expresses intent.
"""

from __future__ import annotations

from .grouping import build_layout_plan

__all__ = ["build_layout_plan"]
