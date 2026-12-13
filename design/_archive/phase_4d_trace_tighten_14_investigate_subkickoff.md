# Sub-kickoff brief — Phase 4d-trace-tighten-14-investigate

This brief is handed to a subagent verbatim. Worktree-isolated.

**This is a READ-ONLY investigation slice. Do NOT ship a fix.**
The deliverable is a markdown report. The two prior "ship blind"
slices (tighten-10, tighten-11, tighten-13) all shipped dormant
infrastructure because their briefs assumed a premise that turned
out wrong. tighten-12-investigate broke that pattern and was the
only correct-premise slice. This slice repeats that pattern for
tighten-14.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Background you need (read in order)

1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
   — current state. The header says it all: 10 visible crossings
   remain on solar_charger after tighten-13. The hypothesis is
   that vertical legs come from power-symbol L-detours at
   `sch_writer.py:962-971`. **Your job is to confirm or refute.**
2. `design/phase_4d_trace_tighten_12_investigation_report.md`
   — the working template for this slice. Same shape: enumerate
   each crossing, attribute to a code path, recommend.
3. `kicad_mcp/authoring/sch_writer.py:920-1075` — the power-symbol
   emit block. Key locations:
   - line 934: `wire_pts = [pin_world, sym_pos]` (straight-line case,
     no L-detour)
   - line 962-971: `wire_pts = [pin, (detour_x, pin_y), (detour_x,
     target_y), sym_pos]` (L-detour case — the hypothesis)
   - line 1067: `wires.append(_emit_wire_segment(p1, p2, ...))`
     — direct push to `wires`, bypasses `solver_segments` and
     `emitted_label_stub_segments`.
4. `kicad_mcp/tests/test_trace_tighten_label_wire_aware.py` —
   has `_count_perpendicular_crossings` helper. Reuse.
5. `scripts/benchmark_solar_charger_tighten.py` — benchmark.

## What we believe but haven't confirmed

The post-tighten-13 memory says the 9 subsystem_0 crossings are
horizontal × vertical, and the vertical legs come from
power-symbol L-detours. **This is a hypothesis, not a verified
measurement.** Confirm it directly:

- Enumerate all 10 crossings (9 in subsystem_0, 1 in subsystem_1).
- For each crossing, identify both segments: net, axis, coords.
- For each segment, attribute it to a code path. Power-symbol
  L-detour segments have UUID seeds matching
  `wire/pwr/<net>/<ref>/<pad>/<si>` (line 1070 of sch_writer.py).
  Label-stub segments have seeds like `wire/label/<net>/<ref>/<pad>`,
  `wire/hlabel/...`, `wire/glabel/...`, `wire/labelmid/...`.
  Trace-solver-emitted segments have seeds based on
  `_deterministic_uuid` of MST topology.

## Deliverables (READ-ONLY)

**One file**: `design/phase_4d_trace_tighten_14_investigation_report.md`

Acceptable scratch artifacts (don't merge):
- Temporary `print()` / logger calls in sch_writer.py — REVERT
  before exit, OR keep on a non-merging branch.
- Scratch scripts under `scripts/_investigate_tighten14*.py`.

### Report sections (required)

**1. Reproduction**

- Run `scripts/benchmark_solar_charger_tighten.py --label tighten-14-investigate`
- Quote ERC + per-type breakdown
- Confirm crossing count is 10
- Output dir path

**2. Per-crossing attribution table**

For each of the 10 crossings:

```
Crossing #N:
  sheet: subsystem_0 | subsystem_1
  seg_H: net=X, coords=(x1,y)→(x2,y), source=<code-path>
  seg_V: net=Y, coords=(x,y1)→(x,y2), source=<code-path>
  intersection: (xi, yi)
```

Where `<code-path>` is one of:
- `power-sym-L-detour` (UUID matches `wire/pwr/.../<si>` and the
  segment is part of a 4-point wire_pts polyline)
- `label-stub` (UUID matches `wire/label/.../` etc., default +X stub)
- `label-stub-shortened` (tighten-12-B3 shortened-stub fallback)
- `label-stub-extended` (tighten-12-B3 +X-extension result)
- `solver-drawn` (UUID matches MST output)
- `power-sym-collision-shift` (the lateral adjustment after L-detour
  at line 1031-1051; produces extra `corner` segments)
- `other` — flag explicitly

You can identify by reading the UUIDs from the .kicad_sch and
matching against the emit code's seed strings. If UUID-matching
is too brittle, instrument sch_writer.py with temporary prints
that tag each `wires.append` call with the emit-site source.

**3. Category counts**

Group the 10 by `(seg_H source, seg_V source)`. Expected
categories per the hypothesis:

- `(label-stub, power-sym-L-detour)` — ~9 (the dominant cluster)
- `(label-stub, label-stub)` — should be 0 (horizontal × horizontal
  is impossible; if non-zero, one side is actually vertical and
  the hypothesis is wrong)
- `(solver-drawn, label-stub)` — possibly some, leftover after B3
- Other combinations — flag explicitly

**4. Fix-path recommendation**

Based on the category counts, recommend ONE of:

- **F1**: Register power-symbol L-detour segments into
  `emitted_label_stub_segments` (or a new
  `emitted_power_symbol_segments` list, combined into
  `existing_wires` at the call site). This is the most likely
  fix if the hypothesis holds.

- **F2**: Change the power-symbol L-detour geometry to avoid
  same-X collisions with neighboring label stubs. Look at line
  961: `detour_x = pin_x + PIN_STUB_LENGTH + PLACEMENT_GRID` —
  the existing offset PUSHES the detour past the label-stub
  column to avoid net-merge. But it may still cross perpendicular
  label-stubs on neighboring Y rows. Tune the offset OR pick a
  detour_x based on actual neighbor stubs.

- **F3**: Re-order emission — emit power-symbol L-detours BEFORE
  label stubs (today's order may be label-stubs first). Then the
  label-stubs see the detours in `existing_wires` and can shift.
  Verify today's order.

- **F4**: Something else the data suggests.

The recommendation should be data-justified — quote the
category counts and explain which path closes the most
crossings.

**5. Default-off impact analysis**

For each recommended path, predict whether the change would
affect default-off (`use_trace_solver=False`) byte-identical
canaries. Power-symbol L-detours run regardless of solver mode,
so a change to that emission path WOULD affect default-off
unless gated. The fix needs to be gate-aware. F1 is the most
default-off-safe (it only adds segments to a list that's
consumed by the wire-aware predicate, which only kicks in when
the list is non-empty AND the new check returns True — both
conditions might still be False in default-off mode on
voltage_divider).

**6. Investigation completeness**

- [ ] All 10 crossings identified with H/V coords + net names
- [ ] All 20 segments attributed to a code path
- [ ] Category counts quoted with at least the
  (label-stub, power-sym-L-detour) bucket size
- [ ] Hypothesis (power-sym-L-detour-dominant) confirmed or refuted
- [ ] One fix-path recommendation with data justification
- [ ] Default-off impact analyzed

## What you're allowed to do

- Read any file
- Add scratch instrumentation (temp prints/logger) — revert OR
  non-merging branch
- Run the benchmark
- Run pytest selectors
- Write scratch scripts under `scripts/_investigate_tighten14*.py`

## What you must NOT do

- Modify production code (beyond reverted scratch instrumentation)
- Commit a fix
- Modify `_label_clear_endpoint`, `emitted_label_stub_segments`,
  or anything in the wire-aware predicate path — that's the
  next slice's territory
- Skip the per-crossing attribution to save time

## What to return

1. Path to the report
2. Top-line recommendation (F1/F2/F3/F4) in one sentence
3. Headline metric (e.g. "9 of 10 crossings are
   (label-stub, power-sym-L-detour) — F1 is the fix")
4. Branch name (or "instrumentation reverted, no branch to merge")
5. Any decision conflicts or surprises

## Final sanity check

- Report under 10 minutes of reading
- Every recommendation claim traces to a quoted data point
- Production code untouched on main (verify with
  `git diff main --stat -- kicad_mcp/`)
- Headline contradicts or confirms the post-tighten-13 hypothesis
  explicitly — don't be silent on whether the prior memory was right
