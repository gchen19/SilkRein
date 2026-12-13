# Sub-kickoff brief — Phase 4d-trace-tighten-6 (Round 3B, label-cluster anchor spread)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-6** — when multiple
SINGLE_LABEL anchors would land within
`LABEL_CLUSTER_RADIUS_MM` of each other, spread them along
their wire chains.

---

## Permission preflight

Standard allowlist. If denied, stop + report.

## Context

R2B's smart-label policy anchors each SINGLE_LABEL at "wire
endpoint farthest from cluster centroid" — but on dense MCU
sheets (visible in today's solar_charger subsystem_0 render),
several labels can collide at the same anchor area, producing
visible label stacking near the STM32 body. This sub-phase
spreads them along their respective trace chains.

## Read in order

1. `design/phase_4d_trace_tighten_strategy.md` —
   **§ 4d-trace-tighten-6**.
2. `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
   — `decide_labels` (the function you'll extend).
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/types.py` —
   `LabelDecision`, `WireSegment`.

## Deliverables

### Cluster-spread post-pass in `decide_labels`

After computing per-net `LabelDecision`s, add a post-pass:

1. Collect all `SINGLE_LABEL` decisions with their anchors.
2. Build a spatial index. For each anchor, find any other
   anchor within `LABEL_CLUSTER_RADIUS_MM = 4.0`.
3. For each cluster of ≥ 2 anchors:
   - Pick the longest wire chain in the cluster.
   - Walk that wire chain outward from the current anchor in
     `WALK_STEP_MM = 1.27` increments until the anchor lands
     ≥ `LABEL_CLUSTER_RADIUS_MM` from any other anchor.
   - Update the LabelDecision's anchor.
   - Cap walks at `MAX_WALK_STEPS = 20`.
4. If a chain is too short to walk: leave the anchor in place
   (best-effort).

Pure function; deterministic — process anchors in lex-id order.

### Tests

New file `kicad_mcp/tests/test_trace_tighten_label_cluster.py`:

- `test_no_cluster_unchanged` — 2 SINGLE_LABELs far apart. No
  movement.
- `test_cluster_of_2_spreads` — 2 labels within radius. After
  pass: pairwise distance ≥ radius.
- `test_cluster_of_4_all_spread` — 4 labels at same anchor area.
  After pass: all pairwise distances ≥ radius.
- `test_short_chain_best_effort` — label whose wire chain is
  shorter than walk distance. Label stays put.
- `test_solar_charger_no_visible_clustering` — full pipeline.
  Count anchor pairs within radius after pass; assert ≤ 5
  (was higher on baseline).

### Decision constraints

- Anchor moves only along the net's own wire segments — labels
  don't migrate to other nets.
- Original anchor preserved if walk would exceed
  `MAX_WALK_STEPS`.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solar_charger subsystem_0 eyeball: visibly less label
  stacking near the STM32 body.
- No new ERC errors.
- Solver-off byte-identical preserved.

## Don't touch

- `LabelPolicy` enum — preserve.
- `POWER_SYMBOLS_ONLY` / `NO_LABEL` / `PER_PIN_LABEL` paths —
  only `SINGLE_LABEL` anchors move.
- Round 3A's territory (`overlap_shift`) — Group A works there.
- Default-off path.

## What to return

1. **What landed** — cluster-spread post-pass.
2. **Test results** — one-line.
3. **Solar_charger metrics**:
   - Cluster pair count before vs after
   - Eyeball delta on subsystem_0 render
4. **Worktree path + branch** for merge.
5. **Decision conflicts**.

## Final sanity check

- All tests pass.
- `git diff main` reviewable in under 250 lines.

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy
- `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
  — `decide_labels` extension point
