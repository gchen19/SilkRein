# Sub-kickoff brief — K-E-c (overlap-driven label clearance)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **K-E-c** — re-arm the dormant body-clearance
predicate in `_label_clear_endpoint` at `sch_writer.py:153`. The
investigation found 75 of 79 label-on-body overlaps on solar_charger
are caused by a flag-gated empty-list at line 624 that disables the
predicate when `honor_spec_positions=True`. K-E-c changes the gate
from flag-driven to **overlap-driven**: always pass the body bbox
list; trust the predicate to no-op when there's no overlap (clean
round-trip case) and shift when there IS overlap (solar_charger
case).

Expected payoff: solar_charger **79 → ≤ 4 label-body overlaps**
(close 95%). ERC stays ≤ 33. mcu_touch_display + cm5_minima
round-trip canaries preserved.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Critical context

**This is K-E-c, NOT K-E (the original investigation recommendation).**
Original K-E said "drop the gate." But the gate's comment at
`sch_writer.py:618-622` documents a real constraint:

```
# Tighten-3 label-shift only fires for fresh emission. Round-trip
# (honor_spec_positions=True) preserves source label positions
# verbatim — re-emitting at shifted positions breaks
# connectivity-by-name when the extractor re-reads the file
# (caught on mcu_touch_display round-trip).
```

Dropping the gate would re-break that round-trip case. **K-E-c is
the right fix**: pass the obstacle list ALWAYS, but rely on the
existing predicate's "if no overlap, return default" behavior to
preserve clean round-trips by definition. Clean rt: source labels
have no overlap → predicate is no-op → byte-identical output. Dirty
rt (= solar_charger benchmark): labels DO overlap → predicate
shifts → improved render. Same code path, different data.

## Read in order

1. `~/SilkRoute/.claude/worktrees/agent-a8976e01afdb8ef4a/design/phase_4d_keepout_label_body_investigation_report.md`
   (in the investigation worktree; also available via the path
   in main checkout once copied). Especially "Dormant predicate
   confirmed" section + the per-overlap table.
2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
   — current state.
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:614-660` — the
   gate to flip. Specifically:
   - Line 623-625: `label_shift_obstacles = [] if honor_spec_positions else list(sheet_body_bbox_list)`
   - Line 632-656: `label_text_obstacles` collection ALSO gated
     by `if not honor_spec_positions:`. Same fix applies.
4. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:149-330` — the
   predicate itself. Verify it has the "return default if no
   collision" early-out (line 187-188: `if not obstacles and
   not text_obs: return default`).
5. `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
   — find `decide_labels` / `SINGLE_LABEL` anchor selection.
   3 of 79 overlaps come from this path bypassing
   `_label_clear_endpoint` entirely. Investigation report
   section 6 has the call site.
6. `kicad_mcp/tests/test_roundtrip_fidelity.py` —
   mcu_touch_display + other round-trip canaries. THESE
   MUST CONTINUE TO PASS unchanged. If they break, your
   change has broken the round-trip contract.
7. `kicad_mcp/tests/test_phase_4c_text_2.py` (lines 216, 227,
   255, 268), `test_trace_tighten_annotation_dedup.py`,
   `test_trace_tighten_label_wire_aware.py` — other tests
   using `honor_spec_positions=True`. Run them all.

## Deliverables

### 1. Flip the obstacle-list gate

At `sch_writer.py:623-625`, replace:

```python
label_shift_obstacles: list[tuple[float, float, float, float]] = (
    [] if honor_spec_positions else list(sheet_body_bbox_list)
)
```

with:

```python
# Phase 4d-keepout-K-E-c: always pass the body bbox list. The
# predicate at _label_clear_endpoint:152-280 returns the default
# +X endpoint when there's no collision, so clean round-trip
# fixtures (mcu_touch_display, etc) remain byte-identical by
# construction — their labels don't overlap bodies, predicate
# no-ops. Solar_charger benchmark labels DO overlap, predicate
# shifts. Same code path, data-driven divergence.
label_shift_obstacles: list[tuple[float, float, float, float]] = (
    list(sheet_body_bbox_list)
)
```

### 2. Flip the text-obstacle gate

At `sch_writer.py:632-656`, the same `if not honor_spec_positions:`
guard wraps `label_text_obstacles` collection. **Remove the guard**
— always collect reference + value text bboxes. Same overlap-driven
logic: clean rt has no collision, predicate no-ops; solar_charger
has collisions, predicate shifts.

(If you find this introduces a regression on a SPECIFIC round-trip
test, narrow the scope: keep the predicate active but skip the
text-obstacle collection just for that case. But default to
flipping both gates.)

### 3. Route SINGLE_LABEL anchor through clearance

In `kicad_mcp/authoring/trace_solver/label_placement.py`, find the
SINGLE_LABEL decision branch. Per investigation: today the
`decision.anchor` is emitted as-is without going through
`_label_clear_endpoint`. The 3 solar_charger SINGLE_LABEL
overlaps come from there.

Two options:
- (a) Have `decide_labels` itself check overlaps against the
  body-bbox list it already has access to.
- (b) Move the body-bbox check INTO the SINGLE_LABEL emit path in
  `sch_writer.py:830+` (the SINGLE_LABEL branch) by calling
  `_label_clear_endpoint` there with the right args.

(b) is the more obvious fit — reuses the existing function. If
(a) is cleaner architecturally, do (a); justify in the report.

### 4. Tests

Extend or add:

- **`test_solar_charger_label_body_overlap_drop`** (in
  `kicad_mcp/tests/test_trace_tighten_label_wire_aware.py` or
  similar). Reuse the helper from the investigation's scratch
  scripts: enumerate (label, body) pairs that overlap. Target:
  79 → ≤ 4 on solar_charger.
- **mcu_touch_display round-trip canary unchanged**. Run
  `test_roundtrip_fidelity.py` — every test must still pass.
- **voltage_divider byte-identical canary** — must still pass.
- **All `honor_spec_positions=True` tests** in
  `test_phase_4c_text_2.py`, `test_trace_tighten_annotation_dedup.py`,
  `test_trace_tighten_label_wire_aware.py` — must still pass.

### 5. Benchmark

Run `scripts/benchmark_solar_charger_tighten.py --label k-e-c`.
Quote:
- ERC total + per-type breakdown (target: ≤ 33; identical to
  current is ideal)
- Label-body overlap count (79 → ≤ 4 target)
- Output dir path

### Decision constraints

- **mcu_touch_display round-trip MUST PASS UNCHANGED.** This is
  the load-bearing canary; if it breaks, K-E-c is wrong and
  needs different scope.
- **voltage_divider byte-identical** (default-off canary). MUST
  pass.
- ERC stays ≤ 33. Anything new is a bug.
- Label-body overlaps drop ≥ 90% (79 → ≤ 8). 95% (79 → 4) is
  the upper-bound goal.
- DO NOT introduce new flags. The whole point of K-E-c is that
  the existing predicate is data-driven; we just stop hiding
  data from it.
- DO NOT touch the predicate body itself
  (`_label_clear_endpoint`'s inner predicates / extension loop).
  Already correct from tighten-3/5/12.
- DO NOT touch trace_solver internals.

## Exit criteria

- mcu_touch_display round-trip passes unchanged (verify
  byte-equality or test passing — whichever the test enforces).
- voltage_divider byte-identical preserved.
- All `honor_spec_positions=True` tests pass.
- Solar_charger label-body overlaps drop from 79 to ≤ 4 (or
  document why fewer close).
- ERC stays 33.

## Don't touch

- The predicate body (`_label_anchor_inside_body`,
  `_label_midpoint_inside_body`, `_label_text_collides`,
  `_stub_crosses_wire`, +X-extension loop) — all correct.
- Trace solver / cleanup / shift.
- Power-symbol L-detour (tighten-14 territory).
- Upstream keepout / placement / FR.

## What to return

1. Files changed (path + one-line rationale each)
2. pytest summary (one line). Confirm `test_roundtrip_fidelity`
   pass count.
3. Solar_charger metrics: ERC + breakdown, label-body overlap
   count before (79) vs after, output dir
4. Branch + worktree path
5. **mcu_touch_display round-trip status** with rationale
6. Decision conflicts — especially if label-body overlap count
   stays above 8 (suggests predicate-internal issue, not the
   gate alone)

## Final sanity check

- mcu_touch_display round-trip passes
- voltage_divider byte-identical
- `git diff main` reviewable in under 200 lines (this should
  be small — flip 2 gates + 1 SINGLE_LABEL route + 1 test)
- The change is data-driven, no new flags introduced

---

## Companion files referenced

- `kicad_mcp/authoring/sch_writer.py:614-660` — the gate
- `kicad_mcp/authoring/sch_writer.py:149-330` — the predicate
  (don't touch)
- `kicad_mcp/authoring/trace_solver/label_placement.py` —
  SINGLE_LABEL path
- `kicad_mcp/tests/test_roundtrip_fidelity.py` — the load-bearing
  canary
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
- Investigation report (in the prior worktree)
