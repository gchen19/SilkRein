"""End-to-end orchestrator.

The runnable pipeline is :func:`glue.run_on_spec` — it wires the layers to the
existing symbol catalog + geometry helpers (parse → grouping → place → templates
→ classify → route → Geometry → score), which is how we run sample problems
today. This module is the thin public face of that:

    L3 grouping ── L2 templates ── L1 place + route ── L0 validate + score

``generate`` returns the gate + legibility for a spec; for the full diagnosable
result (per-layer decisions, counts, diagnostics) call ``glue.run_on_spec``
directly. A Geometry-native pipeline that drops the catalog dependency is a later
refinement; until then the glue's reuse path is canonical.
"""

from __future__ import annotations

from dataclasses import dataclass

from .glue import RunResult, run_on_spec
from .ir import Geometry
from .layer0_invariants import InvariantReport, LegibilityScore, validate_invariants


@dataclass
class GenerationResult:
    geometry: Geometry
    invariants: InvariantReport
    legibility: LegibilityScore
    run: RunResult  # the full diagnosable result (diagnostics, counts, …)


def generate(spec: dict) -> GenerationResult:
    """Run the full pipeline on a circuit spec dict; return gate + legibility.

    Delegates to :func:`glue.run_on_spec` (the runnable, diagnostics-instrumented
    path) and projects its result onto the Layer-0 view.
    """
    res = run_on_spec(spec)
    return GenerationResult(
        geometry=res.geometry,
        invariants=validate_invariants(res.score),
        legibility=res.legibility,
        run=res,
    )
