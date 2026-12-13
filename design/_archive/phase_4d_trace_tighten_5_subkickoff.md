# Sub-kickoff brief — Phase 4d-trace-tighten-5 (Round 3A, stub-on-bus shift placement)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-5** — bias the
parallel-shift direction so that reconnect-stubs land in clear
bus-free zones rather than crossing other segments.

---

## Permission preflight

Standard allowlist. If denied, stop + report.

## Context

R2A (4d-trace-3) shipped `shift_parallel_overlaps` with
stub-reconnect Z-shape to keep ERC stable. The trade-off is
~152 stub-on-bus crossings on solar_charger — the stubs are
themselves wires that can cross other segments. Pure-shift
would orphan endpoints (~178 ERC errors), so stub-reconnect is
the ERC-stability path; this sub-phase reduces the
collateral crossings.

## Read in order

1. `design/phase_4d_trace_tighten_strategy.md` —
   **§ 4d-trace-tighten-5**.
2. `kicad_mcp/kicad_mcp/authoring/trace_solver/overlap_shift.py`
   — `shift_parallel_overlaps` (the function you'll extend).

## Deliverables

### Density-aware shift direction

In `shift_parallel_overlaps`:

1. After building the per-axis segment index, also build a
   **per-axis density map**: for each Y coord (rounded to the
   grid step), the count of horizontal segments. Same for X.
2. When picking which segment to shift in an overlap pair AND
   which orthogonal direction to shift it:
   - Compute the prospective new coord for each sign (+/-).
   - Score each candidate by the density at the new coord
     (lower density = better).
   - Pick the sign with the lower density.
3. If both signs are equally dense: fall back to existing
   tie-breaker (positive orthogonal).

Algorithm change is purely about the sign choice — iteration
count, max iters, stub-reconnect shape all unchanged.

### Tests

New file `kicad_mcp/tests/test_trace_tighten_shift_density.py`:

- `test_shift_picks_clear_side` — 3 segments: top side has 2
  busy traces, bottom side is clear. Segment to shift picks
  bottom.
- `test_shift_picks_clear_side_inverse` — same fixture mirrored.
- `test_deterministic_output` — same input → same output.
- `test_solar_charger_stub_on_bus_drops` — full pipeline. Assert
  stub-on-bus crossings drop from 152 baseline to ≤ 50.

### Decision constraints

- ERC stability is preserved — stub-reconnect Z-shape unchanged.
- Determinism preserved — density tie-broken consistently.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solar_charger stub-on-bus crossings ≤ 50 (was 152).
- No new ERC errors.
- Solver-off byte-identical preserved.

## Don't touch

- The shift mechanic itself (stub-reconnect Z-shape) — preserve.
- `MAX_OVERLAP_SHIFT_ITERS` — preserve.
- Round 3B's territory (`decide_labels` cluster post-pass) —
  Group B subagent works there.
- Default-off path.

## What to return

1. **What landed** — density-aware sign picker.
2. **Test results** — one-line.
3. **Solar_charger stub-on-bus crossing count before vs after**.
4. **Worktree path + branch** for merge.
5. **Decision conflicts**.

## Final sanity check

- All tests pass.
- `git diff main` reviewable in under 250 lines.

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy
- `kicad_mcp/kicad_mcp/authoring/trace_solver/overlap_shift.py`
  — function to extend
