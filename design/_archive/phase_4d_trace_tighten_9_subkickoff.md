# Sub-kickoff brief — Phase 4d-trace-tighten-9 (annotation-vs-annotation collision walk)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-9** — close the
biggest visible-quality residual on solar_charger: per-pin
labels, power symbols, free-text annotations, and hierarchical
labels stack on each other in the rendered output even though
they pass ERC. This is the visual ugliness the trace-tighten
work has NOT been addressing (we optimized ERC, not legibility).

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

Phase 4c-keepout-4 (shipped commit `8eec474`) introduced
`_collision_shift_annotation` — a post-emit walk that shifts
free-text / text-box annotations off **part body bboxes**. Phase
4d-trace-tighten-6 (commit `989f255`) added a `SINGLE_LABEL`
anchor spread that walks per-net labels along their wire chains
when ≥ 2 labels land within `LABEL_CLUSTER_RADIUS_MM = 4.0`.

Neither pass deconflicts **annotations against other
annotations**. The current solar_charger render still shows:

| Visible failure mode | Why prior passes miss it |
|---|---|
| `PER_PIN_LABEL` labels stacked near MCU pin clusters | tighten-6 only walks SINGLE_LABEL anchors with wire chains; PER_PIN_LABELs have no chain |
| Power symbol (`+3V3` / `GND`) sitting on top of a label | 4c-keepout-4 doesn't track power-symbol bboxes; tighten-6 doesn't see power symbols |
| Free-text R3 annotation overlapping a SINGLE_LABEL block | 4c-keepout-4 checks annotation vs body, not annotation vs other annotation |
| Hierarchical / global labels stacked at a cross-sheet pin | label_placement doesn't deconflict hier/global vs same-coord labels |
| Two SINGLE_LABEL anchors close enough to visually merge but on nets with no shared wire chain | tighten-6's walk fails when no chain exists for either label |

This sub-phase generalizes the existing collision walk to treat
ALL emitted text as one obstacle pool, deconflicting pairs.

## Read in order

1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_keepout_shipped.md`
   — context for K25 / `_collision_shift_annotation`.
2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_shipped.md`
   — the trace-tighten record, especially tighten-6 (label
   cluster anchor spread).
3. `design/phase_4d_trace_tighten_strategy.md` — strategy doc.
4. `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — look for:
   - `_collision_shift_annotation` (existing free-text shifter)
   - The emit tail where `labels`, `power_symbols`, `wires`
     are appended to `lines`. Annotation pool needs to be
     gathered here.
5. `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
   — `_spread_label_clusters` (tighten-6's per-net walker).

## Deliverables

### New helper `_collide_text_vs_text`

In a new module `kicad_mcp/kicad_mcp/authoring/sch/annotation_collisions.py`:

```python
"""Phase 4d-trace-tighten-9 — Annotation-vs-annotation
collision walk.

Generalizes the K25 (4c-keepout-4) annotation-vs-body walker
to treat all emitted text — per-pin labels, power-symbol
text, hier/global labels, free-text annotations — as one
obstacle pool. Each text item's anchor shifts to clear ANY
other text item, not just bodies.

Pure function. Deterministic.
"""

from dataclasses import dataclass
from typing import Optional

@dataclass(frozen=True)
class AnnotationItem:
    """One emittable text object — keyed by (kind, name, uuid)
    so the post-pass can reorder its emission without losing
    identity. ``kind`` ∈ {label, hier_label, global_label,
    power_symbol, free_text, dnp_callout}."""
    kind: str
    name: str
    uuid: str
    anchor: tuple[float, float]  # input anchor — may shift
    direction: str  # cardinal — may pivot during shift
    text_bbox: tuple[float, float, float, float]  # rendered footprint
    is_pinned: bool  # author intent / hier_label spec — never shifts

ANNOTATION_CLEAR_RADIUS_MM = 0.5  # padding around each bbox
MAX_ANNOTATION_SHIFT_ITERS = 6


def resolve_annotation_collisions(
    items: list[AnnotationItem],
    body_bboxes: list[tuple[float, float, float, float]],
) -> list[AnnotationItem]:
    """Iteratively resolve text-vs-text and text-vs-body
    collisions.

    Algorithm (Decision #5 of the keepout/trace-solver
    strategies: iterate, don't optimize):

    1. Sort items deterministically: pinned first (anchors are
       fixed by author intent / cross-sheet contract), then by
       priority order (power_symbol > hier_label > free_text >
       label).
    2. For each non-pinned item:
       a. Build a transient obstacle list = ``body_bboxes`` +
          every OTHER item's current bbox + ``ANNOTATION_CLEAR_RADIUS_MM``
          padding.
       b. If this item's bbox doesn't overlap any obstacle:
          keep its current anchor + direction.
       c. Otherwise: try the 4 cardinals at distances [0, 1.27,
          2.54, 3.81, 5.08] mm from the original anchor. Pick
          the first clear position.
       d. If no clear position: emit ``warnings.warn`` with the
          item's name + kind; keep original anchor.
    3. Loop up to ``MAX_ANNOTATION_SHIFT_ITERS`` outer passes —
       each iteration may free space for items that bailed.
    4. Return new list (immutable; don't mutate input).
    """
    ...
```

### Wire into `build_sch`'s emission tail

Today's emit tail at `sch_writer.py:1460`+ has:

```python
lines.extend(wires)
lines.extend(junctions)
lines.extend(no_connects)
lines.extend(labels)
lines.extend(power_symbols)
lines.extend(symbols_out)
```

Refactor so each emit point that produces text (a `(label …)`,
`(hierarchical_label …)`, `(global_label …)`, `(text …)`,
`(text_box …)`, or `(symbol … power:GND …)`) appends an
`AnnotationItem` to a shared collection FIRST, then once the
full set is computed, runs `resolve_annotation_collisions`,
then emits the s-expr text with the resolved anchors.

That's a non-trivial refactor. Order of operations:

1. Collect all annotation items during the existing emit loops
   (don't emit strings yet; build the item list).
2. After the per-net + per-part loops finish: invoke
   `resolve_annotation_collisions`.
3. Emit the s-expr strings using `final_anchor` from each
   resolved item.

Power symbols are tricky — they're full `(symbol …)` blocks,
not bare text. Resolve their text-only bbox (the "+3V3" label
inside the symbol), not the whole symbol body. The symbol body
stays at its pin tip; only the text label inside the symbol
shifts orthogonally.

**Pin: hier_label / global_label / cross-sheet items**: don't
shift. Their position is contractual (matches a `(pin …)` on
the parent sheet, or the global-name binding contract). Mark
`is_pinned=True`.

### Tests

New file `kicad_mcp/tests/test_trace_tighten_annotation_dedup.py`:

- `test_two_labels_at_same_coord_shift_apart` — 2 SINGLE_LABEL
  items at (50, 50). After resolution: pairwise distance ≥
  `ANNOTATION_CLEAR_RADIUS_MM` + bbox.
- `test_power_symbol_vs_label_shifts_label` — power symbol
  ("+3V3") at pin tip, label at same coord. Expected: power
  symbol stays, label shifts.
- `test_hier_label_pinned_no_shift` — hier_label at a
  cross-sheet anchor, free-text annotation overlapping. Expect
  the hier_label keeps position; free-text shifts.
- `test_4_cardinal_directions_tried` — fixture where the
  outward direction is blocked but a perpendicular cardinal
  is clear. Verify the perpendicular is picked.
- `test_warn_when_no_clear_position` — 5×5 grid of labels;
  middle one has no clear cardinal. Expect
  `warnings.warn("...couldn't deconflict...")`; original
  position preserved.
- `test_deterministic_output` — same input, same output.
- `test_solver_off_byte_identical_voltage_divider` — solver
  off; voltage_divider canary unchanged.

### Solar_charger benchmark

In the new test file, add:

- `test_solar_charger_annotation_overlap_drops` — full
  pipeline via `scripts/benchmark_solar_charger_tighten.py`
  pattern. Count text-text overlap pairs in the emitted
  .kicad_sch (post-shift) — assert ≤ 5 pairs (was higher;
  exact baseline depends on what's measurable).

### Decision constraints

- Visual change is the entire point — solver-off paths stay
  byte-identical, but solver-on canaries (voltage_divider, etc.)
  may produce different annotation positions. Document any
  intentional diffs.
- Don't change semantic content of any annotation. Position
  shifts only.
- Pinned items (cross-sheet bonded, author-set via R23
  `criticality=high`) never shift. Locked decision.
- Order shifts by priority so the high-priority items
  (power_symbols, hier_labels) effectively get the "best
  position"; lower-priority items navigate around them.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solver-off byte-identical canaries preserved.
- Solar_charger parent-project ERC stays ≤ 33 (no regression).
- Visual eyeball check on solar_charger subsystem_0 render:
  fewer text stacks near the MCU body. Capture before/after
  PNGs at `renders/phase_4d_trace_tighten/9_annotation_dedup/`.

## Don't touch

- `_pin_world_position` / placer / keepout body passes —
  upstream.
- Cross-sheet `(hierarchical_label …)` / `(global_label …)`
  semantics — only their anchor position when not pinned.
  Pinned anchors NEVER shift.
- The trace solver pipeline (`solve_mst_pairs`, `emit_wire_segments`,
  `shift_parallel_overlaps`, `cleanup_segments`, etc.) — orthogonal.
- Default-off path.

## What to return

1. **What landed** — `resolve_annotation_collisions` + refactored
   emit tail.
2. **Test results** — pytest one-line.
3. **Solar_charger visual delta**:
   - Text-text overlap pair count before vs after (your own
     post-emit walker counting)
   - Eyeball assessment of subsystem_0
4. **Worktree path + branch** for merge.
5. **Decision conflicts** if any.

## Final sanity check

- All tests pass.
- Solver-off canaries byte-identical.
- `git diff main` reviewable in under 500 lines (this is a
  medium-scope refactor of the emission tail).

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy
- `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — emission tail
- `scripts/benchmark_solar_charger_tighten.py` — canonical
  benchmark
- `renders/phase_4d_pmars/solar_charger_full_pipeline/` —
  pre-tighten-9 baseline render
