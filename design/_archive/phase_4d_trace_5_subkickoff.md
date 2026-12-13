# Sub-kickoff brief — Phase 4d-trace-5 (Round 3, trace cleanup)

This brief is **handed to a subagent verbatim** by the
4d-trace-solver orchestrator. Worktree-isolated. Smallest
sub-phase; runs after Rounds 1 + 2 (1+2 + 3 + 4) have all
landed.

You are implementing **Phase 4d-trace-5 — trace cleanup**:
balance Z-shapes, merge co-linear adjacent segments, drop
duplicates. Cosmetic-quality polish on top of an already-correct
trace pipeline.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

Rounds 1 + 2 shipped:
- **Round 1**: `solve_mst_pairs` + `emit_wire_segments` — drawn
  trace segments per net.
- **Round 2A**: `shift_parallel_overlaps` — orthogonal shifts to
  break parallel overlap.
- **Round 2B**: `decide_labels` — per-net label policy.

The pipeline produces correct + ERC-clean output but with
cosmetic artifacts: asymmetric Z-shapes (mid-segment off-center
when both ends are free), co-linear adjacent segments that could
merge into one, duplicate segments emitted from MST edges that
share endpoints. This sub-phase scrubs those.

Mirrors `tscircuit/schematic-trace-solver`'s
`TraceCleanupSolver` (`balanceZShapes` + `countTurns`).

## Read in order

1. `design/phase_4d_trace_solver_strategy.md` — full strategy.
   Especially:
   - **§ 4d-trace-5** — implementation sketch
   - **Locked decisions** — most relevant: #5 (iterate, don't
     optimize), #6 (each solver pure)
2. `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
   `WireSegment` + `is_crossing`.
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/__init__.py` — where
   to add the new export.

## Reference: tscircuit/schematic-trace-solver

`lib/solvers/TraceCleanupSolver/`:
- `TraceCleanupSolver.ts` — top-level orchestration
- `balanceZShapes.ts` — Z-shape recentering algorithm
- `countTurns.ts` — bend-counting metric

You may port with attribution.

## Deliverables

### `cleanup.py`

New file `kicad_mcp/kicad_mcp/authoring/trace_solver/cleanup.py`:

```python
"""Phase 4d-trace-5 — Cleanup pass on emitted segments.

Runs after MST emit + parallel-shift + label-placement. Polishes
cosmetic artifacts:
  - Z-shape recentering (mid-segment moves to midpoint when both
    ends are free)
  - Co-linear segment merging (two segments with shared endpoint
    + same direction → one)
  - Duplicate segment removal

Pure function. Per Decision #5 of the trace-solver strategy:
iterate at most MAX_CLEANUP_ITERS passes; bail out otherwise.
"""

MAX_CLEANUP_ITERS = 6


def cleanup_segments(
    segments: list[WireSegment],
    body_bboxes: list[tuple[float, float, float, float]],
) -> list[WireSegment]: ...


def count_turns(segments: list[WireSegment]) -> dict[str, int]:
    """Per-net bend count metric. For QA logging."""
    ...
```

Algorithm:

1. **Drop duplicates**: same `(a, b, net_name)` tuple emitted
   twice (or `(a, b)` and `(b, a)`). Keep the first.
2. **Merge co-linear adjacent**: walk pairs that share an
   endpoint AND have equal direction (same sign on Δx / Δy).
   Merge into one segment.
3. **Balance Z-shapes** (iterate up to `MAX_CLEANUP_ITERS`):
   - Detect any 3-segment Z-shape: segment A horizontal,
     segment B vertical (the "leg"), segment C horizontal,
     where A's right endpoint = B's top, C's left endpoint =
     B's bottom (or any rotation).
   - The leg's X (or Y) sits at some position between A's left
     and C's right. The "balanced" position is the midpoint.
   - Move the leg to the midpoint IFF the moved leg + the
     re-attached A and C don't cross any body bbox (use
     existing `_segment_crosses_bbox`).
   - If `moved`: continue iterating; else break.
4. **Re-drop duplicates** after balancing (in case balancing
   produced any).
5. Return new list (immutable; don't mutate input).

`count_turns`: per net, count distinct (segment-direction-change)
points across the segments. Returned for logging.

### Wire into `build_sch`

After `decide_labels` (and before emitting wire blocks):

```python
if use_trace_solver:
    segments = emit_wire_segments(mst, body_bboxes, ...)
    segments = shift_parallel_overlaps(segments)
    label_decisions = decide_labels(...)
    segments = cleanup_segments(segments, body_bboxes)
    # emit (wire ...) blocks from segments
    # emit labels per label_decisions
    # log: count_turns(segments) per net to debug
```

### Tests

New file `kicad_mcp/tests/test_trace_solver_cleanup.py`:

- `test_z_shape_balance` — 3-segment Z with leg off-center
  (e.g., A=(0,0)→(7,0), B=(7,0)→(7,5), C=(7,5)→(10,5)).
  Expected: leg X moves to midpoint of A.left + C.right (=5)
  IF that doesn't cross a body. Result: A=(0,0)→(5,0),
  B=(5,0)→(5,5), C=(5,5)→(10,5).
- `test_z_shape_balance_blocked_by_body` — same fixture but
  with a body at the midpoint X. Expected: leg stays in place.
- `test_collinear_merge` — 2 segments (0,0)→(5,0) and
  (5,0)→(10,0). Expected: merged into (0,0)→(10,0).
- `test_duplicate_dropped` — 2 segments with same endpoints
  + same net. Expected: 1 segment in result.
- `test_reverse_endpoint_duplicate` — segment (0,0)→(5,0) and
  (5,0)→(0,0) — same line, opposite direction. Expected: 1
  segment in result.
- `test_count_turns_per_net` — 3-pin net with L-shape + Z-shape.
  Expected: `count_turns` returns `{net_name: 3}` (one bend on
  L, two on Z).
- `test_no_cleanup_needed_passthrough` — already-clean segments.
  Expected: identical output.
- `test_deterministic_output` — same input twice → same output.

### Export

Update `kicad_mcp/kicad_mcp/authoring/trace_solver/__init__.py`:

```python
from .cleanup import cleanup_segments, count_turns, MAX_CLEANUP_ITERS
```

Plus `__all__`.

## Exit criteria

- All existing tests pass.
- New tests in `test_trace_solver_cleanup.py` pass.
- Solver-off byte-identical: every existing canary stays
  byte-identical with `use_trace_solver=False`.
- Solar_charger with full pipeline (Rounds 1+2+3) on:
  - ERC clean
  - Total segment count after cleanup ≤ MST emit count + 10%
  - No duplicate segments
  - Total bend count drops vs Round 2 baseline
- `cleanup_segments` is pure + deterministic.

## Don't touch

- Round 1/2 modules (`mst_pair_solver.py`,
  `trace_lines_emitter.py`, `overlap_shift.py`,
  `label_placement.py`) — preserve.
- `WireSegment` schema — only consume; don't change.
- The placer — upstream.
- Anything outside `trace_solver/` except `__init__.py` +
  `build_sch` integration call.

## What to return

1. **What landed** — `cleanup_segments` + `count_turns` +
   wire-in.
2. **Test results** — pytest one-line.
3. **Solar_charger metrics**:
   - Segment count before vs after cleanup
   - Duplicate segments removed
   - Z-shapes balanced
   - Total bend count before vs after (via `count_turns`)
4. **Worktree path + branch name** for the merge.
5. **Decision conflicts** if any.

## Final sanity check

- All existing + new tests pass.
- Solver-off canaries byte-identical.
- `git status` shows only intended changes (new `cleanup.py`,
  new test file, `__init__.py` + `build_sch` edits).
- `git diff main` reviewable in under 250 lines.

---

## Companion files referenced

- `design/phase_4d_trace_solver_strategy.md` — strategy + decisions
- `kicad_mcp/kicad_mcp/authoring/trace_solver/` — Rounds 1 + 2
  modules
- `scripts/roundtrip_solar_charger_inference.py` — integration test
- https://github.com/tscircuit/schematic-trace-solver — MIT reference
