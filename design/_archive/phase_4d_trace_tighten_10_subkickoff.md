# Sub-kickoff brief — Phase 4d-trace-tighten-10 (wire-crossing-aware elbow scoring)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-10** — close the
second-biggest visible residual on solar_charger: drawn wires
of net A cross drawn wires of net B at perpendicular
intersections. KiCad treats unjunctioned wire crossings as
electrically separate (so ERC stays clean), but the rendered
schematic looks visually messy — particularly in the dense MCU
region of subsystem_0.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

The trace solver's elbow chooser (`emit_wire_segments`'s scoring
loop) picks the best variant per MST edge using:

```
score = length + bend_penalty_mm * bend_count + body_collision_penalty
```

where `body_collision_penalty` is ∞ if any segment of the
variant crosses a body bbox. **There is no penalty for
crossing other wires.** The U-detour + A* extensions
(tighten-2) only avoid bodies, not other wires.

Result: the MST emits each net independently in (sorted)
order; later nets can choose routes that perpendicular-slice
through earlier nets' wires. On solar_charger this produces
the visible "X" crossings near the MCU pin cluster.

KiCad supports declaring a crossing intentional via the
`is_crossing: bool` field on `WireSegment` (the trace-solver
strategy's Decision #7) — that flag exists today but nothing
sets it. Crossings are just emitted as regular wires that
visually overlap.

## Read in order

1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_solver_shipped.md`
   — context for `emit_wire_segments` and the elbow scoring
   architecture.
2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_shipped.md`
   — tighten-2 (U-detour + A*) extended the scoring; build on
   the same pattern.
3. `design/phase_4d_trace_tighten_strategy.md` — strategy
   doc, especially Locked Decision #7 (`is_crossing` flag).
4. `kicad_mcp/kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
   — `emit_wire_segments`, `_generate_elbow_variants`,
   `_score_variant`. The score formula is the extension point.
5. `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
   `WireSegment.is_crossing` field.

## Deliverables

### Extend `_score_variant` with wire-crossing penalty

In `trace_lines_emitter.py`:

```python
WIRE_CROSSING_PENALTY_MM = 5.0  # one full grid cell worth of cost
```

Modify the variant-scoring loop so that when computing a
candidate variant for an MST edge, the scorer counts
perpendicular crossings with **already-emitted segments of
OTHER nets** and adds `WIRE_CROSSING_PENALTY_MM * crossing_count`
to the variant's score. Same-net segment-touching (legitimate
T-junction at MST internal nodes) does NOT count as a crossing.

The score formula becomes:

```
score = length
      + bend_penalty_mm * bend_count
      + body_collision_penalty
      + WIRE_CROSSING_PENALTY_MM * other_net_crossing_count
```

### Iteration order matters

`emit_wire_segments` processes MST edges in some sort order
(today's order is per-net then by edge). When edge N is being
scored, edges 1..N-1 of OTHER nets are already in the obstacle
map and counted. Edges of THIS net are not yet emitted; they
don't count as obstacles to themselves.

Concretely: maintain a running `emitted_by_other_nets:
list[WireSegment]` index. After each MST edge is emitted, add
its segments to the index keyed by net. When scoring a new edge
for net N, the obstacle pool is `emitted_by_other_nets` minus
this net's prior segments.

This makes order-of-emission matter. Process nets in deterministic
order (alphabetic by net name, then by MST edge index).
Document the chosen order in the module docstring.

### Mark crossings on emit

When the chosen variant has nonzero `other_net_crossing_count`,
set `WireSegment.is_crossing=True` on the segment(s) that
actually cross. This satisfies Locked Decision #7 — the
crossings are declared intentional, not accidental.

The renderer (existing KiCad emission) doesn't render `is_crossing`
specially today, but it's the schema field for "this crossing
is deliberate." Future work could render a hop-over arc; today
the flag is documentation-only but still worth setting.

### Constants module placement

Define `WIRE_CROSSING_PENALTY_MM` alongside the existing
`DEFAULT_BEND_PENALTY_MM` in `trace_lines_emitter.py`. Surface
it via `kicad_mcp.authoring.trace_solver`'s `__init__.py` /
`__all__`.

### Tests

New file `kicad_mcp/tests/test_trace_tighten_wire_crossing.py`:

- `test_2_pin_route_prefers_no_crossing` — fixture with one
  already-emitted horizontal wire blocking the natural L-shape
  for a new edge. Two candidate elbow variants: L-up (crosses
  the obstacle) vs L-down (doesn't). Assert L-down wins.
- `test_crossing_unavoidable_marked_is_crossing` — fixture
  where every variant crosses an obstacle. Verify
  `is_crossing=True` is set on the resulting segments.
- `test_no_self_crossing_penalty` — a 3-pin MST whose two edges
  share an endpoint shouldn't penalize itself. Verify the
  shared endpoint is treated as a junction, not a crossing.
- `test_iteration_order_deterministic` — same input twice →
  same output. Permute net iteration order; verify the chosen
  variant for a net depends only on the global state at scoring
  time, not on randomness.
- `test_score_includes_crossing_penalty` — unit test on
  `_score_variant` directly. Same variant, two obstacle pools
  (one with crossings, one without). Score difference equals
  `WIRE_CROSSING_PENALTY_MM * crossing_count`.
- `test_solver_off_byte_identical_voltage_divider` — solver-off
  canary unchanged.

### Solar_charger benchmark

In the new test file:

- `test_solar_charger_wire_crossings_drop` — full pipeline
  via the canonical benchmark. Count perpendicular wire
  crossings in the emitted .kicad_sch (write a small helper:
  for each segment pair (a, b) on different nets where one is
  horizontal and one is vertical, check if their bbox-intersect
  is a single point and that point sits in the interior of
  BOTH segments). Assert ≤ 10 crossings (baseline today should
  be measured first; target -50%).

### Decision constraints

- Default-off byte-identical preserved.
- Power-net MST + cross-sheet stub emission paths unchanged.
- The 5 baseline elbow variants + U-detour + A* fallback all
  preserve — only the SCORE term changes.
- `WIRE_CROSSING_PENALTY_MM = 5.0` is the proposed default.
  Tune via solar_charger eyeball after first pass; ratio
  against `DEFAULT_BEND_PENALTY_MM = 1.0` matters more than
  absolute value.
- Crossings between segments of the SAME net do not count.
- Crossings at MST T-junctions (legitimate connection points)
  do not count.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solver-off byte-identical canaries preserved.
- Solar_charger parent-project ERC stays ≤ 33 (no regression).
- Solar_charger wire-crossing count drops ≥ 50% vs the
  pre-tighten-10 baseline (measure first; report both numbers).
- Visible eyeball check on subsystem_0 render: fewer X-shape
  crossings in the MCU region.

## Don't touch

- `solve_mst_pairs` — orthogonal. The MST connection topology
  doesn't change; only the segment routing per edge does.
- `shift_parallel_overlaps` / `cleanup_segments` —
  orthogonal post-passes; preserve.
- A* fallback in `astar_router.py` — its obstacle map only
  counts bodies today; extending it to also avoid wires is
  out of scope (recommend follow-up if the residual is dense).
- `is_crossing` semantics in KiCad renderer — we set the flag;
  rendering it is KiCad's job.
- Default-off path.

## What to return

1. **What landed** — score-term extension + iteration-order
   stabilization + `is_crossing` flag setting + (if needed)
   any obstacle-map plumbing.
2. **Test results** — pytest one-line.
3. **Solar_charger metrics**:
   - Wire-crossing count before vs after
   - Total ERC stays ≤ 33
4. **Worktree path + branch** for merge.
5. **Decision conflicts** if any.

## Final sanity check

- All tests pass.
- Solver-off canaries byte-identical.
- `git diff main` reviewable in under 350 lines.

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy
- `kicad_mcp/kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
  — `emit_wire_segments` + `_score_variant`
- `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
  `WireSegment.is_crossing` field
- `scripts/benchmark_solar_charger_tighten.py` — canonical
  benchmark
