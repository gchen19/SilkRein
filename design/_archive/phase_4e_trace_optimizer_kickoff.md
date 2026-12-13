# Phase 4e — within-cluster trace optimizer (kickoff)

Continuing after the label resolver overhaul (commit `7d26d8e`).

## What this slice does

After parts are placed (Phase A BSP + Phase B FR/K-series) and BEFORE
the trace solver computes wire paths, iteratively move parts within
their own subsystem cluster until total trace length shortens AND no
wire crosses a component body. When a net's trace cannot be routed
without crossing a body, drop the wire and emit a net label instead
— the existing annotation_collisions resolver makes space for it.

## Out of scope

- Inter-subsystem moves (parts stay in their assigned cluster).
- Rotation. Parts stay at their current rotation; only translation.
- Pin swaps. Pin assignments come from the spec and don't change.
- Re-partitioning subsystems. The clustering is fixed input.

## Algorithm

```
def optimize_cluster_for_traces(parts, nets, cluster_bbox, body_bboxes):
    layout = current_positions(parts)
    traces = compute_mst_traces(parts, nets, layout)
    total_len = sum(t.length for t in traces)

    for iter in range(MAX_ITERS):
        improved = False
        for part in parts:
            best_pos, best_len = layout[part], total_len
            for cand in grid_neighbors(layout[part], cluster_bbox):
                new_layout = layout | {part: cand}
                if part_collides_with_body(part, cand, new_layout):
                    continue
                new_traces = compute_mst_traces(parts, nets, new_layout)
                if any(crosses_body(t, body_bboxes) for t in new_traces):
                    continue
                new_total = sum(t.length for t in new_traces)
                if new_total < best_len:
                    best_pos, best_len = cand, new_total
            if best_pos != layout[part]:
                layout[part] = best_pos
                total_len = best_len
                improved = True
        if not improved:
            break

    # Fallback: any net whose trace still crosses a body → use label.
    for net in nets:
        if route_crosses_body(net, layout, body_bboxes):
            mark_net_as_label(net)
    return layout
```

## Verification harness

Build `/tmp/trace_opt_sandbox/test_optimizer.py`:
- 3 parts (R1, R2, R3) at positions where initial placement creates
  a body-crossing wire: e.g. `R1 ──── R2` but `R3` sits between them.
- 2 nets: R1-R2, R2-R3.
- Run optimizer. Visually verify: parts moved so R3 isn't between
  R1 and R2; total length shortens; no body crossings.
- Render before+after via kicad-cli + obstacle-pool overlay.

Iterate against the rendered overlay until visibly clean BEFORE
applying to solar_charger.

## Integration

- New kwarg `use_trace_optimizer: bool = False` on `build_sch` and
  `build_multi_sheet_project`.
- `scripts/two_phase_render.py` opts in for benchmark renders.
- Default-off preserves voltage_divider + mcu_touch_display byte
  canaries.

## Followups (next slice)

- Label-fallback "make space" path: when wire is dropped in favor of
  a label, the label resolver may need to widen the available
  cluster bbox to fit the label without overlapping bodies. The
  current resolver only shifts within existing free space.
- Energy-minimization variant: instead of greedy "first improvement
  wins", score multiple candidate positions and pick the one with
  the lowest objective.
- Pin swap: when two pins on the same part connect to nets that
  would route better if their pins swapped (and the spec allows it),
  swap them.

## Test contract

45-test kickoff suite must remain green. Default-off
``use_trace_optimizer=False`` keeps voltage_divider + mcu_touch_display
byte-identical.
