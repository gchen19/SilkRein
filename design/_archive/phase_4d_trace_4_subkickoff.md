# Sub-kickoff brief — Phase 4d-trace-4 (Round 2B, smart net-label placement)

This brief is **handed to a subagent verbatim** by the
4d-trace-solver orchestrator. Worktree-isolated.

You are implementing **Phase 4d-trace-4 — smart net-label
placement**. Decides which nets get `(label …)` blocks at all
when `use_trace_solver=True`, and where labels land for the nets
that still need them.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

Round 1 (4d-trace-1+2) shipped: when `use_trace_solver=True`,
nets get drawn as wire chains via MST. The current Round 1
implementation (per the orchestrator's brief) suppresses
per-pin labels for any net that got drawn, and keeps per-pin
labels for nets in `mst.skipped_nets`. **That's a coarse
suppress-all-or-keep-all policy.** This sub-phase replaces it
with the strategy doc's per-net rules.

Per `phase_4d_trace_solver_strategy.md` § 4d-trace-4:

| Net type | Label policy |
|---|---|
| Power nets (`GND`, `+V*`, `VCC`) | Power symbol per pin (existing). Emit `(label …)` only if MST couldn't route to a power symbol. |
| Cross-sheet | `(hierarchical_label …)` per sheet (existing). No per-pin signal label. |
| Single-sheet, ≤ 3 pins, MST drew all edges | No label needed — wire is the connectivity. |
| Single-sheet, > 3 pins OR MST couldn't draw all | Single label at the wire endpoint farthest from cluster centroid. |
| Net with explicit `purpose` / `criticality` | Always label, regardless of above. Author intent. |

Mirrors `tscircuit/schematic-trace-solver`'s `NetLabelPlacementSolver`
+ `availableFacingDirections` mechanic.

## Read in order

1. `design/phase_4d_trace_solver_strategy.md` — full strategy.
   Especially:
   - **§ 4d-trace-4** — the implementation sketch + the table
     above
   - **Locked decisions** — most relevant: #4
     (drawn-vs-labeled is decided per-net, not per-pin),
     #6 (solver pipeline staged + pure)
2. `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
   `MstSolution` (has `edges_per_net` and `skipped_nets`) and
   `WireSegment` (has `net_name` so you can map back).
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py`:
   - Skim the `build_sch` emission tail. Find where per-pin
     `(label …)` blocks are constructed (search for
     `(label "`).
   - Skim where power symbols are emitted
     (`_emit_power_symbol` or similar).
   - Skim `(hierarchical_label …)` emission for cross-sheet
     nets.

## Reference: tscircuit/schematic-trace-solver

`lib/solvers/NetLabelPlacementSolver/` —
their version. Most useful files (read via gh api):
- `SingleNetLabelPlacementSolver.ts` — per-net algorithm
- `anchors.ts` — where labels can anchor on a trace
- `geometry.ts` — direction-finding logic
- `collisions.ts` — collision-aware placement

You may port helpers with attribution.

## Deliverables

### `label_placement.py`

New file `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`:

```python
"""Phase 4d-trace-4 — Smart net-label placement.

Decides which nets need (label …) blocks emitted and where each
label anchors. Replaces the per-pin-label convention when
use_trace_solver=True.
"""

from enum import Enum

class LabelPolicy(Enum):
    NO_LABEL = "no_label"           # wire is the connectivity
    SINGLE_LABEL = "single_label"   # one label per net at a chosen anchor
    POWER_SYMBOLS_ONLY = "power_symbols_only"  # GND etc. — power symbols suffice
    PER_PIN_LABEL = "per_pin_label" # legacy fallback (skipped_nets)

@dataclass(frozen=True)
class LabelDecision:
    net_name: str
    policy: LabelPolicy
    # When SINGLE_LABEL or POWER_SYMBOLS_ONLY-with-fallback:
    anchor: Optional[tuple[float, float]] = None
    direction: Optional[str] = None   # "x+", "x-", "y+", "y-"


def decide_labels(
    nets: list[NetSpec],
    mst: MstSolution,
    segments: list[WireSegment],
    cross_sheet_nets: set[str],
    pin_anchors: dict[tuple[str, str], PinAnchor],
    obstacle_bboxes: list[tuple[float, float, float, float]],
) -> list[LabelDecision]: ...
```

Algorithm:

For each net:
1. **Cross-sheet** → emit `LabelPolicy.PER_PIN_LABEL` (legacy
   path will emit hierarchical_label per existing code).
2. **Has explicit `purpose` or `criticality` annotation** →
   `SINGLE_LABEL`. Anchor = wire endpoint farthest from
   cluster centroid. Pick the available cardinal direction
   (4 candidates) that lands in clear space (not on a body
   bbox).
3. **Power net** (`GND`, `+V*`, `VCC|VDD|VSYS|VBUS|VBAT`):
   - Power symbols already emit per pin. If MST routed all
     pins via power-symbol Steiner points → `POWER_SYMBOLS_ONLY`,
     no `(label …)`.
   - If any pin couldn't route to a power symbol → `SINGLE_LABEL`
     at that pin's tip; pick clear-direction.
4. **Single-sheet, ≤ 3 pins, MST drew all edges** → `NO_LABEL`.
5. **Single-sheet, > 3 pins OR MST didn't cover all** →
   `SINGLE_LABEL` at the segment endpoint farthest from cluster
   centroid; pick clear-direction.
6. **Skipped net** (single pin, etc.) → `PER_PIN_LABEL`
   (legacy).

The "pick clear-direction" subroutine: try `["x+", "x-", "y+",
"y-"]` in pin-outward order; pick the first where the label's
estimated rendered bbox doesn't overlap any obstacle. If all 4
collide, pick the original outward direction + emit
`warnings.warn(f"label for {net_name} couldn't find clear
direction")`.

### Wire into `build_sch`

Replace Round 1's coarse "suppress all per-pin labels for drawn
nets" with the per-net policy:

```python
if use_trace_solver:
    segments = emit_wire_segments(mst, body_bboxes, ...)
    segments = shift_parallel_overlaps(segments)
    label_decisions = decide_labels(
        spec.nets, mst, segments, cross_sheet_nets,
        pin_anchors, body_bboxes,
    )
    # For each label_decision:
    #   - PER_PIN_LABEL: keep existing per-pin emission
    #   - NO_LABEL: skip all label emission for this net
    #   - SINGLE_LABEL: emit one (label "<net>") at decision.anchor + decision.direction
    #   - POWER_SYMBOLS_ONLY: skip label emission; power symbols suffice
```

### Tests

New file `kicad_mcp/tests/test_trace_solver_labels.py`:

- `test_3_pin_signal_net_no_label` — 3 pins, all drawn via MST.
  Expected: `LabelPolicy.NO_LABEL` decided; 0 `(label …)` blocks
  in emit.
- `test_7_pin_signal_net_single_label` — 7 pins on one net.
  Expected: `SINGLE_LABEL`; exactly 1 `(label …)` block at the
  farthest-from-centroid wire endpoint.
- `test_gnd_net_power_symbols_only` — 5 caps + power symbol
  per pin; MST routes via Steiner points. Expected:
  `POWER_SYMBOLS_ONLY`; 0 `(label "GND")` blocks; power symbols
  emitted as before.
- `test_purpose_annotated_net_always_labels` — 2-pin signal
  net with `NetSpec.purpose = "..."`. Expected: `SINGLE_LABEL`
  even though only 2 pins.
- `test_cross_sheet_net_per_pin` — 2 pins on different sheets.
  Expected: `PER_PIN_LABEL` decision; existing
  hierarchical_label emission unaffected.
- `test_clear_direction_picked_when_outward_blocked` — pin
  outward direction is blocked by a body; expect label shifts
  to a clear cardinal.
- `test_warning_when_no_clear_direction` — fixture where all 4
  cardinals collide. Expected `warnings.warn`.
- `test_existing_canaries_solver_off_byte_identical` —
  voltage_divider, rc_filter, parallel_3, two_stage_lpf,
  role_grammar_minimal: solver-off output must stay byte-
  identical (default `use_trace_solver=False` is unchanged).

### Solar_charger metrics test

Add a smoke test in `test_trace_solver_labels.py`:

- `test_solar_charger_label_count_drops` — load
  `solar_charger/extracted_with_purposes.json`, run
  `infer_and_partition_subsystems_to_sheets`, build with
  `use_trace_solver=True`. Assert total `(label …)` count in
  emitted .kicad_sch files drops by ≥ 80% vs current baseline
  (snapshotted pre-Round-2B). Skip with `pytest.skipif` when
  the corpus file isn't present.

### Export

Update `kicad_mcp/kicad_mcp/authoring/trace_solver/__init__.py`:

```python
from .label_placement import (
    decide_labels, LabelDecision, LabelPolicy,
)
```

Plus `__all__`.

## Exit criteria

- All existing tests pass.
- New tests in `test_trace_solver_labels.py` pass.
- Solver-off byte-identical: every existing canary stays
  byte-identical with `use_trace_solver=False`.
- Solar_charger with solver+shift+labels on:
  - ERC clean (no new label_dangling, no power_pin_not_driven)
  - Total `(label …)` count drops ≥ 80% vs Round 1 baseline
  - Per-net `purpose` / `criticality` labels still emit (author
    intent preserved)
- `decide_labels` is pure + deterministic.

## Don't touch

- `mst_pair_solver.py` — Round 1's MST output is your input.
- `trace_lines_emitter.py` — Round 1's segment emission.
- `overlap_shift.py` — Round 2A's territory; you're parallel
  to that subagent. If Round 2A merged before yours, your code
  consumes its shifted segments. If not, work against the
  pre-shift segments — the integration check after merge will
  catch any composability issue.
- The placer (`_place_parts`) — upstream.
- Cross-sheet hierarchical_label emission code — preserve
  exactly.
- Power symbol emission code — preserve exactly; only suppress
  the `(label "GND")` block when policy says POWER_SYMBOLS_ONLY.

## What to return

1. **What landed** — `decide_labels` + `LabelDecision` +
   `LabelPolicy` + wire-in.
2. **Test results** — pytest one-line.
3. **Canary diff summary** — solver-off byte-identical for all 5
   canaries.
4. **Solar_charger metrics**:
   - Total label count before vs after
   - Power-symbols-only nets: count
   - Single-label nets: count
   - No-label nets: count
   - ERC label_dangling count (must be 0)
5. **Worktree path + branch name** for the merge.
6. **Decision conflicts** if any.

## Final sanity check

- All existing + new tests pass.
- Solver-off canaries byte-identical.
- `git status` shows only intended changes (new
  `label_placement.py`, new test file, `__init__.py` +
  `build_sch` edits).
- `git diff main` reviewable in under 400 lines.

---

## Companion files referenced

- `design/phase_4d_trace_solver_strategy.md` — strategy + decisions
- `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` — Round 1 types
- `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — `build_sch` integration
- `solar_charger/extracted_with_purposes.json` — corpus for the
  smoke test
- `scripts/roundtrip_solar_charger_inference.py` — integration test
- https://github.com/tscircuit/schematic-trace-solver — MIT reference
