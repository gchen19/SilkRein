# Next-session kickoff — intent-realizer slice 2 (M2 to the hand floor)

**Written 2026-06-15.** Entry point for the next session. Continues Track B of
`placement_step4_parallel_sprint_kickoff_2026-06-14.md`. Read that for the full
two-track picture; this is the focused "what to do next."

> **OUTCOME (SHIPPED `e50d63f`, same day).** The §"Slice 2 plan" below — group
> companions into clusters and explicitly pack each as a 2-D blob — was BUILT and
> MEASURED **worse**, then reverted. Radial cluster-stacking splays the blob outward
> and scores looser than the bare legalizer's natural side-by-side packing. The real
> root cause was the placer's **routing-channel courtyard inflation** (~0.25 mm/side
> grown onto every part before legalizing), which floors the pack ~0.5 mm looser than
> the tightly-tucked routed GOLD board and jittered the column. Fix shipped: a
> `tight` intent anchor (`Constraint.tight`) that legalizes the gold-replay
> companions + their anchor IC at the BARE courtyard; driver simplified to pure
> singleton placement. Results: tps61235 M2 5.15→2.89 (gold 2.39) / M4 0.83→1.0; bq
> 2.64→2.15; tps25810 M1 1.52→1.14 (M2 hair looser — splayed board, no column). All
> DRC-clean. **Lesson: when the legalizer loosens a tight seed, suspect courtyard
> inflation before reaching for explicit packing.** Open items in §"Other" still
> stand (B0 IntentRef, B3 agent e2e, Track A route-suite).

## Where we are (branch `phase19-krt-closure-kickoff`, unpushed local commits)

The placement **oracle is trustworthy** and the **intent-realizer's pose is won**:
- Metric suite (M1 pose / M2 tightness / M3 orient / M4 arrange) corpus-validated
  across **3 hand-authored GOOD boards** (tps61235, tps25810, bq25622) — `6edee5c`.
  Per-failure-mode gate, 22/22 green (`tests/test_placement_suite.py`).
- Intent-realizer slice 1 (`fc7829d`): recipe `gold_ref` → `intent_anchor_offsets`
  (gold DIRECTION + tight no-overlap-floor radius + column stacking). **Pose M1
  improves on all 3**: tps61235 2.66→1.13, tps25810 1.52→1.21, bq25622 2.92→1.90;
  M3=1.0. Renders datasheet-faithful.
- Routing steerability (Track A2): `route_through_waypoints` MCP tool shipped
  (`a8ee2b8`) — removable testpads steer FR through a point.

## The one problem slice 2 solves: M2 looseness

The realizer's tightness stays loose (tps61235 M2 **3.74 vs GOOD 2.39**) and the
column jitters (M4 0.833). **Measured root cause** (`700c877`): the realizer places
companions on **rays from the IC**; the hand packs them in **2-D CLUSTERS** (see
`renders/phase19/intent-review-2026-06-15/*_good.png` — a tight blob — vs
`*_intent.png` — a radial spread). Radial is intrinsically looser than a 2-D blob.
Already ruled out:
- hard-pin the ray targets → tighter (M2 3.06) but DRC overlaps (co-directional
  parts collide);
- greedy **radial** de-conflict → tried + reverted; double-spreads under the soft
  legalizer, still can't beat 2-D packing.

## Slice 2 plan — realize the `Cluster` intent (2-D packing)

1. **Group** companions into clusters: by region (co-directional, ≈within an
   angular band) and/or shared structure (the gold's columns/chains are one
   cluster each; co-directional decouplers form another). Start from the gold —
   `derive_gold` already has columns/chains; add a `clusters` field (the §8a
   Cluster intent) grouping the rest by angular proximity + net affinity.
2. **Pack each cluster as a tight 2-D blob** (not a ray): a small shelf/row-pack
   or grid within the cluster's footprint, oriented (active pad → pin), placed as
   a unit in the cluster's datasheet direction at the no-overlap floor.
3. **Place + DON'T let the legalizer loosen it**: either hard-pin the packed
   cluster, or add a tightness-preserving (inward-pulling) legalize pass. The
   kickoff's "legalizer vs tightness" decision lands here.
4. **Validate against the suite** (the bar is already trustworthy): target M2 →
   GOOD floor, M4 → 1.0, while keeping M1 low and M3=1.0, DRC-clean. Eyeball each
   `_intent.png` against `_good.png`.

Anchor: the suite + 3 GOOD boards mean "tighter" is now *measurable* — iterate the
packer until M2 approaches GOOD without regressing M1/M3/M4 or DRC.

## Other open items (after / alongside slice 2)

- **B0 plumbing** — `gold_ref` currently points at the corpus `derived_reference.json`
  (test data). For bundled recipes to ship intent, promote it to a first-class
  registered `IntentRef` (or ship the JSON in the recipe library). Decide before
  wiring intent into a shipped recipe.
- **B0 extractor** — repoint `extract_datasheet_layout` (VLM) to emit *intent*
  (clusters/abut/chain) instead of angles, agreeing on the IntentRef schema.
- **B3** — agent end-to-end: read datasheet → IntentRef → place → score → render.
- **Track A0/A1** — a `route_suite` (unconnected / DRC / hot-loop area / crit-net
  length vs the gold's routed copper) + measure how far FR's working levers reach
  on the gold placement. (A2 waypoint testpad already shipped.)

## Pointers
- Driver: `kicad_mcp/authoring/recipes/datasheet_placement.py` →
  `intent_anchor_offsets` (slice 1; extend for clusters). Compiler wiring:
  `compiler.py` gold_ref branch. Schema: `schema.py` `gold_ref`.
- Gate: `tests/test_placement_suite.py` (+ `placement_suite.py` derive_gold/metrics).
- References: `tests/datasets/hand_authored_references/{tps61235,tps25810,bq25622}/`
  (`good_placement.kicad_pcb` + frozen `derived_reference.json`).
- Validation harness (scratch, gitignored): `scratch/intent_realizer_validate_2026-06-15.py`
  (build default+intent, score, render).
- Review renders: `renders/phase19/intent-review-2026-06-15/` (good vs intent ×3).
