# Sub-kickoff brief — Phase 4d-trace-tighten-11 (Path A: crossing-aware shift_parallel_overlaps)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-11 Path A** — make
`shift_parallel_overlaps` wire-crossing-aware so the
reconnect-stubs it inserts don't slice through other nets'
wires. This closes the residual visible-crossing cluster on
solar_charger that tighten-10's elbow-scorer pathway can't
reach (the scorer's hard-obstacle treatment already rejects
crossings at MST-edge emit time; the crossings we still see
are introduced *later*, in the parallel-shift post-pass).

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Read in order

1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
   — full diagnosis. Especially the section "Where the 13
   visible crossings actually originate".
2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_solver_shipped.md`
   — overall trace solver context.
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/overlap_shift.py`
   — Path A's target file. The `_pick_shift_sign` helper at
   line ~282 is the natural extension point — it already scores
   candidates against per-axis density (tighten-5). Add a
   second score term for crossing count.
4. `kicad_mcp/kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
   — has `_perpendicular_crosses` (line ~362) and
   `_count_other_net_crossings` (line ~410). Reuse — don't
   reimplement. If you need them in a third module too, promote
   to a shared `trace_solver/_geometry.py` util; otherwise import
   from `trace_lines_emitter` is fine.
5. `kicad_mcp/kicad_mcp/authoring/trace_solver/trace_lines_emitter.py:86`
   — `WIRE_CROSSING_PENALTY_MM = 5.0` constant for reference;
   the shift's penalty should be a DIFFERENT constant (different
   magnitude regime).

## Context

`shift_parallel_overlaps` is a post-MST-emission pass: it
detects pairs of parallel segments that visually overlap and
nudges one of them orthogonally by `PARALLEL_SHIFT_MM = 1.27mm`
(one grid step). The shift adds **reconnect-stubs** at both
endpoints to preserve ERC connectivity (the segment becomes a
Z-shape). These reconnect-stubs are where most of solar_charger's
visible crossings come from — they're inserted by the shift
algorithm without any awareness of other nets' wires running
through the new stub coords.

The existing `_pick_shift_sign` chooses +1 vs -1 (which
orthogonal direction to shift) by scoring against per-axis
density (tighten-5: prefer the clearer side). We extend it to
also count how many crossings each sign would create with
already-emitted segments from OTHER nets.

## Deliverables

### Add `SHIFT_CROSSING_PENALTY_MM` constant

In `overlap_shift.py`, near `PARALLEL_SHIFT_MM`:

```python
# Per-crossing penalty in the orthogonal-sign picker. A
# wire-crossing introduced by the chosen sign costs this many
# "density-equivalent units" against the candidate. 3.0 places
# crossings above two density-bucket co-tenants but below a
# unique-coord placement that's three buckets away — i.e. we'll
# accept up to ~3 parallel co-tenants to avoid a single
# crossing.
SHIFT_CROSSING_PENALTY_MM = 3.0
```

Rationale for 3.0 (don't change without empirical eyeball):
density is integer "co-tenant count"; crossings are integer
"wires we'd slice through". A crossing on the rendered
schematic is visually MORE annoying than a couple of co-located
parallel neighbors (which read as a bus), so weight crossings
higher per-unit. But not so high they dominate density entirely
— that risks shifting onto an empty axis far from the original
position. 3.0 is the natural mid-ratio.

### Extend `_pick_shift_sign` with crossing-awareness

The signature today:

```python
def _pick_shift_sign(
    seg: WireSegment, axis: str, magnitude: int,
    h_density: dict[float, int], v_density: dict[float, int],
) -> int:
```

Extend to:

```python
def _pick_shift_sign(
    seg: WireSegment, axis: str, magnitude: int,
    h_density: dict[float, int], v_density: dict[float, int],
    other_segments: list[WireSegment] | None = None,
) -> int:
```

For each candidate sign (+1, -1):

1. Compute the prospective shifted body coords (same as
   today — used for density bucket lookup).
2. Compute the reconnect-stub coords that would be inserted
   alongside (same as `_shift_segment_with_stubs` produces).
3. Count perpendicular crossings of the (shifted body + both
   stubs) against `other_segments` filtered to **different
   net_name** than `seg`. Use the existing
   `_perpendicular_crosses` predicate from
   `trace_lines_emitter.py`.
4. The total score for that sign is:
   `density_count + SHIFT_CROSSING_PENALTY_MM * crossing_count`
5. Pick the sign with the lower score. Tie-break: today's
   behavior (+1).

The `other_segments` arg is None-default for backwards
compatibility with existing callers / synthetic test fixtures.
When None, the function behaves exactly as today.

### Thread `other_segments` from `shift_parallel_overlaps`

The caller in `shift_parallel_overlaps` (around line ~432) needs
to pass the current `out` list to `_pick_shift_sign`. Subtle
point: `out` includes the loser segment itself. Either pass
`out` and let `_count_other_net_crossings` filter by net_name
(loser's net stays in but won't perpendicular-cross its own
horizontal stub, etc.) — OR pre-filter to `[s for s in out if s
is not loser_seg]`. The simpler call is to pass `out` and trust
the net-name filter; document this in a one-line comment.

### Same-magnitude opposite-sign fallback

In `shift_parallel_overlaps`'s inner loop (around line ~432-459),
there's a "same-magnitude opposite sign" fallback when the
chosen sign collides with an existing segment. That fallback
already uses `_pick_shift_sign`'s recommended-sign-first
ordering. Keep that ordering — i.e. the new crossing-awareness
just changes WHICH sign is "recommended", but the
collision-driven fallback to the opposite sign is preserved.
This means crossing-awareness is an `_pick_shift_sign`-level
change only; the outer loop need not know about it.

### Iteration coupling — don't double-count

The outer pass loops up to `MAX_OVERLAP_SHIFT_ITERS = 6`. Each
pass refreshes `endpoint_count`, `h_density`, `v_density`. The
crossing count for `_pick_shift_sign` is computed on-demand
from `out` — that means within one pass, after segment N is
shifted, its new stubs become obstacles for segment N+1's sign
pick. This is correct (we want that ordering effect — same
guarantee that tighten-10's elbow scorer already establishes).

But: the `_pick_shift_sign` call happens in a `for magnitude in
range(1, MAX_INNER_SHIFT_STEPS + 1)` loop (~line 432). For a
single pair, the same `out` is seen at every magnitude. That's
fine; crossing count doesn't change with magnitude (the shift
direction is what matters, magnitude only changes step
distance which doesn't change which other-net wires would be
crossed).

Tiny perf note: cache the crossing count per sign across
magnitudes if the loop becomes hot. Today it's O(N) per call
which is fine for our segment counts (<2000 typically).

### Tests

New file `kicad_mcp/tests/test_trace_tighten_overlap_crossing.py`:

- `test_pick_shift_sign_prefers_no_crossing_side` — Build a
  fixture where shifting +1 would route the reconnect-stub
  through another net's wire, while shifting -1 wouldn't.
  Assert `_pick_shift_sign` returns `-1`.
- `test_pick_shift_sign_density_still_wins_when_no_crossings` —
  Both signs produce zero crossings; density picks the winner
  (preserves tighten-5 behavior on canaries with no crossings).
- `test_pick_shift_sign_crossings_outweigh_density_at_ratio_3` —
  Direct unit test of the score formula. +1 has 1 crossing + 0
  density; -1 has 0 crossings + 3 density. -1 should still win
  (3 = 3*1 tie, BUT today's tie-break favors +1; ensure new
  scoring still picks -1 when density count exactly matches the
  crossing penalty — adjust assertion based on actual
  tie-break design). Add a clear comment in the test about how
  the tie-break resolves.
- `test_pick_shift_sign_none_other_segments_matches_legacy` —
  Pass `other_segments=None`. Output must match today's
  density-only behavior on the existing tighten-5 canaries.
- `test_shift_parallel_overlaps_threads_other_segments` — A
  fixture with two overlapping pairs (one on each net). After
  `shift_parallel_overlaps`, count cross-net wire crossings in
  the result. Assert that the count is lower than what you'd
  get with `other_segments=None` forced.
- `test_solver_off_byte_identical_voltage_divider` — Solver-off
  canary unchanged. (Same pattern as previous tighten slices.)

### Solar_charger benchmark assertion

Add this test in the new file:

- `test_solar_charger_wire_crossings_drop_from_path_a` — Run
  the full pipeline via `roundtrip_solar_charger_inference.py`
  + `build_multi_sheet_project` with `use_trace_solver=True`.
  Count perpendicular wire crossings in the resulting
  .kicad_sch files (parse the (wire ...) tokens; pair
  horizontal-vs-vertical segments on different nets; check
  interior-point intersections). Assert ≤ 8 crossings
  (target: 13 → ≤ 4, so ≤ 8 leaves margin for the slightly
  different fixture state in tests).

(The benchmark script `scripts/benchmark_solar_charger_tighten.py`
is the canonical way to verify visually + ERC; the test asserts
the metric.)

### Decision constraints

- Default-off byte-identical preserved.
- ERC stays ≤ 33 (no regression vs current).
- Visible wire crossings on solar_charger drop from 13 → ≤ 4
  (target -70%). Measure both numbers via the benchmark and
  report.
- `_pick_shift_sign` signature stays backwards-compatible
  (`other_segments` is optional with `None` default).
- `SHIFT_CROSSING_PENALTY_MM = 3.0` is the proposed default.
  Tune via solar_charger eyeball if first measurement shows
  it's not strong enough OR is too aggressive (e.g. pushes
  shifts onto empty far-away coords). Report final value.
- No changes to `solve_mst_pairs`, `emit_wire_segments`,
  `decide_labels`, `cleanup_segments`, or the legacy stub path
  in `sch_writer.py`. This is Path A; Path B is a separate
  slice if Path A doesn't reach the target.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solver-off byte-identical canaries preserved.
- Solar_charger parent-project ERC stays ≤ 33 (run
  `scripts/benchmark_solar_charger_tighten.py --label
  tighten-11-test` and quote the per-type breakdown).
- Solar_charger visible wire-crossing count drops ≥ 50% vs
  current (the 13 baseline). Quote both numbers.
- Visible eyeball check (you'll have a PNG render): fewer
  X-shape crossings in the MCU region of subsystem_0.

## Don't touch

- `solve_mst_pairs` / `emit_wire_segments` (tighten-10 territory)
- `decide_labels` / `cleanup_segments`
- Legacy label-and-stub path in `sch_writer.py`
- Default-off path — must stay byte-identical

## What to return

1. **What landed** — `_pick_shift_sign` signature extension +
   `SHIFT_CROSSING_PENALTY_MM` constant + caller plumbing
   in `shift_parallel_overlaps`.
2. **Test results** — pytest one-line.
3. **Solar_charger metrics** (via the benchmark):
   - Wire-crossing count before vs after (count both with a
     helper if you don't already have one)
   - Total ERC + per-type breakdown
   - Output directory path for renders.
4. **Worktree path + branch** for merge.
5. **Decision conflicts** if any.

## Final sanity check

- All tests pass.
- Solver-off canaries byte-identical.
- `git diff main` reviewable in under 250 lines (this is a
  much smaller slice than tighten-10).

---

## Companion files referenced

- `kicad_mcp/authoring/trace_solver/overlap_shift.py` (~554 lines today)
- `kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
  — `_perpendicular_crosses` (line ~362),
  `_count_other_net_crossings` (line ~410)
- `scripts/benchmark_solar_charger_tighten.py` — canonical
  benchmark with parent-project ERC
- `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
  — preservation memory written at end of previous session
