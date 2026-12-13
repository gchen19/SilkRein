# Sub-kickoff brief — Phase 4d-trace-tighten-2 (Round 2A, detour-aware elbow chooser)

This brief is handed to a subagent verbatim. Worktree-isolated.

**Scope note (2026-04-29):** this brief originally bundled
sub-phase 3 (degenerate-coordinate handling) with sub-phase 2.
Sub-phase 3 has already shipped on main as part of Round 1
v2 (commits `80798fa` + follow-up `49392f0`). This brief is
now **sub-phase 2 only** — detour-aware elbow chooser.

You are implementing **Phase 4d-trace-tighten-2** — extend the
elbow chooser with U-shape detours and an optional micro-A*
fallback to eliminate "couldn't avoid hard obstacles" warnings
on solar_charger.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

Solar_charger today's full-pipeline run still emits ~5
collision-fallback warnings from `emit_wire_segments`'s elbow
chooser:

- `R2.2 → R3.1 (net Net-(J7-Pad1))`
- `R1.1 → U3.4 (net Net-(R1-Pad1))`
- `D5.1 → R29.1 (net Net-(D5-Pad1))`
- `C6.1 → J3.1 (net +BATT)`
- `C1.1 → TP5.1 (net +VDC)`

Each of these is a 2-pin trace where all 5 baseline variants
(straight, L×2, Z×2) collide with a body bbox. The current
fallback emits a straight line + `warnings.warn`. Adding
U-shape detours (route around an obstacle's top/bottom or
left/right edge) should close most of these without needing
the micro-A* fallback. A* is the last-resort safety net.

## Read in order

1. `design/phase_4d_trace_tighten_strategy.md` —
   **§ 4d-trace-tighten-2** for the implementation sketch.
2. `kicad_mcp/kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
   — the existing elbow chooser
   (`_generate_elbow_variants`, scoring loop).
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
   `WireSegment`, `PinAnchor`, `TraceEdge`.

## Deliverables

### Extend `_generate_elbow_variants` with U-shape detours

In `trace_lines_emitter.py`, add 4 U-shape variants after the
existing 5 (straight, L×2, Z×2):

- **U-up**: 3-segment route up-and-over the obstacle's top edge.
  - Pin A → up to `Y_top = max(obstacle.y1, max(a.y, b.y)) + CLEARANCE_MM`
  - across to Pin B's column
  - down to Pin B
- **U-down**: 3-segment route under the obstacle's bottom edge.
  - Pin A → down to `Y_bot = min(obstacle.y0, min(a.y, b.y)) - CLEARANCE_MM`
  - across to Pin B's column
  - up to Pin B
- **U-left** / **U-right**: symmetric variants for vertical
  primary axis.

Constants:

```python
DETOUR_CLEARANCE_MM = 2.54  # one grid step beyond the obstacle edge
```

The U-detour generator needs the body bbox list (currently
passed to the scoring step but not to the variant generator).
Thread `body_bboxes` into `_generate_elbow_variants` so it can
compute `Y_top` / `Y_bot` etc. relative to the obstacles
actually in the way. Use the union bbox of all obstacles
between the two pins (not just the first one) so a single
U-detour clears multiple bodies.

Score each U-detour with the same formula as the baseline
variants:
- length + `bend_penalty_mm * bend_count` + body-collision
  penalty
- U-detours have 2 bends each (one more than L, one fewer than
  Z)

Pick lowest among all 9 candidates. **No behavior change for
nets where straight or L variants already win** — the U-detour
adds candidates, doesn't change scoring.

### Micro-A* fallback

When all 9 baselines + U-detours score `body_collision_penalty`
> 0 (i.e., none clear), invoke a 1.27mm grid A* through the
bounding box of the two pin anchors expanded by
`A_STAR_BBOX_PAD_MM = 20`.

```python
A_STAR_BBOX_PAD_MM = 20.0
MAX_A_STAR_NODES = 500
A_STAR_GRID_MM = 1.27  # KiCad's standard grid step
```

A* node cost: Manhattan distance to goal + `bend_penalty_mm *
total_bends_so_far`. Edge cost: grid step (1.27 mm). Obstacles:
the body bbox list (any grid node that falls inside any bbox is
impassable).

Returns `list[WireSegment]` for the path + total bend count;
if A* exhausts `MAX_A_STAR_NODES` without finding a route:
emit best-effort straight + `warnings.warn` (existing behavior).

**New helper module**:
`kicad_mcp/kicad_mcp/authoring/trace_solver/astar_router.py`.

Keep it standalone + pure:

```python
def astar_route(
    a: tuple[float, float],
    b: tuple[float, float],
    body_bboxes: list[tuple[float, float, float, float]],
    *,
    grid_mm: float = A_STAR_GRID_MM,
    bbox_pad_mm: float = A_STAR_BBOX_PAD_MM,
    max_nodes: int = MAX_A_STAR_NODES,
    bend_penalty_mm: float = 1.0,
) -> Optional[list[WireSegment]]: ...
```

Returns `None` when no route found.

### Tests

New file `kicad_mcp/tests/test_trace_solver_detour.py`:

- `test_u_up_when_obstacle_in_l_path` — 2-pin connection at
  (0, 0) → (20, 0); body bbox at (8, -2, 12, 2) blocks
  straight; L variants also blocked because the body extends
  beyond the corner; U-up succeeds at `Y_top = 4.54` (≈2 +
  CLEARANCE).
- `test_u_down_when_obstacle_above_l_path` — symmetric.
- `test_u_left_when_vertical_primary_axis` — pins at (0, 0) →
  (0, 20); body blocks straight; U-left routes via `X_left`.
- `test_u_detour_scored_against_baseline` — fixture where both
  L and U-up clear: assert L wins on the score (shorter +
  fewer bends).
- `test_a_star_fallback_on_all_blocked` — 2-pin connection
  with a maze of bbox obstacles such that all 9 variants
  collide. A* finds a route. Returned segments have all
  endpoints on grid.
- `test_a_star_bails_at_max_nodes` — pathological maze that
  exhausts the node cap. Expect `warnings.warn` + best-effort
  straight fallback.
- `test_deterministic_output` — same input twice → same output
  for both the elbow chooser and A*.
- `test_solver_off_byte_identical_voltage_divider` — solver-off
  emission unchanged.

### Solar_charger benchmark

In `test_trace_solver_detour.py`:

- `test_solar_charger_no_collision_fallback` — full pipeline
  (mirror the `test_solar_charger_label_drop_from_coincident_suppression`
  skipif pattern in `test_trace_solver_degenerate.py`). Run the
  full pipeline + capture warnings; assert zero
  "couldn't avoid hard obstacles; falling back to labels"
  warnings.

### Export

Update `kicad_mcp/kicad_mcp/authoring/trace_solver/__init__.py`:

```python
from .astar_router import (
    astar_route,
    A_STAR_BBOX_PAD_MM, MAX_A_STAR_NODES, A_STAR_GRID_MM,
)
```

Plus `__all__`.

## Exit criteria

- All existing tests pass (currently 549 on main; you should
  land at 549 + your new tests).
- New tests pass.
- Solver-off byte-identical canaries preserved
  (voltage_divider, rc_filter, parallel_3, two_stage_lpf,
  role_grammar_minimal).
- Solar_charger:
  - **Zero "couldn't avoid hard obstacles" warnings** (was 5
    on today's full pipeline).
  - No new ERC categories introduced (current baseline 106
    total ERC; should stay ≤ 106).

## Don't touch

- The 5 baseline elbow variants — extend, don't replace.
- The body-collision penalty scoring — preserve.
- `solve_mst_pairs` — Round 1's work; preserve.
- `decide_labels` — Round 1's work; preserve.
- `shift_parallel_overlaps` / `cleanup_segments` — orthogonal.
- Default-off (`use_trace_solver=False`) path — must stay
  byte-identical.
- Round 2B's territory (`build_multi_sheet_project` root-sheet
  emitter) — Group B subagent works there.

## What to return

1. **What landed** — U-detour variants + A* router + wire-in.
2. **Test results** — pytest one-line summary.
3. **Solar_charger metrics**:
   - Collision-fallback warning count before vs after (target 0)
   - Total ERC count (should stay ≤ 106)
   - A* invocation count (how often the fallback fires)
4. **Worktree path + branch name** for merge.
5. **Decision conflicts** if any.

## Final sanity check

- All tests pass.
- Solver-off canaries byte-identical.
- `git status` shows only intended changes.
- `git diff main` reviewable in under 600 lines.

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy
- `kicad_mcp/kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
  — extension point
- `/tmp/pmars_solar_charger_v2.py` — orchestrator's reference
  benchmark script
