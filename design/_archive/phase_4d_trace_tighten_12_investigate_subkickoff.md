# Sub-kickoff brief — Phase 4d-trace-tighten-12-investigate

This brief is handed to a subagent verbatim. Worktree-isolated.

**This is a READ-ONLY investigation slice. Do NOT ship a fix.**
The deliverable is a markdown report with data — score
breakdowns, attribution to code paths, and a clear
recommendation on which fix path (B1/B2/B3/B4) the data
supports. The two prior slices (tighten-10, tighten-11) BOTH
shipped dormant infrastructure because they were dispatched
without empirical grounding. This slice exists to break that
pattern.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Background you need

**Read these before doing anything else:**

1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
   — corrected diagnosis (post-tighten-11). Especially the
   "Corrected diagnosis" section and the "tighten-12 candidate
   paths" section listing B1-B4.
2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_solver_shipped.md`
   — overall trace solver architecture.
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
   — `_score_variant` (line ~436), `emit_wire_segments`,
   `_count_other_net_crossings`. Constants:
   `COLLISION_PENALTY_MM` (hard-obstacle penalty),
   `WIRE_CROSSING_PENALTY_MM = 5.0` (soft, from tighten-10),
   `TEXT_COLLISION_PENALTY_MM` (soft, for text annotations).
4. `kicad_mcp/kicad_mcp/authoring/trace_solver/cleanup.py` /
   `cleanup_segments` — the merge-on-collinear post-pass.
5. `kicad_mcp/kicad_mcp/authoring/trace_solver/astar_router.py`
   — A* fallback used when all elbow variants collide hard.
6. `scripts/benchmark_solar_charger_tighten.py` — canonical
   benchmark, writes to `renders/phase_4d_trace_tighten/<label>/`.

## What we know going in

- Solar_charger has 13 visible perpendicular wire crossings
  on different nets in the trace-solver-on output: 12 in
  subsystem_0, 1 in subsystem_1.
- All 13 are long×long (both segments > 2 grid steps).
- Bypassing `shift_parallel_overlaps` entirely yields the SAME
  13 — the post-pass introduces zero of them.
- The tighten-10 metric was: 4239 `_score_variant` calls;
  2206 calls with `n_cross > 0`; **0 calls** where `n_cross > 0
  AND n_hard == 0`. So the soft wire-crossing penalty exists in
  the score but never differentiates within the body-collision-free
  tier (because that tier was empty for crossings).
- Either: (i) the elbow scorer is forced — no crossing-free
  variant existed for the MST edge that produced the crossing;
  (ii) the picker is indifferent — multiple variants tied on
  `n_hard`, and the tighten-10 cross penalty wasn't enough; OR
  (iii) the crossings are not from `_score_variant` at all
  — they're from `cleanup_segments` merging segments
  post-hoc, or from A* fallback running without wire-obstacle
  awareness.

## Deliverables (READ-ONLY — no source code changes)

**One file**: `design/phase_4d_trace_tighten_12_investigation_report.md`

Contents specified below. Do NOT modify
`trace_lines_emitter.py` / `cleanup.py` / `astar_router.py` /
`overlap_shift.py` / `sch_writer.py` except for **scratch
instrumentation** that you revert before exiting (or keep on a
branch that does NOT merge to main). Acceptable instrumentation
patterns:

- Add temporary `print(...)` / `logger.debug(...)` calls inside
  `_score_variant` and `emit_wire_segments` that dump
  per-call score breakdowns to a side-channel (stderr or a tmp
  log file). REVERT BEFORE EXIT.
- Add a temporary diagnostic script under `scripts/_investigate_*.py`
  that runs the solar_charger benchmark and dumps the metrics
  you need. Acceptable to keep this script in the branch (just
  don't merge it to main — leave it as scratch).

**Report sections (required)**:

### 1. Reproduction & crossing identification

- Run `scripts/benchmark_solar_charger_tighten.py --label tighten-12-investigate`
- Quote: total ERC, per-type breakdown, output directory
- Write a small helper (or reuse from tighten-10's test file)
  to enumerate the 13 crossings. For each crossing, record:
  ```
  Crossing #N:
    sheet: subsystem_0 | subsystem_1
    seg_a: net=X, axis=horizontal, coords=(x1,y1)→(x2,y2)
    seg_b: net=Y, axis=vertical,   coords=(x3,y3)→(x4,y4)
    intersection_point: (xi, yi)
  ```
  Quote ALL 13 in a table. Use net names from
  the solar_charger spec.

### 2. Attribution — which code path emitted each crossing?

For each of the 13, determine:
- Which MST edge (net_name + endpoint pin refs) produced
  `seg_a`? Same for `seg_b`?
- Was the winning variant from the standard elbow set (5
  variants), the U-detour set, or A* fallback?
- For the elbow case: quote the `_score_variant` breakdown of
  the winning variant + the runner-up: length, bends, n_hard,
  n_soft, n_cross. Identify whether the runner-up had:
  - Same `n_hard`, lower `n_cross` → **indifferent** (a fix
    that adds OTHER penalty terms or relaxes hard-obstacle
    could rescue this)
  - Higher `n_hard` and lower `n_cross` → **forced** (the
    only crossing-free variants had body collisions; tighten-10
    correctly preferred the picked variant)
  - No alternative emitted at all → **no-alternatives** (the
    A* fallback path)
- For the A*-fallback case: was the obstacle map limited to
  body bboxes only? If yes, this is the B1 candidate.

Group the 13 into the three categories and quote counts.

### 3. cleanup_segments analysis

Does `cleanup_segments` introduce new crossings as it merges
collinear segments? Test: run the pipeline twice — once with
`cleanup_segments` enabled (today's default) and once with it
no-op'd. Count crossings in each. If the cleaned version has
MORE crossings than the un-cleaned, B3 (post-emission
eliminator) becomes more attractive.

### 4. Iteration order analysis

What order are MST edges processed today? Quote the iteration
order code (where in `emit_wire_segments`). For the 13
crossings, identify: was `seg_a` emitted before or after
`seg_b` chronologically? If `seg_a` was emitted later AND
`seg_a` is the shorter edge of the pair, then **B4
(longest-first global order)** would likely help — `seg_b`
would have claimed space first, `seg_a` could route around.

### 5. Recommendation

Based on the category breakdown:
- If >50% indifferent → B2 (relax hard-obstacle for some
  body region) is the highest-leverage fix
- If >50% no-alternatives via A* → B1 (A* obstacle extension)
- If >50% from `cleanup_segments` merge → B3 (post-eliminator)
- If >50% iteration-order-sensitive → B4 (longest-first)

Recommend the top ONE path with quoted-data justification.
Don't hedge — pick the path that gets the most leverage from
the data. Mention secondary paths only if a single fix won't
close the whole 13.

### 6. Investigation completeness checks

- [ ] All 13 crossings identified with coords + net names
- [ ] All 13 attributed to a code path (elbow, U-detour, A*,
  cleanup, or shift — though shift is ruled out by prior
  measurement, confirm)
- [ ] Score breakdowns quoted for at least 5 representative
  crossings (no need to dump all 13 if they cluster)
- [ ] cleanup_segments contribution measured (count delta)
- [ ] Iteration order documented
- [ ] One clear recommendation, with data justification

## What you're allowed to do

- Read any file in the repo.
- Add temporary instrumentation (prints / logger calls) to
  trace_solver modules — REVERT or keep on a non-merging
  branch.
- Run the benchmark as many times as needed.
- Run any pytest selector.
- Write scratch scripts under `scripts/_investigate_*.py` —
  don't merge.

## What you must NOT do

- **Do not modify production code beyond scratch instrumentation.**
  No new constants, no new helpers in production modules, no
  signature changes. The deliverable is the report.
- **Do not commit a "fix"** — even if you see the answer
  obviously. Future user dispatches the fix slice based on
  your report.
- **Do not modify `shift_parallel_overlaps` / `_pick_shift_sign`** —
  tighten-11 shipped that; it's confirmed dormant; don't
  re-investigate.

## What to return

1. Path to the report file
2. Top-line recommendation (B1, B2, B3, or B4) in one sentence
3. Headline metric (e.g. "12 of 13 crossings are indifferent
   variant ties — B2 is the high-leverage fix")
4. Branch name (or note "instrumentation reverted, no branch
   to merge")
5. Any decision conflicts or surprises

## Final sanity check

- Report is reviewable in under 10 minutes
- Every claim in the recommendation traces to a quoted data
  point in the report
- Production code is unchanged on main (verify with `git diff
  main --stat -- kicad_mcp/`)

---

## Companion files referenced

- `kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
  — `_score_variant`, `emit_wire_segments`
- `kicad_mcp/authoring/trace_solver/cleanup.py` — `cleanup_segments`
- `kicad_mcp/authoring/trace_solver/astar_router.py` — A*
  fallback
- `kicad_mcp/tests/test_trace_tighten_wire_crossing.py` — has
  `_count_perpendicular_crossings` helper to reuse
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
- `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
  — corrected diagnosis + B1-B4 candidate paths
