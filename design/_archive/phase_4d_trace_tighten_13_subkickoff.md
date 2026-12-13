# Sub-kickoff brief — Phase 4d-trace-tighten-13 (label-stub-vs-stub awareness)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-13** — close the
remaining solar_charger wire-crossings that tighten-12 B3-reframed
left on the table. After B3 shipped, solar_charger sits at **10
visible crossings (was 13, −23%)**. The remaining 10 are invisible
to B3's new wire-crossing predicate because:

- ~5 are **label-stub × label-stub** — neither side appears in
  `solver_segments`, so B3's predicate is blind to them.
- ~4 are **second-emission** — a drawn-trace wire exists at decision
  time, but a LATER stub on the same row crosses an EARLIER stub
  that the earlier stub's check predated.

The fix lives in the same function (`_label_clear_endpoint`) and
mirrors the existing `label_stub_index` pattern at
`sch_writer.py:770` (the power-symbol path's coord-set).

Expected payoff: **10 → ≤ 2 crossings.** ERC stays ≤ 33.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Read in order

1. `~/SilkRoute/design/phase_4d_trace_tighten_12_investigation_report.md`
   — full diagnosis. Read sections 2 (per-crossing attribution),
   5 (recommendation), and "Surprises".
2. `~/SilkRoute/design/phase_4d_trace_tighten_12_B3_subkickoff.md`
   — the brief B3 implemented. Background on `_label_clear_endpoint`.
3. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
   — current state. Quote the "13 → 10" result + the two
   residual clusters (label-stub × label-stub; second-emission).
4. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:149-330`
   — current `_label_clear_endpoint` after B3 (+ shortened-stub
   fallback). The new predicate to add lives alongside the existing
   `_stub_crosses_wire`.
5. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:770-779` — the
   existing `label_stub_index` pattern for power-symbol path. Same
   shape, different consumer.
6. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:780-1230` — the
   four call sites of `_label_clear_endpoint` (lines ~832, ~1140,
   ~1169, ~1226 after B3 — verify with grep, line numbers shifted
   from B3's edits).

## What's missing in B3

B3 added `existing_wires: Optional[list]` (`trace_solver.WireSegment`
elements) — but this only contains DRAWN-TRACE wires from the
solver. Label-fallback stubs emitted moments earlier by the same
call site are NOT in this list.

Concretely: for net A's pin (pad=1), `_label_clear_endpoint` runs and
emits stub_end1. For net B's pin (pad=2) on the same Y-row,
`_label_clear_endpoint` runs next and chooses stub_end2. The wires
the function checks are `solver_segments`, which doesn't contain
the stub_end1 segment because B3 didn't add it.

## Deliverables

### 1. Build a running `emitted_label_stub_segments` list

In `build_sch`, alongside the existing `emitted_label_bboxes: list`
declared at line ~551:

```python
# Phase 4d-trace-tighten-13: track every emitted label-stub
# SEGMENT (not just its bbox) so subsequent _label_clear_endpoint
# calls can dodge already-placed stubs. Analogous to the existing
# label_stub_index (line ~770) which is point-set for power-symbol
# placement; this is segment-list for wire-crossing detection.
emitted_label_stub_segments: list = []  # list[trace_solver.WireSegment]-shape
```

Don't reuse `solver_segments` (that list comes from the trace
solver and shouldn't grow at sch_writer time). Build a parallel list.

### 2. Append each emitted stub to the list

At all 4 `_label_clear_endpoint` call sites (the per-pin label
branches), AFTER computing `stub_end` and BEFORE appending the
wire to `wires`, also append a `WireSegment`-shape record to
`emitted_label_stub_segments`:

```python
from kicad_mcp.authoring.trace_solver.types import WireSegment

# ... existing call site after B3 ...
stub_end = _label_clear_endpoint(
    pin_world, n.name, label_shift_obstacles,
    own_ref_bbox=sheet_body_bboxes.get(ref),
    text_obstacles=emitted_label_bboxes if not honor_spec_positions else None,
    existing_wires=solver_segments + emitted_label_stub_segments,  # combined obstacles
)
emitted_label_stub_segments.append(
    WireSegment(
        a=pin_world, b=stub_end,
        net_name=n.name,
        # use a sentinel for fields the dataclass requires — segment-
        # level WireSegment fields like is_crossing/route_strategy don't
        # need to be set since the consumer (_stub_crosses_wire) only
        # uses a, b, and net_name.
    )
)
```

(Verify the `WireSegment` dataclass minimum-required fields. If the
constructor has more required positional args, fill them with defaults
that mirror what the trace solver would set for a "manually-emitted
label-stub" segment. Check `trace_solver/types.py`.)

The KEY insight: `existing_wires=solver_segments + emitted_label_stub_segments`
gives `_label_clear_endpoint` visibility into BOTH classes of
obstacles. No new function signature needed — just feed it more data
from the call site.

### 3. Order-of-emission matters

Each call appends to the list AFTER computing its own stub_end.
That means stub N+1 sees stub N as an obstacle, but stub N didn't
see stub N+1 (correct — stub N+1 didn't exist yet).

This is the SAME ordering rule that tighten-10 established for the
elbow scorer. Document it in a one-line comment at the call site.

### 4. Second-emission re-check (the harder half)

For the second-emission cluster (~4 of 10): even with the
`emitted_label_stub_segments` list growing, sometimes the FIRST stub
gets placed at a position that a LATER stub then crosses. The first
stub's check predates the obstacle.

Two approaches:

**Approach A (re-check pass):** After all 4 call sites have run,
do a final pass over `emitted_label_stub_segments` checking each
stub against ALL OTHERS (now-complete list) and re-emit shortened
or extended versions for any that conflict. **Risk:** changes wire
geometry post-emission which could invalidate `wires` and
`emitted_label_bboxes`. Surgical re-write needed.

**Approach B (priority ordering):** Process pin-side label emissions
in deterministic priority order — e.g. by pin coord (X then Y) so
adjacent stubs see each other consistently. May or may not help
because the "natural" iteration order may already be tight.

**Approach C (skip the second-emission cluster):** B3 + the new
list-extension closes ~5 (the label-stub×label-stub cluster).
Accept the remaining ~4 as residual, target 10 → ≤ 5.

**Recommend Approach C for this slice.** Document Approach A as
follow-up if ≤ 2 is the eventual target. Don't over-engineer in one
slice.

If after measuring Approach C still misses the ≤ 5 target, fall
back and try Approach A (the re-check pass) — but be careful: any
wire-geometry change must be paired with an
`emitted_label_bboxes` update.

### 5. Tests

Extend `kicad_mcp/tests/test_trace_tighten_label_wire_aware.py`
with:

- `test_label_stub_dodges_earlier_emitted_stub` — fixture: two
  nets, both label-fallback, pin coords on adjacent Y rows. After
  first call, the second call sees the first's stub in
  `existing_wires` and either shortens or extends past.
- `test_solar_charger_wire_crossings_drop_v2` — full pipeline.
  Update the existing `test_solar_charger_wire_crossings_drop`
  assertion or add new. Target: 10 → ≤ 5 (Approach C). If your
  measurement shows ≤ 3 you can tighten; document the actual
  number.
- `test_solver_off_byte_identical_voltage_divider` — Voltage_divider
  is already byte-identical via B3. Verify still true (the new list
  is empty in default-off mode... wait, NO, default-off still emits
  label-stubs via the same path. The new list will grow. Check if
  voltage_divider has any cross-net stub pairs — if not, the
  predicate is no-op and byte-identical is preserved. If it does,
  the geometry changes. Investigate before claiming byte-identical;
  if not preserved, document why and accept it for the canary
  (default-off solver path includes label emission and B3 already
  modified it).

### 6. Benchmark

Run `scripts/benchmark_solar_charger_tighten.py --label tighten-13`
and quote:
- ERC total + per-type breakdown (target: ≤ 33)
- Crossing count (target: 10 → ≤ 5)
- Output dir

### Decision constraints

- Don't change the `_label_clear_endpoint` signature — just feed
  it more data via `existing_wires`.
- Don't touch the trace solver or `_score_variant` etc.
- Don't touch the existing `label_stub_index` (the power-symbol
  path's coord-set). That's a different consumer.
- Don't touch upstream keepout (root cause but out of scope; see
  the investigation §"Surprises" item 4).
- If Approach A is needed, gate any post-emission rewrite behind
  `use_trace_solver=True` so default-off canaries are unaffected.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Default-off canary status documented (preserved or not, with
  rationale).
- Solar_charger ERC ≤ 33 (no regression).
- Solar_charger crossings 10 → ≤ 5 (Approach C) or 10 → ≤ 2
  (Approach A if you went there).

## Don't touch

- `_perpendicular_crosses`, `WIRE_CROSSING_PENALTY_MM`,
  `_score_variant`, `emit_wire_segments`, `cleanup_segments` —
  upstream of this slice.
- `shift_parallel_overlaps`, `_pick_shift_sign` — tighten-11
  territory.
- Existing `label_stub_index` (line ~770) and `power_sym_index`
  (line ~787) — different consumers.
- Upstream keepout / placement.

## What to return

1. **What landed** — list declaration + 4 call-site list-extends
   + signature-level changes if any.
2. **Test results** — pytest one-line.
3. **Solar_charger metrics**:
   - ERC + per-type breakdown
   - Crossing count before (10) vs after
   - Output dir path
4. **Worktree path + branch** for merge.
5. **Default-off byte-identical status** — preserved? Explain.
6. **Decision conflicts** if any — especially if the
   `emitted_label_stub_segments` list reveals that the
   label-stub×label-stub cluster isn't ~5 but some other number,
   or if Approach C undershoots and you need Approach A.

## Final sanity check

- All tests pass.
- `git diff main` reviewable in under 200 lines (this is a
  smaller slice than B3-reframed).
- Default-off behavior documented explicitly.

---

## Companion files referenced

- `kicad_mcp/authoring/sch_writer.py:149-330` — `_label_clear_endpoint`
  after B3
- `kicad_mcp/authoring/sch_writer.py:770-790` — `label_stub_index`
  pattern (reference, don't reuse)
- `kicad_mcp/authoring/trace_solver/types.py` — `WireSegment` dataclass
- `kicad_mcp/tests/test_trace_tighten_label_wire_aware.py` — test file
  to extend
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
- `design/phase_4d_trace_tighten_12_investigation_report.md` —
  investigation
- `design/phase_4d_trace_tighten_12_B3_subkickoff.md` — B3 brief
