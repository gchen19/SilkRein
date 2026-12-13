# Sub-kickoff brief — Phase 4d-trace-tighten-1 (Round 1, degenerate-coordinate handling)

This brief is handed to a subagent verbatim by the
4d-trace-tighten orchestrator. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-1 — degenerate-
coordinate handling**. After a 2026-04-29 investigation, this
was promoted to Round 1 (replacing the originally-scoped
cross-sheet stub fix, which targeted a non-bug — see strategy
doc § 4d-trace-tighten-X for the dropped slice).

This sub-phase closes the **biggest ERC residual on
solar_charger**: 31 `wire_dangling` micro-segment errors emitted
by the trace solver when pins on a net coincide at the same
world coordinate (e.g. USB-C SHIELD pads, multi-pad lib_symbols
that expose multiple pads at one geometric point).

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

Solar_charger full-pipeline run (subsystem inference → PMARS
stitch → multi-sheet emit + trace solver) today produces **106
ERC violations across both sub-sheets**:
- subsystem_0: 57 (incl. 20 `wire_dangling`, 3 `label_dangling`)
- subsystem_1: 49 (incl. 11 `wire_dangling`)

Inspecting the actual `wire_dangling` items reveals tiny
horizontal/vertical wires of length 0.0254 to 1.55 mm at
clustered coordinates — these are the trace solver's MST
emissions where two pins of the same net coincide at one world
point. Manhattan distance < the chosen rounding precision →
the MST emits a fragment wire that's not connected to
anything.

The fix: filter degenerate-coordinate MST edges before
emission. Skip both the wire AND the SINGLE_LABEL fallback that
gets triggered when MST didn't cover all pins.

## Read in order

1. `design/phase_4d_trace_tighten_strategy.md` —
   **§ 4d-trace-tighten-1** for the implementation sketch +
   **§ 4d-trace-tighten-X** for why the original Round 1 was
   dropped.
2. `kicad_mcp/kicad_mcp/authoring/trace_solver/mst_pair_solver.py`
   — `solve_mst_pairs` (where edges are produced).
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/trace_lines_emitter.py`
   — `emit_wire_segments` (where edges become wires).
4. `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
   — `decide_labels` (where SINGLE_LABEL fallback fires).
5. `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
   `TraceEdge`, `MstSolution`, `WireSegment`, `PinAnchor`.

## Deliverables

### Add `DEGENERATE_EPS_MM` constant + edge filter to `solve_mst_pairs`

In `mst_pair_solver.py`:

```python
DEGENERATE_EPS_MM = 0.01  # 10 microns — well below KiCad's 0.0254 minimum
```

In `solve_mst_pairs`, after the per-net candidate-node set is
built but before/inside the MST computation: filter pairs where
`abs(a.pos[0] - b.pos[0]) + abs(a.pos[1] - b.pos[1]) <
DEGENERATE_EPS_MM`. The resulting MST won't contain those edges.

Tracking degenerate clusters: extend `MstSolution` with a new
field `coincident_only_nets: list[str]` — nets where EVERY pin
is at coincident coords (no MST edges produced). The label
solver consumes this to know "this net is electrically a single
point; skip label entirely."

(Implementation choice: list, not set, for `MstSolution`'s
existing frozen-dataclass shape. Sorted deterministically.)

### Skip near-zero emit in `emit_wire_segments`

In `emit_wire_segments`:
- Skip any edge where the two endpoint anchors are within
  `DEGENERATE_EPS_MM` after rounding.
- Don't emit a `WireSegment` for degenerate pairs even if a
  variant produces one — return zero segments for that edge.

### Update `decide_labels` to consume coincident-only nets

In `decide_labels`:
- Read `mst.coincident_only_nets`.
- For each net in that list: `LabelPolicy.NO_LABEL` (no
  per-pin label, no SINGLE_LABEL fallback — the pads are
  electrically one point per the lib_symbol layout).
- Preserve existing logic for all other net cases.

### Tests

New file `kicad_mcp/tests/test_trace_solver_degenerate.py`:

- `test_4_coincident_pins_no_mst_edges` — 4 pads at one world
  coord on one net. Expected: 0 MST edges; `MstSolution.coincident_only_nets`
  contains the net; `LabelPolicy.NO_LABEL`.
- `test_mixed_coincident_plus_separated` — 4 coincident + 1
  separated pad on one net. Expected: 1 MST edge (to separated
  pad); net NOT in `coincident_only_nets`; `LabelPolicy` per
  existing rules (likely SINGLE_LABEL at outer endpoint).
- `test_threshold_just_below_eps` — 2 pins at distance
  `0.5 * DEGENERATE_EPS_MM` apart. Expected: filtered as
  degenerate.
- `test_threshold_just_above_eps` — 2 pins at distance
  `2 * DEGENERATE_EPS_MM` apart. Expected: MST edge present;
  WireSegment emitted.
- `test_emit_wire_segments_skips_degenerate` — feed an MST
  containing a degenerate-distance edge (constructed manually).
  Expected: 0 WireSegments returned for that edge.
- `test_deterministic_output` — same input → same output.
- `test_solver_off_byte_identical` — voltage_divider canary
  with `use_trace_solver=False` is byte-identical (degenerate
  filter only activates on the solver path).

### Solar_charger benchmark

In `test_trace_solver_degenerate.py`:

- `test_solar_charger_wire_dangling_drops` — run full pipeline
  (mirror the existing `test_solar_charger_label_count_drops`
  skipif pattern in `test_trace_solver_labels.py`). Run ERC
  via `kicad-cli` (use absolute path
  `/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli` if
  PATH lookup fails; or check both `shutil.which("kicad-cli")`
  AND the absolute KiCad.app path in the skipif). Assert
  `wire_dangling` count across both sub-sheets drops from 31
  to ≤ 5.

### Export

Update `kicad_mcp/kicad_mcp/authoring/trace_solver/__init__.py`:

```python
from .mst_pair_solver import solve_mst_pairs, DEGENERATE_EPS_MM
```

Plus `__all__`.

## Exit criteria

- All existing tests pass.
- New tests in `test_trace_solver_degenerate.py` pass.
- Solver-off byte-identical canaries preserved (verify
  voltage_divider, rc_filter, parallel_3, two_stage_lpf,
  role_grammar_minimal).
- Solar_charger full-pipeline benchmark (run the orchestrator's
  reference script — see Companion files below):
  - **Total ERC ≤ 75** across both sub-sheets (was 106)
  - **`wire_dangling` ≤ 5** (was 31)
  - **No new ERC error categories** introduced
  - Total label count drops by 3-5 from USB-C cluster
    suppression

## Don't touch

- `solve_mst_pairs`'s power-net Steiner-point logic — preserve.
- `emit_wire_segments`'s elbow-chooser / variant scoring —
  preserve.
- `shift_parallel_overlaps` / `cleanup_segments` /
  `decide_labels`'s non-degenerate paths — preserve.
- The legacy hier/global stub-and-label path in `sch_writer.py`
  — already correct (the investigation outcome).
- Default-off (`use_trace_solver=False`) path — must stay
  byte-identical across every existing canary.
- The cross-sheet stub fix territory (`build_sch`'s
  `hier_label_positions` kwarg) — that was the dropped slice;
  don't recreate it.

## What to return

1. **What landed** — `DEGENERATE_EPS_MM` constant + edge filter
   in `solve_mst_pairs` + `emit_wire_segments` skip + `decide_labels`
   coincident-only-net handling.
2. **Test results** — pytest one-line.
3. **Solar_charger metrics** (before vs after):
   - Total ERC count
   - `wire_dangling` count
   - Label count
4. **Worktree path + branch name** for merge.
5. **Decision conflicts** if any.

## Final sanity check

- All existing + new tests pass.
- Solver-off canaries byte-identical (run `pytest -k canary` or
  the existing `test_solver_off_byte_identical` patterns).
- `git status` shows only intended changes.
- `git diff main` reviewable in under 350 lines.

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy
- `kicad_mcp/kicad_mcp/authoring/trace_solver/` — pipeline modules
- `/tmp/pmars_solar_charger_v2.py` — orchestrator's reference
  benchmark script that exercises the full pipeline
  (extraction → subsystem inference → PMARS stitch →
  multi-sheet emit + trace solver). Reads cleanly; copy it
  into a fresh tmp file if needed.
- `renders/phase_4d_pmars/solar_charger_full_pipeline/` —
  pre-tighten baseline render + ERC reports
