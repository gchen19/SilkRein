# SR-197 S6 research — a sound O(k) locality test for the connectivity globals

Branch `feat/sch-gd-heldout-corpus`. Continues
`design/sch_gd_197_vlm_proxy_and_s5_2026-07-11.md` (§5c framed S6, §10 left
T1 needing ~10× on kit with "all remaining levers research-grade"). This
session attacks the stated blocker head-on:

> "verifying invariance cheaply without recomputing the global pass IS the
> research problem (union-find has no cheap sound locality test today)."

**Result: the blocker is retired.** A sound sufficient condition exists, costs
O(k) per candidate (k = moved coordinate occurrences, ~4–10 for a cap nudge),
and its measured hit rate on real descents is 64–97 % with **zero unsoundness
in 3,898 compared frames** across 4 boards. Harness + proof:
`kicad_mcp/scratchpad/s6_locality_test.py` (committed); raw:
`kicad_mcp/scratchpad/s6_locality_results.json`.

## 1. The test

The connectivity globals (`_build_wire_connectivity` → `_infer_wire_nets` →
`_detect_lethal_net_merge`) are pure functions of (a) the multiset of rounded
wire-endpoint coords with wire identity (edges), (b) label/power anchor
(coord, net) pairs, and (c) — via the `_infer_wire_nets` uncolored-component
FALLBACK at `boundary_score.py:1678` — wire interior SPANS vs anchor coords.

Between a cached frame and the current frame, let the *changed occurrences*
be wire endpoints and anchors whose coords changed, matched by uuid (in an
integrated implementation this is the mutation's undo list — free). Declare
the global outputs invariant iff:

1. no **vacated** coord had an unchanged occupant (no coincidence with
   unchanged structure lost);
2. no **entered** coord has an unchanged occupant (no new coincidence
   created);
3. the **grouping of changed occurrences by coord** is identical old vs new
   (mutual coincidences among moved items preserved — this subsumes the
   "uniform rigid delta" special case and handles revert+apply diffs and
   multi-group moves);
4. no wire/anchor added or removed, no anchor net changed;
5. every changed wire in an **uncolored component** gathers the same
   anchor-net set on its old span as its new span (the fallback's input);
6. no changed anchor enters/leaves the span of an unchanged uncolored wire.

Under 1–4 the old→new coord relabeling is a coincidence-graph isomorphism
fixing all unchanged coords, preserving wire membership and endpoint
coloring; 5–6 pin the span fallback. Hence the wire-net map is IDENTICAL
(same keys, same frozensets) and the net-merge violation set is identical up
to translated `location` coords of merges whose root coord moved — gate-safe,
because the refine/glue gates consume only counts, kinds, and areas, never
locations. (History: the first harness draft omitted 5–6 and measured exactly
2 unsound frames on tps61235 — both span-fallback crossings. With 5–6:
zero everywhere. The fallback is not a footnote; it is the one part of the
output that depends on wire INTERIOR geometry.)

Costs, per candidate: conditions 1–3 are O(k) dict lookups against a
coord→occupants index (maintained O(k) per move from the undo list);
5–6 are O(k × local) with a grid over uncolored-wire spans / anchor coords
(the harness brute-forces them, so its timed cost is an UPPER bound).

## 2. Measured (real `_run_once` descents, all score_pool calls captured)

| board | frames | hit rate | of which no-change | UNSOUND | missed wins | test µs (mean) | full conn+infer µs | ratio |
|---|---|---|---|---|---|---|---|---|
| tps61235 | 278 | 63.7 % | 122 | **0** | 5 | 4.2 | 205 | 49× |
| mcu_decoupling_congestion | 1 551 | **97.4 %** | 38 | **0** | 3 | 23.2 | 353 | 15× |
| esp_prog (held-out) | 1 077 | 83.9 % | 717 | **0** | 8 | 6.2 | 622 | 100× |
| sonde_u (held-out) | 992 | 86.9 % | 620 | **0** | 29 | 15.3 | 1 400 | 91× |
| **interf_u (held-out, T1-named)** | **6 450** | **92.1 %** | 4 345 | **0** | 21 | 73.1 | **26 425** | **361×** |

- **Soundness is 100 %** (0 predicted-invariant frames whose wire-net map or
  semantic merge set actually changed). Ground truth = full recompute per
  frame; merge compared coord-stripped (locations translate under rigid
  moves, see §1).
- "Missed wins" (predicted variant, actually invariant) are 0.3–3 % — the
  test is tight, not just sound.
- Variant reasons split two ways: `add_remove` (phase-2 label-slide stub
  appends + cross-actor surface swaps; dominant on tps61235/esp_prog) and
  genuine occupancy/grouping changes (dominant on mcu — real connectivity
  edits the gate MUST see). The mcu 97.4 % is the number that matters for
  T1: it is the phase-1 cap-nudge regime that scales with part count.
- The no-change column: on held-out boards 58–67 % of consecutive frames have
  IDENTICAL connectivity input (label rotations, caption/glyph moves, pierce
  candidates that touch no wire/anchor). A trivial input-equality memo
  (S6-a0 below) already covers those; the locality test earns its keep on
  mcu-like churn where only 2.5 % are no-change.
- **interf_u (added post-write, run on a CI-loaded box — µs are noisy but the
  within-run ratio stands): the full conn+infer pass costs ~26 ms/call at this
  net density, ×6 450 calls — a far larger e2e share than the post-S5.1
  cProfile 8 % suggested. At 92.1 % hit rate, S6-a ALONE is worth roughly
  25–30 % of interf_u's `_run_once` wall.** Its `fallback_anchor_crossing`
  count (34) also shows conditions 5–6 doing real work at scale. Its test-µs
  max (19 ms) is the harness's brute-force condition-5 scan over ~all anchor
  coords — the impl's grid removes that tail.

**Pairwise-delta upper bound** (same frames, deduped grid-candidate pairs, the
exact population score_pool's `sorted(_cand)` loop iterates; surface-swap
frames excluded):

| board | avg affected pairs / candidate | avg total pairs | share |
|---|---|---|---|
| tps61235 | 55.7 | 531 | 12.8 % |
| mcu | 157.1 | 1 584 | 9.4 % |
| esp_prog | 15.9 | 1 910 | **1.0 %** |
| sonde_u | 79.3 | 3 370 | **2.8 %** |

A candidate move touches 1–13 % of the pairwise work, and the share SHRINKS
as boards grow — the scaling property the kit 10× needs.

## 3. What this unlocks — the incremental-score substrate

The globals alone are only ~8 % of interf_u's `_score` post-S5.1; the prize is
that **proven-invariant globals make everything else delta-safe**. All four
kit wall actors (`refine_for_legibility._score`, glyph_pierce `_counts`, glue
`_score_fn`, stub-resolver) are the same shape: mutate-k-glyphs → full score →
accept/revert. One substrate serves them all:

- **S6-a0 — input-equality memo** (trivially sound, no locality test): cache
  (edges, anchors) dicts + global outputs per caller; on dict-equality, reuse.
  Catches 58–67 % of held-out frames and every revert-to-baseline re-score
  with a 2–4 entry LRU. Lowest-risk first slice.
- **S6-a — locality fast path**: on cache miss, diff frames (O(W) dict pass,
  still ≪ full pass), run conditions 1–6; hit → reuse cached map + merge set
  (translating moved merge locations); miss → full recompute + re-cache.
- **S6-b — persistent pool**: stop rebuilding the pool per `_score`; apply
  the move's undo list to a maintained pool (bbox updates on moved
  obstacles). Removes the 14.5 % build_pool share and gives S6-c its stable
  obstacle identity.
- **S6-c — pairwise delta**: cache violations keyed by ascending (i, j); per
  candidate, drop pairs touching changed obstacles, re-classify changed ×
  grid-neighbors, and rebuild the violation LIST in canonical (i, j) order.
  Consulted global indexes (`pin_tip_anchors`, `pin_owning_body`,
  `body_nets`) change only in moved entries; conservative invalidation =
  also re-classify any pair whose obstacle anchors a changed index coord.
- **S6-d — canonical resum for bit-exactness**: aw_cost totals and lex counts
  are float/int aggregates over ORDERED contribution sequences. Delta the
  sequences, then RE-SUM the full sequence in canonical order (O(V) float
  adds, ~µs) — bit-identical totals by construction, sidestepping
  float-associativity. Same trick for aw_cost's raw-scan and pin-text-crowd
  sources (ascending-index order) and hygiene counts (ints).
- **S6-e — hygiene + CA delta**: `detect_wire_hygiene` (per-wire×body) and
  the critical-attach proximity re-derive recompute only moved wires/pins.

State placement: per-CALLER cache threaded into `score_pool` (the descent
owns frame lineage; cross-actor interleaving makes a module-global cache
self-defeating — the capture stream showed actor switches as surface swaps).

Ceiling estimate (interf_u `_score` shares, §9 of the VLM doc): score_pool
37 % → ~×10 via S6-a/c (1–3 % affected pairs + 87 % globals hits),
aw_cost 30 %-billed (py-spy says less) → delta'd likewise, build_pool
14.5 % → O(k) via S6-b, hygiene 11.6 % + CA 7 % → S6-e. Realistic **5–15× on
`_score` at held-out scale**, compounding with the same substrate under the
other three kit actors. That is the T1 path.

## 4. Extension (not yet built): structured add/remove

Phase-2 label slides append/remove one stub wire per candidate (92/278
tps61235 frames). A single-edge addition has a provable structured delta
(the new edge bonds the slid label's coord back to its pin's component; the
map changes only by the new wire's entry when both endpoints resolve into one
already-colored component). Worth a rule when phase-2-heavy boards matter;
phase-1 dominates the T1 boards, so it is not on the critical path.

## 5. Implementation cautions (from the code audit)

- The impl must use RAW endpoints for span checks (`_seg_passes_through_point`
  tol 0.1) — the harness used rounded keys, fine for validation but not for
  the product path.
- Wire/anchor uuid stability across `build_pool_from_geometry` calls is the
  identity backbone for diffs — S6-b's persistent pool removes that
  dependency entirely (identity = the maintained obstacle object).
- **Do not reuse the raw parent forest on a locality-test hit.** Path-
  compressed parent POINTERS can reference moved coords from unmoved entries,
  so renaming the k moved keys is not enough (stale values ⇒ KeyError or
  wrong root). Resolve the forest ONCE at build into `coord → component_id`
  (O(W), amortized over its cache lifetime); under a passing move the
  maintenance is exactly O(k): delete the k old coords, insert the k new
  coords with their same component ids. `_detect_lethal_wire_through_pin`'s
  terminal exemption then reads current-coord component ids directly.
- `_detect_lethal_net_merge` skips `power:PWR_FLAG` by lib_id — name-based,
  move-invariant, no extra condition needed.
- Merge violation `location` = component root coord: translate cached
  locations for moved roots, or accept location drift (gate-safe; diagnose
  overlays would drift — prefer translating).

## 6. Next steps (ranked)

1. **S6-a0 + S6-a in `legibility_refine._score`** behind the existing
   byte-safety discipline (default-ON candidate: bit-identical by
   construction; validate with the S5 gate — 17 emit-goldens, pool contract,
   destack=False validator, then gate train).
2. **S6-b/c/d as one slice** (they only pay off together) on
   `refine_for_legibility` first, then port to glue `_score_fn`/pierce
   `_counts` the way S5.4 ported the pool build.
3. Re-wall interf_u/kit; if kit still misses T1, the remaining lever is
   S7 candidate pre-filter — which the incremental scorer makes sound
   (exact cheap re-scores, not heuristic bounds).

## 7. Session parallel track

SR-217 (wholesale post-hygiene final-frame guard for legibility_refine — the
VLM session's quality finding) delegated to a subagent on
`fix/217-final-frame-guard` off this branch's `5525e085`, own worktree
`~/SilkRoute`. Scorer-orchestration layer; no file collision
with this branch's score_pool work. Report pending at time of writing.
