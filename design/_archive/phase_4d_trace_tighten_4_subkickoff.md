# Sub-kickoff brief — Phase 4d-trace-tighten-4 (Round 2B, root-sheet rail-label suppression)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-4** — extend the
smart-label policy to the root-sheet hierarchical-rail emission.

---

## Permission preflight

Standard allowlist. If denied, stop + report.

## Context

R2B (4d-trace-4) shipped per-net `LabelPolicy` for sub-sheets
but the root-sheet hierarchical-rail emitter in
`build_multi_sheet_project` emits per-rail labels outside
`decide_labels`'s scope. On solar_charger, this leaves ~9
unnecessary root-sheet rail labels and keeps the total label
drop at 78.2% vs the 80% strategy-doc target.

## Read in order

1. `design/phase_4d_trace_tighten_strategy.md` —
   **§ 4d-trace-tighten-4**.
2. `kicad_mcp/kicad_mcp/authoring/sch/hierarchy.py` —
   `build_multi_sheet_project`. Find the root-sheet hierarchical-
   rail emission loop (search for `hierarchical_label` near the
   root-sheet emit path).
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
   — `decide_labels` policy you'll reuse.

## Deliverables

### Refactor root-sheet hier-label emission

In `build_multi_sheet_project`'s root-sheet path:

```python
if use_trace_solver:
    # Compute per-rail policy
    rail_decisions = []
    for net_name in cross_sheet_nets:
        if _is_power_net(net_name):
            policy = LabelPolicy.POWER_SYMBOLS_ONLY
        else:
            policy = LabelPolicy.SINGLE_LABEL
        rail_decisions.append(LabelDecision(...))
    # Emit per policy:
    #   POWER_SYMBOLS_ONLY → no rail label
    #   SINGLE_LABEL → one label per rail at the clearest anchor
```

For SINGLE_LABEL, pick the anchor from the existing root-sheet
visualizer's per-rail position; run the clear-direction
subroutine.

### Tests

New file `kicad_mcp/tests/test_trace_tighten_root_rail.py`:

- `test_root_sheet_power_rails_no_label` — 2 cross-sheet power
  rails. Expected: root sheet has 0 power-rail labels (power
  symbols only).
- `test_root_sheet_signal_rails_single_label` — 2 cross-sheet
  signal rails. Expected: root sheet has 2 SINGLE_LABELs.
- `test_solar_charger_label_drop_crosses_80pct` — full pipeline.
  Assert total label drop ≥ 80% (was 78.2%).

### Decision constraints

- Hierarchical_label emission per sub-sheet is **preserved
  unchanged**. Only the root-sheet rail-label emission changes.
- Power-symbol emission unchanged.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solar_charger total label drop ≥ 80%.
- No new ERC errors.
- Solver-off byte-identical preserved.

## Don't touch

- Sub-sheet hier-label emission — preserve.
- Power-symbol emission — preserve.
- Round 2A's territory (`emit_wire_segments` / `solve_mst_pairs` /
  `decide_labels` core) — Group A subagent works there.
- Default-off path.

## What to return

1. **What landed** — root-sheet rail policy + wire-in.
2. **Test results** — one-line.
3. **Solar_charger label drop % before vs after**.
4. **Worktree path + branch** for merge.
5. **Decision conflicts**.

## Final sanity check

- All tests pass.
- `git diff main` reviewable in under 300 lines.

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy
- `kicad_mcp/kicad_mcp/authoring/sch/hierarchy.py` —
  build_multi_sheet_project
- `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
  — `decide_labels` / `LabelPolicy`
