# Sub-kickoff brief — Phase 4d-trace-3 (Round 2A, parallel-trace overlap shift)

This brief is **handed to a subagent verbatim** by the
4d-trace-solver orchestrator. Worktree-isolated.

You are implementing **Phase 4d-trace-3 — parallel-trace overlap
shift**. Smallest of the post-passes; runs after Round 1
(4d-trace-1+2: MST + drawn segments).

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

You are working on the kicad_mcp project at
`~/SilkRoute`. Round 1 (4d-trace-1+2) has
already landed on main: a new module
`kicad_mcp/kicad_mcp/authoring/trace_solver/` exists with
`solve_mst_pairs` and `emit_wire_segments` returning a list of
`WireSegment`s.

**Problem this slice solves:** when 4d-trace-2 emits two
horizontal (or vertical) segments at the same Y (or X) with
overlapping X-range (Y-range), they visually merge into one
line. This sub-phase shifts the lower-priority segment
orthogonally by `PARALLEL_SHIFT_MM = 1.27` (one grid step) until
they're separated.

## Read in order

1. `design/phase_4d_trace_solver_strategy.md` — full strategy.
   Especially:
   - **§ 4d-trace-3** — implementation sketch
   - **Locked decisions** — most relevant: #5 (iterate, don't
     optimize, cap 6 passes), #7 (routes can cross other routes
     with `is_crossing` flag, but not bodies)
2. `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
   `WireSegment` dataclass (already shipped). It has an
   `is_crossing: bool = False` field; you'll set it `True` on
   shifted-but-still-touching segments.
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/__init__.py` — to
   add the new export.

## Deliverables

### `overlap_shift.py`

New file `kicad_mcp/kicad_mcp/authoring/trace_solver/overlap_shift.py`:

```python
"""Phase 4d-trace-3 — Parallel-segment overlap shift.

Detects pairs of axis-aligned segments that share an axis +
range; shifts the lower-priority one orthogonally until they're
separated. Per Decision #5 of the trace-solver strategy:
iterate up to MAX_OVERLAP_SHIFT_ITERS; emit warning + best
effort on non-convergence.
"""

PARALLEL_SHIFT_MM = 1.27  # one grid step
PARALLEL_SHIFT_TOLERANCE_MM = 0.1
MAX_OVERLAP_SHIFT_ITERS = 6


def shift_parallel_overlaps(
    segments: list[WireSegment],
) -> list[WireSegment]: ...
```

Algorithm:
1. Loop up to `MAX_OVERLAP_SHIFT_ITERS`:
   a. `moved = False`.
   b. Build per-axis index: group segments by axis + coord.
      A segment is "horizontal" if `abs(a.y - b.y) <
      PARALLEL_SHIFT_TOLERANCE_MM`; "vertical" if X-aligned;
      else "diagonal" (shouldn't exist after MST emission, but
      pass through if so).
   c. For each pair on the same axis + coord (within tolerance)
      with overlapping range:
      - Pick the lower-priority segment to shift (priority:
        longer-segment > shorter; ties broken by net-name
        alphabetic).
      - Move it by `PARALLEL_SHIFT_MM` orthogonally (positive Y
        for horizontal-on-same-Y; positive X for vertical-on-
        same-X).
      - Mark `moved = True`.
   d. If `not moved`: break.
2. After the loop, walk segments once more; for any pair still
   on the same axis + coord, set `is_crossing=True` on the
   lower-priority one and emit a `warnings.warn`
   (`"could not shift {n} parallel-overlapping segments after
   {MAX_OVERLAP_SHIFT_ITERS} passes"`).
3. Return new list (immutable; don't mutate the input).

**Pure function**: same input → same output. Deterministic.

### Wire into `build_sch`

In `build_sch`, after the `emit_wire_segments` call (only when
`use_trace_solver=True`):

```python
segments = emit_wire_segments(mst, body_bboxes, ...)
segments = shift_parallel_overlaps(segments)
# emit (wire ...) blocks from segments
```

### Tests

New file `kicad_mcp/tests/test_trace_solver_shift.py`:

- `test_no_overlap_unchanged` — 2 segments at different Y. Expect
  both returned with original positions.
- `test_2_segment_overlap_shifts_one` — same Y, overlapping
  X-range. Expect one of the two shifted to a new Y; no overlap
  after.
- `test_5_segment_stack_spreads` — 5 segments on same Y,
  overlapping X-ranges. Expect 5 distinct Y coords after.
- `test_priority_longer_wins` — segment A is 50mm wide, B is
  10mm wide on same Y. Expect B shifts (shorter loses
  priority).
- `test_max_iters_warning` — construct a fixture impossible to
  resolve in 6 passes (tight grid of mutually-blocking
  segments). Capture warnings; expect `"could not shift"`.
  Returned segments include `is_crossing=True` on the residuals.
- `test_deterministic_output` — same input twice → same output.

### Export

Update `kicad_mcp/kicad_mcp/authoring/trace_solver/__init__.py`:

```python
from .overlap_shift import (
    shift_parallel_overlaps,
    PARALLEL_SHIFT_MM,
    MAX_OVERLAP_SHIFT_ITERS,
)
```

Plus `__all__`.

## Exit criteria

- All existing tests pass.
- New tests in `test_trace_solver_shift.py` pass.
- Solver-off byte-identical canaries: still byte-identical
  (this slice only runs when `use_trace_solver=True`).
- Solar_charger with solver+shift on:
  - ERC clean
  - For every pair of emitted segments, no parallel overlap
    (same axis, same coord ± tolerance, overlapping range)
    OR `is_crossing=True` was set on the residual.
  - Parallel-overlap residual count drops from Round 1 baseline
    to ≤ 2 segments globally.

## Don't touch

- `mst_pair_solver.py` / `trace_lines_emitter.py` — Round 1
  pieces; preserve.
- The placer (`_place_parts`) — upstream.
- The `WireSegment` dataclass — only set its `is_crossing`
  flag; don't change the schema.
- Existing tests in `test_trace_solver_mst.py` /
  `test_trace_solver_emit.py` — must stay green.
- Round 2B's territory (`build_sch` label-emission policy) —
  Group B subagent works there; you only edit the wire-shift
  step.

## What to return

1. **What landed** — `shift_parallel_overlaps` + wire-in.
2. **Test results** — pytest one-line summary.
3. **Solar_charger metrics**:
   - Parallel-overlap residual count before vs after
   - Number of `is_crossing=True` residuals (worst-case crosses
     that couldn't be avoided)
4. **Worktree path + branch name** for the merge.
5. **Decision conflicts** if any.

## Final sanity check

- All existing + new tests pass.
- `git status` shows only intended changes
  (new `overlap_shift.py`, new test file, `__init__.py` +
  `build_sch` edits).
- `git diff main` reviewable in under 200 lines.

---

## Companion files referenced

- `design/phase_4d_trace_solver_strategy.md` — strategy + decisions
- `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
  WireSegment definition (Round 1 output)
- `scripts/roundtrip_solar_charger_inference.py` — integration test
