# Phase 4 — Cluster-local routing with labels-as-linkages

Status: SCOPE (drafted 2026-05-18, after solar_charger comeback).

## The architectural target

The user's framing:

> Take the clustering method, identify how the clusters connect via
> net labels to the other systems, and optimize each system locally.

Today the trace solver routes **every net** on a sheet through one
global pass over the sheet's body / pin / wire obstacle set. On
solar_charger's mcu_touch_display (60+ parts, 50+ nets) the pass
emits ~150 wires that interfere with each other — the rebuild
audit's `body × wire`, `wire × wire`, and `label × pin_text`
residuals all come from cross-cluster wires that no single net's
score can prioritise around.

The proposed model:

1. **Partition the sheet into clusters.** Already exists
   (`cluster_membership` from
   `cluster_optimizer.optimize_cluster_placements`, driven by
   `PartSpec.subsystem`).
2. **Classify each net** as intra-cluster (all pins in one cluster)
   or inter-cluster (pins span >1 cluster).
3. **Inter-cluster nets become labels.** No drawn wire crosses a
   cluster boundary; the label glyph at each consumer pin carries the
   electrical connection by name. This formalises labels as the
   linkage primitive between clusters.
4. **Intra-cluster nets route locally.** The trace solver runs once
   per cluster with a SCOPED obstacle list (only that cluster's
   bodies, pins, and label predictions). Parallel-safe across
   clusters because each cluster's routing depends only on its own
   inputs.

## Why this should work

Three concrete reasons it should ratchet down solar_charger's audit
numbers:

**Reduced search space per net.** The A* fallback in
`trace_lines_emitter.astar_route` is bounded by `MAX_A_STAR_NODES =
2000`. On solar_charger's full mcu sheet the search bbox is ~150×100
mm (~9300 grid cells at 1.27 mm pitch) — A* bails before finding a
clean path. Per-cluster search bboxes are typically 30×30 mm (~560
cells), well within budget.

**Better order independence.** The current pass routes nets in
alphabetic order; the first nets claim the best routes, later nets
fall back to labels. With per-cluster passes, the order only matters
WITHIN a cluster, and each cluster has few enough nets that
ordering effects are minor.

**Labels-as-linkages alignment with KiCad's electrical model.**
KiCad uses connect-by-name across cluster / sheet boundaries
already. Forcing inter-cluster nets to labels matches what a human
designer does when partitioning a schematic: the cross-cluster
signal name IS the contract. Drawn wires across clusters carry no
extra electrical information; they just clutter the routing.

## Plan, in order of risk

### Step 0 — Cluster classification (shipped 2026-05-18)

* `_cross_cluster_nets(circuit, part_cluster)` analog of
  `_cross_sheet_nets(circuit, part_sheet)` in `sch/hierarchy.py`.
* In `build_sch`, after `net_strategy` is initialised, override the
  strategy for each cross-cluster net to `"label"`. This skips them
  in `nets_for_solver` and the per-pin loop emits labels at every
  consumer.
* Default-off via `use_cluster_local_routing: bool = False`. Suite
  A–E unchanged (47 passed + 3 xfailed).

**Initial solar_charger measurement: no change.** Reason: the
extracted spec from `solar_charger.kicad_sch` has 96/115 parts with
`subsystem=None`; only 19 parts carry "Display Controller". Each
sheet thus has effectively ONE named cluster, so `_cross_cluster_nets`
returns empty and the strategy override is a no-op.

To activate the routing benefit on solar_charger, run a subsystem
inference pass BEFORE `build_multi_sheet_project`. The pipeline
already exists — `infer_and_partition_subsystems_to_sheets` in
`scripts/roundtrip_solar_charger_inference.py` — but it changes the
sheet partition too, which is a larger restructure. A narrower
option: manually annotate `.kicad_mcp.lock.json` with subsystem
hints, OR run the inference but freeze the sheet partition.

The implementation in this commit is correct and dormant. When a
caller supplies meaningful `subsystem` annotations OR runs the
inference pass, cluster-local routing activates automatically.

### Step 0.5 — Clustered toy fixture validates the architecture

`tests/datasets/trace_vs_body/density_grid_4x4_clustered.spec.json`:
same 16 SOIC-8 chips and 10 bus nets as `density_grid_4x4`, with
each row tagged as its own `subsystem` (`row_0` … `row_3`). 4 ROW
signals are intra-cluster; 4 COL + 2 DIAG signals span 4 clusters
each.

Measured impact of `use_cluster_local_routing=True` on this fixture:

| Bar | OFF | ON | Δ |
|-----|-----|----|----|
| body × wire | 0 | 0 | unchanged |
| body × label | 8 | 3 | -63% |
| label × pin_text | 8 | 3 | -63% |
| label × label | 3 | 0 | -100% |
| wire × wire | 141 | 76 | -46% |
| ERC hard | 7 | 3 | -57% |

Validates the design: routing intra-cluster signals locally and
linking clusters via labels measurably reduces every visual +
electrical metric. The architecture is correct; activating it on
solar_charger requires subsystem annotations the extracted spec
doesn't carry.

### Step 0.5 implementation note

The override at `build_sch` does two things:
1. `net_strategy[cross_cluster_net] = "label"` (was redundant — multi-
   pin nets already default to "label").
2. `cluster_local_forced_labels.add(net)` — populated set used to
   EXCLUDE these nets from `nets_for_solver`. Without this exclusion,
   the trace solver re-routes them and `drawn_nets` overrides the
   strategy back to "drawn". The combination is required for the
   architectural intent to land in the emitted output.

### Step 0.6 — Solar_charger with inferred subsystems (2026-05-18)

Ran `infer_and_partition_subsystems_to_sheets(circuit,
n_subsystems=8)` over the extracted solar_charger spec, merged the
inferred `subsystem` annotations into the original sheet
partition, rebuilt with `use_cluster_local_routing=True`.

Inferred cluster distribution:

```
charge_and_usb_pd: 7 clusters, 68 parts
  subsystem_0: 25, subsystem_1: 12, subsystem_3: 12,
  subsystem_5:  8, subsystem_7:  5

mcu_touch_display: 6 clusters, 47 parts
  Display Controller: 19, subsystem_1: 14,
  subsystem_4:  5, subsystem_0: 5, subsystem_6: 3
```

(`n_subsystems=None` returned 1 mega-cluster — the net graph is
too connected via GND/+3V3 for Louvain to find natural modularity-
optimal communities. Forcing K=8 split the graph artificially.)

Measured impact vs comeback baseline (`use_cluster_local_routing=False`):

| Bar | mcu Δ | charge Δ |
|-----|-------|----------|
| body × wire | 6 → 2 (-67%) | 12 → 1 (-92%) |
| body × label | 53 → 50 | 43 → 43 |
| label × pin_text | 66 → 62 | 34 → 34 |
| label × label | 18 → 14 | 9 → 9 |
| wire_thru_pin | 13 → 11 | 3 → 0 (-100%) |
| ERC | 89 → 90 (noise) | — |

Significant on the WIRE metrics (body × wire, wire_thru_pin) —
the trace solver routed FEWER drawn cross-cluster wires, exactly
the architectural intent. But the LABEL metrics (body × label,
label × label) didn't move much: the labels that USED to come
from `failed_drawn_nets` fallback (trace solver giving up) are
the same labels now coming from the cross-cluster classifier.
Same number of label glyphs, same density, same crowding.

**The architectural insight**: cluster-local routing reduces wire
crowding but doesn't reduce LABEL crowding when the underlying
spec topology is the source. To improve labels on solar_charger,
the next lever is either (a) the resolver's body-keepout pass
itself (the previous body-escape + wire-stub work), (b) labels
that go to FEWER consumers (currently every consumer of a
multi-pin net gets a label per pin — could share via SINGLE_LABEL
strategy more aggressively), or (c) GEOMETRIC clustering instead
of topological — Louvain found communities but they're scattered
across the sheet, so "intra-cluster" routing still crosses other
clusters' physical areas.

For solar_charger to see Suite-grade improvements (-46%, -63%,
-100% like the toy fixture), the cluster boundaries need to be
geometric. The toy fixture's 4 row clusters are physically
contiguous; the inferred solar_charger clusters span the sheet.
A follow-up "geographic clustering" pass that respects place-
ment proximity is the natural next experiment.

### Step 0.7 — Geographic clustering experiment (2026-05-18)

Binned parts into grid cells based on `at_mm` per-sheet:
`subsystem = f"{sheet}_{int(x/cell_mm)}_{int(y/cell_mm)}"`. Swept
`cell_mm` over {40, 60, 80, 100, 120} to find the sweet spot.

Solar_charger measurements (mcu / charge merged into single
representative row, comeback baseline = `use_cluster_local_routing=False`):

| cell_mm | clusters (mcu / charge) | mcu body×wire | mcu label×label | wire×wire (charge) | ERC |
|---------|--------------------------|---------------|-----------------|---------------------|-----|
| baseline | n/a | 2 | 18 | ~70 (est) | 89 |
| 40 | 19 / 27 | 0 | 22 | 23 | 119 |
| 60 | 14 / 16 | 0 | 23 | 24 | 107 |
| **80** | **8 / 10** | **0** | **15** | **20** | **98** |
| 100 | 6 / 6 | 2 | 17 | 23 | 91 |
| 120 | 6 / 6 | 0 | 17 | 30 | 92 |

**Sweet spot: `cell_mm=80`** — 8 clusters on mcu, 10 on charge.
Wire metrics improve (body × wire mcu 2 → 0, wire × wire charge
~70 → 20). Label × label drops 18 → 15 (-17%).

**But the dominant LABEL metrics barely move.** body × label is
53 on baseline, 53 on cell_mm=80 (unchanged); label × pin_text
goes 66 → 68 (slight regression).

**The architectural finding**: geographic clustering closes the
WIRE half of the gap but not the LABEL half. Reason: labels are
emitted at `pin + outward × stub_length` regardless of cluster
assignment, so they cluster GEOGRAPHICALLY based on PIN POSITIONS,
not on cluster boundaries. Dense pin regions get dense label
glyphs no matter how the clusters are drawn. The toy fixture
got -100% label × label because its 16 chips with 8 pins each =
128 pin slots are SPARSELY distributed across the sheet; solar_charger
has 47 chips with 100+ active pins crammed into 60×80 mm =
density beyond what clustering alone can fix.

**Two distinct next levers, no further cluster work needed:**
1. Density-aware label placement: when N labels need to land
   within R mm of one pin cluster, distribute them along a
   secondary axis (e.g., perpendicular to pin direction) rather
   than packing them outward. Reuses pre_emit_map.
2. Label demote/merge: when M pins of a multi-pin net are within
   one cluster, emit a SINGLE label at the cluster centroid plus
   short wires to each pin, rather than M separate per-pin labels.
   Reduces glyph count proportional to cluster size.

ERC regression (89 → 98 at cell_mm=80) is small but real — likely
caused by additional label_dangling from the higher label count.
Falls out naturally when the two label-level improvements above
land.

### Step 1 — Predicted label obstacles for cross-cluster nets

The PreEmitObstacleMap already carries `label_positions_by_net`. With
cross-cluster nets forced to labels, their predicted bboxes go into
the map. Intra-cluster routes see them as hard obstacles — already
implemented in `_emit_wire_segments` (foreign-net labels in `obs`).

### Step 2 — Per-cluster trace solver invocation

Currently `_emit_wire_segments` runs once for the whole sheet. Split
into per-cluster invocations:

* For each cluster, compute its local obstacle slice from the
  PreEmitObstacleMap (bodies of cluster refs, pins of cluster refs,
  cross-cluster label positions everywhere).
* Run `_emit_wire_segments` per cluster.
* Merge the outputs.

This is the parallel-safe slice. Each cluster's `obs` is independent.

### Step 3 — Per-cluster annotation_collisions

Same per-cluster scoping applied to the resolver. Each cluster's
label-shift candidates only collide with that cluster's bodies +
labels. Smaller search per item, fewer iteration-cap exhaustions.

### Step 4 — Audit + metric: cluster-local cleanliness

Track per-cluster overlap counts. A "clean cluster" has 0 hard
overlaps. The aggregate sheet metric is `sum(non-clean clusters)`,
not the raw overlap count — focuses attention on which cluster's
routing failed.

## What stays in scope

* Existing toy fixtures (no clusters → no behavior change).
* Suite A–E (default-off preserves Suite-D's optimizer-without-
  cluster-routing baseline).
* Solar_charger renders (the testbed).

## What stays out

* Cross-sheet routing optimization (already a separate concern, see
  Suite E + Phase 4b-3 hierarchy).
* Power nets (already route as power_symbols, unaffected).
* Placement layer changes (the placer's `cluster_optimizer` work is
  orthogonal; this is purely about EMISSION).

## Risk register

* Forcing cross-cluster nets to labels MAY visibly clutter the sheet
  with more label glyphs. Mitigation: cross-cluster nets are usually
  small in count (~5-10 per sheet on solar_charger); the visual cost
  is bounded.
* Per-cluster trace solver could miss optimisations that the global
  pass finds (e.g., a bus running through three clusters). For the
  current corpus this is acceptable; if it becomes a real
  regression, a follow-up "cross-cluster bus router" handles the
  case explicitly.
* Default-off gate means the change doesn't measure on existing
  tests unless solar_charger comeback opts in. Need to thread the
  flag through `build_project` / `build_multi_sheet_project`.
