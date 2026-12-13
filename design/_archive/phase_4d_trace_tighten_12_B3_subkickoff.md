# Sub-kickoff brief — Phase 4d-trace-tighten-12 B3-reframed (wire-aware _label_clear_endpoint)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **B3-reframed** — extend the label-fallback
path's `_label_clear_endpoint` to dodge already-emitted
drawn-trace wires alongside the body/text obstacles it
already handles. This is the fix path the tighten-12
investigation recommended after the prior mental model
(reconnect-stubs / elbow-scorer) was disproven on real fixtures.

The expected payoff: solar_charger visible wire-crossings
**13 → ≤ 4** (close ≥ 70%). ERC stays ≤ 33.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Read in order

1. `~/SilkRoute/design/phase_4d_trace_tighten_12_investigation_report.md`
   — full investigation with score breakdowns, per-crossing
   attribution, and the exact reframing of B3. Especially
   sections "5. Recommendation" and "Surprises".
2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
   — context on why the two prior slices were dormant.
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:140-270`
   — `_label_clear_endpoint` (signature + extension loop +
   four inner predicates). This is THE target function.
4. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:438-680`
   — `build_sch`'s solver section. Note `solver_segments` at
   line 440 is empty when `use_trace_solver=False` (this is
   what preserves the default-off byte-identical contract for
   free — the new wire check is a no-op when the list is
   empty).
5. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:780-1200`
   — the FOUR call sites of `_label_clear_endpoint`:
   - line ~782 (PER_PIN_LABEL drawn-fallback branch — failed-net case)
   - line ~1091 (hierarchical label branch)
   - line ~1119 (global label branch)
   - line ~1175 (plain label branch)
   All four pass the same shape; threading
   `existing_wires=solver_segments` everywhere is mechanical.
6. `kicad_mcp/authoring/trace_solver/trace_lines_emitter.py:362`
   — `_perpendicular_crosses(seg_a, seg_b)`. Reuse this
   predicate; do NOT reimplement. Import from
   `trace_solver.trace_lines_emitter` or promote to
   `trace_solver/_geometry.py` if a third caller emerges.

## Why this is high-leverage (from the investigation)

- 0 of 13 solar_charger crossings are between two clean drawn-traces.
- 13 of 13 involve ≥ 1 label-fallback stub from a FAILED net.
- 34/100 nets fail to draw and fall back to labels (root cause is
  upstream keepout — out of scope here).
- `_label_clear_endpoint` already extends +X by 2.54 mm steps up
  to `_LABEL_DETOUR_MAX_MM = 15.0` to dodge bodies + text. The
  loop trivially extends to also dodge wires.
- Default-off byte-identical is free: `solver_segments` is empty
  when `use_trace_solver=False`.

## Deliverables

### 1. Extend `_label_clear_endpoint` signature

Add a new kwarg matching the existing pattern:

```python
def _label_clear_endpoint(
    pin_world: tuple[float, float],
    label_text: str,
    body_bboxes: list[tuple[float, float, float, float]],
    *,
    own_ref_bbox: Optional[tuple[float, float, float, float]] = None,
    font_size_mm: float = 1.27,
    base_stub_length: float = PIN_STUB_LENGTH,
    text_obstacles: Optional[list[tuple[float, float, float, float]]] = None,
    existing_wires: Optional[list] = None,  # list[trace_solver.WireSegment]
) -> tuple[float, float]:
```

- `existing_wires=None` default preserves every legacy caller
  byte-identical.
- The type annotation is `Optional[list]` (avoid circular import
  from trace_solver; document the element type in a one-line
  comment).
- If the list is None or empty, the new wire-crossing check is
  a no-op.

### 2. Add `_wire_crosses` inner predicate

Alongside `_label_anchor_inside_body`, `_label_midpoint_inside_body`,
`_label_text_collides`, add:

```python
def _stub_crosses_wire(anchor: tuple[float, float]) -> bool:
    """True iff the stub from ``pin_world`` to ``anchor`` would
    perpendicular-cross any segment of a DIFFERENT net in
    ``existing_wires``.

    The stub is horizontal (default +X direction); any
    already-emitted vertical wire on a different net whose
    interior intersects the stub's interior counts. Vertical
    wires from the SAME net (rare in the legacy path but possible
    via cross-sheet bonding) don't count.
    """
    if not existing_wires:
        return False
    stub_seg = (pin_world, anchor)
    for w in existing_wires:
        # Same-net wires can legitimately touch (label-stub T-junctions
        # onto a drawn-trace of the same net). Don't count those.
        if w.net_name == label_text:
            continue
        if _perpendicular_crosses(stub_seg, (w.a, w.b)):
            return True
    return False
```

Then include it in `_collides`:

```python
def _collides(anchor: tuple[float, float]) -> bool:
    return (_label_anchor_inside_body(anchor)
            or _label_midpoint_inside_body(anchor)
            or _label_text_collides(anchor)
            or _stub_crosses_wire(anchor))
```

The existing +X extension loop now also dodges wires automatically.

### 3. Thread `solver_segments` through the 4 call sites

Lines 782, 1091, 1119, 1175 in `sch_writer.py`. At each, add:

```python
existing_wires=solver_segments,
```

Mechanical change; all four call sites are inside `build_sch`
where `solver_segments` is in scope. Keep `solver_segments` as
the parameter name at the call site for clarity even though the
function-side kwarg is `existing_wires`.

### 4. Import `_perpendicular_crosses`

At the top of `sch_writer.py` (or wherever the existing
trace_solver imports live), add:

```python
from kicad_mcp.authoring.trace_solver.trace_lines_emitter import (
    _perpendicular_crosses,
)
```

If `_perpendicular_crosses` is private (leading `_`) and the
trace_solver `__init__.py` doesn't export it, either:
- (a) Add it to `__all__` in
  `kicad_mcp/authoring/trace_solver/__init__.py` and rename to
  `perpendicular_crosses` (no leading underscore — same pattern
  tighten-11 used for `SHIFT_CROSSING_PENALTY_MM`); OR
- (b) Promote to `kicad_mcp/authoring/trace_solver/_geometry.py`
  and import there.

(a) is simpler. Pick (a) unless there's a reason not to.

### 5. Tests

New file `kicad_mcp/tests/test_trace_tighten_label_wire_aware.py`:

- `test_label_clear_endpoint_no_existing_wires_matches_legacy` —
  Pass `existing_wires=None`. Output identical to today on a
  fixture with bodies + text obstacles but no wires.
- `test_label_clear_endpoint_dodges_perpendicular_wire` —
  Fixture: one already-emitted vertical wire on net "OTHER"
  crosses the default +X stub path of a label for net "LABEL".
  Assert the chosen endpoint is past the wire (one
  `PLACEMENT_GRID` step beyond, or whatever the +X-extension
  finds clear).
- `test_label_clear_endpoint_same_net_wire_does_not_block` —
  Fixture: vertical wire on net "FOO" crosses the +X stub path
  of a label ALSO for net "FOO". Assert the stub does not
  extend (same-net touch is fine — that's a legitimate
  T-junction).
- `test_label_clear_endpoint_unsolvable_falls_back_to_default` —
  Fixture: every +X extension up to `_LABEL_DETOUR_MAX_MM` is
  blocked by a wall of perpendicular wires. Assert the function
  returns the default +X endpoint (matches existing
  give-up behavior).
- `test_solver_off_byte_identical_voltage_divider` — Confirm
  the existing `voltage_divider.kicad_sch` round-trip is
  byte-identical (this is what the empty-list path guarantees,
  but assert it explicitly).
- `test_solar_charger_wire_crossings_drop` — Full pipeline via
  `roundtrip_solar_charger_inference.py` + `build_multi_sheet_project`
  with `use_trace_solver=True`. Count perpendicular wire
  crossings via the helper at
  `kicad_mcp/tests/test_trace_tighten_wire_crossing.py`'s
  `_count_perpendicular_crossings` (or
  `test_trace_tighten_overlap_crossing.py` which imports it).
  Assert crossings drop from 13 to ≤ 4 (target -70%). If your
  measurement shows ≤ 6 but not ≤ 4, document why and pick the
  tightest assertion that passes — don't set it loose.

### 6. Benchmark + render

Run `scripts/benchmark_solar_charger_tighten.py --label tighten-12-b3`
and quote:
- Total ERC + per-type breakdown (target: stays ≤ 33).
- Crossing count via the helper (target: 13 → ≤ 4).
- The output directory path.

### Decision constraints

- Default-off byte-identical: `solver_segments` is empty in
  default-off mode, so the new predicate is a no-op. Verify with
  the voltage_divider canary.
- ERC must stay ≤ 33. If it regresses, debug — but the
  +X-extension-only loop should be safe because it preserves the
  "same-axis extension" invariant that the existing code relies
  on for connectivity (see lines 256-260 of sch_writer.py for
  the rationale).
- Visible crossings drop from 13 to ≤ 4 (-70%). If you can't
  hit ≤ 4, quote what you got and explain. The investigation
  predicted DISPLAY_DATA_CMD's 7 crossings should all close
  (since the stub crossing it can now extend past).
- Don't touch upstream keepout. The 34/100 net-failure rate is
  the deeper cause but out of scope here — B3-reframed closes
  the symptom.
- Don't touch the trace_solver itself. The existing
  `_perpendicular_crosses` is exported / imported only;
  signature and behavior unchanged.
- Don't add cardinal switching (-X / +Y / -Y) to the extension
  loop. Lines 256-260 explain why: axis switching can T-junction
  onto another net's wire and electrically merge nets. Preserve
  +X-only extension.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solver-off canaries byte-identical (verify voltage_divider).
- Solar_charger parent ERC ≤ 33 (no regression).
- Solar_charger crossings 13 → ≤ 4 (target -70%).

## Don't touch

- `_perpendicular_crosses` itself — reuse only.
- `shift_parallel_overlaps`, `_pick_shift_sign` — tighten-11
  territory.
- `_score_variant`, `emit_wire_segments` — tighten-10 territory.
- `cleanup_segments` — investigation confirmed it HELPS
  (-7 crossings); don't disable or modify.
- Upstream keepout / placement — root cause but out of scope.

## What to return

1. **What landed** — function signature change + new predicate
   + 4 call-site threads + import (with file path:line).
2. **Test results** — pytest one-line.
3. **Solar_charger metrics**:
   - Total ERC + per-type breakdown (before vs after if you
     have the post-tighten-11 number handy; otherwise just
     "after").
   - Crossing count before (13) vs after.
   - Output dir path.
4. **Worktree path + branch** for merge.
5. **Decision conflicts** if any — especially if you find the
   `existing_wires` path doesn't help as much as the investigation
   predicted (e.g. DISPLAY_DATA_CMD stays at the same corridor
   because the LATE-emitted label-stubs are what move, not the
   EARLIER-emitted drawn-trace).

## Final sanity check

- All tests pass.
- voltage_divider byte-identical.
- `git diff main` reviewable in under 250 lines.
- The 6 (or more) new tests + the new predicate + signature
  change are the only production code edits. Imports, threading,
  test file are the bulk.

---

## Companion files referenced

- `kicad_mcp/authoring/sch_writer.py:140-270` — target function
- `kicad_mcp/authoring/sch_writer.py:438-680, 780-1200` —
  call sites + solver_segments scope
- `kicad_mcp/authoring/trace_solver/trace_lines_emitter.py:362`
  — `_perpendicular_crosses`
- `kicad_mcp/authoring/trace_solver/__init__.py` — export point
- `kicad_mcp/tests/test_trace_tighten_wire_crossing.py` /
  `test_trace_tighten_overlap_crossing.py` — crossing-count
  helper
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
- `design/phase_4d_trace_tighten_12_investigation_report.md` —
  recommendation source
