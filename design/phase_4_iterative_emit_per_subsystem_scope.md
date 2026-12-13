# Phase 4 — Iterative emit + per-subsystem parallelism

Status: SCOPE (drafted 2026-05-18, after the single-pass emit-time-aware
placement landed in `8900329`).

## The architectural target

The user's framing:

> Iterative work — emit → check → update → emit → check, repeat.
> And, be able to parallelize the subsystems.

Today the pipeline is one-shot:

```
for each net in net_strategy_order:
    emit labels at first-clear-from-pin position
    append emitted bboxes to shared obstacle list
post-pass: run annotation_collisions resolver (shift loop)
```

The single-pass placement made progress (label × label -39%,
wire_thru_pin -31% on solar_charger mcu) but plateaued because:

* The FIRST net's labels are placed against an obstacle map of
  bodies only (no labels exist yet). They claim prime real estate.
* Later nets see the earlier labels but can't displace them — the
  earlier nets already committed.
* The annotation_collisions resolver then tries to shift the
  bad ones, but its candidate set is local-to-each-label and
  its iteration cap (16) is reached before a body-clear position
  is found in dense regions.

Net effect: labels in dense regions like the STM32 left-side pin
column stay at body-overlapping positions because no SINGLE pass
could see the future placements that would have made a better
ordering possible.

## The iterative model

```
INPUTS:
  obstacle_map = PreEmitObstacleMap (bodies, pin tips, free text)
  cluster_membership = dict[cluster_name, [refs]]
  nets = circuit.nets

PER SUBSYSTEM (parallelizable):
  local_obstacle_map = obstacle_map.slice_for_cluster(cluster_name)
  iter_count = 0
  while iter_count < MAX_ITERS:
    iter_count += 1
    bad_count = 0
    for each label in cluster's labels (priority order: rotation-locked, then dangling, then plain):
      old_position = label.position
      new_position = _label_clear_endpoint(
        pin, label.text, local_obstacle_map,
        excluding=label.own_bbox_in_map,
      )
      if new_position != old_position:
        local_obstacle_map.update(label, new_position)
        bad_count += (hard_overlap_count(new_position) > 0)
    if bad_count == 0:
      break  # converged
    if iter_count > 1 and no_changes_this_iter:
      break  # stuck

MERGE PHASE:
  for each label across subsystems:
    emit at its final position
```

## Key properties

**Convergence**: each iteration is monotonic-improving by score
(`(hard, soft, distance)` lex tuple, same as Stage 4 / emit-time
wide search). The shared obstacle map can only get denser, but
each label's score is bounded below by 0 — eventually the score
of a label after re-placement is ≥ its current score, and we
stop.

**Parallelism per subsystem**: the obstacle map slice for cluster
A contains:
* All bodies on the sheet (anyone's body can block anyone)
* All cross-cluster label positions (FROZEN from prior pass —
  treated as foreign)
* Cluster A's own bodies + pins + emitted labels (mutable)

Cluster B's slice is symmetric. The two slices share the FROZEN
cross-cluster labels but mutate independently. Sound for
parallelism: no two clusters write to the same row of the
obstacle map. Cross-cluster signals are LABELS — by definition,
the only inter-cluster "wire" is a name-binding, not a geometric
path.

**Two-phase iteration**: the loop runs in TWO modes:
1. Intra-cluster: re-place labels within each cluster's local
   slice; freeze cross-cluster labels.
2. Inter-cluster: re-place cross-cluster label glyphs at the
   sheet level, with intra-cluster labels frozen.

The two phases alternate. Each phase reduces ITS overlap count
without disturbing the other phase's frozen state. Convergence is
joint when both phases report no changes.

## Why this should work where single-pass didn't

The dense-region labels on solar_charger mcu (~50 labels per the
STM32 column) sit inside foreign bodies because:
* The body of the foreign chip is at a fixed location.
* The label sits at `pin + outward × stub_length` which lands in
  that body.
* The escape requires a perpendicular shift, but at single emit
  time no candidate was strictly better (the perpendicular shift
  collided with the NEXT label's prospective spot which didn't
  yet exist as an obstacle).

After one round of all labels emitted, the obstacle map is
maximally populated. A second pass sees:
* The labels above and below (so perpendicular shift to their
  position now collides).
* The labels two grids over (so a 2-grid perpendicular shift
  also collides).

But ALSO sees that the perpendicular shift TO THE FAR END of the
column (e.g., 12 grids up) is empty — those positions weren't
candidates in the local-only search but they're available now
that the resolver knows the whole column is committed.

The iterative pass essentially "compresses" labels in the column,
freeing up perpendicular space that the original local search
couldn't see.

## Concrete first increment (this commit if context allows)

Refactor the per-net label-emission loop in build_sch into a
callable function `_emit_labels_pass(nets, obstacle_map,
labels_so_far_list, …)`. The function appends to the shared
labels list and updates `emitted_label_bboxes`. Run it twice when
`use_iterative_emit_refinement=True`:
1. Pass 1: empty `emitted_label_bboxes`. All nets emit labels.
2. Pass 2: `emitted_label_bboxes` populated from pass 1.
   `labels_so_far_list` is CLEARED before pass 2 (we'll re-append
   below). Re-emit all labels seeing the full pass-1 picture.

Both passes use the same `_label_clear_endpoint` wide-search
branch from `8900329`. Pass 2 has strictly more information.

This is the simplest demonstration of the iterative idea. It
duplicates the work (full re-emission) but proves the model. A
follow-up can:
* Limit pass 2 to only re-emit the labels still in hard overlap
  (incremental, not full re-emission).
* Add the per-subsystem parallel structure once the iteration
  itself is proven on a serial implementation.

## Why pass-twice should help solar_charger

Pass 1 commits labels in net-name alphabetic order. Early
alphabetic nets claim positions. Pass 2 sees all of them and
picks better spots for the labels that were trapped.

The bound on improvement: bounded by the geometric room available.
If a region is physically impossible to satisfy, no number of
passes helps. But where space EXISTS but wasn't searched (because
the search was order-blind), the second pass finds it.

## Parallelism implementation (deferred)

Once iterative refinement is in place:

1. Partition labels by cluster (`subsystem` field on each part).
2. For each cluster, build its local obstacle map slice.
3. Run the iterative loop per-cluster in parallel (e.g., via
   `concurrent.futures.ProcessPoolExecutor` — pure-Python, no
   shared mutable state).
4. After all clusters converge, run the inter-cluster phase that
   refines cross-cluster label positions.

The work is embarrassingly parallel because each cluster's
`emitted_label_bboxes` is independent. Convergence is local to
each cluster.

## Out of scope

* Replacing the annotation_collisions resolver entirely. The
  resolver remains as a final safety net for items the iterative
  emit couldn't satisfy (truly impossible regions).
* Re-doing the trace solver per-iteration. The wires from
  drawn-strategy nets are stable across label iterations.
* Changing the `_label_clear_endpoint` candidate set. Same wide-
  search, called more times with richer state.

## Risk register

* **Performance**: pass-twice doubles the per-net label emit
  work. On solar_charger ~200 labels × 2 passes × 64 candidates
  each = ~25K candidate evaluations. Still subsecond.
* **Stability**: pass 2 might oscillate — label A moves to free
  position X, label B (whose prior position X was the obstacle
  blocking A) now moves to A's old position, freeing X again.
  Stop oscillation via score-monotonicity: pass 2's emit only
  commits a move if the new score is strictly less than the
  current score (existing Stage 4 criterion).
* **Determinism**: net-name alphabetic order is stable across
  runs, so the iteration is deterministic for a given spec. No
  randomness introduced.

## Next steps

1. Land the refactor that extracts the per-net loop into a
   reusable function.
2. Run pass-twice on solar_charger; measure body × label,
   label × pin_text, label × label deltas vs the single-pass
   baseline (`8900329`).
3. If pass-twice doesn't move body × label, the issue is
   geometric impossibility, not iteration — pivot to label
   demote/merge.
4. Parallelize per-subsystem.
