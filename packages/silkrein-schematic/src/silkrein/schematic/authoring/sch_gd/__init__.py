"""sch_gd — graph-drawing-based schematic generation (the redesign).

This package is the **parallel, additive** re-architecture of schematic
generation described in ``design/schematic_redesign_plan_2026-05-25.md``. It
does NOT replace the existing emitter (``authoring/sch_writer.py`` +
``authoring/sch/*``); that codebase stays the production path and is imported
and *wrapped* here, never forked, while this scaffold is filled in.

The reframe: schematic generation is a **graph-drawing problem with semantic
constraints**, not a PCB-autorouting problem. The single most important
architectural rule baked into this package:

    Correctness is a binary gate (Layer 0). Taste is a separate score.
    Never fuse them into one objective. (The current `(lex_tuple, HPWL)`
    accept key fusing them is the root cause of over-compaction.)

Four layers, top to bottom (see ``README.md`` for the full diagram):

    Layer 3  JUDGMENT   — functional grouping, block placement, flow intent,
                          sheet boundaries. LLM-eligible. Emits a `LayoutPlan`.
    Layer 2  TEMPLATES  — recognize-then-draw sub-circuits (decoupler↔pin,
                          crystal+load-caps, divider, RC filter, diff pair) via
                          a `Primitive` registry. Emits placed `LocalLayout`s.
    Layer 1  GEOMETRY   — deterministic: constrained placement (separation
                          constraints), unified wire-vs-label classification,
                          orthogonal/bend-min routing. Emits full `Geometry`.
    Layer 0  INVARIANTS — pure correctness gate (LETHAL+HARD only) + a separate
                          `legibility_score` (SOFT/COSMETIC + flow + whitespace).

Status: SCAFFOLD. Layer 0 and the IR are working code; Layers 1–3 are typed
interfaces with `NotImplementedError` stubs tagged with their migration step.
"""

from __future__ import annotations

__all__ = ["__scaffold__"]

# Marker so callers/tests can detect the scaffold is importable without
# pulling the (stubbed) pipeline.
__scaffold__ = True
